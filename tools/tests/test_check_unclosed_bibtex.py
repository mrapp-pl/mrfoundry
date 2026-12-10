"""Tests for ``tools/check_constants.py``, ``check_materials.py`` and ``check_profile.py``.

A BibTeX entry that is never closed hides every entry after it (issue #570). Each checker
prints it once, as one error line naming the file and the line of the entry (the checker
tests in ``packages/mrf-core/tests`` cover the missing-key errors next to it). The unclosed
entry goes at the end of a copy of a real file, so it hides none of the file's entries and the
tests do not depend on what ``data/`` cites. The profiles are the fictitious fixtures of
``tests/fixtures/profiles/``; the unclosed entry is made up for the tests.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS.parent
PUBLIC_BIB = REPO_ROOT / "docs" / "theory" / "refs.bib"
PROFILE_A = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"

# Put at the end of a real file, it hides none of that file's entries. Its ``@`` is on the
# second of its lines.
UNCLOSED_ENTRY = "% fictitious\n@misc{Unclosed1999,\n  title = {x},\n"

# Long enough for a slow machine.
RUN_TIMEOUT_S = 120


def make_unclosed(bib: Path, source: Path) -> int:
    """Write ``source`` with the unclosed entry after it to ``bib``; return the entry's line."""
    text = source.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        text += "\n"
    bib.write_text(text + UNCLOSED_ENTRY, encoding="utf-8")
    return text.count("\n") + 2


def run_tool(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLS / name), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
    )


def assert_one_unclosed_line(
    completed: subprocess.CompletedProcess[str], path: Path, line: int
) -> None:
    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    lines = [
        entry for entry in completed.stderr.splitlines() if entry.startswith(f"error: {path}:")
    ]
    assert lines == [
        f"error: {path}: line {line}: BibTeX entry @misc{{Unclosed1999 is never closed (add its "
        "closing '}'), so any entry after it is ignored"
    ], completed.stderr
    # The unclosed entry is the only error: it hides none of the file's entries.
    assert ", 1 error(s)," in completed.stderr, completed.stderr


@pytest.mark.parametrize("tool", ["check_constants.py", "check_materials.py"])
def test_an_unclosed_entry_is_one_error_line(tmp_path: Path, tool: str) -> None:
    bib = tmp_path / "refs.bib"
    line = make_unclosed(bib, PUBLIC_BIB)
    completed = run_tool(tool, "--bib", str(bib))
    assert_one_unclosed_line(completed, bib, line)


def test_check_profile_reports_an_unclosed_public_bib_once(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    line = make_unclosed(bib, PUBLIC_BIB)
    completed = run_tool("check_profile.py", "--path", str(PROFILE_A), "--bib", str(bib))
    assert_one_unclosed_line(completed, bib, line)


def test_check_profile_reports_an_unclosed_profile_refs_bib_once(tmp_path: Path) -> None:
    profile = tmp_path / "a"
    shutil.copytree(PROFILE_A, profile)
    refs = profile / "refs.bib"
    line = make_unclosed(refs, PROFILE_A / "refs.bib")
    completed = run_tool("check_profile.py", "--path", str(profile))
    # No key is checked against it and the content hash, which covers it, is not compared.
    assert_one_unclosed_line(completed, refs, line)
