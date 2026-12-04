"""Tests of mesh loading, voxelization and the voxels-across-wall check."""

import warnings
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import t0
from mrfoundry.geometry.voxelize import (
    CoarseVoxelWarning,
    load_mesh,
    min_voxels_across,
    voxelize,
)

PLACEMENTS_PER_AXIS = 3
"""Grid offsets per axis averaged in the convergence tests (3 x 3 x 3 placements)."""


def test_aligned_cube_is_voxelized_exactly() -> None:
    solid = t0.cube(0.1)
    grid = voxelize(solid.mesh, 0.01)
    assert grid.mask.shape == (12, 12, 12)  # 10 voxels plus one padding layer per side
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)
    np.testing.assert_allclose(grid.origin_m, [-0.06, -0.06, -0.06])
    np.testing.assert_allclose(grid.spacing_m, [0.01, 0.01, 0.01])
    np.testing.assert_allclose(grid.centers_m(0)[[0, -1]], [-0.055, 0.055])


def test_padding_layers_are_empty() -> None:
    grid = voxelize(t0.sphere(0.05).mesh, 0.007, padding_voxels=2)
    mask = grid.mask
    for axis in range(3):
        assert not np.take(mask, [0, 1, -2, -1], axis=axis).any()
    assert mask.any()


def test_anisotropic_voxels() -> None:
    solid = t0.plate(0.02, 0.2, 0.1)
    grid = voxelize(solid.mesh, (0.01, 0.005, 0.002))
    assert grid.mask.shape == (22, 22, 12)
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)


def test_grid_anchor_puts_voxel_boundaries_through_the_anchor() -> None:
    anchor = np.array([0.0013, -0.0021, 0.0004])
    grid = voxelize(t0.cube(0.1).mesh, 0.01, grid_anchor_m=anchor)
    steps = (grid.origin_m - anchor) / grid.spacing_m
    np.testing.assert_allclose(steps, np.round(steps), atol=1e-9)
    # A cube of 10 voxels shifted off the grid still gets 10 voxel centers per axis.
    assert grid.volume_m3 == pytest.approx(1e-3, rel=1e-9)


def test_voxelize_rejects_open_mesh_and_bad_sizes() -> None:
    open_mesh = trimesh.creation.box(extents=(1.0, 1.0, 1.0))
    open_mesh.update_faces(np.arange(len(open_mesh.faces) - 1))
    with pytest.raises(ValueError, match="watertight"):
        voxelize(open_mesh, 0.1)
    cube = t0.cube(0.1).mesh
    for bad in (0.0, -0.01, float("nan"), (0.01, 0.0, 0.01)):
        with pytest.raises(ValueError, match="voxel size"):
            voxelize(cube, bad)
    with pytest.raises(ValueError, match="padding"):
        voxelize(cube, 0.01, padding_voxels=-1)
    with pytest.raises(ValueError, match="grid_anchor_m"):
        voxelize(cube, 0.01, grid_anchor_m=(0.0, float("inf"), 0.0))


def _rms_volume_error(solid: t0.T0Solid, voxel_m: float) -> float:
    """RMS relative volume error over a regular lattice of grid offsets within one voxel."""
    offsets = (np.arange(PLACEMENTS_PER_AXIS) + 0.5) / PLACEMENTS_PER_AXIS * voxel_m
    anchors = np.stack(np.meshgrid(offsets, offsets, offsets), axis=-1).reshape(-1, 3)
    errors = [
        (voxelize(solid.mesh, voxel_m, grid_anchor_m=anchor).volume_m3 - solid.volume_m3)
        / solid.volume_m3
        for anchor in anchors
    ]
    return float(np.sqrt(np.mean(np.square(errors))))


CONVERGENCE_CASES = [
    (t0.cube(0.1), 0.1 / 7.3),
    (t0.plate(0.02, 0.2, 0.15), 0.02 / 4.3),
    (t0.cylinder(0.05, 0.2), 0.1 / 9.3),
    (t0.sphere(0.05, subdivisions=5), 0.1 / 9.3),
    (t0.l_junction(0.02, 0.1, 0.08), 0.02 / 4.3),
    (t0.t_junction(0.02, 0.12, 0.08, 0.1), 0.02 / 4.3),
    (t0.x_junction(0.02, 0.12, 0.1), 0.02 / 4.3),
]


@pytest.mark.parametrize(
    ("solid", "voxel_m"), CONVERGENCE_CASES, ids=[c[0].name for c in CONVERGENCE_CASES]
)
def test_volume_error_decreases_when_halving_the_voxel(solid: t0.T0Solid, voxel_m: float) -> None:
    """Voxel volume converges to the analytic volume (h vs h/2).

    A single grid placement can be lucky or unlucky, so the error is the RMS over
    evenly spread placements of the grid relative to the solid.
    """
    coarse = _rms_volume_error(solid, voxel_m)
    fine = _rms_volume_error(solid, voxel_m / 2)
    assert fine < coarse


@pytest.mark.slow
@pytest.mark.parametrize(
    ("solid", "voxel_m"),
    [c for c in CONVERGENCE_CASES if c[0].name != "sphere"],
    ids=[c[0].name for c in CONVERGENCE_CASES if c[0].name != "sphere"],
)
def test_volume_error_keeps_decreasing_at_h_over_4(solid: t0.T0Solid, voxel_m: float) -> None:
    errors = [_rms_volume_error(solid, voxel_m / f) for f in (1, 2, 4)]
    assert errors[2] < errors[1] < errors[0]


def test_load_stl_in_millimeters(tmp_path: Path) -> None:
    path = tmp_path / "cube.stl"
    trimesh.creation.box(extents=(100.0, 100.0, 100.0)).export(path)
    mesh = load_mesh(path, unit_m=1e-3)
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(1e-3)
    np.testing.assert_allclose(mesh.extents, [0.1, 0.1, 0.1])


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


def test_min_voxels_across_warns_below_four() -> None:
    with pytest.warns(CoarseVoxelWarning, match=r"3\.00 voxels"):
        count = min_voxels_across(0.006, 0.002)
    assert count == pytest.approx(3.0)


def test_min_voxels_across_is_silent_from_four() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert min_voxels_across(0.008, 0.002) == pytest.approx(4.0)
        assert min_voxels_across(0.016, 0.002) == pytest.approx(8.0)


def test_min_voxels_across_uses_the_largest_voxel_edge() -> None:
    with pytest.warns(CoarseVoxelWarning):
        count = min_voxels_across(0.008, (0.001, 0.001, 0.004))
    assert count == pytest.approx(2.0)


def test_min_voxels_across_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="thickness_m"):
        min_voxels_across(0.0, 0.001)
    with pytest.raises(ValueError, match="voxel size"):
        min_voxels_across(0.01, -0.001)
