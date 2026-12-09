"""Tests for ``tools/check_constants.py``, ``check_materials.py`` and ``check_profile.py``.

A BibTeX file that cannot be read (bytes that are not UTF-8, a directory in its place) is one
error line in every checker, not a traceback. The profiles are the fictitious fixtures of
``tests/fixtures/profiles/``; the BibTeX bytes are made up for the tests.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS.parent
PROFILE_A = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"

# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"

KINDS = ["not_utf8", "directory"]


def make_unreadable(bib: Path, kind: str) -> None:
    """Put bytes that are not UTF-8, or a directory, at ``bib`` (replacing a file there)."""
    bib.unlink(missing_ok=True)
    if kind == "not_utf8":
        bib.write_bytes(NOT_UTF8_BIB)
    else:
        bib.mkdir()


def run_tool(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLS / name), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )


def assert_one_error_line(completed: subprocess.CompletedProcess[str], path: Path) -> None:
    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    lines = [line for line in completed.stderr.splitlines() if f"error: {path}:" in line]
    assert len(lines) == 1, completed.stderr
    assert lines[0].startswith(f"error: {path}: cannot read BibTeX file: ")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("tool", ["check_constants.py", "check_materials.py"])
def test_an_unreadable_bib_is_one_error_line(tmp_path: Path, tool: str, kind: str) -> None:
    bib = tmp_path / "refs.bib"
    make_unreadable(bib, kind)
    completed = run_tool(tool, "--bib", str(bib))
    assert_one_error_line(completed, bib)
    assert "1 error(s)" in completed.stderr


@pytest.mark.parametrize("kind", KINDS)
def test_check_profile_reports_an_unreadable_public_bib_once(tmp_path: Path, kind: str) -> None:
    bib = tmp_path / "refs.bib"
    make_unreadable(bib, kind)
    completed = run_tool("check_profile.py", "--path", str(PROFILE_A), "--bib", str(bib))
    assert_one_error_line(completed, bib)
    assert "1 error(s)" in completed.stderr


@pytest.mark.parametrize("kind", KINDS)
def test_check_profile_reports_an_unreadable_profile_refs_bib_once(
    tmp_path: Path, kind: str
) -> None:
    profile = tmp_path / "a"
    shutil.copytree(PROFILE_A, profile)
    refs = profile / "refs.bib"
    make_unreadable(refs, kind)
    completed = run_tool("check_profile.py", "--path", str(profile))
    assert_one_error_line(completed, refs)
    assert "1 error(s)" in completed.stderr
