"""Tests of the grid convergence of the hot spots, h vs h/2 (ADR 0011, "To verify")."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spot_convergence import (
    CELL_REACH_DIAGONALS,
    HOT_SPOT_CONVERGENCE_NAME,
    HOT_SPOT_CONVERGENCE_VERSION,
    HOT_SPOT_COUNT_CHANGE_QUANTITY,
    HOT_SPOT_UNMATCHED_QUANTITY,
    HotSpotComparison,
    compare_hot_spots,
    hot_spot_convergence,
    position_reach_m,
)
from mrfoundry.analysis.hot_spots import HOT_SPOT_METHOD, find_hot_spots
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid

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
# counts across every box), so the distance field is exact on both: the block's peak is
# 15 mm, the bar's pass 10 mm, the block's prominence 5 mm. That lies between the default
# thresholds of the two grids, one voxel diagonal: sqrt(3) * 5 mm = 8.66 mm at h and
# 4.33 mm at h/2. The block is a hot spot only on the fine grid.
BLOCK_PROMINENCE_M = 0.005
BLOCK_BETWEEN_THRESHOLDS = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
    ((0.1, 0.015, 0.015), (0.13, 0.045, 0.045)),
)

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
    """Every hot spot is either matched or unmatched, once; matches are within tolerance."""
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
    assert match.shift_m <= match.tolerance_m
    assert comparison.max_shift_m == match.shift_m
    # Each peak overestimates the inscribed radius by at most about half a diagonal of its
    # grid and lies at least half a diagonal below it at the sampled true center: the change
    # stays within the sum of the two half diagonals.
    coarse_diagonal = _diagonal(result.coarse.field.grid.spacing_m)
    fine_diagonal = _diagonal(result.fine.field.grid.spacing_m)
    assert abs(match.radius_change_m) <= (coarse_diagonal + fine_diagonal) / 2
    _assert_consistent(comparison)


@pytest.mark.parametrize("name", ["cube", "sphere", "cylinder"])
def test_reach_covers_the_true_hot_spot(name: str) -> None:
    # The derivation of the match tolerance: the true location of the hot spot (the center
    # of a compact T0 solid) lies within the reach of the reported position on both grids.
    solid = T0_SOLIDS[name]
    vertices = np.asarray(solid.mesh.vertices_m)
    center = vertices.min(axis=0) / 2 + vertices.max(axis=0) / 2
    comparison = hot_spot_convergence(solid.mesh, H).comparison
    for analysis, reach in (
        (comparison.coarse, comparison.coarse_reach_m),
        (comparison.fine, comparison.fine_reach_m),
    ):
        (spot,) = analysis.hot_spots
        assert np.linalg.norm(np.asarray(spot.position_m) - center) <= reach[0]
        if name != "cylinder":
            # A point-like hot spot has a compact reach: a few voxel diagonals. (The
            # cylinder of length 4 r has a whole segment of its axis at the inscribed radius.)
            assert reach[0] <= 3 * _diagonal(analysis.field.grid.spacing_m)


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
    assert block.inscribed_radius_m == pytest.approx(0.015, rel=1e-6)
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


def _tilted_cylinder(spacing_m: float = 0.002, cells: int = 80) -> DistanceField:
    """Distance field of a cylinder whose axis is not aligned with the grid."""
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
    # All spurious maxima of a tilted cylinder against its single hot spot: every one lies
    # within the tolerance of the single hot spot (its position region spans the axis), but
    # only the nearest is matched.
    field = _tilted_cylinder()
    every = find_hot_spots(field, min_prominence_m=0.0)
    single = find_hot_spots(field)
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
        assert "matched to a closer one" in other.warning.message
    assert comparison.unmatched_fine == ()
    assert comparison.warnings[0].quantity == HOT_SPOT_COUNT_CHANGE_QUANTITY
    assert len(comparison.warnings) == 1 + len(others)
    _assert_consistent(comparison)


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
    assert comparison["unmatched"]["coarse"] == []
    assert [u["zone"] for u in comparison["unmatched"]["fine"]] == [2]
    assert [w["quantity"] for w in comparison["warnings"]] == [
        HOT_SPOT_COUNT_CHANGE_QUANTITY,
        HOT_SPOT_UNMATCHED_QUANTITY,
    ]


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
