"""Tests of the voxel fill (voxel-center sampling) on generated grid layouts."""

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    Alignment,
    ReferencePlane,
    generate_voxel_grid,
    layout_voxel_grid,
    voxelize,
)
from mrfoundry.mesh.alignment import AXES
from mrfoundry.mesh.voxel_grid import VoxelGrid

PLACEMENTS_PER_AXIS = 3
"""Grid offsets per axis averaged in the convergence tests (3 x 3 x 3 placements)."""

NONE = Alignment.none()


def _grid(
    mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    alignment: Alignment = NONE,
) -> VoxelGrid:
    layout = layout_voxel_grid(mesh.bounds_m, spacing_m, alignment)
    return voxelize(mesh, layout)


def _anchored(mesh: SurfaceMesh, spacing_m: float, anchor_m: np.ndarray) -> VoxelGrid:
    """Grid with voxel faces through ``anchor_m`` on every axis."""
    planes = tuple(
        ReferencePlane(f"anchor_{axis}", axis, float(anchor_m[i])) for i, axis in enumerate(AXES)
    )
    return _grid(mesh, spacing_m, Alignment.reference_planes(*planes))


def test_aligned_cube_is_voxelized_exactly() -> None:
    solid = t0.cube(0.1)
    grid = _grid(solid.mesh, 0.01)
    assert grid.shape == (12, 12, 12)  # 10 voxels plus one padding layer per side
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)
    np.testing.assert_allclose(grid.origin_m, [-0.06, -0.06, -0.06])
    np.testing.assert_allclose(grid.spacing_m, [0.01, 0.01, 0.01])
    np.testing.assert_allclose(grid.centers_m(0)[[0, -1]], [-0.055, 0.055])


def test_padding_layers_are_empty() -> None:
    mesh = t0.sphere(0.05).mesh
    layout = layout_voxel_grid(mesh.bounds_m, 0.007, NONE, padding_voxels=2)
    mask = voxelize(mesh, layout).mask
    for axis in range(3):
        assert not np.take(mask, [0, 1, -2, -1], axis=axis).any()
    assert mask.any()


def test_anisotropic_voxels() -> None:
    solid = t0.plate(0.02, 0.2, 0.1)
    grid = _grid(solid.mesh, (0.01, 0.005, 0.002))
    assert grid.shape == (22, 22, 12)
    assert grid.volume_m3 == pytest.approx(solid.volume_m3, rel=1e-9)


def test_cube_shifted_off_the_grid_keeps_its_voxel_count() -> None:
    anchor = np.array([0.0013, -0.0021, 0.0004])
    grid = _anchored(t0.cube(0.1).mesh, 0.01, anchor)
    steps = (np.array(grid.origin_m) - anchor) / np.array(grid.spacing_m)
    np.testing.assert_allclose(steps, np.round(steps), atol=1e-9)
    # A cube of 10 voxels shifted off the grid still gets 10 voxel centers per axis.
    assert grid.volume_m3 == pytest.approx(1e-3, rel=1e-9)


def test_voxelize_rejects_open_mesh() -> None:
    box = trimesh.creation.box(extents=(1.0, 1.0, 1.0))
    open_mesh = SurfaceMesh.from_arrays(box.vertices, box.faces[:-1])
    layout = layout_voxel_grid(open_mesh.bounds_m, 0.1, NONE)
    with pytest.raises(ValueError, match="watertight"):
        voxelize(open_mesh, layout)
    with pytest.raises(ValueError, match="watertight"):
        generate_voxel_grid(open_mesh, 0.1)


def _rms_volume_error(solid: t0.T0Solid, voxel_m: float) -> float:
    """RMS relative volume error over a regular lattice of grid offsets within one voxel."""
    offsets = (np.arange(PLACEMENTS_PER_AXIS) + 0.5) / PLACEMENTS_PER_AXIS * voxel_m
    anchors = np.stack(np.meshgrid(offsets, offsets, offsets), axis=-1).reshape(-1, 3)
    errors = [
        (_anchored(solid.mesh, voxel_m, anchor).volume_m3 - solid.volume_m3) / solid.volume_m3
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
