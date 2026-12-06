"""Tests for ``tools/check_translations.py``."""

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_translations.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_translations", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_i18n(tool: ModuleType, tmp_path: Path) -> Path:
    target = tmp_path / "i18n"
    shutil.copytree(tool.DEFAULT_I18N_DIRS[0], target)
    return target


def test_committed_translations_are_in_sync() -> None:
    tool = _load_tool()
    assert tool.main([]) == 0


def test_a_stale_qm_file_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _copy_i18n(tool, tmp_path)
    qm = next(i18n.glob("*.qm"))
    qm.write_bytes(qm.read_bytes() + b"\x00")
    problems = tool.check_directory(i18n)
    assert len(problems) == 1
    assert "differs" in problems[0]
    assert tool.main([str(i18n)]) == 1


def test_missing_and_orphan_qm_files_are_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    i18n = _copy_i18n(tool, tmp_path)
    qm = next(i18n.glob("*.qm"))
    qm.rename(i18n / "orphan_xx.qm")
    problems = tool.check_directory(i18n)
    assert any("missing" in problem for problem in problems)
    assert any("no .ts source" in problem for problem in problems)


def test_a_directory_without_ts_files_is_reported(tmp_path: Path) -> None:
    tool = _load_tool()
    problems = tool.check_directory(tmp_path)
    assert problems == [f"{tmp_path}: no .ts files"]
    assert tool.main([str(tmp_path)]) == 1


def test_lrelease_is_found_next_to_the_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    fake = tmp_path / "pyside6-lrelease"
    fake.write_text("", encoding="ascii")
    monkeypatch.setattr(tool.sys, "executable", str(tmp_path / "python"))
    assert tool._lrelease() == str(fake)


def test_lrelease_falls_back_to_path_and_fails_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.sys, "executable", str(tmp_path / "python"))  # no lrelease there
    monkeypatch.setattr(tool.shutil, "which", lambda _name: "/somewhere/pyside6-lrelease")
    assert tool._lrelease() == "/somewhere/pyside6-lrelease"
    monkeypatch.setattr(tool.shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="uv sync"):
        tool._lrelease()
