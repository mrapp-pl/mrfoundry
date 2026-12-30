"""Tests of the grid convergence of the hot spots, h vs h/2 (ADR 0011, "To verify")."""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Callable
from fractions import Fraction

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spot_convergence import (
    CELL_REACH_DIAGONALS,
    HOT_SPOT_CONVERGENCE_NAME,
    HOT_SPOT_CONVERGENCE_VERSION,
    HOT_SPOT_COUNT_CHANGE_QUANTITY,
    HOT_SPOT_POSITION_OFFSET_QUANTITY,
    HOT_SPOT_UNMATCHED_QUANTITY,
    HotSpotComparison,
    HotSpotConvergence,
    compare_hot_spots,
    hot_spot_convergence,
    position_reach_m,
    position_regions_m,
)
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
    HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    find_hot_spots,
)
from mrfoundry.analysis.inscribed_radius import INSCRIBED_RADIUS_ERROR_QUANTITY
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import DEFAULT_ALIGNMENT, Alignment, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    MIN_VOXELS_ACROSS_WALL,
    VOXELS_ACROSS_WALL_QUANTITY,
)

H = 0.005
"""Coarse spacing h of the tests, in meters; the fine grid has h/2."""


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


# Two cubes (100 mm and 60 mm) joined by a 20 mm x 20 mm bar, as in test_hot_spots.py: two
# hot spots, the small one with a prominence of 30 - 10 = 20 mm.
DUMBBELL = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)

# A 60 mm cube joined by a 20 mm x 20 mm bar to a 30 mm block. Every face lies on a voxel
# face of both grids (bounding-box alignment, coordinates in multiples of h/2 and even voxel
# counts across every box), so the maximum of the distance field in every box is half a voxel
# below half its width on both: the block's peak is 15 mm - h/2, the bar's pass 10 mm - h/2,
# the block's prominence 5 mm. That lies between the default
# thresholds of the two grids, one voxel diagonal: sqrt(3) * 5 mm = 8.66 mm at h and
# 4.33 mm at h/2. The block is a hot spot only on the fine grid.
BLOCK_PROMINENCE_M = 0.005
BLOCK_BETWEEN_THRESHOLDS = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
    ((0.1, 0.015, 0.015), (0.13, 0.045, 0.045)),
)


def _compare_bare_grids(
    mesh: SurfaceMesh, spacing_m: float, alignment: Alignment = DEFAULT_ALIGNMENT
) -> HotSpotComparison:
    """The comparison at h and h/2 on the fields of the bare voxel grids.

    Some solids below were chosen for the errors of that field, which move the hot spot from
    one grid to the other; the exact field of the same grids does not.
    """
    coarse, fine = (
        find_hot_spots(distance_field_m(generate_voxel_grid(mesh, h, alignment=alignment).grid))
        for h in (spacing_m, spacing_m / 2)
    )
    return compare_hot_spots(coarse, fine)


T0_SOLIDS = {
    "cube": t0.cube(0.1),
    "sphere": t0.sphere(0.05),
    "cylinder": t0.cylinder(0.05, 0.2),
    "plate": t0.plate(0.02, 0.2, 0.2),
    "l_junction": t0.l_junction(0.02, 0.1, 0.1),
    "t_junction": t0.t_junction(0.02, 0.2, 0.1, 0.1),
    "x_junction": t0.x_junction(0.02, 0.2, 0.1),
}


def _diagonal(spacing_m: tuple[float, float, float]) -> float:
    return math.sqrt(sum(step * step for step in spacing_m))


def _assert_consistent(comparison: HotSpotComparison) -> None:
    """Invariants of the implementation: every hot spot is either matched or unmatched,
    once; matches are within their tolerance; a position warning exactly when the offset
    exceeds its limit."""
    coarse_zones = [m.coarse_zone for m in comparison.matches] + [
        u.zone for u in comparison.unmatched_coarse
    ]
    fine_zones = [m.fine_zone for m in comparison.matches] + [
        u.zone for u in comparison.unmatched_fine
    ]
    assert sorted(coarse_zones) == list(range(1, comparison.coarse_count + 1))
    assert sorted(fine_zones) == list(range(1, comparison.fine_count + 1))
    for match in comparison.matches:
        assert match.tolerance_m == match.coarse_reach_m + match.fine_reach_m
        assert match.shift_m <= match.tolerance_m
        assert match.coarse_reach_m == comparison.coarse_reach_m[match.coarse_zone - 1]
        assert match.fine_reach_m == comparison.fine_reach_m[match.fine_zone - 1]
        shift = np.subtract(match.fine_position_m, match.coarse_position_m)
        assert match.shift_m == pytest.approx(float(np.linalg.norm(shift)))
        assert (match.warning is None) == match.position_converged
    assert comparison.agrees == (comparison.hot_spots_agree and comparison.necks_agree)
    assert comparison.hot_spots_agree == (
        not comparison.unmatched_coarse
        and not comparison.unmatched_fine
        and all(m.position_converged for m in comparison.matches)
    )
    for analysis, reach in (
        (comparison.coarse, comparison.coarse_reach_m),
        (comparison.fine, comparison.fine_reach_m),
    ):
        # The reported position is a voxel of the position region at least when the region
        # is the core (default threshold), so the reach is at least half a diagonal.
        half = CELL_REACH_DIAGONALS * _diagonal(analysis.field.grid.spacing_m)
        assert len(reach) == len(analysis.hot_spots)
        assert all(r >= half for r in reach)


@pytest.mark.parametrize("name", sorted(T0_SOLIDS))
def test_t0_solids_have_one_matched_hot_spot(name: str) -> None:
    solid = T0_SOLIDS[name]
    result = hot_spot_convergence(solid.mesh, H)
    comparison = result.comparison

    assert comparison.coarse_count == comparison.fine_count == 1
    (match,) = comparison.matches
    assert (match.coarse_zone, match.fine_zone) == (1, 1)
    assert comparison.agrees
    assert comparison.count_change == 0
    assert not comparison.has_warnings
    assert comparison.max_shift_m == match.shift_m
    coarse_diagonal = _diagonal(result.coarse.field.grid.spacing_m)
    fine_diagonal = _diagonal(result.fine.field.grid.spacing_m)
    # The position converged: the coarse position lies within half a coarse plus half a
    # fine diagonal of the fine position region. (The match tolerance would not show it:
    # for the plate it is larger than the plate.)
    assert match.offset_limit_m == pytest.approx((coarse_diagonal + fine_diagonal) / 2)
    assert match.position_converged
    assert match.warning is None
    # Each peak overestimates the inscribed radius by at most about half a diagonal of its
    # grid and lies at least half a diagonal below it at the sampled true center: the change
    # stays within the sum of the two half diagonals.
    assert abs(match.radius_change_m) <= (coarse_diagonal + fine_diagonal) / 2
    _assert_consistent(comparison)


def _moved(
    mesh: SurfaceMesh, rotation: tuple[float, float, float], offset_m: tuple[float, float, float]
) -> SurfaceMesh:
    """The mesh rotated about its bounding-box center (Euler angles x, y, z in radians), then
    moved so that this center lies at ``offset_m``."""
    vertices = np.asarray(mesh.vertices_m)
    center = vertices.min(axis=0) / 2 + vertices.max(axis=0) / 2
    turned = Rotation.from_euler("xyz", rotation).apply(vertices - center)
    return SurfaceMesh.from_arrays(turned + np.asarray(offset_m), mesh.faces)


# Compact solids whose true hot spot is their center ``x*``. The T0 solids are centered on
# the grid (bounding-box alignment); the others use the plain placement (a voxel face at the
# minimum corner, the spacing as requested), sizes that are not multiples of h and rotated
# faces, so that ``x*`` lies off the voxel centers and faces of both grids.
COMPACT_SOLIDS: dict[str, tuple[SurfaceMesh, tuple[float, float, float], Alignment | None]] = {
    "t0_cube": (T0_SOLIDS["cube"].mesh, (0.0, 0.0, 0.0), None),
    "t0_sphere": (T0_SOLIDS["sphere"].mesh, (0.0, 0.0, 0.0), None),
    "t0_cylinder": (T0_SOLIDS["cylinder"].mesh, (0.0, 0.0, 0.0), None),
    "sphere_off_grid": (
        _moved(t0.sphere(0.0237).mesh, (0.0, 0.0, 0.0), (0.0031, -0.0017, 0.0044)),
        (0.0031, -0.0017, 0.0044),
        Alignment.none(),
    ),
    "large_sphere_off_grid": (
        _moved(t0.sphere(0.0412).mesh, (0.0, 0.0, 0.0), (-0.0022, 0.0013, 0.0008)),
        (-0.0022, 0.0013, 0.0008),
        Alignment.none(),
    ),
    "rotated_cube": (
        _moved(t0.cube(0.047).mesh, (0.3, 0.5, 0.7), (0.0012, 0.0029, -0.0036)),
        (0.0012, 0.0029, -0.0036),
        Alignment.none(),
    ),
    "rotated_cube_2": (
        _moved(t0.cube(0.061).mesh, (1.1, -0.4, 0.25), (-0.0041, 0.0007, 0.0019)),
        (-0.0041, 0.0007, 0.0019),
        Alignment.none(),
    ),
}


@pytest.mark.parametrize("name", sorted(COMPACT_SOLIDS))
def test_reach_covers_the_true_hot_spot(name: str) -> None:
    # The derivation of the match tolerance: the true location of the hot spot lies within
    # the reach of the reported position on both grids, also off the voxel centers.
    mesh, center, alignment = COMPACT_SOLIDS[name]
    vertices = np.asarray(mesh.vertices_m)
    assert vertices.min(axis=0) / 2 + vertices.max(axis=0) / 2 == pytest.approx(center)
    if alignment is None:
        result = hot_spot_convergence(mesh, H)
    else:
        result = hot_spot_convergence(mesh, H, alignment=alignment)
    comparison = result.comparison
    for analysis, reach in (
        (comparison.coarse, comparison.coarse_reach_m),
        (comparison.fine, comparison.fine_reach_m),
    ):
        (spot,) = analysis.hot_spots
        assert np.linalg.norm(np.subtract(spot.position_m, center)) <= reach[0]
        if name != "t0_cylinder":
            # A point-like hot spot has a compact reach: a few voxel diagonals. (The
            # cylinder of length 4 r has a whole segment of its axis at the inscribed radius.)
            assert reach[0] <= 3 * _diagonal(analysis.field.grid.spacing_m)
    (match,) = comparison.matches
    assert match.position_converged
    assert not comparison.has_warnings
    if name != "t0_cylinder":
        # Both positions lie within their reach of x*, so the shift is at most the sum of the
        # two compact reaches: an absolute bound in voxel diagonals, not the pair tolerance.
        coarse_diagonal = _diagonal(comparison.coarse.field.grid.spacing_m)
        fine_diagonal = _diagonal(comparison.fine.field.grid.spacing_m)
        assert match.shift_m <= 3 * (coarse_diagonal + fine_diagonal)


def test_dumbbell_hot_spots_match() -> None:
    result = hot_spot_convergence(DUMBBELL, H)
    comparison = result.comparison

    assert comparison.coarse_count == comparison.fine_count == 2
    big, small = comparison.matches
    assert (big.coarse_zone, big.fine_zone) == (1, 1)
    assert (small.coarse_zone, small.fine_zone) == (2, 2)
    assert comparison.agrees
    assert not comparison.warnings
    assert 0.0 <= big.fine_position_m[0] <= 0.1
    assert 0.2 <= small.fine_position_m[0] <= 0.26
    # The tolerance separates the two hot spots: neither could be matched to the other one.
    apart = float(np.linalg.norm(np.subtract(big.fine_position_m, small.coarse_position_m)))
    assert apart > comparison.coarse_reach_m[1] + comparison.fine_reach_m[0]
    apart = float(np.linalg.norm(np.subtract(small.fine_position_m, big.coarse_position_m)))
    assert apart > comparison.coarse_reach_m[0] + comparison.fine_reach_m[1]
    _assert_consistent(comparison)


def test_hot_spot_found_only_on_the_finer_grid_warns() -> None:
    result = hot_spot_convergence(BLOCK_BETWEEN_THRESHOLDS, H)
    comparison = result.comparison
    coarse_threshold = result.coarse.min_prominence_m
    fine_threshold = result.fine.min_prominence_m
    assert fine_threshold < BLOCK_PROMINENCE_M < coarse_threshold

    assert comparison.coarse_count == 1
    assert comparison.fine_count == 2
    assert comparison.count_change == 1
    (match,) = comparison.matches
    assert (match.coarse_zone, match.fine_zone) == (1, 1)
    assert comparison.unmatched_coarse == ()
    (block,) = comparison.unmatched_fine
    assert block.grid == "fine"
    assert block.zone == 2
    assert 0.1 <= block.position_m[0] <= 0.13
    # Half a voxel of the fine grid (h/2) below the true 15 mm.
    assert block.inscribed_radius_m == pytest.approx(0.015 - 0.25 * H, rel=1e-6)
    fine_block = result.fine.hot_spots[1]
    assert fine_block.prominence_m == pytest.approx(BLOCK_PROMINENCE_M, rel=1e-6)
    assert block.nearest_zone == 1
    assert block.nearest_distance_m is not None
    assert block.nearest_tolerance_m is not None
    assert block.nearest_distance_m > block.nearest_tolerance_m
    assert not comparison.agrees

    count, unmatched = comparison.warnings
    assert count.code == WarningCode.OUT_OF_RANGE
    assert count.quantity == HOT_SPOT_COUNT_CHANGE_QUANTITY
    assert count.value == 1.0
    assert count.valid_range is not None
    assert not count.valid_range.contains(count.value)
    assert unmatched.quantity == HOT_SPOT_UNMATCHED_QUANTITY
    assert unmatched is block.warning
    assert "depends on the grid" in unmatched.message
    # The study collects the comparison warnings after those of the analyses.
    assert result.warnings[-2:] == comparison.warnings
    assert result.has_warnings
    _assert_consistent(comparison)


def test_common_threshold_resolves_the_block_on_both_grids() -> None:
    # The same threshold on both grids, between the defaults: the block is a hot spot on
    # both, and the sets agree.
    threshold = 0.9 * BLOCK_PROMINENCE_M
    result = hot_spot_convergence(BLOCK_BETWEEN_THRESHOLDS, H, min_prominence_m=threshold)
    comparison = result.comparison

    assert result.coarse.min_prominence_m == result.fine.min_prominence_m == threshold
    assert comparison.coarse_count == comparison.fine_count == 2
    assert comparison.agrees
    assert not comparison.warnings
    _assert_consistent(comparison)


def _tilted_cylinder(spacing_m: float, cells: int) -> DistanceField:
    """Distance field of a cylinder whose axis is not aligned with the grid; the grid spans
    ``cells * spacing_m`` on every axis, centered on the cylinder."""
    centers = (np.arange(cells) + 0.5) * spacing_m - cells * spacing_m / 2
    points = np.stack(np.meshgrid(centers, centers, centers, indexing="ij"), axis=-1)
    axis = np.array([1.0, 0.37, 0.21])
    axis /= np.linalg.norm(axis)
    along = points @ axis
    radial = np.linalg.norm(points - along[..., None] * axis, axis=-1)
    mask = (radial < 0.012) & (np.abs(along) < 0.07)
    origin = -cells * spacing_m / 2
    grid = VoxelGrid(mask=mask, origin_m=(origin,) * 3, spacing_m=(spacing_m,) * 3)
    return distance_field_m(grid)


def test_a_hot_spot_is_matched_once() -> None:
    # All spurious maxima of a tilted cylinder at 2 mm against its single hot spot at 1 mm:
    # every one lies within the tolerance of the single hot spot (its position region spans
    # the axis), but only one can be matched, the nearest.
    every = find_hot_spots(_tilted_cylinder(0.002, 80), min_prominence_m=0.0)
    single = find_hot_spots(_tilted_cylinder(0.001, 160))
    assert len(every.hot_spots) > 2
    assert len(single.hot_spots) == 1

    comparison = compare_hot_spots(every, single)

    (match,) = comparison.matches
    assert match.fine_zone == 1
    others = comparison.unmatched_coarse
    assert len(others) == len(every.hot_spots) - 1
    for other in others:
        assert other.nearest_zone == 1
        assert other.nearest_distance_m is not None
        assert other.nearest_tolerance_m is not None
        assert other.nearest_distance_m >= match.shift_m
        assert other.nearest_distance_m <= other.nearest_tolerance_m
        assert "is matched to another one" in other.warning.message
        assert "the coarse grid has more hot spots here" in other.warning.message
    assert comparison.unmatched_fine == ()
    assert comparison.warnings[0].quantity == HOT_SPOT_COUNT_CHANGE_QUANTITY
    assert len(comparison.warnings) == 1 + len(others)
    _assert_consistent(comparison)


def _spheres_field(spacing_m: float, centers_x_m: tuple[float, ...]) -> DistanceField:
    """Distance field of separate spheres of radius 8 mm centered on the x axis."""
    radius_m = 0.008
    low = min(centers_x_m) - 2 * radius_m
    cells_x = math.ceil((max(centers_x_m) - min(centers_x_m) + 4 * radius_m) / spacing_m)
    cells_yz = math.ceil(4 * radius_m / spacing_m)
    x = low + (np.arange(cells_x) + 0.5) * spacing_m
    yz = -2 * radius_m + (np.arange(cells_yz) + 0.5) * spacing_m
    px, py, pz = np.meshgrid(x, yz, yz, indexing="ij")
    mask = np.zeros(px.shape, dtype=bool)
    for center_x in centers_x_m:
        mask |= (px - center_x) ** 2 + py**2 + pz**2 < radius_m**2
    origin = (low, -2 * radius_m, -2 * radius_m)
    return distance_field_m(VoxelGrid(mask=mask, origin_m=origin, spacing_m=(spacing_m,) * 3))


def test_matching_takes_the_second_nearest_when_the_nearest_is_taken() -> None:
    # Coarse hot spots at x = 0 and 20 mm, fine ones at x = -14 and 13 mm. The nearest fine
    # hot spot of both coarse ones is the one at 13 mm; the coarse one at 20 mm is closer and
    # takes it. The coarse one at 0 mm is within the tolerance of the fine one at -14 mm,
    # which is left over: the two are a pair, not two unmatched hot spots with equal counts.
    coarse = find_hot_spots(_spheres_field(0.003, (0.0, 0.02)))
    fine = find_hot_spots(_spheres_field(0.0015, (-0.014, 0.013)))
    assert len(coarse.hot_spots) == len(fine.hot_spots) == 2
    left_coarse, right_coarse = np.argsort([spot.position_m[0] for spot in coarse.hot_spots])
    left_fine, right_fine = np.argsort([spot.position_m[0] for spot in fine.hot_spots])
    positions_coarse = np.array([spot.position_m for spot in coarse.hot_spots])
    positions_fine = np.array([spot.position_m for spot in fine.hot_spots])
    distance = np.linalg.norm(positions_coarse[:, None] - positions_fine[None, :], axis=-1)
    assert distance[left_coarse, right_fine] < distance[left_coarse, left_fine]
    assert distance[right_coarse, right_fine] < distance[left_coarse, right_fine]
    reach_coarse = position_reach_m(coarse)
    reach_fine = position_reach_m(fine)
    assert distance[left_coarse, left_fine] <= reach_coarse[left_coarse] + reach_fine[left_fine]

    comparison = compare_hot_spots(coarse, fine)

    assert comparison.unmatched_coarse == comparison.unmatched_fine == ()
    pairs = {(m.coarse_zone - 1, m.fine_zone - 1) for m in comparison.matches}
    assert pairs == {(left_coarse, left_fine), (right_coarse, right_fine)}
    assert not any(w.quantity == HOT_SPOT_UNMATCHED_QUANTITY for w in comparison.warnings)
    # They are different spheres, though: the positions do not converge.
    assert not comparison.agrees
    assert {w.quantity for w in comparison.warnings} == {HOT_SPOT_POSITION_OFFSET_QUANTITY}
    _assert_consistent(comparison)


# A 40 mm cube, a 36 mm x 36 mm bar 80 mm long and a 42 mm cube: two true hot spots (inscribed
# radius 20 and 21 mm) with a pass of 18 mm between them, prominences of 2 and 3 mm. Both
# grids keep one hot spot, but in different cubes: the coarse grid (h = 2.5 mm, threshold
# 4.3 mm) overestimates the smaller cube most and holds the larger one as an unresolved
# maximum, the fine grid puts its hot spot in the larger cube. This is on the bare grids; the
# exact field puts both hot spots in the larger cube.
BAR_BETWEEN_CUBES = _boxes(
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.04, 0.002, 0.002), (0.12, 0.038, 0.038)),
    ((0.12, -0.001, -0.001), (0.162, 0.041, 0.041)),
)


def test_a_hot_spot_that_moves_to_another_cube_with_the_grid_warns() -> None:
    comparison = _compare_bare_grids(BAR_BETWEEN_CUBES, 0.0025)

    assert comparison.coarse_count == comparison.fine_count == 1
    (coarse_spot,) = comparison.coarse.hot_spots
    (fine_spot,) = comparison.fine.hot_spots
    assert [w.quantity for w in coarse_spot.warnings] == [HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY]
    assert coarse_spot.position_m[0] < 0.04  # in the smaller cube
    assert 0.12 < fine_spot.position_m[0] < 0.162  # in the larger cube
    # The position region of the coarse hot spot stops at the saddle of the unresolved
    # maximum, like its core, so its reach does not span the bar: the two hot spots are too
    # far apart to be the same one (module docstring, "Match tolerance", step 4).
    assert comparison.matches == ()
    (unmatched_coarse,) = comparison.unmatched_coarse
    (unmatched_fine,) = comparison.unmatched_fine
    for unmatched in (unmatched_coarse, unmatched_fine):
        assert unmatched.nearest_zone == 1
        assert unmatched.nearest_distance_m is not None
        assert unmatched.nearest_tolerance_m is not None
        assert unmatched.nearest_distance_m > unmatched.nearest_tolerance_m
        assert "beyond the match tolerance" in unmatched.warning.message
    assert coarse_spot.position_m[0] + unmatched_coarse.reach_m < 0.12  # not the larger cube
    assert not comparison.agrees
    assert comparison.warnings == (unmatched_coarse.warning, unmatched_fine.warning)
    assert all(w.quantity == HOT_SPOT_UNMATCHED_QUANTITY for w in comparison.warnings)
    assert all(w.code == WarningCode.OUT_OF_RANGE for w in comparison.warnings)
    assert all("depends on the grid" in w.message for w in comparison.warnings)
    _assert_consistent(comparison)


# A 24 mm cube, a 22.58 mm x 22.58 mm bar 12 mm long and a 23.31 mm cube on one axis, the
# plain placement at h = 2 mm (issue #713). The fine grid keeps one hot spot in the first
# cube and holds the second cube as an unresolved maximum, whose saddle lies within one
# diagonal of the peak; the coarse grid reports its hot spot in the middle of the bar.
BAR_BETWEEN_NEAR_TWIN_CUBES = _boxes(
    ((0.00032, -0.012, -0.012), (0.02432, 0.012, 0.012)),
    ((0.02432, -0.01129, -0.01129), (0.03632, 0.01129, 0.01129)),
    ((0.03632, -0.011655, -0.011655), (0.05963, 0.011655, 0.011655)),
)
BAR_START_X_M = 0.02432
"""Where the bar of :data:`BAR_BETWEEN_NEAR_TWIN_CUBES` leaves the first cube."""
SECOND_CUBE_START_X_M = 0.03632
"""Where the bar of :data:`BAR_BETWEEN_NEAR_TWIN_CUBES` enters the second cube."""


def test_position_region_stops_at_the_saddle_of_an_unresolved_maximum() -> None:
    comparison = _compare_bare_grids(BAR_BETWEEN_NEAR_TWIN_CUBES, 0.002, Alignment.none())

    assert comparison.coarse_count == comparison.fine_count == 1
    (fine_spot,) = comparison.fine.hot_spots
    assert [w.quantity for w in fine_spot.warnings] == [HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY]
    assert fine_spot.position_m[0] < BAR_START_X_M
    (match,) = comparison.matches
    assert BAR_START_X_M < match.coarse_position_m[0] < SECOND_CUBE_START_X_M
    # Like the core, the fine position region keeps only the voxels above the saddle of the
    # unresolved maximum, so it does not reach over the bar into the second cube: every
    # region voxel lies within the reach of the position in the first cube.
    assert fine_spot.position_m[0] + comparison.fine_reach_m[0] < SECOND_CUBE_START_X_M
    # The coarse position in the middle of the bar is therefore not where the fine grid
    # puts the hot spot.
    assert match.shift_m <= match.tolerance_m
    assert match.offset_m > match.offset_limit_m
    assert not match.position_converged
    assert not comparison.agrees
    (warning,) = comparison.warnings
    assert warning is match.warning
    assert warning.quantity == HOT_SPOT_POSITION_OFFSET_QUANTITY
    assert warning.code == WarningCode.OUT_OF_RANGE
    assert warning.value == match.offset_m
    assert warning.valid_range is not None
    assert warning.valid_range.max == match.offset_limit_m
    assert not warning.valid_range.contains(warning.value)
    assert "depends on the grid" in warning.message
    _assert_consistent(comparison)


@pytest.mark.parametrize(
    ("mesh", "spacing_m", "alignment"),
    [
        (BAR_BETWEEN_CUBES, 0.0025, DEFAULT_ALIGNMENT),
        (BAR_BETWEEN_NEAR_TWIN_CUBES, 0.002, Alignment.none()),
    ],
    ids=["cubes", "near twin cubes"],
)
def test_the_exact_field_agrees_where_the_bare_grids_do_not(
    mesh: SurfaceMesh, spacing_m: float, alignment: Alignment
) -> None:
    comparison = hot_spot_convergence(mesh, spacing_m, alignment=alignment).comparison
    assert comparison.agrees
    assert len(comparison.matches) == 1
    _assert_consistent(comparison)


@pytest.mark.parametrize("shift_m", [0.0, 0.1, -0.73])
@pytest.mark.parametrize("h_mm", [1, 2, 3, 4, 5, 6, 7])
def test_an_offset_equal_to_its_limit_is_within_it(h_mm: int, shift_m: float) -> None:
    # Issue #2194: a coarse block of 2 voxels, whose position is its lowest voxel, and a fine block
    # whose nearest voxel lies (3, 3, 3) h/4 from it: exactly half the sum of the diagonals of h
    # and h/2.
    h = h_mm * 1e-3
    coarse_mask = np.zeros((4, 4, 4), dtype=bool)
    coarse_mask[1:3, 1:3, 1:3] = True
    fine_mask = np.zeros((8, 8, 8), dtype=bool)
    fine_mask[4:7, 4:7, 4:7] = True
    origin = (shift_m, shift_m, shift_m)
    coarse, fine = (
        find_hot_spots(distance_field_m(VoxelGrid(mask=m, origin_m=origin, spacing_m=(d, d, d))))
        for m, d in ((coarse_mask, h), (fine_mask, h / 2.0))
    )
    comparison = compare_hot_spots(coarse, fine)
    (match,) = comparison.matches
    assert match.offset_m == pytest.approx(0.75 * math.sqrt(3.0) * h)
    assert match.offset_m == pytest.approx(match.offset_limit_m)
    assert match.position_converged
    assert match.warning is None


@pytest.mark.parametrize("shift_m", [0.0, 0.1, -0.73])
@pytest.mark.parametrize("h_mm", [1, 3, 5, 6, 7, 11])
def test_a_distance_equal_to_the_match_tolerance_is_within_it(h_mm: int, shift_m: float) -> None:
    # Hot spots of one voxel: their match tolerance is half the sum of the diagonals of h and h/2,
    # and the first two centers lie (3, 3, 3) h/4 apart.
    h = h_mm * 1e-3
    coarse_mask = np.zeros((14, 14, 14), dtype=bool)
    fine_mask = np.zeros((14, 14, 14), dtype=bool)
    for i in (2, 5):
        coarse_mask[i, i, i] = True
    for i in (6, 10):
        fine_mask[i, i, i] = True
    origin = (shift_m, shift_m, shift_m)
    coarse, fine = (
        find_hot_spots(distance_field_m(VoxelGrid(mask=m, origin_m=origin, spacing_m=(d, d, d))))
        for m, d in ((coarse_mask, h), (fine_mask, h / 2.0))
    )
    comparison = compare_hot_spots(coarse, fine)
    assert len(comparison.matches) == 2
    assert comparison.matches[0].shift_m == pytest.approx(comparison.matches[0].tolerance_m)


def _solid_with_equal_distances(size: int) -> np.ndarray:
    """A few turned boxes and ellipsoids whose voxels tie at many distances."""
    rng = np.random.default_rng(size)
    points = np.stack(np.meshgrid(*[np.arange(n) for n in (44, 36, 32)], indexing="ij"), axis=-1)
    mask = np.zeros(points.shape[:3], dtype=bool)
    for _ in range(4):
        center = rng.uniform(0.25, 0.75, 3) * (44, 36, 32)
        radius = rng.uniform(3.0, 9.0, 3)
        local = (points - center) @ Rotation.random(random_state=rng).as_matrix()
        mask |= (np.abs(local) <= radius).all(axis=-1)
        mask |= ((local / radius[::-1]) ** 2).sum(axis=-1) <= 1.0
    mask[[0, -1]] = mask[:, [0, -1]] = mask[:, :, [0, -1]] = False
    return mask


@pytest.mark.parametrize("seed", [2, 11, 46, 52, 89, 307])
def test_core_and_position_region_do_not_depend_on_the_voxel_size(seed: int) -> None:
    # Distances of a bare grid are square roots of whole numbers of voxels, so they often equal
    # the lower limit of the core (seed 11) or a saddle (the seeds from 46 on); rounding must not
    # decide. The reported saddle is a value of the field, without any allowance.
    mask = _solid_with_equal_distances(seed)
    counts = set()
    for h_mm in (1, 2, 3, 5, 6, 7):
        h = h_mm * 1e-3
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(h, h, h))
        analysis = find_hot_spots(distance_field_m(grid))
        cores = tuple(spot.core_voxel_count for spot in analysis.hot_spots)
        for spot in analysis.hot_spots:
            assert spot.unresolved_saddle_m in (None, *analysis.field.values_m[mask].tolist())
        assert tuple(len(region) for region in position_regions_m(analysis)) == cores
        counts.add(cores)
    assert len(counts) == 1


@pytest.mark.parametrize("threshold_m", [5e-324, 4e-10])
@pytest.mark.parametrize("steps", [1, 2])
def test_a_threshold_below_the_rounding_of_the_field_works(threshold_m: float, steps: int) -> None:
    # Two peaks that lie one or two single-precision steps above the saddle between them.
    saddle = np.float32(0.0045)
    peak = saddle
    for _ in range(steps):
        peak = np.nextafter(peak, np.float32(1.0))
    mask = np.zeros((7, 3, 3), dtype=bool)
    mask[1:-1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.005, 0.005, 0.005))
    values = np.zeros(mask.shape)
    values[1:-1, 1, 1] = np.array([0.004, peak, saddle, peak, 0.004], dtype=np.float32)
    field = dataclasses.replace(distance_field_m(grid), values_m=values)
    analysis = find_hot_spots(field, min_prominence_m=threshold_m)
    assert len(analysis.hot_spots) == 1  # the two peaks cannot be told apart
    [region] = position_regions_m(analysis)
    assert analysis.hot_spots[0].position_m in [tuple(center) for center in region.tolist()]


def test_the_two_grids_must_be_a_coarse_and_a_fine_grid() -> None:
    result = hot_spot_convergence(DUMBBELL, H)
    with pytest.raises(ValueError, match="must be finer"):
        compare_hot_spots(result.fine, result.coarse)
    with pytest.raises(ValueError, match="must be finer"):
        compare_hot_spots(result.coarse, result.coarse)
    elsewhere = _moved(DUMBBELL, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
    far = find_hot_spots(distance_field_m(generate_voxel_grid(elsewhere, H / 2).grid))
    with pytest.raises(ValueError, match="do not overlap"):
        compare_hot_spots(result.coarse, far)


def test_position_reach_of_a_cube_aligned_with_the_grid() -> None:
    # A 60 mm cube at 5 mm: the position region is the central 4 x 4 x 4 voxels (distance
    # 25 or 30 mm, within one diagonal of the 30 mm peak); the reported position is a corner
    # voxel of the central 2 x 2 x 2, so the farthest region voxel is 2 diagonals away.
    mesh = _boxes(((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)))
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, H).grid))
    diagonal = math.sqrt(3) * H
    assert position_reach_m(analysis) == pytest.approx((2.5 * diagonal,))


def test_provenance_is_json() -> None:
    result = hot_spot_convergence(BLOCK_BETWEEN_THRESHOLDS, H)
    record = json.loads(json.dumps(result.to_provenance()))

    assert record["requested_spacing_m"] == [H] * 3
    assert record["refinement_factor"] == 2.0
    assert record["hot_spot_method"]["name"] == HOT_SPOT_METHOD
    assert record["min_prominence_m"] is None
    assert record["study"]["fine"]["grid"]["generation"]["requested_spacing_m"] == [H / 2] * 3
    assert len(record["hot_spots"]["coarse"]["hot_spots"]) == 1
    assert len(record["hot_spots"]["fine"]["hot_spots"]) == 2
    comparison = record["comparison"]
    assert comparison["name"] == HOT_SPOT_CONVERGENCE_NAME
    assert comparison["version"] == HOT_SPOT_CONVERGENCE_VERSION
    assert comparison["counts"] == {"coarse": 1, "fine": 2}
    assert comparison["agrees"] is False
    (match,) = comparison["matches"]
    assert match["zones"] == {"coarse": 1, "fine": 1}
    assert match["shift_m"] <= match["tolerance_m"]
    assert match["offset_m"] <= match["offset_limit_m"]
    assert match["position_converged"] is True
    assert comparison["unmatched"]["coarse"] == []
    assert [u["zone"] for u in comparison["unmatched"]["fine"]] == [2]
    assert [w["quantity"] for w in comparison["warnings"]] == [
        HOT_SPOT_COUNT_CHANGE_QUANTITY,
        HOT_SPOT_UNMATCHED_QUANTITY,
    ]


# A 12 mm plate: 2 voxels across at h = 6 mm, 4 at h/2. The grid generation and the hot spot
# analysis of the coarse grid both find the thin wall.
THIN_PLATE_SPACING_M = 0.006
THIN_PLATE = t0.plate(0.012, 0.12, 0.12).mesh


@pytest.fixture(scope="module")
def thin_plate() -> HotSpotConvergence:
    return hot_spot_convergence(THIN_PLATE, THIN_PLATE_SPACING_M)


def _wall_warnings(warnings: tuple[RuleWarning, ...]) -> list[RuleWarning]:
    return [w for w in warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]


def test_thinnest_wall_warning_is_listed_once_per_grid(thin_plate: HotSpotConvergence) -> None:
    result = thin_plate

    # Both parts of the coarse grid carry the warning; the fine grid resolves the wall.
    (study_warning,) = _wall_warnings(result.study.coarse.warnings)
    (hot_spot_warning,) = _wall_warnings(result.coarse.warnings)
    assert study_warning.value == pytest.approx(2.0)
    assert hot_spot_warning.value == study_warning.value
    assert hot_spot_warning.valid_range == study_warning.valid_range
    assert not _wall_warnings(result.study.fine.warnings)
    assert not _wall_warnings(result.fine.warnings)
    # The whole list names the wall once, with the hot spot analysis's advice (a finer
    # spacing): the convergence check takes no wall thickness.
    assert _wall_warnings(result.warnings) == [hot_spot_warning]
    assert all(w is not study_warning for w in result.warnings)
    others = [w for w in result.study.warnings if w is not study_warning]
    assert list(result.warnings[: len(others)]) == others
    assert all(w in result.warnings for w in result.coarse.warnings)
    # The parts keep their own warnings.
    assert study_warning in result.study.warnings


def test_thinnest_wall_warning_with_another_count_is_kept(
    thin_plate: HotSpotConvergence,
) -> None:
    result = thin_plate
    (hot_spot_warning,) = _wall_warnings(result.coarse.warnings)
    assert hot_spot_warning.value is not None
    other = hot_spot_warning.model_copy(update={"value": hot_spot_warning.value + 0.5})
    coarse = dataclasses.replace(
        result.coarse,
        warnings=tuple(other if w is hot_spot_warning else w for w in result.coarse.warnings),
    )
    changed = dataclasses.replace(
        result, comparison=dataclasses.replace(result.comparison, coarse=coarse)
    )

    (study_warning,) = _wall_warnings(result.study.coarse.warnings)
    assert _wall_warnings(changed.warnings) == [study_warning, other]


def test_thinnest_wall_warning_of_the_hot_spots_alone_is_kept() -> None:
    # With one voxel required the grid generation does not warn, the hot spot analysis
    # (which always requires MIN_VOXELS_ACROSS_WALL) still does.
    result = hot_spot_convergence(THIN_PLATE, THIN_PLATE_SPACING_M, min_voxels_across_wall=1.0)

    assert not _wall_warnings(result.study.warnings)
    hot_spot_warnings = _wall_warnings(result.coarse.warnings)
    assert len(hot_spot_warnings) == 1
    assert _wall_warnings(result.warnings) == hot_spot_warnings


def test_thinnest_wall_warning_with_the_stricter_requirement_is_kept() -> None:
    # Five voxels required: on the coarse grid both warn with the same count, and the grid
    # generation's copy, which asks for more voxels, stays; on the fine grid (4 voxels) only
    # the grid generation warns.
    result = hot_spot_convergence(THIN_PLATE, THIN_PLATE_SPACING_M, min_voxels_across_wall=5.0)

    (study_coarse,) = _wall_warnings(result.study.coarse.warnings)
    (hot_spot_coarse,) = _wall_warnings(result.coarse.warnings)
    (study_fine,) = _wall_warnings(result.study.fine.warnings)
    assert not _wall_warnings(result.fine.warnings)
    assert hot_spot_coarse.value == study_coarse.value
    assert study_coarse.valid_range is not None
    assert hot_spot_coarse.valid_range is not None
    assert study_coarse.valid_range.min > hot_spot_coarse.valid_range.min
    assert _wall_warnings(result.warnings) == [study_coarse, study_fine]


@pytest.mark.parametrize("flag", [True, False, np.True_])
def test_a_bool_prominence_threshold_is_rejected(flag: object) -> None:
    # Issue #1610: True was used as a threshold of 1 m and recorded as a JSON true.
    with pytest.raises(TypeError, match="min_prominence_m must be a real number"):
        hot_spot_convergence(t0.cube(0.05).mesh, 0.01, min_prominence_m=flag)  # type: ignore[arg-type]


# Real numbers beyond the float range (issue #1662).
HUGE_IDS = ["10**400", "-10**400", "Fraction(10**400)"]


@pytest.mark.parametrize("huge", [10**400, -(10**400), Fraction(10**400)], ids=HUGE_IDS)
def test_a_prominence_threshold_beyond_the_float_range_is_rejected(huge: object) -> None:
    # Issue #1662: an integer too large for a float raised OverflowError.
    with pytest.raises(ValueError, match="min_prominence_m must be finite and >= 0"):
        hot_spot_convergence(t0.cube(0.05).mesh, 0.01, min_prominence_m=huge)  # type: ignore[arg-type]


@pytest.mark.parametrize("huge", [10**400, -(10**400), Fraction(10**400)], ids=HUGE_IDS)
def test_a_required_voxel_count_beyond_the_float_range_is_rejected(huge: object) -> None:
    # Issue #1664: the argument reaches analyze_distance_field, which raised OverflowError.
    with pytest.raises(ValueError, match="min_voxels_across_wall must be positive and finite"):
        hot_spot_convergence(t0.cube(0.05).mesh, 0.01, min_voxels_across_wall=huge)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "threshold", [0, np.float64(0.004), np.float32(0.004), Fraction(1, 250)], ids=repr
)
def test_a_prominence_threshold_of_another_real_type_is_recorded_as_its_float(
    threshold: object,
) -> None:
    # Issue #1662: an np.float32 or Fraction threshold was stored as given, and the
    # provenance was not JSON.
    result = hot_spot_convergence(t0.cube(0.05).mesh, 0.01, min_prominence_m=threshold)  # type: ignore[arg-type]
    as_float = float(threshold)  # type: ignore[arg-type]
    record = json.loads(json.dumps(result.to_provenance()))
    assert type(result.min_prominence_m) is float
    assert record["min_prominence_m"] == as_float
    assert result.coarse.min_prominence_m == result.fine.min_prominence_m == as_float


def test_the_check_can_be_stopped_between_its_stages() -> None:
    class Stop(Exception):
        pass

    def allowing(checks: int) -> Callable[[], None]:
        left = iter(range(checks))

        def check() -> None:
            if next(left, None) is None:
                raise Stop

        return check

    for checks in range(5):
        with pytest.raises(Stop):
            hot_spot_convergence(DUMBBELL, 0.01, check_cancelled=allowing(checks))
    result = hot_spot_convergence(DUMBBELL, 0.01, check_cancelled=allowing(5))
    plain = hot_spot_convergence(DUMBBELL, 0.01)
    assert result.comparison.to_provenance() == plain.comparison.to_provenance()


def test_invalid_input() -> None:
    mesh = t0.cube(0.05).mesh
    with pytest.raises(ValueError, match="spacing_m"):
        hot_spot_convergence(mesh, 0.0)
    for bad in (-1e-3, math.nan, math.inf):
        with pytest.raises(ValueError, match="min_prominence_m"):
            hot_spot_convergence(mesh, 0.01, min_prominence_m=bad)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.01).grid))
    with pytest.raises(TypeError, match="HotSpotAnalysis"):
        compare_hot_spots(analysis, analysis.field)  # type: ignore[arg-type]


def test_grids_that_agree_are_confirmed_only_without_a_warning() -> None:
    clean = hot_spot_convergence(DUMBBELL, H)
    assert clean.comparison.agrees
    assert clean.grid_warnings == ((), ())
    assert clean.is_confirmed
    # Issue #2208: a T junction beside a boss is missing on both grids, and only the one at h/2 has
    # a warning about it.
    junction = _boxes(
        ((0.0, 0.0, 0.0), (0.3, 0.06, 0.02)),
        ((0.0, 0.0, -0.01), (0.04, 0.06, 0.03)),
        ((0.19, 0.0, 0.0), (0.21, 0.06, 0.1)),
    )
    missed = hot_spot_convergence(junction, H)
    assert missed.comparison.agrees
    coarse, fine = missed.grid_warnings
    assert coarse == ()
    assert [w.quantity for w in fine] == [HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY]
    assert missed.doubtful_warnings == fine
    assert not missed.is_confirmed


def test_grids_that_differ_are_not_confirmed_without_any_warning_about_a_grid() -> None:
    result = hot_spot_convergence(BLOCK_BETWEEN_THRESHOLDS, H)
    assert not result.comparison.agrees
    assert result.doubtful_warnings == ()
    assert result.study.comparison_warnings == ()
    assert not result.is_confirmed


def test_fields_measured_to_different_things_are_not_confirmed() -> None:
    clean = hot_spot_convergence(DUMBBELL, H)
    assert clean.is_confirmed
    fine = clean.study.fine
    assert fine.field.reference is DistanceReference.SURFACE
    other = DistanceReference.OUTSIDE_VOXEL_CENTER
    study = dataclasses.replace(
        clean.study,
        fine=dataclasses.replace(fine, field=dataclasses.replace(fine.field, reference=other)),
    )
    mixed = dataclasses.replace(clean, study=study)
    assert mixed.comparison.agrees
    assert mixed.doubtful_warnings == ()
    assert not mixed.is_confirmed


def test_only_warnings_of_the_finer_grid_about_hot_spots_make_an_agreement_doubtful() -> None:
    # Issue #2208: the 20 mm plate has 2 voxels across at h and 4 at h/2.
    plate = hot_spot_convergence(t0.plate(0.02, 0.2, 0.2).mesh, 0.01)
    assert VOXELS_ACROSS_WALL_QUANTITY in [w.quantity for w in plate.grid_warnings[0]]
    assert plate.grid_warnings[1] == ()
    assert plate.is_confirmed

    def with_fine_warning(quantity: str, value: float | None = None) -> HotSpotConvergence:
        warning = RuleWarning(
            code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=value, message="raw"
        )
        fine = dataclasses.replace(plate.comparison.fine, warnings=(warning,))
        return dataclasses.replace(
            plate, comparison=dataclasses.replace(plate.comparison, fine=fine)
        )

    for quantity in (
        HOT_SPOT_UNDECIDED_VOLUME_QUANTITY,
        HOT_SPOT_UNDECIDED_ZONES_QUANTITY,
        INSCRIBED_RADIUS_ERROR_QUANTITY,
    ):
        assert with_fine_warning(quantity).grid_warnings[1]
        assert with_fine_warning(quantity).is_confirmed
    assert not with_fine_warning(VOXELS_ACROSS_WALL_QUANTITY).is_confirmed
    # The number of this warning is no thickness in meters.
    assert not with_fine_warning(VOXELS_ACROSS_WALL_QUANTITY, 2.0).is_confirmed


def test_the_check_does_not_search_for_the_largest_sphere() -> None:
    # In a sleeve the search takes longer than the check, and ends with a warning (issue #1068).
    tube = trimesh.creation.annulus(r_min=0.04, r_max=0.05, height=0.12, sections=64)
    sleeve = SurfaceMesh.from_arrays(tube.vertices, tube.faces)
    result = hot_spot_convergence(sleeve, 0.0025)
    for level in (result.study.coarse, result.study.fine):
        assert level.inscribed is None
        assert level.max_distance_m == level.sampled_max_distance_m
    assert result.is_confirmed


@pytest.mark.parametrize("quantity", [HIDDEN_SECTION_QUANTITY, NARROW_PLACE_QUANTITY])
def test_a_thinner_section_that_the_finer_grid_resolves_makes_no_agreement_doubtful(
    quantity: str,
) -> None:
    # A low boss of 30 x 30 mm on a block of 50 mm: the thinnest wall is estimated as the block,
    # and the warning names the boss, which has 6 voxels across the largest edge at h/2.
    model = _boxes(((0.0, 0.0, 0.0), (0.1, 0.08, 0.05)), ((0.03, 0.02, 0.05), (0.06, 0.05, 0.062)))
    sunk = hot_spot_convergence(model, (0.008, 0.008, 0.01))  # unequal: the largest edge counts
    assert sunk.comparison.agrees
    (warning,) = sunk.grid_warnings[1]
    assert warning.quantity == HIDDEN_SECTION_QUANTITY
    assert warning.value == pytest.approx(0.03, rel=1e-3)
    assert sunk.doubtful_warnings == ()
    assert sunk.is_confirmed

    def with_section(value: float | None) -> HotSpotConvergence:
        section = RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=quantity,
            value=value,
            message="raw",
        )
        # On both grids, which search the same surface.
        coarse, fine = (
            dataclasses.replace(grid, warnings=(section,))
            for grid in (sunk.study.coarse, sunk.study.fine)
        )
        study = dataclasses.replace(sunk.study, coarse=coarse, fine=fine)
        return dataclasses.replace(sunk, study=study)

    enough_m = MIN_VOXELS_ACROSS_WALL * max(sunk.study.fine.grid.spacing_m)
    assert with_section(enough_m).is_confirmed
    assert not with_section(0.99 * enough_m).is_confirmed
    assert not with_section(None).is_confirmed


def test_a_low_pin_named_only_on_the_finer_grid_makes_no_agreement_doubtful() -> None:
    # A pin 10 mm wide and 5.5 mm tall: under half a voxel edge at h (13.9 mm), over it at h/2.
    pin = _boxes(
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.05)), ((0.045, 0.045, 0.05), (0.055, 0.055, 0.0555))
    )
    result = hot_spot_convergence(pin, 0.014)
    assert result.comparison.agrees
    coarse, fine = result.grid_warnings
    assert NARROW_PLACE_QUANTITY not in [w.quantity for w in coarse]
    (named,) = (w for w in fine if w.quantity == NARROW_PLACE_QUANTITY)
    assert named.value == pytest.approx(0.01, rel=1e-6)
    assert named not in result.doubtful_warnings
    assert _with_narrow_places(result, (), (0.01,)).is_confirmed
    # It is a doubt when the grid at h could not search for it, or names it as well.
    grid = result.study.coarse
    estimate = grid.wall_estimate
    assert estimate is not None
    for other in (
        dataclasses.replace(grid, wall_estimate=None),
        dataclasses.replace(grid, thinnest_wall_m=None),
        dataclasses.replace(
            grid,
            wall_estimate=dataclasses.replace(
                estimate, thickness_m=0.0099 + 2.0 * estimate.spacing_m
            ),
        ),
        dataclasses.replace(grid, warnings=(named,)),
    ):
        study = dataclasses.replace(result.study, coarse=other)
        assert named in dataclasses.replace(result, study=study).doubtful_warnings


def _with_narrow_places(
    result: HotSpotConvergence, coarse_m: tuple[float, ...], fine_m: tuple[float, ...]
) -> HotSpotConvergence:
    coarse, fine = (
        dataclasses.replace(
            grid,
            warnings=tuple(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=NARROW_PLACE_QUANTITY,
                    value=value,
                    message="raw",
                )
                for value in values
            ),
        )
        for grid, values in ((result.study.coarse, coarse_m), (result.study.fine, fine_m))
    )
    study = dataclasses.replace(result.study, coarse=coarse, fine=fine)
    return dataclasses.replace(result, study=study)


def test_a_place_that_h_did_not_search_is_a_doubt_only_below_4_voxels_at_half_h() -> None:
    result = hot_spot_convergence(_boxes(((0.0, 0.0, 0.0), (0.1, 0.1, 0.05))), 0.01)
    estimate = result.study.coarse.wall_estimate
    assert estimate is not None
    # As with a wall of 2 voxels at h: nothing is thinner than its estimate by more than the error.
    too_coarse = dataclasses.replace(estimate, thickness_m=2.0 * estimate.spacing_m)
    coarse = dataclasses.replace(result.study.coarse, wall_estimate=too_coarse)
    result = dataclasses.replace(result, study=dataclasses.replace(result.study, coarse=coarse))
    enough_m = MIN_VOXELS_ACROSS_WALL * max(result.study.fine.grid.spacing_m)
    assert _with_narrow_places(result, (), (enough_m,)).is_confirmed
    assert not _with_narrow_places(result, (), (0.99 * enough_m,)).is_confirmed


def test_a_place_just_below_the_limit_of_the_search_at_h_stays_a_doubt() -> None:
    result = hot_spot_convergence(_boxes(((0.0, 0.0, 0.0), (0.1, 0.1, 0.05))), 0.01)
    estimate = result.study.coarse.wall_estimate
    assert estimate is not None
    estimate = dataclasses.replace(estimate, thickness_m=0.012 + 2.0 * estimate.spacing_m)
    coarse = dataclasses.replace(result.study.coarse, wall_estimate=estimate)
    result = dataclasses.replace(result, study=dataclasses.replace(result.study, coarse=coarse))
    # The search below 12 mm can miss a place within 2 % of that limit, however tall it is.
    assert not _with_narrow_places(result, (), (0.0119,)).is_confirmed
    assert _with_narrow_places(result, (), (0.0117,)).is_confirmed


def test_a_low_pin_hides_no_doubt_about_another_place() -> None:
    block = _boxes(((0.0, 0.0, 0.0), (0.1, 0.1, 0.05)))
    result = hot_spot_convergence(block, 0.01)  # 20 mm have 4 voxels across at h/2
    assert result.is_confirmed

    def doubts(coarse_m: tuple[float, ...], fine_m: tuple[float, ...]) -> list[float | None]:
        return [w.value for w in _with_narrow_places(result, coarse_m, fine_m).doubtful_warnings]

    # The place that both grids name stays a doubt, the pin is none.
    assert doubts((0.015,), (0.015, 0.004)) == [0.015]
    assert doubts((0.0151,), (0.015, 0.004)) == [0.015]
    # A place that the grid at h/2 resolves is no reason to doubt the pin.
    assert doubts((0.025,), (0.025, 0.004)) == []
    # A low pin that only h names can be hidden at h/2 by a lower and narrower one.
    assert doubts((0.006,), (0.004,)) == [0.004]
    # But not where the estimate at h/2 contains it already.
    estimate = result.study.fine.wall_estimate
    assert estimate is not None
    low = dataclasses.replace(estimate, thickness_m=0.0059 + 2.0 * estimate.spacing_m)
    fine = dataclasses.replace(result.study.fine, wall_estimate=low)
    result = dataclasses.replace(result, study=dataclasses.replace(result.study, fine=fine))
    assert doubts((0.006,), (0.004,)) == []


def test_grid_warnings_count_the_repeated_wall_warning_once() -> None:
    result = hot_spot_convergence(t0.plate(0.02, 0.2, 0.2).mesh, 0.01)
    coarse, fine = result.grid_warnings
    assert [w.quantity for w in coarse].count(VOXELS_ACROSS_WALL_QUANTITY) == 1
    assert (*coarse, *fine, *result.study.comparison_warnings, *result.comparison.warnings) == (
        result.warnings
    )
