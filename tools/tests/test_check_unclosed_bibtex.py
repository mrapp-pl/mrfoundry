"""Tests for ``tools/check_constants.py``, ``check_materials.py`` and ``check_profile.py``.

A BibTeX entry that is never closed hides every entry after it (issue #570). Each checker
prints it once, as one error line naming the file and the line of the entry (the checker
tests in ``packages/mrf-core/tests`` cover the missing-key errors next to it). The profiles are
the fictitious fixtures of ``tests/fixtures/profiles/``; the unclosed entry is made up for the
tests.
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

# Put in front of a real file, it hides every entry of that file.
UNCLOSED_ENTRY = "% fictitious\n@misc{Unclosed1999,\n  title = {x},\n"

# Long enough for a slow machine.
RUN_TIMEOUT_S = 120


def make_unclosed(bib: Path, source: Path) -> None:
    bib.write_text(UNCLOSED_ENTRY + source.read_text(encoding="utf-8"), encoding="utf-8")


def run_tool(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLS / name), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
    )


def assert_one_unclosed_line(completed: subprocess.CompletedProcess[str], path: Path) -> None:
    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    lines = [line for line in completed.stderr.splitlines() if line.startswith(f"error: {path}:")]
    assert lines == [
        f"error: {path}: line 2: BibTeX entry @misc{{Unclosed1999 is never closed (add its "
        "closing '}'), so every entry after it is ignored"
    ], completed.stderr


@pytest.mark.parametrize("tool", ["check_constants.py", "check_materials.py"])
def test_an_unclosed_entry_is_one_error_line(tmp_path: Path, tool: str) -> None:
    bib = tmp_path / "refs.bib"
    make_unclosed(bib, PUBLIC_BIB)
    completed = run_tool(tool, "--bib", str(bib))
    assert_one_unclosed_line(completed, bib)
    assert "1 error(s)" in completed.stderr


def test_check_profile_reports_an_unclosed_public_bib_once(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    make_unclosed(bib, PUBLIC_BIB)
    completed = run_tool("check_profile.py", "--path", str(PROFILE_A), "--bib", str(bib))
    assert_one_unclosed_line(completed, bib)


def test_check_profile_reports_an_unclosed_profile_refs_bib_once(tmp_path: Path) -> None:
    profile = tmp_path / "a"
    shutil.copytree(PROFILE_A, profile)
    refs = profile / "refs.bib"
    make_unclosed(refs, PROFILE_A / "refs.bib")
    completed = run_tool("check_profile.py", "--path", str(profile))
    assert_one_unclosed_line(completed, refs)
    # No key is checked against it and the content hash, which covers it, is not compared.
    assert "1 error(s)" in completed.stderr
