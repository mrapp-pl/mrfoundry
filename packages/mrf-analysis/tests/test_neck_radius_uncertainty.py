"""Tests of the bounds on the radius of a neck ("Neck radius" in ``mrfoundry.analysis.hot_spots``)
and of the comparison of the necks at h and h/2 ("Neck convergence" in
``mrfoundry.analysis.hot_spot_convergence``)."""

from __future__ import annotations

import dataclasses
import itertools
import json
import math

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.feeding import feeding_routes
from mrfoundry.analysis.hot_spot_convergence import (
    HOT_SPOT_UNMATCHED_QUANTITY,
    NECK_RADIUS_CHANGE_QUANTITY,
    NECK_RADIUS_UNCHECKED_QUANTITY,
    NECK_UNMATCHED_QUANTITY,
    HotSpotComparison,
    compare_hot_spots,
)
from mrfoundry.analysis.hot_spots import (
    HotSpotAnalysis,
    ZoneConnection,
    _widest_ways_m,
    find_hot_spots,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

H = 0.004


def _solid(*boxes: Box, seed: int | None = None) -> SurfaceMesh:
    """The union of ``boxes``, turned at random when a seed is given."""
    mesh = t0.boxes_union_mesh(boxes)
    vertices = np.asarray(mesh.vertices)
    if seed is not None:
        vertices = Rotation.random(random_state=np.random.default_rng(seed)).apply(vertices)
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _necked(kind: str, neck_m: float, seed: int | None = None) -> SurfaceMesh:
    """Two blocks whose neck lets a ball of radius ``neck_m`` pass, and no larger one."""
    if kind == "bar":  # a square bar, 20 mm long
        return _solid(
            ((-0.06, -0.03, -0.03), (0.0, 0.03, 0.03)),
            ((0.0, -neck_m, -neck_m), (0.02, neck_m, neck_m)),
            ((0.02, -0.025, -0.025), (0.07, 0.025, 0.025)),
            seed=seed,
        )
    # The blocks overlap in a square of side d. The ball passes between two re-entrant edges,
    # d * sqrt(2) apart in the edge neck; the corner neck has the same distance.
    d = neck_m * math.sqrt(2)
    if kind == "edge":
        return _solid(
            ((-0.06, -0.06, 0.0), (d, d, 0.06)), ((0.0, 0.0, 0.0), (0.05, 0.05, 0.06)), seed=seed
        )
    return _solid(((-0.06,) * 3, (d,) * 3), ((0.0,) * 3, (0.05,) * 3), seed=seed)


def _analyze(mesh: SurfaceMesh, spacing_m: float = H) -> HotSpotAnalysis:
    return find_hot_spots(distance_field_m(generate_voxel_grid(mesh, spacing_m)))


def _compare(mesh: SurfaceMesh, spacing_m: float = H) -> HotSpotComparison:
    return compare_hot_spots(_analyze(mesh, spacing_m), _analyze(mesh, spacing_m / 2))


def _range_m(neck: ZoneConnection) -> tuple[float, float]:
    assert neck.neck_radius_uncertainty_m is not None
    assert neck.neck_radius_uncertainty_above_m is not None
    return (
        neck.neck_radius_m - neck.neck_radius_uncertainty_m,
        neck.neck_radius_m + neck.neck_radius_uncertainty_above_m,
    )


@pytest.mark.parametrize("kind", ["corner", "edge", "bar"])
def test_the_true_radius_lies_between_the_bounds(kind: str) -> None:
    rng = np.random.default_rng(2469)
    checked = 0
    for case in range(8):
        neck_m, spacing_m = float(rng.uniform(0.001, 0.01)), float(rng.uniform(0.004, 0.009))
        seed = None if case == 0 else case
        analysis = _analyze(_necked(kind, neck_m, seed), spacing_m)
        assert analysis.field.reference is DistanceReference.SURFACE
        half_diagonal_m = math.hypot(*analysis.field.grid.spacing_m) / 2
        if len(analysis.hot_spots) == 2 and not analysis.connections:
            assert neck_m <= half_diagonal_m  # a neck is lost only when it is this thin
            continue
        if len(analysis.hot_spots) != 2:
            continue
        (neck,) = analysis.connections
        low, high = _range_m(neck)
        rounding_m = neck.neck_radius_m * analysis.field.rounding_rtol(neck.neck_radius_m)
        assert low - rounding_m <= neck_m <= high + rounding_m
        assert high - neck.neck_radius_m == pytest.approx(half_diagonal_m)
        assert neck.neck_radius_m - low <= half_diagonal_m
        assert neck.connection_shown is (neck.neck_radius_m > half_diagonal_m)
        checked += 1
    assert checked >= 5


def test_the_corner_neck_of_the_issue_is_reported_too_wide_within_its_uncertainty() -> None:
    # Issue #2469: 1.5 mm, less than one voxel across at 9.17 mm.
    (neck,) = _analyze(_necked("corner", 0.0015), 0.055 / 6).connections
    low, high = _range_m(neck)
    assert neck.neck_radius_m > 0.0024
    assert low == 0.0
    assert neck.connection_shown is False
    assert high > 0.0015


# Blocks A and B face each other across a gap of 1 mm between two parallel edges. A bar with a
# half width of 5 mm joins each to a third block C below them.
GAP = _solid(
    ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),
    ((0.0407, 0.0407, 0.0), (0.08, 0.08, 0.04)),
    ((0.0, 0.0, -0.09), (0.08, 0.08, -0.03)),
    ((0.015, 0.015, -0.03), (0.025, 0.025, 0.0)),
    ((0.055, 0.055, -0.03), (0.065, 0.065, 0.0)),
)


def test_a_neck_that_only_the_grid_has_is_covered() -> None:
    analysis = _analyze(GAP)
    assert analysis.field.reference is DistanceReference.SURFACE
    assert len(analysis.hot_spots) == 3
    below = analysis.zones[_voxel(analysis, (0.04, 0.04, -0.06))]
    necks = {(c.zone_a, c.zone_b): c for c in analysis.connections}
    (gap,) = [neck for zones, neck in necks.items() if below not in zones]
    bars = [neck for zones, neck in necks.items() if below in zones]
    assert len(bars) == 2
    half_diagonal_m = math.hypot(*analysis.field.grid.spacing_m) / 2
    assert 0.0 < gap.neck_radius_m <= half_diagonal_m
    low, high = _range_m(gap)
    assert low == 0.0
    assert gap.connection_shown is False
    # A ball gets from A to B through C, so the upper bound is that of the bars.
    widest_m = min(bar.neck_radius_m for bar in bars)
    assert gap.neck_radius_m < widest_m
    assert high == pytest.approx(widest_m + half_diagonal_m)
    assert high >= 0.005


def _voxel(analysis: HotSpotAnalysis, point_m: tuple[float, float, float]) -> tuple[int, int, int]:
    grid = analysis.field.grid
    i, j, k = (
        int((x - o) // h) for x, o, h in zip(point_m, grid.origin_m, grid.spacing_m, strict=True)
    )
    return i, j, k


def test_widest_ways_match_a_search_over_all_ways() -> None:
    rng = np.random.default_rng(7)
    for _ in range(40):
        count = int(rng.integers(2, 9))
        pairs = [p for p in itertools.combinations(range(count), 2) if rng.random() < 0.5]
        necks = [(a, b, float(rng.integers(1, 6))) for a, b in pairs]  # with equal radii
        widest = np.zeros((count, count))
        for a, b, radius in necks:
            widest[a, b] = widest[b, a] = radius
        for via in range(count):
            widest = np.maximum(widest, np.minimum(widest[:, [via]], widest[[via], :]))
        assert _widest_ways_m(necks, count) == [widest[a, b] for a, b, _ in necks]


def test_a_bare_grid_has_no_bound_and_its_necks_are_not_checked() -> None:
    mesh = _necked("bar", 0.01)
    coarse, fine = (
        find_hot_spots(distance_field_m(generate_voxel_grid(mesh, h).grid)) for h in (H, H / 2)
    )
    (neck,) = coarse.connections
    assert neck.neck_radius_uncertainty_m is None
    assert neck.neck_radius_uncertainty_above_m is None
    assert neck.connection_shown is None

    for pair in ((coarse, fine), (coarse, _analyze(mesh, H / 2)), (_analyze(mesh), fine)):
        comparison = compare_hot_spots(*pair)
        (match,) = comparison.neck_matches
        assert match.limit_m is None
        assert match.converged is None
        assert comparison.unchecked_neck_count == 1
        assert comparison.agrees
        (warning,) = comparison.warnings
        assert warning.quantity == NECK_RADIUS_UNCHECKED_QUANTITY
        assert warning.value == 1.0


@pytest.mark.parametrize("kind", ["corner", "edge", "bar"])
def test_the_change_of_a_radius_is_within_the_limit_of_the_two_bounds(kind: str) -> None:
    comparison = _compare(_necked(kind, 0.006, seed=3), 0.006)
    (coarse,), (fine,) = comparison.coarse.connections, comparison.fine.connections
    (match,) = comparison.neck_matches
    assert (match.coarse_radius_m, match.fine_radius_m) == (
        coarse.neck_radius_m,
        fine.neck_radius_m,
    )
    assert match.radius_change_m == fine.neck_radius_m - coarse.neck_radius_m
    larger, smaller = (fine, coarse) if match.radius_change_m > 0 else (coarse, fine)
    assert larger.neck_radius_uncertainty_m is not None
    assert smaller.neck_radius_uncertainty_above_m is not None
    assert match.limit_m == pytest.approx(
        larger.neck_radius_uncertainty_m + smaller.neck_radius_uncertainty_above_m
    )
    assert match.converged
    assert comparison.agrees
    assert not comparison.warnings


@pytest.mark.parametrize("sign", [-1.0, 1.0])
def test_a_change_beyond_the_limit_is_not_converged(sign: float) -> None:
    comparison = _compare(_necked("bar", 0.01))
    (coarse,), (fine,) = comparison.coarse.connections, comparison.fine.connections
    low, high = _range_m(coarse)
    # The range of the fine grid is moved to just inside and just outside that of the coarse one.
    below, above = fine.neck_radius_uncertainty_m, fine.neck_radius_uncertainty_above_m
    assert below is not None
    assert above is not None
    edge_m = high + below if sign > 0 else low - above
    for beyond_m, converged in ((-1e-5, True), (1e-5, False)):
        moved = dataclasses.replace(fine, neck_radius_m=edge_m + sign * beyond_m)
        result = compare_hot_spots(
            comparison.coarse, dataclasses.replace(comparison.fine, connections=(moved,))
        )
        (match,) = result.neck_matches
        assert match.converged is converged
        assert result.necks_agree is result.agrees is converged
        assert result.hot_spots_agree
        assert [w.quantity for w in result.warnings] == (
            [] if converged else [NECK_RADIUS_CHANGE_QUANTITY]
        )
        if not converged:
            (warning,) = result.warnings
            assert warning.value == abs(match.radius_change_m)
            assert warning.valid_range is not None
            assert warning.valid_range.max == match.limit_m


@pytest.mark.parametrize("lost_on", ["coarse", "fine"])
def test_a_neck_on_one_grid_only_is_not_converged(lost_on: str) -> None:
    comparison = _compare(_necked("bar", 0.01))
    analyses = {"coarse": comparison.coarse, "fine": comparison.fine}
    analyses[lost_on] = dataclasses.replace(analyses[lost_on], connections=())
    result = compare_hot_spots(analyses["coarse"], analyses["fine"])
    assert result.neck_matches == ()
    (neck,) = result.unmatched_necks
    assert neck.grid == ("fine" if lost_on == "coarse" else "coarse")
    assert neck.other_zones == (1, 2)
    assert not result.agrees
    assert result.hot_spots_agree
    (warning,) = result.warnings
    assert warning.quantity == NECK_UNMATCHED_QUANTITY
    assert f"does not exist on the {lost_on} grid" in warning.message


def test_a_thin_tilted_bar_is_lost_on_the_coarse_grid() -> None:
    comparison = _compare(_necked("bar", 0.0014, seed=2))
    assert len(comparison.matches) == 2
    assert comparison.coarse.connections == ()
    assert [w.quantity for w in comparison.warnings] == [NECK_UNMATCHED_QUANTITY]
    assert not comparison.agrees


def test_a_neck_of_an_unmatched_hot_spot_has_no_second_warning() -> None:
    # The block of 30 mm is a hot spot on the fine grid only (test_hot_spot_convergence.py).
    mesh = _solid(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
        ((0.1, 0.015, 0.015), (0.13, 0.045, 0.045)),
    )
    comparison = _compare(mesh, 0.005)
    (neck,) = comparison.unmatched_necks
    assert neck.grid == "fine"
    assert None in neck.other_zones
    assert neck.warning is None
    assert comparison.warnings[-1].quantity == HOT_SPOT_UNMATCHED_QUANTITY


def test_the_provenance_states_the_radii_the_change_and_the_limit() -> None:
    comparison = _compare(_necked("bar", 0.01))
    (match,) = comparison.neck_matches
    record = json.loads(json.dumps(comparison.to_provenance()))
    assert record["unmatched_necks"] == []
    assert record["necks"] == [
        {
            "zones": {"coarse": [1, 2], "fine": [1, 2]},
            "neck_radius_m": {"coarse": match.coarse_radius_m, "fine": match.fine_radius_m},
            "radius_change_m": match.radius_change_m,
            "limit_m": match.limit_m,
            "converged": True,
        }
    ]


def test_a_feeding_route_repeats_the_uncertainty_of_its_necks() -> None:
    analysis = _analyze(GAP)
    connections = {(c.zone_a, c.zone_b): c for c in analysis.connections}
    result = feeding_routes(analysis, [1])
    half_diagonal_m = math.hypot(*analysis.field.grid.spacing_m) / 2
    for route in result.routes:
        for neck in route.necks:
            a, b = sorted((neck.near_zone, neck.far_zone))
            connection = connections[(a, b)]
            assert neck.neck_radius_uncertainty_m == connection.neck_radius_uncertainty_m
            assert neck.neck_radius_uncertainty_above_m == pytest.approx(half_diagonal_m)
            assert neck.connection_shown is connection.connection_shown
        assert route.bottleneck is not None
        assert route.bottleneck.neck_radius_m == route.bottleneck_radius_m
        record = route.to_provenance()
        assert record["bottleneck_radius_uncertainty_m"] == (
            route.bottleneck.neck_radius_uncertainty_m
        )
        assert record["bottleneck_radius_uncertainty_above_m"] == pytest.approx(half_diagonal_m)
