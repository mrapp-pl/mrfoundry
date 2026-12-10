"""Tests for ``tools/check_constants.py``, ``check_materials.py`` and ``check_profile.py``.

A BibTeX file that cannot be read (bytes that are not UTF-8, a directory in its place, and for
the profile's ``refs.bib`` also a dangling symbolic link or a named pipe) is one error line in
every checker, not a traceback or a hang. The profiles are the fictitious fixtures of
``tests/fixtures/profiles/``; the BibTeX bytes are made up for the tests.
"""

from __future__ import annotations

import os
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


# Long enough for a slow machine; a checker that opens a named pipe waits forever.
RUN_TIMEOUT_S = 120


def run_tool(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLS / name), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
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


@pytest.mark.parametrize(
    "kind",
    [
        *KINDS,
        pytest.param(
            "dangling_symlink",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows"),
        ),
        pytest.param(
            "fifo",
            marks=pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo"),
        ),
    ],
)
def test_check_profile_reports_an_unreadable_profile_refs_bib_once(
    tmp_path: Path, kind: str
) -> None:
    profile = tmp_path / "a"
    shutil.copytree(PROFILE_A, profile)
    refs = profile / "refs.bib"
    if kind == "dangling_symlink":
        refs.unlink()
        refs.symlink_to(tmp_path / "no_such_file.bib")
    elif kind == "fifo":
        refs.unlink()
        if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
            os.mkfifo(refs)
    else:
        make_unreadable(refs, kind)
    completed = run_tool("check_profile.py", "--path", str(profile))
    assert_one_error_line(completed, refs)
    if kind == "not_utf8":
        # Bytes that are not UTF-8 cannot be hashed, so the hash is not compared.
        assert "1 error(s)" in completed.stderr
    else:
        # The content hash leaves out a refs.bib that is not a regular file, so the released
        # fixture no longer matches its hash, as before.
        assert "does not match its content_hash" in completed.stderr
        assert "2 error(s)" in completed.stderr
