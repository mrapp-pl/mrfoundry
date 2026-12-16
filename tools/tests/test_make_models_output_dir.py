"""Tests for the OUTPUT_DIR check of ``tools/make_t0_models.py`` and
``tools/make_placeholder_models.py``: a file in the way is a one-line error, not a traceback."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load(file_name: str, writer: str) -> tuple[ModuleType, str]:
    spec = importlib.util.spec_from_file_location(f"{file_name[:-3]}_output_dir", TOOLS / file_name)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, writer


TOOL_CASES = [
    pytest.param(("make_t0_models.py", "write_t0_models"), id="t0"),
    pytest.param(("make_placeholder_models.py", "write_placeholder_models"), id="placeholder"),
]


@pytest.fixture(params=TOOL_CASES)
def tool(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> tuple[ModuleType, list[Path]]:
    """The tool module with its writer replaced by a recorder, and the recorded folders."""
    module, writer = _load(*request.param)
    calls: list[Path] = []

    def record(directory: Path, names: Sequence[str] | None = None) -> list[Path]:
        calls.append(directory)
        return []

    monkeypatch.setattr(module, writer, record)
    return module, calls


def _error(module: ModuleType, argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as exc_info:
        module.main(argv)
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback" not in captured.err
    lines = captured.err.strip().splitlines()
    error_lines = [line for line in lines if "error:" in line]
    assert len(error_lines) == 1
    return error_lines[0]


def test_an_output_dir_that_is_a_file_is_an_error(
    tool: tuple[ModuleType, list[Path]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module, calls = tool
    afile = tmp_path / "afile"
    afile.write_text("keep me", encoding="utf-8")
    line = _error(module, [str(afile)], capsys)
    assert "exists and is not a directory" in line
    assert str(afile) in line
    assert calls == []
    assert afile.read_text(encoding="utf-8") == "keep me"


@pytest.mark.parametrize("below", [("sub",), ("sub", "deeper")])
def test_an_output_dir_under_a_file_is_an_error(
    tool: tuple[ModuleType, list[Path]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    below: tuple[str, ...],
) -> None:
    module, calls = tool
    afile = tmp_path / "afile"
    afile.write_text("keep me", encoding="utf-8")
    line = _error(module, [str(afile.joinpath(*below))], capsys)
    assert f"'{afile}'" in line
    assert "is not a directory" in line
    assert calls == []


def test_an_existing_directory_is_accepted(
    tool: tuple[ModuleType, list[Path]], tmp_path: Path
) -> None:
    module, calls = tool
    assert module.main([str(tmp_path)]) == 0
    assert calls == [tmp_path]


def test_a_missing_directory_under_a_directory_is_accepted(
    tool: tuple[ModuleType, list[Path]], tmp_path: Path
) -> None:
    module, calls = tool
    target = tmp_path / "new" / "nested"
    assert module.main([str(target)]) == 0
    assert calls == [target]


def test_a_broken_symlink_is_an_error(
    tool: tuple[ModuleType, list[Path]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module, calls = tool
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "missing")
    line = _error(module, [str(dangling)], capsys)
    assert "exists and is not a directory" in line
    assert calls == []


def test_a_symlink_to_a_directory_is_accepted(
    tool: tuple[ModuleType, list[Path]], tmp_path: Path
) -> None:
    module, calls = tool
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert module.main([str(link / "new")]) == 0
    assert calls == [link / "new"]
