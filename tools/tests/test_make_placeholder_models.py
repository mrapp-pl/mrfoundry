"""Tests for ``tools/make_placeholder_models.py``: files, the warning, and ``mrf import``."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from mrfoundry.app import cli

TOOL = Path(__file__).resolve().parents[2] / "tools" / "make_placeholder_models.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_placeholder_models", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_main_writes_both_steps_and_warns_on_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load()
    assert tool.main([str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert "PLACEHOLDER" in captured.err
    assert "wrote" in captured.out
    for name in ("t1_placeholder.step", "t4_placeholder.step"):
        assert (tmp_path / name).stat().st_size > 0


def test_parts_option_selects_one(tmp_path: Path) -> None:
    tool = _load()
    written = tool.write_placeholder_models(tmp_path, ["t4"])
    assert [p.name for p in written] == ["t4_placeholder.step"]


@pytest.mark.parametrize("name", ["t1", "t4"])
def test_mrf_import_of_the_generated_step_succeeds(
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load()
    (step,) = tool.write_placeholder_models(tmp_path, [name])
    project = tmp_path / f"{name}.mrcast"
    code = cli.main(["import", str(step), "-o", str(project)])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert project.stat().st_size > 0
