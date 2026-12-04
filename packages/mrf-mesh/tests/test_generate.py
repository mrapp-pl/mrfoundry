"""Tests of the voxel grid generator: automatic spacing, resolution checks and limits."""

import math

import edt
import numpy as np
import pytest
import trimesh

from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    MIN_VOXELS_ACROSS_WALL,
    Alignment,
    estimate_thinnest_wall,
    generate_voxel_grid,
    voxels_across_wall,
)

PLATE_THICKNESS_M = 0.02
WALL_SOLIDS = [
    t0.plate(PLATE_THICKNESS_M, 0.2, 0.15),
    t0.l_junction(0.02, 0.1, 0.08),
    t0.t_junction(0.02, 0.12, 0.08, 0.1),
    t0.x_junction(0.02, 0.12, 0.1),
]
"""Solids whose thinnest wall is a 0.02 m plate."""


@pytest.mark.parametrize("solid", WALL_SOLIDS, ids=lambda s: s.name)
def test_auto_spacing_gives_at_least_four_voxels_across_the_wall(solid: t0.T0Solid) -> None:
    generated = generate_voxel_grid(solid.mesh)
    grid = generated.grid
    across = PLATE_THICKNESS_M / grid.max_spacing_m
    # At least N voxels; and not wastefully fine (the module docstring bounds it by N + 3).
    assert MIN_VOXELS_ACROSS_WALL <= across <= MIN_VOXELS_ACROSS_WALL + 3
    assert not generated.warnings
    assert generated.spacing_mode == "auto"
    assert generated.thinnest_wall_source == "estimated"
    assert generated.thinnest_wall_m is not None
    assert abs(generated.thinnest_wall_m - PLATE_THICKNESS_M) <= 1.5 * grid.max_spacing_m


def _rotated(
    mesh: trimesh.Trimesh, angle_rad: float, axis: tuple[float, float, float]
) -> trimesh.Trimesh:
    """``mesh`` rotated by ``angle_rad`` about ``axis`` through the origin (Rodrigues)."""
    k = np.asarray(axis, dtype=np.float64) / np.linalg.norm(axis)
    cross = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    transform = np.eye(4)
    transform[:3, :3] = (
        np.eye(3) + math.sin(angle_rad) * cross + (1.0 - math.cos(angle_rad)) * cross @ cross
    )
    rotated = mesh.copy()
    rotated.apply_transform(transform)
    return rotated


ROTATIONS = [
    (math.radians(30.0), (0.0, 1.0, 0.0)),
    (0.6, (1.0, 1.0, 0.3)),
    (0.9, (0.2, 1.0, 0.7)),
    (2.1, (-0.4, 0.3, 1.0)),
]
"""Rotations that put every face of the T0 solids oblique to the grid axes (except the
first, which keeps one axis)."""


@pytest.mark.parametrize("rotation", ROTATIONS, ids=lambda r: f"{r[0]:.2f}rad")
@pytest.mark.parametrize("solid", WALL_SOLIDS, ids=lambda s: s.name)
def test_auto_spacing_on_rotated_walls(
    solid: t0.T0Solid, rotation: tuple[float, tuple[float, float, float]]
) -> None:
    # Castings are not aligned with the grid: the staircase of oblique faces must not be
    # taken for a thin wall (it used to drive the grid to the cell limit, with warnings).
    mesh = _rotated(solid.mesh, *rotation)
    generated = generate_voxel_grid(mesh, max_cells=2_000_000)
    grid = generated.grid
    across = PLATE_THICKNESS_M / grid.max_spacing_m
    assert MIN_VOXELS_ACROSS_WALL <= across <= MIN_VOXELS_ACROSS_WALL + 3
    assert not generated.warnings
    assert grid.cell_count < 500_000
    assert generated.thinnest_wall_m is not None
    assert abs(generated.thinnest_wall_m - PLATE_THICKNESS_M) <= 1.5 * grid.max_spacing_m


@pytest.mark.parametrize("rotation", ROTATIONS, ids=lambda r: f"{r[0]:.2f}rad")
def test_thinnest_wall_estimate_on_a_rotated_plate(
    rotation: tuple[float, tuple[float, float, float]],
) -> None:
    mesh = _rotated(t0.plate(PLATE_THICKNESS_M, 0.2, 0.15).mesh, *rotation)
    grid = generate_voxel_grid(mesh, PLATE_THICKNESS_M / 7.3).grid
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    assert abs(estimate.thickness_m - PLATE_THICKNESS_M) <= 1.5 * grid.max_spacing_m


@pytest.mark.parametrize("solid", [t0.sphere(0.05), t0.cylinder(0.05, 0.1)], ids=lambda s: s.name)
def test_auto_spacing_on_curved_walls_is_never_too_coarse(solid: t0.T0Solid) -> None:
    generated = generate_voxel_grid(solid.mesh)
    # The thinnest wall is the diameter 0.1 m; curved walls may get more than N + 3 voxels.
    assert 0.1 / generated.grid.max_spacing_m >= MIN_VOXELS_ACROSS_WALL
    assert not generated.warnings


@pytest.mark.parametrize("min_voxels", [4.0, 6.0, 8.0])
def test_auto_spacing_follows_the_required_voxel_count(min_voxels: float) -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    grid = generate_voxel_grid(plate.mesh, min_voxels_across_wall=min_voxels).grid
    assert PLATE_THICKNESS_M / grid.max_spacing_m >= min_voxels


def test_auto_spacing_warns_when_the_cell_limit_forces_a_coarser_grid() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    generated = generate_voxel_grid(plate.mesh, max_cells=4_000)
    grid = generated.grid
    assert grid.cell_count <= 4_000
    assert PLATE_THICKNESS_M / grid.max_spacing_m < MIN_VOXELS_ACROSS_WALL
    quantities = {w.quantity for w in generated.warnings}
    assert quantities == {"spacing_m", "voxels_across_thinnest_wall"}
    assert all(w.code is WarningCode.OUT_OF_RANGE for w in generated.warnings)
    limit = next(w for w in generated.warnings if w.quantity == "spacing_m")
    assert "cell limit" in limit.message
    assert limit.valid_range is not None
    assert limit.value is not None
    assert limit.value > limit.valid_range.max
    assert generated.to_provenance()["generation"]["warnings"]


def test_given_wall_thickness_sets_the_spacing() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    generated = generate_voxel_grid(
        plate.mesh, thinnest_wall_m=PLATE_THICKNESS_M, alignment=Alignment.none()
    )
    assert generated.grid.spacing_m == pytest.approx((0.005, 0.005, 0.005))
    assert generated.thinnest_wall_source == "given"
    assert generated.voxels_across_thinnest_wall == pytest.approx(4.0)
    assert not generated.warnings


def test_explicit_spacing_is_checked_against_the_wall() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    fine = generate_voxel_grid(plate.mesh, PLATE_THICKNESS_M / 6)
    assert not fine.warnings
    coarse = generate_voxel_grid(plate.mesh, PLATE_THICKNESS_M / 2.5)
    assert [w.quantity for w in coarse.warnings] == ["voxels_across_thinnest_wall"]
    given = generate_voxel_grid(plate.mesh, 0.008, thinnest_wall_m=PLATE_THICKNESS_M)
    assert given.voxels_across_thinnest_wall == pytest.approx(2.5)
    assert len(given.warnings) == 1


def test_explicit_spacing_over_the_cell_limit_is_an_error() -> None:
    with pytest.raises(ValueError, match="max_cells"):
        generate_voxel_grid(t0.cube(0.1).mesh, 0.001, max_cells=10_000)


def test_too_coarse_spacing_without_inside_voxels_warns() -> None:
    # One 5 mm cell across a 2 mm plate, starting at its face: its center lies outside.
    generated = generate_voxel_grid(
        t0.plate(0.002, 0.2, 0.15).mesh, (0.01, 0.01, 0.005), alignment=Alignment.none()
    )
    assert not generated.grid.mask.any()
    assert any(w.quantity == "inside_cells" for w in generated.warnings)


def test_invalid_generator_parameters() -> None:
    mesh = t0.cube(0.1).mesh
    with pytest.raises(ValueError, match="min_voxels_across_wall"):
        generate_voxel_grid(mesh, min_voxels_across_wall=0.0)
    with pytest.raises(ValueError, match="thinnest_wall_m"):
        generate_voxel_grid(mesh, thinnest_wall_m=-1.0)
    with pytest.raises(ValueError, match="padding"):
        generate_voxel_grid(mesh, 0.01, padding_voxels=0)
    with pytest.raises(ValueError, match="max_cells"):
        generate_voxel_grid(mesh, max_cells=26)


@pytest.mark.parametrize(
    ("solid", "thickness_m"),
    [
        (t0.cube(0.1), 0.1),
        (t0.cylinder(0.05, 0.2), 0.1),
        (t0.sphere(0.05), 0.1),
        *((s, PLATE_THICKNESS_M) for s in WALL_SOLIDS),
    ],
    ids=lambda v: v.name if isinstance(v, t0.T0Solid) else "",
)
def test_thinnest_wall_estimate_is_within_its_stated_uncertainty(
    solid: t0.T0Solid, thickness_m: float
) -> None:
    grid = generate_voxel_grid(solid.mesh, thickness_m / 7.3).grid
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    # Curved surfaces add up to about half a voxel to the flat-wall bound.
    assert abs(estimate.thickness_m - thickness_m) <= 2.0 * grid.max_spacing_m
    assert estimate.lower_bound_m < thickness_m < estimate.upper_bound_m + grid.max_spacing_m


def test_voxels_across_wall_warns_below_four() -> None:
    result = voxels_across_wall(0.006, 0.002)
    assert result.value == pytest.approx(3.0)
    assert result.unit == "1"
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert "3.00 voxels" in warning.message


def test_voxels_across_wall_is_silent_from_four() -> None:
    assert not voxels_across_wall(0.008, 0.002).has_warnings
    assert voxels_across_wall(0.016, 0.002).value == pytest.approx(8.0)


def test_voxels_across_wall_uses_the_largest_voxel_edge() -> None:
    result = voxels_across_wall(0.008, (0.001, 0.001, 0.004))
    assert result.value == pytest.approx(2.0)
    assert result.has_warnings


def test_voxels_across_wall_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="thickness_m"):
        voxels_across_wall(0.0, 0.001)
    with pytest.raises(ValueError, match="spacing"):
        voxels_across_wall(0.01, -0.001)
    with pytest.raises(ValueError, match="min_voxels"):
        voxels_across_wall(0.01, 0.001, min_voxels=math.nan)


def test_thinnest_wall_estimate_reuses_a_precomputed_distance_field() -> None:
    grid = generate_voxel_grid(t0.plate(PLATE_THICKNESS_M, 0.1, 0.08).mesh, 0.004).grid
    field = edt.edt(
        np.array(grid.mask, order="C"), anisotropy=grid.spacing_m, black_border=True
    ).astype(np.float64)
    assert estimate_thinnest_wall(grid, distance_m=field) == estimate_thinnest_wall(grid)
    with pytest.raises(ValueError, match="shape"):
        estimate_thinnest_wall(grid, distance_m=field[:-1])
