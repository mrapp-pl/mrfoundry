"""Tests for ``tools/make_t0_models.py`` (I2): the command line and the files it writes."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
import trimesh

from mrfoundry.cad import read_step, volume_m3

TOOL = Path(__file__).resolve().parents[1] / "make_t0_models.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_t0_models_i2", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def test_the_builders_are_the_seven_t0_solids() -> None:
    assert set(tool.BUILDERS) == {
        "cube",
        "cylinder",
        "sphere",
        "plate",
        "l_junction",
        "t_junction",
        "x_junction",
    }


def test_main_writes_only_the_named_solid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = tool.main([str(tmp_path / "models"), "--solids", "cube"])
    assert code == 0
    models = tmp_path / "models"
    assert sorted(p.name for p in models.iterdir()) == ["cube.step", "cube.stl"]
    assert capsys.readouterr().out.splitlines() == [
        f"wrote {models / 'cube.step'}",
        f"wrote {models / 'cube.stl'}",
    ]


def test_written_cube_has_the_demo_size_in_both_files(tmp_path: Path) -> None:
    written = tool.write_t0_models(tmp_path, ["cube"])
    assert [p.name for p in written] == ["cube.step", "cube.stl"]
    # SIZE_MM = 100: the STEP file is read back in meters, the STL is in millimeters.
    assert volume_m3(read_step(tmp_path / "cube.step")) == pytest.approx(1.0e-3, rel=1e-6)
    stl = trimesh.load(tmp_path / "cube.stl", force="mesh")
    assert isinstance(stl, trimesh.Trimesh)
    assert stl.volume == pytest.approx(1.0e6, rel=1e-6)


def test_plate_has_the_demo_wall_thickness(tmp_path: Path) -> None:
    # WALL_MM = 20 and SIZE_MM = 100: a 100 x 100 x 20 mm plate.
    tool.write_t0_models(tmp_path, ["plate"])
    stl = trimesh.load(tmp_path / "plate.stl", force="mesh")
    assert isinstance(stl, trimesh.Trimesh)
    assert stl.volume == pytest.approx(200_000.0, rel=1e-6)
    assert sorted(stl.extents) == pytest.approx([20.0, 100.0, 100.0])


def test_main_creates_a_missing_directory(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b"
    assert tool.main([str(target), "--solids", "cube"]) == 0
    assert (target / "cube.step").is_file()
    assert (target / "cube.stl").is_file()


def test_main_rejects_an_unknown_solid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(tmp_path), "--solids", "torus"])
    assert excinfo.value.code == 2
    assert "invalid choice: 'torus'" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []
