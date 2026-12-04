"""Tests of the Euclidean distance field, including M0 test #1 from ADR 0005.

M0 test #1: the maximum of the distance field equals the radius of the largest inscribed
sphere within +-1/2 voxel on the T0 solids.

The test runs on grids where a voxel center lies at the center of the inscribed sphere
and flat faces lie on voxel boundaries (an integer or, for curved solids, an odd number
of voxels across the inscribed diameter). For an arbitrary grid placement the sampled
maximum can be off by more than half a voxel: the nearest voxel center can be up to
sqrt(3)/2 voxel from the sphere center, and a flat face can be misplaced by up to half a
voxel on each side. That case is characterized separately with a 1-voxel bound.
"""

import math

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.geometry import t0
from mrfoundry.geometry.voxelize import voxelize

# The edt package computes in single precision: allow this relative rounding error of the
# distances on top of the geometric tolerances.
FLOAT32_RTOL = 1e-6


def _edt_max_m(solid: t0.T0Solid, voxel_m: float, anchor: np.ndarray | None = None) -> float:
    grid = voxelize(solid.mesh, voxel_m, grid_anchor_m=anchor)
    return float(distance_field_m(grid.mask, grid.spacing_m).max())


def _radius(solid: t0.T0Solid) -> float:
    assert solid.inscribed_radius_m is not None
    return solid.inscribed_radius_m


def test_one_dimensional_distances() -> None:
    field = distance_field_m(np.array([0, 1, 1, 1, 1, 1, 0], dtype=bool), 0.002)
    np.testing.assert_allclose(field, [0.0, 0.002, 0.004, 0.006, 0.004, 0.002, 0.0])
    assert field.dtype == np.float64


def test_array_border_counts_as_outside() -> None:
    field = distance_field_m(np.ones(3, dtype=bool), 0.5)
    np.testing.assert_allclose(field, [0.5, 1.0, 0.5])


def test_anisotropic_spacing() -> None:
    mask = np.zeros((5, 5), dtype=bool)
    mask[1:4, 1:4] = True
    field = distance_field_m(mask, (1.0, 3.0))
    # The center voxel is 2 voxels from the outside along both axes: 2 m along x, 6 m along y.
    assert field[2, 2] == pytest.approx(2.0)
    assert field[0, 0] == 0.0


def test_invalid_input_raises() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        distance_field_m(np.ones((2, 2, 2, 2), dtype=bool), 1.0)
    with pytest.raises(ValueError, match="spacing_m"):
        distance_field_m(np.ones((2, 2), dtype=bool), (1.0, 0.0))
    with pytest.raises(ValueError, match="parallel"):
        distance_field_m(np.ones((2, 2), dtype=bool), 1.0, parallel=0)


# (solid, voxels across the inscribed diameter): aligned grids at several resolutions.
ALIGNED_CASES = [
    (solid, n)
    for solid, counts in (
        (t0.cube(0.1), (8, 9, 16, 25)),
        (t0.plate(0.02, 0.2, 0.15), (6, 9, 12, 17)),
        (t0.cylinder(0.05, 0.2), (9, 15, 21, 31)),
        (t0.sphere(0.05, subdivisions=5), (9, 15, 21, 31)),
    )
    for n in counts
]


@pytest.mark.parametrize(
    ("solid", "voxels_across"),
    ALIGNED_CASES,
    ids=[f"{s.name}-{n}" for s, n in ALIGNED_CASES],
)
def test_m0_edt_max_equals_inscribed_radius_within_half_voxel(
    solid: t0.T0Solid, voxels_across: int
) -> None:
    radius = _radius(solid)
    voxel_m = 2.0 * radius / voxels_across
    error = _edt_max_m(solid, voxel_m) - radius
    assert abs(error) <= 0.5 * voxel_m + FLOAT32_RTOL * radius


@pytest.mark.slow
@pytest.mark.parametrize("voxels_across", [61, 101])
@pytest.mark.parametrize(
    "solid",
    [t0.cube(0.1), t0.plate(0.02, 0.2, 0.15), t0.cylinder(0.05, 0.2), t0.sphere(0.05, 6)],
    ids=lambda s: s.name,
)
def test_m0_edt_max_at_fine_resolution(solid: t0.T0Solid, voxels_across: int) -> None:
    radius = _radius(solid)
    voxel_m = 2.0 * radius / voxels_across
    error = _edt_max_m(solid, voxel_m) - radius
    assert abs(error) <= 0.5 * voxel_m + FLOAT32_RTOL * radius


def _placement_errors(solid: t0.T0Solid, placements: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    radius = _radius(solid)
    errors = []
    for _ in range(placements):
        voxel_m = 2.0 * radius / rng.uniform(6.0, 30.0)
        anchor = rng.uniform(0.0, voxel_m, 3)
        error = _edt_max_m(solid, voxel_m, anchor) - radius
        # Remove the single-precision rounding allowance, then express in voxels.
        error -= math.copysign(min(abs(error), FLOAT32_RTOL * radius), error)
        errors.append(error / voxel_m)
    return np.array(errors)


ARBITRARY_PLACEMENT_SOLIDS = [
    t0.cube(0.1),
    t0.plate(0.02, 0.2, 0.15),
    t0.cylinder(0.05, 0.2),
    t0.sphere(0.05, subdivisions=5),
]


@pytest.mark.parametrize("solid", ARBITRARY_PLACEMENT_SOLIDS, ids=lambda s: s.name)
def test_edt_max_for_arbitrary_grid_placement_is_within_one_voxel(solid: t0.T0Solid) -> None:
    errors = _placement_errors(solid, placements=8, seed=11)
    assert errors.min() >= -math.sqrt(3.0) / 2.0
    assert errors.max() <= 1.0


@pytest.mark.slow
@pytest.mark.parametrize("solid", ARBITRARY_PLACEMENT_SOLIDS, ids=lambda s: s.name)
def test_edt_max_for_many_grid_placements_is_within_one_voxel(solid: t0.T0Solid) -> None:
    errors = _placement_errors(solid, placements=60, seed=12)
    assert errors.min() >= -math.sqrt(3.0) / 2.0
    assert errors.max() <= 1.0


SCALED_SOLIDS = [
    t0.cube(0.1),
    t0.plate(0.02, 0.2, 0.15),
    t0.cylinder(0.05, 0.2),
    t0.sphere(0.05),
    t0.l_junction(0.02, 0.1, 0.08),
    t0.t_junction(0.02, 0.12, 0.08, 0.1),
    t0.x_junction(0.02, 0.12, 0.1),
]


@pytest.mark.parametrize("scale", [0.25, 2.0, 3.7])
@pytest.mark.parametrize("solid", SCALED_SOLIDS, ids=lambda s: s.name)
def test_scaling_the_solid_scales_the_edt_max(solid: t0.T0Solid, scale: float) -> None:
    """Scaling the solid and the voxel by k scales the distance field maximum by k."""
    voxel_m = 0.1 * min(solid.mesh.extents)
    scaled = trimesh.Trimesh(vertices=solid.mesh.vertices * scale, faces=solid.mesh.faces)
    base = _edt_max_m(solid, voxel_m)
    grid = voxelize(scaled, scale * voxel_m)
    assert float(distance_field_m(grid.mask, grid.spacing_m).max()) == pytest.approx(
        scale * base, rel=1e-6
    )


@pytest.mark.parametrize(
    "solid",
    [
        t0.l_junction(0.02, 0.1, 0.2),
        t0.t_junction(0.02, 0.12, 0.08, 0.2),
        t0.x_junction(0.02, 0.12, 0.2),
    ],
    ids=lambda s: s.name,
)
def test_junction_inscribed_radius_matches_a_fine_distance_field(solid: t0.T0Solid) -> None:
    """Check the closed-form junction radii against a fine, anisotropic voxel grid.

    The section is resolved finely in x and y; the deep extrusion (z) can stay coarse.
    """
    radius = _radius(solid)
    voxel_xy_m = 0.02 / 100
    edt_max = _edt_max_m_aniso(solid, (voxel_xy_m, voxel_xy_m, 0.02))
    assert abs(edt_max - radius) <= voxel_xy_m


def _edt_max_m_aniso(solid: t0.T0Solid, spacing_m: tuple[float, float, float]) -> float:
    grid = voxelize(solid.mesh, spacing_m)
    return float(distance_field_m(grid.mask, grid.spacing_m).max())
