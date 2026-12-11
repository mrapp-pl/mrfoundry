"""A path-filtered workflow must run on a pull request that changes a tool it calls.

When a workflow in ``.github/workflows/`` limits its ``pull_request`` trigger with ``paths``,
every ``tools/<name>.py`` that it runs (``python tools/...`` or ``python3 tools/...``) has to
match one of those paths. Otherwise a pull request that changes only that tool does not run
the workflow, and a break shows up only in the next scheduled or tagged run (#793).

The workflow files are read line by line, without a YAML library: the project does not
depend on one, and the filter is a plain block list under ``on: pull_request: paths:``.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW_FILES = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))

# Tools that a path-filtered workflow calls but that need not trigger it, with the reason.
# test_exemptions_are_still_needed fails when an entry no longer applies.
EXEMPT: dict[tuple[str, str], str] = {
    ("release.yml", "tools/check_release_version.py"): (
        "its step runs only for a pushed v* tag and is skipped in the pull request dry run; "
        "tools/tests/test_check_release_version.py covers it in CI"
    ),
}

_KEY = re.compile(r"^(?P<indent>[ ]*)(?P<key>[\w-]+|'[^']*'|\"[^\"]*\"):(?P<rest>.*)$")
_ITEM = re.compile(r"^(?P<indent>[ ]*)-[ \t]+(?P<value>.*)$")
_TOOL_CALL = re.compile(r"\bpython3?[ \t]+(?P<path>tools/[^\s'\"`]+?\.py)(?![\w.])")


def _strip_value(value: str) -> str:
    """Return a YAML scalar without its trailing comment and quotes."""
    value = value.strip()
    if value[:1] in {'"', "'"}:
        return value[1 : value.index(value[0], 1)]
    return value.split(" #", 1)[0].rstrip()


def _is_blank(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _block(lines: list[str], start: int, indent: int) -> list[str]:
    """Return the lines after ``start`` that are indented deeper than ``indent``."""
    block: list[str] = []
    for line in lines[start + 1 :]:
        if _is_blank(line):
            block.append(line)
            continue
        if len(line) - len(line.lstrip(" ")) <= indent:
            break
        block.append(line)
    return block


def _child(lines: list[str], key: str) -> tuple[int, str, list[str]] | None:
    """Find ``key:`` at the smallest indent of ``lines``.

    Return its indent, the rest of its line and its block, or None when it is missing.
    """
    keyed = [
        (i, m) for i, line in enumerate(lines) if not _is_blank(line) and (m := _KEY.match(line))
    ]
    if not keyed:
        return None
    top = min(len(m.group("indent")) for _, m in keyed)
    for i, match in keyed:
        if len(match.group("indent")) == top and _strip_value(match.group("key")) == key:
            return top, match.group("rest"), _block(lines, i, top)
    return None


def pull_request_paths(text: str) -> list[str] | None:
    """Return the ``on: pull_request: paths:`` list of a workflow, or None without one."""
    lines = text.splitlines()
    on = _child(lines, "on")
    if on is None:
        raise ValueError("no top-level on: key")
    _, _, on_block = on
    pull_request = _child(on_block, "pull_request")
    if pull_request is None:
        return None
    _, pr_rest, pr_block = pull_request
    if _strip_value(pr_rest):
        raise ValueError(f"pull_request is not a block mapping: {pr_rest.strip()!r}")
    paths = _child(pr_block, "paths")
    if paths is None:
        return None
    _, rest, path_block = paths
    if _strip_value(rest):
        raise ValueError(f"pull_request.paths is not a block list: {rest.strip()!r}")
    items: list[str] = []
    for line in path_block:
        if _is_blank(line):
            continue
        match = _ITEM.match(line)
        if match is None:
            raise ValueError(f"unexpected line in pull_request.paths: {line!r}")
        items.append(_strip_value(match.group("value")))
    return items


def tool_calls(text: str) -> set[str]:
    """Return the ``tools/<name>.py`` scripts that a workflow runs with ``python``."""
    return {m.group("path") for m in _TOOL_CALL.finditer(text)}


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    """Translate a GitHub filter pattern with ``*`` and ``**`` into a regular expression.

    GitHub also gives ``?``, ``+`` and ``[...]`` a meaning (``?`` and ``+`` repeat the preceding
    character). No workflow uses them, so they raise instead of being matched wrongly.
    """
    unsupported = sorted(set(pattern) & {"?", "+", "[", "]"})
    if unsupported:
        raise ValueError(f"unsupported filter pattern characters {unsupported} in {pattern!r}")
    parts: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(parts))


def is_covered(path: str, patterns: list[str]) -> bool:
    """Return whether ``path`` triggers a filter; a later ``!pattern`` excludes it again."""
    covered = False
    for pattern in patterns:
        negated = pattern.startswith("!")
        if _pattern_regex(pattern[1:] if negated else pattern).fullmatch(path):
            covered = not negated
    return covered


def uncovered_tools(text: str) -> set[str] | None:
    """Return the tools a path-filtered workflow runs but its paths miss; None without a filter."""
    paths = pull_request_paths(text)
    if paths is None:
        return None
    return {tool for tool in tool_calls(text) if not is_covered(tool, paths)}


FILTERED = [p for p in WORKFLOW_FILES if pull_request_paths(p.read_text(encoding="utf-8"))]


def test_some_workflows_have_a_paths_filter() -> None:
    assert "nightly.yml" in {p.name for p in FILTERED}


@pytest.mark.parametrize("path", FILTERED, ids=lambda p: p.name)
def test_pull_request_paths_cover_the_tools_a_workflow_runs(path: Path) -> None:
    missing = uncovered_tools(path.read_text(encoding="utf-8")) or set()
    missing -= {tool for name, tool in EXEMPT if name == path.name}
    assert not missing, (
        f"{path.name} runs {sorted(missing)} but its pull_request.paths does not list them, "
        "so a pull request that changes only one of them does not run the workflow"
    )


@pytest.mark.parametrize(("name", "tool"), sorted(EXEMPT))
def test_exemptions_are_still_needed(name: str, tool: str) -> None:
    missing = uncovered_tools((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert missing is not None, (
        f"{name} has no pull_request.paths filter: remove {tool!r} from EXEMPT"
    )
    assert tool in missing, f"EXEMPT entry ({name!r}, {tool!r}) is stale: remove it"


_NIGHTLY_LIKE = """\
name: X
on:
  schedule:
    - cron: "0 0 * * *"
  pull_request:
    paths:
      - .github/workflows/x.yml  # this file
      - 'tools/a.py'
      - "tools/b_*.py"
  push:
    paths:
      - tools/c.py
jobs:
  x:
    steps:
      - run: uv run python tools/a.py --flag
      - run: |
          uv run --no-project python3 tools/b_one.py \\
            out
          uv run python tools/c.py
      # A mention (tools/d.py) without python is not a call.
"""


def test_pull_request_paths_reads_the_block_list() -> None:
    assert pull_request_paths(_NIGHTLY_LIKE) == [
        ".github/workflows/x.yml",
        "tools/a.py",
        "tools/b_*.py",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "name: X\non:\n  pull_request:\n  push:\n    paths:\n      - a\n",
        "name: X\non: [push, pull_request]\n",
        "name: X\non:\n  push:\n    paths:\n      - a\n",
        "name: X\non:\n  pull_request:\n    branches: [main]\njobs:\n  paths:\n    - a\n",
    ],
)
def test_pull_request_paths_without_a_filter(text: str) -> None:
    assert pull_request_paths(text) is None


def test_pull_request_paths_rejects_a_flow_list() -> None:
    with pytest.raises(ValueError, match="block list"):
        pull_request_paths("on:\n  pull_request:\n    paths: [a, b]\n")


def test_pull_request_paths_rejects_a_flow_mapping() -> None:
    with pytest.raises(ValueError, match="block mapping"):
        pull_request_paths("on:\n  pull_request: {paths: [a]}\n")


@pytest.mark.parametrize("pattern", ["tools/?.py", "tools/a+.py", "tools/[ab].py"])
def test_is_covered_rejects_unsupported_patterns(pattern: str) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        is_covered("tools/a.py", [pattern])


def test_pull_request_paths_needs_on() -> None:
    with pytest.raises(ValueError, match="no top-level on"):
        pull_request_paths("name: X\njobs: {}\n")


def test_tool_calls() -> None:
    assert tool_calls(_NIGHTLY_LIKE) == {"tools/a.py", "tools/b_one.py", "tools/c.py"}


def test_uncovered_tools_ignores_push_paths() -> None:
    assert uncovered_tools(_NIGHTLY_LIKE) == {"tools/c.py"}


@pytest.mark.parametrize(
    ("path", "patterns", "expected"),
    [
        ("tools/a.py", ["tools/a.py"], True),
        ("tools/a.py", ["tools/b.py"], False),
        ("tools/notices_qt.py", ["tools/notices_*.py"], True),
        ("tools/sub/a.py", ["tools/*.py"], False),
        ("tools/sub/a.py", ["tools/**"], True),
        ("tools/a.py", ["tools/**", "!tools/a.py"], False),
        ("tools/a.py", ["!tools/a.py", "tools/**"], True),
        ("tools/a_py", ["tools/a.py"], False),
    ],
)
def test_is_covered(path: str, patterns: list[str], expected: bool) -> None:
    assert is_covered(path, patterns) is expected
