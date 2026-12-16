"""Pushes to main must build Windows when a repo file that the bundle takes in changes.

``installer/mrfoundry.spec`` puts repo files into the bundle through paths written as
``REPO_ROOT / "..."``. The ``on: push: paths:`` filter of ``build-windows.yml`` has to match
each of them, or a push to main that changes only such a file (for example a page of the
offline user guide in ``docs/user/``) builds no new bundle (#1210).

A path that is a directory in the repo counts as covered when a file directly inside it is.
Only the literal form ``REPO_ROOT / "..."`` is found: a path built another way (``joinpath``,
an f-string) is not checked, so the spec keeps to that form. The workflow is read line by line,
without a YAML library, as in ``test_workflow_tool_paths.py``.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "installer" / "mrfoundry.spec"
WORKFLOW = ROOT / ".github" / "workflows" / "build-windows.yml"

# Spec paths that are not bundle inputs, with the reason.
# test_exemptions_are_still_in_the_spec fails when an entry no longer applies.
EXEMPT: dict[str, str] = {
    "build": "the git-ignored work directory the spec writes to, not a tracked input",
}

# REPO_ROOT followed by one or more ``/ "segment"`` parts.
_REPO_PATH = re.compile(r'\bREPO_ROOT((?:\s*/\s*"[^"\n]+")+)')
_SEGMENT = re.compile(r'"([^"\n]+)"')


def spec_repo_paths(text: str) -> set[str]:
    """Return the repo-relative paths that a spec names as ``REPO_ROOT / "..."``."""
    return {"/".join(_SEGMENT.findall(match.group(1))) for match in _REPO_PATH.finditer(text)}


def push_paths(text: str) -> list[str]:
    """Return the ``on: push: paths:`` block list of a workflow."""
    lines = text.splitlines()
    try:
        on = lines.index("on:")
    except ValueError:
        raise ValueError("no top-level on: key") from None
    items: list[str] = []
    section = ""
    in_paths = False
    for line in lines[on + 1 :]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            break
        if indent == 2:
            section = stripped.split(":", 1)[0]
            in_paths = False
        elif section == "push" and indent == 4:
            in_paths = stripped == "paths:"
        elif section == "push" and in_paths and stripped.startswith("- "):
            value = stripped[2:].split(" #", 1)[0].strip()
            items.append(value.strip("\"'"))
    if not items:
        raise ValueError("no on: push: paths: block list")
    return items


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    """Translate a GitHub filter pattern with ``*`` and ``**`` into a regular expression."""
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


def is_covered(path: str, patterns: list[str], root: Path = ROOT) -> bool:
    """Return whether a change to ``path`` (a file in it, for a directory) triggers the filter."""
    probe = f"{path}/any_file.md" if (root / path).is_dir() else path
    covered = False
    for pattern in patterns:
        negated = pattern.startswith("!")
        if _pattern_regex(pattern[1:] if negated else pattern).fullmatch(probe):
            covered = not negated
    return covered


def test_push_paths_cover_the_repo_files_the_spec_bundles() -> None:
    patterns = push_paths(WORKFLOW.read_text(encoding="utf-8"))
    inputs = spec_repo_paths(SPEC.read_text(encoding="utf-8")) - set(EXEMPT)
    assert "docs/user" in inputs, "the spec no longer names docs/user: update this test"
    missing = sorted(path for path in inputs if not is_covered(path, patterns))
    assert not missing, (
        f"installer/mrfoundry.spec bundles {missing} but the push paths of build-windows.yml "
        "do not match them, so a push to main that changes only one of them builds no bundle"
    )


@pytest.mark.parametrize("path", sorted(EXEMPT))
def test_exemptions_are_still_in_the_spec(path: str) -> None:
    assert path in spec_repo_paths(SPEC.read_text(encoding="utf-8")), (
        f"EXEMPT entry {path!r} is stale: remove it"
    )


def test_spec_repo_paths() -> None:
    text = """\
A = REPO_ROOT / "docs/theory/refs.bib"
B = (REPO_ROOT / "docs/user").glob("*.md")
C = load("x", REPO_ROOT / "tools" / "x.py")
D = OTHER_ROOT / "not/this"
"""
    assert spec_repo_paths(text) == {"docs/theory/refs.bib", "docs/user", "tools/x.py"}


def test_push_paths_reads_only_the_push_block() -> None:
    text = """\
name: X
on:
  # A comment.
  push:
    branches: [main]
    paths:
      - "a/**"  # a comment
      - 'b.txt'
      - c/*.py
  pull_request:
    paths:
      - "not/this"
jobs:
  paths:
    - "nor/this"
"""
    assert push_paths(text) == ["a/**", "b.txt", "c/*.py"]


def test_push_paths_needs_a_filter() -> None:
    with pytest.raises(ValueError, match="push: paths"):
        push_paths("name: X\non:\n  push:\n    branches: [main]\n")


@pytest.mark.parametrize(
    ("path", "patterns", "expected"),
    [
        ("docs/theory/refs.bib", ["docs/theory/refs.bib"], True),
        ("docs/theory/refs.bib", ["docs/user/**"], False),
        ("docs/user", ["docs/user/**"], True),
        ("docs/user", ["docs/user/*.md"], True),
        ("docs/user/images", ["docs/user/*.md"], False),
        ("docs/user/images", ["docs/user/**"], True),
        ("packages/mrf-app/src/mrfoundry/app/i18n", ["packages/*/src/**"], True),
        ("tools/x.py", ["tools/**", "!tools/x.py"], False),
    ],
)
def test_is_covered(path: str, patterns: list[str], expected: bool, tmp_path: Path) -> None:
    for directory in ("docs/user/images", "packages/mrf-app/src/mrfoundry/app/i18n"):
        (tmp_path / directory).mkdir(parents=True)
    assert is_covered(path, patterns, tmp_path) is expected
