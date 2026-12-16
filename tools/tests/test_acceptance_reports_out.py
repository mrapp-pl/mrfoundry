"""The M0 and M1 acceptance reports check ``--out`` before any check runs.

Issue #1195: ``tools/m0_acceptance_report.py`` and ``tools/m1_acceptance_report.py`` used to
run every check and print the report before ``--out`` failed with a traceback. For the M1
tool the exit code was 1, the same as "a check is not done".
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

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
