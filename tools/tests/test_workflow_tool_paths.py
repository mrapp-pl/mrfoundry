"""A path-filtered workflow must run on a pull request that changes a tool it calls.

When a workflow in ``.github/workflows/`` limits its ``pull_request`` trigger with ``paths``,
every ``tools/<name>.py`` that it runs (``python tools/...`` or ``python3 tools/...``) has to
match one of those paths. Otherwise a pull request that changes only that tool does not run
the workflow, and a break shows up only in the next scheduled or tagged run (#793).

The same holds for the ``tools/`` modules that such a tool imports, directly or through another
imported module: ``import x``, ``from x import y`` and ``importlib.import_module("x")`` with a
literal name, where ``tools/x.py`` exists (#832). A module loaded from a file path (for example
with ``importlib.util.spec_from_file_location``) is not followed.

``build-windows.yml`` has the same list under ``push`` and ``pull_request``, and it also covers
the test files that its pytest step runs and the other files that the job reads (#2361).

The workflow files are read line by line, without a YAML library: the project does not
depend on one, and the filter is a plain block list under ``on: <event>: paths:``.
"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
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


def event_paths(text: str, event: str) -> list[str] | None:
    """Return the ``on: <event>: paths:`` list of a workflow, or None without one."""
    lines = text.splitlines()
    on = _child(lines, "on")
    if on is None:
        raise ValueError("no top-level on: key")
    _, _, on_block = on
    trigger = _child(on_block, event)
    if trigger is None:
        return None
    _, event_rest, event_block = trigger
    if _strip_value(event_rest):
        raise ValueError(f"{event} is not a block mapping: {event_rest.strip()!r}")
    paths = _child(event_block, "paths")
    if paths is None:
        return None
    _, rest, path_block = paths
    if _strip_value(rest):
        raise ValueError(f"{event}.paths is not a block list: {rest.strip()!r}")
    items: list[str] = []
    for line in path_block:
        if _is_blank(line):
            continue
        match = _ITEM.match(line)
        if match is None:
            raise ValueError(f"unexpected line in {event}.paths: {line!r}")
        items.append(_strip_value(match.group("value")))
    return items


def pull_request_paths(text: str) -> list[str] | None:
    """Return the ``on: pull_request: paths:`` list of a workflow, or None without one."""
    return event_paths(text, "pull_request")


def tool_calls(text: str) -> set[str]:
    """Return the ``tools/<name>.py`` scripts that a workflow runs with ``python``."""
    return {m.group("path") for m in _TOOL_CALL.finditer(text)}


def _is_import_module(func: ast.expr) -> bool:
    """Return whether ``func`` is ``importlib.import_module`` or a bare ``import_module``."""
    if isinstance(func, ast.Attribute):
        return (
            func.attr == "import_module"
            and isinstance(func.value, ast.Name)
            and func.value.id == "importlib"
        )
    return isinstance(func, ast.Name) and func.id == "import_module"


def imported_names(source: str) -> set[str]:
    """Return the top-level module names that ``source`` imports.

    Covers ``import x`` and ``import x.y`` (gives ``x``), absolute ``from x import y`` and
    ``importlib.import_module("x")`` with a literal name. Relative imports are skipped: ``tools/``
    is not a package.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                names.add(node.module.split(".", 1)[0])
        elif (
            isinstance(node, ast.Call)
            and _is_import_module(node.func)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            names.add(node.args[0].value.split(".", 1)[0])
    return names


def imported_tools(tool: str, tools_dir: Path = TOOLS) -> set[str]:
    """Return the ``tools/<name>.py`` modules that ``tool`` imports, directly or transitively.

    ``tool`` is a path like ``tools/sbom_native.py``; the result does not contain it. A name is a
    tools module only when ``<tools_dir>/<name>.py`` exists, so the standard library and the
    installed packages are left out.
    """
    found: set[str] = set()
    todo = [tool]
    while todo:
        current = todo.pop()
        file = tools_dir / Path(current).relative_to("tools")
        if not file.is_file():
            raise ValueError(f"{current} does not exist")
        source = file.read_text(encoding="utf-8")
        for name in sorted(imported_names(source)):
            module = f"tools/{name}.py"
            if module != tool and module not in found and (tools_dir / f"{name}.py").is_file():
                found.add(module)
                todo.append(module)
    return found


def required_tools(text: str, exempt: set[str] | None = None, tools_dir: Path = TOOLS) -> set[str]:
    """Return the tools a workflow runs, minus ``exempt``, and the tools modules they import."""
    called = tool_calls(text) - (exempt or set())
    required = set(called)
    for tool in called:
        required |= imported_tools(tool, tools_dir)
    return required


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


def uncovered_imports(
    text: str, exempt: set[str] | None = None, tools_dir: Path = TOOLS
) -> set[str] | None:
    """Return the tools modules that a path-filtered workflow's tools import but its paths miss.

    Tools in ``exempt`` are not followed, but they still count when another tool imports them.
    The tools the workflow runs itself are left to ``uncovered_tools``. None without a filter.
    """
    paths = pull_request_paths(text)
    if paths is None:
        return None
    checked = tool_calls(text) - (exempt or set())
    return {
        module
        for module in required_tools(text, exempt, tools_dir) - checked
        if not is_covered(module, paths)
    }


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


@pytest.mark.parametrize("path", FILTERED, ids=lambda p: p.name)
def test_pull_request_paths_cover_the_modules_a_tool_imports(path: Path) -> None:
    exempt = {tool for name, tool in EXEMPT if name == path.name}
    missing = uncovered_imports(path.read_text(encoding="utf-8"), exempt) or set()
    assert not missing, (
        f"{path.name} runs tools that import {sorted(missing)} but its pull_request.paths does "
        "not list them, so a pull request that changes only one of them does not run the workflow"
    )


@pytest.mark.parametrize(("name", "tool"), sorted(EXEMPT))
def test_exemptions_are_still_needed(name: str, tool: str) -> None:
    missing = uncovered_tools((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert missing is not None, (
        f"{name} has no pull_request.paths filter: remove {tool!r} from EXEMPT"
    )
    assert tool in missing, f"EXEMPT entry ({name!r}, {tool!r}) is stale: remove it"


def _build_windows() -> str:
    return (WORKFLOWS / "build-windows.yml").read_text(encoding="utf-8")


def test_build_windows_has_the_same_paths_for_pushes_and_pull_requests() -> None:
    push = event_paths(_build_windows(), "push")
    assert push, "build-windows.yml has no push.paths filter"
    assert pull_request_paths(_build_windows()) == push, (
        "build-windows.yml: push.paths and pull_request.paths must be the same list"
    )


def test_build_windows_paths_cover_the_tests_it_runs() -> None:
    _, jobs = _build_windows().split("\njobs:\n", 1)
    # The backtick is PowerShell's line continuation: only the arguments of pytest have it.
    tests = set(re.findall(r"^[ ]+(tools/tests/test_\w+\.py)(?: `)?$", jobs, re.MULTILINE))
    assert tests, "no test files found in the pytest step of build-windows.yml"
    paths = pull_request_paths(_build_windows()) or []
    missing = sorted(test for test in tests if not is_covered(test, paths))
    assert not missing, f"build-windows.yml runs {missing} but its path lists do not have them"


@pytest.mark.parametrize(
    "path",
    [
        ".gitattributes",
        ".github/actions/setup-uv-qt/action.yml",
        ".github/workflows/build-windows.yml",
        "LICENSE",
        "conftest.py",
        "docs/theory/refs.bib",
        "docs/user/README.md",
        "installer/mrfoundry.spec",
        "packages/mrf-app/LICENSE",
        "packages/mrf-app/hatch_build.py",
        "packages/mrf-app/src/mrfoundry/app/main.py",
        "packages/mrf-native/CMakeLists.txt",
        "packages/mrf-native/src/native.cpp",
        "pyproject.toml",
        # tools/third_party_licenses.py loads the notices modules by file path.
        "tools/notices_h5py.py",
        "tools/notices_native.py",
        "tools/notices_ocp.py",
        "tools/notices_qt.py",
        "tools/notices_vtk.py",
        "uv.lock",
    ],
)
def test_build_windows_paths_cover_the_files_the_job_reads(path: str) -> None:
    assert (ROOT / path).is_file(), f"{path} does not exist: correct this test"
    assert is_covered(path, pull_request_paths(_build_windows()) or [])


@pytest.mark.parametrize(
    "path",
    ["README.md", "docs/cli.md", "packages/mrf-app/tests/test_cli.py", "tools/bench_edt.py"],
)
def test_build_windows_paths_leave_out_other_files(path: str) -> None:
    assert not is_covered(path, pull_request_paths(_build_windows()) or [])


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


def test_event_paths_reads_the_list_of_the_event() -> None:
    assert event_paths(_NIGHTLY_LIKE, "push") == ["tools/c.py"]
    assert event_paths(_NIGHTLY_LIKE, "merge_group") is None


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


def test_imported_names() -> None:
    source = """\
import os, json
import importlib.metadata
from pathlib import Path
from . import relative
from .sibling import thing
import importlib
from importlib import import_module

a = importlib.import_module("tool_a")
b = import_module("tool_b.sub")
c = importlib.import_module(NAME)
d = other.import_module("not_this")
"""
    assert imported_names(source) == {
        "os",
        "json",
        "importlib",
        "pathlib",
        "tool_a",
        "tool_b",
    }


def _write_tools(tools_dir: Path, files: dict[str, str]) -> None:
    tools_dir.mkdir()
    for name, source in files.items():
        (tools_dir / name).write_text(source, encoding="utf-8")


def test_imported_tools_follows_imports_transitively(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    _write_tools(
        tools_dir,
        {
            "main.py": 'import importlib, re\nimport helper\nx = importlib.import_module("dyn")\n',
            "helper.py": "from deep import thing\nimport main\n",
            "dyn.py": "import sys\n",
            "deep.py": "import helper\n",
            "unused.py": "",
        },
    )
    assert imported_tools("tools/main.py", tools_dir) == {
        "tools/helper.py",
        "tools/dyn.py",
        "tools/deep.py",
    }


_RELEASE_LIKE = """\
on:
  pull_request:
    paths:
      - 'tools/main.py'
      - 'tools/skipped.py'
jobs:
  x:
    steps:
      - run: python3 tools/main.py
      - run: python3 tools/skipped.py
"""


def test_uncovered_imports(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    _write_tools(
        tools_dir,
        {
            "main.py": 'import importlib\nh = importlib.import_module("helper")\n',
            "helper.py": "",
            "skipped.py": "import other\n",
            "other.py": "",
        },
    )
    assert uncovered_imports(_RELEASE_LIKE, tools_dir=tools_dir) == {
        "tools/helper.py",
        "tools/other.py",
    }
    assert uncovered_imports(_RELEASE_LIKE, {"tools/skipped.py"}, tools_dir) == {"tools/helper.py"}
    covered = _RELEASE_LIKE.replace("      - 'tools/skipped.py'\n", "      - 'tools/*.py'\n")
    assert uncovered_imports(covered, tools_dir=tools_dir) == set()
    assert uncovered_imports("on:\n  push:\n", tools_dir=tools_dir) is None


def test_main_release_yml_missed_the_notices_modules() -> None:
    """The paths filter of release.yml before #832 misses the modules sbom_native imports."""
    before = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    for module in ("notices_h5py", "notices_native", "notices_ocp", "notices_qt", "notices_vtk"):
        before = before.replace(f"      - 'tools/{module}.py'\n", "")
    assert "notices_" not in before.split("permissions:", 1)[0]
    assert uncovered_imports(before, {"tools/check_release_version.py"}) == {
        "tools/notices_h5py.py",
        "tools/notices_native.py",
        "tools/notices_ocp.py",
        "tools/notices_qt.py",
        "tools/notices_vtk.py",
    }


def test_uncovered_imports_counts_an_exempt_tool_that_another_tool_imports(
    tmp_path: Path,
) -> None:
    tools_dir = tmp_path / "tools"
    _write_tools(tools_dir, {"main.py": "import skipped\n", "skipped.py": ""})
    text = _RELEASE_LIKE.replace("      - 'tools/skipped.py'\n", "")
    assert uncovered_imports(text, {"tools/skipped.py"}, tools_dir) == {"tools/skipped.py"}
    assert uncovered_imports(_RELEASE_LIKE, {"tools/skipped.py"}, tools_dir) == set()


def test_imported_tools_reads_a_tool_in_a_subdirectory(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    _write_tools(tools_dir, {"a.py": "import b\n", "b.py": "", "helper.py": ""})
    (tools_dir / "sub").mkdir()
    (tools_dir / "sub" / "a.py").write_text("import helper\n", encoding="utf-8")
    assert imported_tools("tools/sub/a.py", tools_dir) == {"tools/helper.py"}


def test_imported_tools_rejects_a_missing_tool(tmp_path: Path) -> None:
    tools_dir = tmp_path / "tools"
    _write_tools(tools_dir, {})
    with pytest.raises(ValueError, match=r"tools/gone\.py does not exist"):
        imported_tools("tools/gone.py", tools_dir)
