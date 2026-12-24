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
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    NECK_CONNECTION_NOT_SHOWN_QUANTITY,
    NECK_MIN_VOXELS_ACROSS,
    NECK_VOXELS_ACROSS_QUANTITY,
    NECK_WARNING_QUANTITIES,
    HotSpotAnalysis,
    ZoneConnection,
    _neck_uncertainties_m,
    _neck_warnings,
    _widest_ways_m,
    find_hot_spots,
    necks_with_warning,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY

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
        (match,) = comparison.necks
        assert match.limit_m is None
        assert match.converged is None
        assert comparison.unchecked_neck_count == 1
        assert comparison.agrees
        (warning,) = comparison.warnings
        assert warning.quantity == NECK_RADIUS_UNCHECKED_QUANTITY
        assert warning.value == 1.0


@pytest.mark.parametrize("kind", ["corner", "edge", "bar"])
def test_the_change_of_a_radius_is_within_the_limit_of_the_two_bounds(kind: str) -> None:
    neck_m = 0.006
    comparison = _compare(_necked(kind, neck_m, seed=3), 0.006)
    (coarse,), (fine,) = comparison.coarse.connections, comparison.fine.connections
    (match,) = comparison.necks
    assert match.coarse_radius_m == match.coarse_way_m == coarse.neck_radius_m
    assert match.fine_radius_m == match.fine_way_m == fine.neck_radius_m
    assert match.radius_change_m == match.way_change_m == fine.neck_radius_m - coarse.neck_radius_m
    assert match.coarse_range_m == _range_m(coarse)
    assert match.fine_range_m == _range_m(fine)
    for low, high in (match.coarse_range_m, match.fine_range_m):
        assert low <= neck_m <= high
    larger, smaller = (fine, coarse) if match.way_change_m > 0 else (coarse, fine)
    assert larger.neck_radius_uncertainty_m is not None
    assert smaller.neck_radius_uncertainty_above_m is not None
    rounding_m = sum(
        analysis.field.rounding_rtol(neck.neck_radius_m) * neck.neck_radius_m
        for analysis, neck in ((comparison.coarse, coarse), (comparison.fine, fine))
    )
    assert match.limit_m == pytest.approx(
        larger.neck_radius_uncertainty_m + smaller.neck_radius_uncertainty_above_m + rounding_m,
        rel=1e-12,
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
    half_diagonal_m = math.hypot(*comparison.fine.field.grid.spacing_m) / 2
    edge_m = math.hypot(high, half_diagonal_m) if sign > 0 else low - half_diagonal_m
    for beyond_m, converged in ((-1e-6, True), (1e-6, False)):
        moved = dataclasses.replace(fine, neck_radius_m=edge_m + sign * beyond_m)
        result = compare_hot_spots(
            comparison.coarse, dataclasses.replace(comparison.fine, connections=(moved,))
        )
        (match,) = result.necks
        assert match.converged is converged
        assert result.necks_agree is result.agrees is converged
        assert result.hot_spots_agree
        assert [w.quantity for w in result.warnings] == (
            [] if converged else [NECK_RADIUS_CHANGE_QUANTITY]
        )
        if not converged:
            (warning,) = result.warnings
            assert warning.value == abs(match.way_change_m)
            assert warning.valid_range is not None
            assert warning.valid_range.max == match.limit_m


@pytest.mark.parametrize("bare", [False, True])
@pytest.mark.parametrize("lost_on", ["coarse", "fine"])
def test_hot_spots_joined_on_one_grid_only_are_not_converged(lost_on: str, bare: bool) -> None:
    mesh = _necked("bar", 0.01)
    analyses = {}
    for name, h in (("coarse", H), ("fine", H / 2)):
        generated = generate_voxel_grid(mesh, h)
        analyses[name] = find_hot_spots(distance_field_m(generated.grid if bare else generated))
    analyses[lost_on] = dataclasses.replace(analyses[lost_on], connections=())
    result = compare_hot_spots(analyses["coarse"], analyses["fine"])
    (neck,) = result.necks
    radii = {"coarse": neck.coarse_radius_m, "fine": neck.fine_radius_m}
    ways = {"coarse": neck.coarse_way_m, "fine": neck.fine_way_m}
    assert radii[lost_on] is None
    assert ways[lost_on] == 0.0
    assert neck.radius_change_m is None
    assert neck.converged is False
    assert not result.agrees
    assert result.hot_spots_agree
    (warning,) = result.warnings
    assert warning.quantity == NECK_UNMATCHED_QUANTITY
    assert warning.value == max(ways.values())
    assert f"does not exist on the {lost_on} grid" in warning.message


def test_a_thin_tilted_bar_is_lost_on_the_coarse_grid() -> None:
    comparison = _compare(_necked("bar", 0.0014, seed=2))
    assert len(comparison.matches) == 2
    assert comparison.coarse.connections == ()
    assert [w.quantity for w in comparison.warnings] == [NECK_UNMATCHED_QUANTITY]
    assert not comparison.agrees


def test_zones_that_meet_around_a_point_agree_whichever_pair_touches() -> None:
    # Four cubes of 40 mm, 28 mm apart, on a plate of 11 mm, turned by 45 degrees: the zones meet
    # above the middle of the plate, and each grid joins another diagonal pair there.
    spans = ((0.0, 0.04), (0.068, 0.108))
    mesh = t0.boxes_union_mesh(
        (
            ((0.0, 0.0, 0.0), (0.108, 0.108, 0.011)),
            *(((x0, y0, 0.0), (x1, y1, 0.04)) for x0, x1 in spans for y0, y1 in spans),
        )
    )
    vertices = Rotation.from_euler("z", 45, degrees=True).apply(np.asarray(mesh.vertices))
    comparison = _compare(
        SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False), 0.005
    )
    assert comparison.coarse_count == comparison.fine_count == 4
    one_sided = [n for n in comparison.necks if None in (n.coarse_radius_m, n.fine_radius_m)]
    assert {n.coarse_radius_m is None for n in one_sided} == {True, False}
    for neck in comparison.necks:
        assert min(neck.coarse_way_m, neck.fine_way_m) > 0.0
        assert neck.converged
    assert comparison.agrees
    assert not comparison.warnings


# Three blocks in a row, joined by bars with half widths of 10 mm and 6 mm.
ROW = _solid(
    ((0.0, -0.03, -0.03), (0.06, 0.03, 0.03)),
    ((0.06, -0.01, -0.01), (0.09, 0.01, 0.01)),
    ((0.09, -0.028, -0.028), (0.146, 0.028, 0.028)),
    ((0.146, -0.006, -0.006), (0.176, 0.006, 0.006)),
    ((0.176, -0.026, -0.026), (0.228, 0.026, 0.026)),
)


def _relabeled(analysis: HotSpotAnalysis, new_label: dict[int, int]) -> HotSpotAnalysis:
    """The same analysis with other zone labels."""
    lookup = np.array([0, *(new_label[zone] for zone in sorted(new_label))], dtype=np.int32)
    necks = []
    for neck in analysis.connections:
        a, b = sorted((new_label[neck.zone_a], new_label[neck.zone_b]))
        necks.append(dataclasses.replace(neck, zone_a=a, zone_b=b))
    spots = [dataclasses.replace(s, zone=new_label[s.zone]) for s in analysis.hot_spots]
    return dataclasses.replace(
        analysis,
        zones=lookup[analysis.zones],
        hot_spots=tuple(sorted(spots, key=lambda spot: spot.zone)),
        connections=tuple(sorted(necks, key=lambda neck: (neck.zone_a, neck.zone_b))),
    )


def test_the_necks_are_matched_through_the_zones_and_not_by_label() -> None:
    coarse, fine = _analyze(ROW), _analyze(ROW, H / 2)
    plain = compare_hot_spots(coarse, fine)
    assert [n.coarse_zones for n in plain.necks] == [(1, 2), (2, 3)]
    assert plain.agrees
    new_label = {1: 2, 2: 3, 3: 1}
    turned = compare_hot_spots(coarse, _relabeled(fine, new_label))
    assert {m.coarse_zone: m.fine_zone for m in turned.matches} == new_label
    assert turned.agrees
    assert [n.fine_zones for n in turned.necks] == [(2, 3), (3, 1)]
    for neck, same in zip(turned.necks, plain.necks, strict=True):
        assert dataclasses.replace(neck, fine_zones=same.fine_zones) == same
    # The two necks differ by more than the limits, so a mix-up would show.
    wide, thin = plain.necks
    assert wide.limit_m is not None
    assert wide.coarse_way_m - thin.fine_way_m > 0.003
    assert (wide.fine_radius_m, thin.fine_radius_m) == tuple(
        neck.neck_radius_m for neck in fine.connections
    )


def test_only_the_neck_that_is_lost_is_named() -> None:
    coarse, fine = _analyze(ROW), _analyze(ROW, H / 2)
    kept, _lost = coarse.connections
    comparison = compare_hot_spots(dataclasses.replace(coarse, connections=(kept,)), fine)
    first, second = comparison.necks
    assert (first.converged, second.converged) == (True, False)
    assert second.coarse_zones == (2, 3)
    assert [w.quantity for w in comparison.warnings] == [NECK_UNMATCHED_QUANTITY]


def test_the_bottleneck_of_a_route_is_its_narrowest_neck() -> None:
    analysis = _analyze(ROW)
    route = feeding_routes(analysis, [1]).route(3)
    assert route is not None
    thin, wide = route.necks
    assert thin.neck_radius_m < wide.neck_radius_m
    assert route.bottleneck is thin
    record = route.to_provenance()
    assert record["bottleneck_radius_uncertainty_m"] == thin.neck_radius_uncertainty_m
    assert thin.neck_radius_uncertainty_m != wide.neck_radius_uncertainty_m


def test_a_neck_of_exactly_half_a_diagonal_does_not_show_a_connection() -> None:
    field = _analyze(ROW).field
    half_diagonal_m = math.hypot(*field.grid.spacing_m) / 2
    for rounding, shown in ((-1.0, False), (0.0, False), (0.5, False), (3.0, True)):
        radius_m = half_diagonal_m * (1.0 + rounding * field.rounding_rtol(half_diagonal_m))
        neck = ZoneConnection(1, 2, radius_m, *_neck_uncertainties_m(field, radius_m, radius_m))
        assert neck.connection_shown is shown


def test_a_neck_of_an_unmatched_hot_spot_has_no_second_warning() -> None:
    # The block of 30 mm is a hot spot on the fine grid only (test_hot_spot_convergence.py).
    mesh = _solid(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
        ((0.1, 0.015, 0.015), (0.13, 0.045, 0.045)),
    )
    comparison = _compare(mesh, 0.005)
    assert len(comparison.fine.connections) == 1
    assert comparison.necks == ()
    assert comparison.warnings[-1].quantity == HOT_SPOT_UNMATCHED_QUANTITY


def test_the_provenance_states_the_radii_the_change_and_the_limit() -> None:
    comparison = _compare(_necked("bar", 0.01))
    (match,) = comparison.necks
    assert match.coarse_range_m is not None
    assert match.fine_range_m is not None
    radii = {"coarse": match.coarse_radius_m, "fine": match.fine_radius_m}
    record = json.loads(json.dumps(comparison.to_provenance()))
    assert record["necks"] == [
        {
            "zones": {"coarse": [1, 2], "fine": [1, 2]},
            "neck_radius_m": radii,
            "radius_change_m": match.radius_change_m,
            "widest_way_m": radii,
            "widest_way_range_m": {
                "coarse": list(match.coarse_range_m),
                "fine": list(match.fine_range_m),
            },
            "widest_way_change_m": match.radius_change_m,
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


def _two_blocks(half_m: float, h: float, *, bare: bool = False) -> HotSpotAnalysis:
    """Two blocks joined by a bar whose faces lie on voxel faces."""
    mesh = _solid(
        ((0.0, -0.03, -0.03), (0.06, 0.03, 0.03)),
        ((0.06, -half_m, -half_m), (0.12, half_m, half_m)),
        ((0.12, -0.03, -0.03), (0.18, 0.03, 0.03)),
    )
    generated = generate_voxel_grid(mesh, h)
    return find_hot_spots(distance_field_m(generated.grid if bare else generated))


@pytest.mark.parametrize("bare", [False, True])
def test_a_neck_with_too_few_voxels_across_warns(bare: bool) -> None:
    analysis = _two_blocks(0.01, 0.005, bare=bare)
    (neck,) = analysis.connections
    (warning,) = neck.warnings
    assert warning in analysis.warnings
    assert warning.quantity == NECK_VOXELS_ACROSS_QUANTITY
    assert warning.value is not None
    assert warning.value == pytest.approx(2 * neck.neck_radius_m / 0.005, rel=1e-12)
    assert warning.value < NECK_MIN_VOXELS_ACROSS
    assert warning.valid_range is not None
    assert warning.valid_range.min == NECK_MIN_VOXELS_ACROSS
    assert "between zones 1 and 2" in warning.message
    assert "connected" not in warning.message
    record = json.loads(json.dumps(analysis.to_provenance(), allow_nan=False))
    assert record["connections"][0]["warnings"][0]["message"] == warning.message


@pytest.mark.parametrize("bare", [False, True])
def test_a_neck_of_enough_voxels_does_not_warn(bare: bool) -> None:
    (neck,) = _two_blocks(0.01, 0.0025, bare=bare).connections
    assert neck.neck_radius_m > 0.0075
    assert neck.warnings == ()


def test_the_limit_itself_is_enough() -> None:
    field = _two_blocks(0.01, 0.005).field
    limit_m = NECK_MIN_VOXELS_ACROSS * 0.005 / 2
    for rounding, count in ((1.0, 0), (0.0, 0), (-0.5, 0), (-3.0, 1)):
        radius_m = limit_m * (1.0 + rounding * field.rounding_rtol(limit_m))
        assert len(_neck_warnings(field, ZoneConnection(1, 2, radius_m))) == count


def test_a_neck_that_may_not_exist_gives_one_warning_that_says_both() -> None:
    # A bar of one voxel.
    analysis = _two_blocks(0.002, 0.004)
    (neck,) = analysis.connections
    assert neck.connection_shown is False
    (warning,) = neck.warnings
    assert warning.quantity == NECK_CONNECTION_NOT_SHOWN_QUANTITY
    assert "voxels across" in warning.message
    assert "cannot tell whether the zones are connected" in warning.message


def test_the_largest_voxel_edge_counts() -> None:
    # 3.5 of the largest edge and 7 of the smallest, which would be enough.
    mesh = _necked("bar", 0.01)
    grid = generate_voxel_grid(mesh, (0.005, 0.0025, 0.0025))
    (neck,) = find_hot_spots(distance_field_m(grid)).connections
    (warning,) = neck.warnings
    assert warning.value == pytest.approx(2 * neck.neck_radius_m / 0.005, rel=1e-6)
    assert 2 * neck.neck_radius_m / 0.0025 > NECK_MIN_VOXELS_ACROSS


def test_neck_warnings_follow_those_of_the_hot_spots() -> None:
    # The second block has 3 voxels across, the bar one.
    mesh = _solid(
        ((0.0, -0.0275, -0.0275), (0.055, 0.0275, 0.0275)),
        ((0.055, -0.0025, -0.0025), (0.085, 0.0025, 0.0025)),
        ((0.085, -0.0075, -0.0075), (0.1, 0.0075, 0.0075)),
    )
    field = distance_field_m(generate_voxel_grid(mesh, 0.005))
    analysis = find_hot_spots(field, min_prominence_m=0.004)
    assert [w.quantity for w in analysis.warnings] == [
        HOT_SPOT_VOXELS_ACROSS_QUANTITY,
        NECK_CONNECTION_NOT_SHOWN_QUANTITY,
        VOXELS_ACROSS_WALL_QUANTITY,
    ]


def _bosses(*bars: tuple[float, float]) -> HotSpotAnalysis:
    """A row of blocks of 40 mm on a grid of 4 mm, joined by bars with these limits in y and z."""
    boxes: list[Box] = []
    for i, bar in enumerate(bars):
        x = 0.06 * i
        boxes.append(((x + 0.04, bar[0], bar[0]), (x + 0.06, bar[1], bar[1])))
    boxes += [((0.06 * i, 0.0, 0.0), (0.06 * i + 0.04, 0.04, 0.04)) for i in range(len(bars) + 1)]
    return find_hot_spots(distance_field_m(generate_voxel_grid(_solid(*boxes), 0.004)))


def test_many_thin_necks_give_one_warning_of_each_kind() -> None:
    one, three, five = (0.02, 0.024), (0.016, 0.028), (0.012, 0.032)
    analysis = _bosses(five, one, three, one, three)
    assert [len(neck.warnings) for neck in analysis.connections] == [1] * 5
    listed = [w for w in analysis.warnings if w.quantity in NECK_WARNING_QUANTITIES]
    unclear, thin = listed
    assert (unclear.quantity, thin.quantity) == NECK_WARNING_QUANTITIES
    for warning, count, rest in ((unclear, "2 necks are", "cannot tell"), (thin, "3 other", "few")):
        assert warning.quantity is not None
        necks = necks_with_warning(analysis.connections, warning.quantity)
        assert warning.message.startswith(count)
        assert len(necks) == int(count[0])
        assert rest in warning.message
        a, b = necks[0].zone_a, necks[0].zone_b
        assert (a, b) == ((2, 3) if warning is unclear else (3, 4))
        assert f"the thinnest of them, between zones {a} and {b}, is only" in warning.message
        assert warning.value == min(w.value for neck in necks for w in neck.warnings if w.value)
