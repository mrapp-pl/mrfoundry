"""Tests of surface mesh loading."""

from pathlib import Path

import pytest
import trimesh

from mrfoundry.geometry.surface_mesh import load_mesh


def test_load_stl_in_millimeters(tmp_path: Path) -> None:
    path = tmp_path / "cube.stl"
    trimesh.creation.box(extents=(100.0, 100.0, 100.0)).export(path)
    mesh = load_mesh(path, unit_m=1e-3)
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(1e-3)
    assert list(mesh.extents) == pytest.approx([0.1, 0.1, 0.1])


@pytest.mark.parametrize("suffix", [".obj", ".ply", ".off"])
def test_load_other_mesh_formats(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / f"cube{suffix}"
    trimesh.creation.box(extents=(2.0, 2.0, 2.0)).export(path)
    mesh = load_mesh(path, unit_m=0.5)
    assert mesh.volume == pytest.approx(1.0)


def test_load_mesh_rejects_step_and_bad_units(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mrf-cad"):
        load_mesh(tmp_path / "part.step", unit_m=1e-3)
    path = tmp_path / "cube.stl"
    trimesh.creation.box().export(path)
    with pytest.raises(ValueError, match="unit_m"):
        load_mesh(path, unit_m=0.0)
