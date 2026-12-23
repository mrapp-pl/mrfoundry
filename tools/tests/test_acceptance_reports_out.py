"""The M0 and M1 acceptance reports check ``--out`` before any check runs.

Issue #1195: ``tools/m0_acceptance_report.py`` and ``tools/m1_acceptance_report.py`` used to
run every check and print the report before ``--out`` failed with a traceback. For the M1
tool the exit code was 1, the same as "a check is not done".

Issue #1555: a write of ``--out`` that still fails after the report is printed, and an
``OSError`` from the ``--out`` checks before the run, end with one ``error:`` line and exit
code 2 instead of a traceback.
"""

from __future__ import annotations

import errno
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


m0_report = _load("m0_acceptance_report")
m1_report = _load("m1_acceptance_report")

TOOLS_UNDER_TEST = pytest.mark.parametrize(
    ("tool", "extra"),
    [(m0_report, ["--solids", "cube"]), (m1_report, [])],
    ids=["m0_acceptance_report", "m1_acceptance_report"],
)


def _forbid_checks(monkeypatch: pytest.MonkeyPatch, tool: ModuleType) -> None:
    """Make the checks fail loudly, so a test proves the tool stopped before them."""

    def no_checks(*args: object, **kwargs: object) -> None:
        raise AssertionError("a check ran before the --out error")

    monkeypatch.setattr(tool, "run_checks", no_checks)


def _bad_out_paths(tmp_path: Path) -> list[tuple[Path, str]]:
    a_file = tmp_path / "a_file"
    a_file.write_text("", encoding="utf-8")
    a_folder = tmp_path / "a_folder"
    a_folder.mkdir()
    return [
        (tmp_path / "nodir" / "report.md", "does not exist"),
        (a_file / "report.md", "is not a directory"),
        (a_folder, "is a directory, not a file"),
    ]


@TOOLS_UNDER_TEST
def test_a_bad_out_is_an_argparse_error_before_any_check(
    tool: ModuleType,
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_checks(monkeypatch, tool)
    for out, reason in _bad_out_paths(tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            tool.main([*extra, "--out", str(out)])
        assert excinfo.value.code == 2, out
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "error: argument --out:" in captured.err
        assert reason in captured.err
        assert "Traceback" not in captured.err


@TOOLS_UNDER_TEST
def test_a_new_file_in_an_existing_folder_is_written(
    tool: ModuleType,
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The normal case still works: the checks run and the report lands in the file.
    monkeypatch.setattr(tool, "run_checks", lambda *args, **kwargs: [])
    monkeypatch.setattr(tool, "format_report", lambda checks: "report text")
    out = tmp_path / "report.md"
    assert tool.main([*extra, "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == "report text\n"
    assert capsys.readouterr().out == "report text\n"


@TOOLS_UNDER_TEST
def test_a_failed_write_of_out_is_one_error_line_with_exit_code_2(
    tool: ModuleType,
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #1555: a write that fails after the checks (a full disk, a read-only file) used
    # to end in a traceback with exit code 1, the same as "a check failed / not done".
    monkeypatch.setattr(tool, "run_checks", lambda *args, **kwargs: [])
    monkeypatch.setattr(tool, "format_report", lambda checks: "report text")

    def full_disk(self: Path, *args: object, **kwargs: object) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", full_disk)
    out = tmp_path / "report.md"
    assert tool.main([*extra, "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == "report text\n"
    error_lines = captured.err.splitlines()
    assert len(error_lines) == 1
    assert error_lines[0].startswith("error: ")
    assert str(out) in error_lines[0]
    assert "No space left on device" in error_lines[0]
    assert "Traceback" not in captured.err


@TOOLS_UNDER_TEST
def test_a_failed_write_wins_over_a_failed_check(
    tool: ModuleType,
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A failed check alone is exit code 1; when --out cannot be written either, the usage
    # error (2) is what the caller sees.
    class FailedCheck:
        is_failure = True
        criterion = number = "1"
        case = title = "a check"

    monkeypatch.setattr(tool, "run_checks", lambda *args, **kwargs: [FailedCheck()])
    monkeypatch.setattr(tool, "format_report", lambda checks: "report text")

    def read_only(self: Path, *args: object, **kwargs: object) -> int:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "write_text", read_only)
    out = tmp_path / "report.md"
    assert tool.main([*extra, "--out", str(out)]) == 2
    err = capsys.readouterr().err
    # One line that names the file once (on Windows the error shows it in repr form).
    assert len(err.splitlines()) == 1
    assert err.count(out.name) == 1
    assert err.startswith("error: ")
    assert "Traceback" not in err


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Linux raises ENAMETOOLONG for a long name; Windows reports it as a missing file",
)
@TOOLS_UNDER_TEST
def test_a_name_too_long_for_the_file_system_is_a_usage_error_before_any_check(
    tool: ModuleType,
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #1555: a name longer than the file system allows. Issue #1838: on Python 3.14 too.
    _forbid_checks(monkeypatch, tool)
    out = tmp_path / ("a" * 300 + ".md")
    with pytest.raises(SystemExit) as excinfo:
        tool.main([*extra, "--out", str(out)])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: argument --out:" in captured.err
    assert str(out) in captured.err
    assert "Traceback" not in captured.err


@TOOLS_UNDER_TEST
@pytest.mark.parametrize("unusable", ["out", "folder"])
@pytest.mark.parametrize(
    ("code", "reason"),
    [(errno.ENAMETOOLONG, "File name too long"), (errno.EACCES, "Permission denied")],
    ids=["name_too_long", "access_denied"],
)
def test_a_path_that_cannot_be_checked_is_a_usage_error_before_any_check(
    tool: ModuleType,
    extra: list[str],
    unusable: str,
    code: int,
    reason: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #1838: since Python 3.14 exists() and is_dir() return False for every OSError,
    # as os.path does on every version. With them in place this covers 3.14 on 3.13 too.
    # The error is simulated, so the test needs no file system limit and no non-root user.
    _forbid_checks(monkeypatch, tool)
    folder = tmp_path / "folder"
    folder.mkdir()
    out = folder / "report.md"
    bad = out if unusable == "out" else folder
    real_stat = os.stat

    def failing_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if path == bad:
            raise OSError(code, reason, str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", failing_stat)
    monkeypatch.setattr(Path, "exists", lambda self: os.path.exists(self))
    monkeypatch.setattr(Path, "is_dir", lambda self: os.path.isdir(self))
    with pytest.raises(SystemExit) as excinfo:
        tool.main([*extra, "--out", str(out)])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: argument --out:" in captured.err
    assert reason in captured.err
    assert "Traceback" not in captured.err
