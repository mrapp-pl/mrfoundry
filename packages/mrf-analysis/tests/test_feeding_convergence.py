"""Tests of the comparison of the feeding routes at h and h/2 (issue #2491)."""

from __future__ import annotations

import dataclasses
import functools
import json
import math

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import feeding_routes
from mrfoundry.analysis.feeding_convergence import (
    FEEDING_DEFICIT_CHANGE_QUANTITY,
    FEEDING_FED_ON_ONE_GRID_QUANTITY,
    FEEDING_ROUTES_UNCHECKED_QUANTITY,
    FeedingRouteComparison,
    RouteComparison,
    compare_feeding_routes,
)
from mrfoundry.analysis.hot_spot_convergence import HotSpotComparison, compare_hot_spots
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

# Four blocks of 53, 32, 34 and 29 mm on the corners of a plate of 130 x 130 x 8.4 mm (#2491).
PLATE: tuple[Box, ...] = (
    ((0.0, 0.0, 0.0), (0.13, 0.13, 0.0084)),
    ((0.0, 0.0, 0.0), (0.053, 0.053, 0.053)),
    ((0.0, 0.098, 0.0), (0.032, 0.13, 0.032)),
    ((0.096, 0.0, 0.0), (0.13, 0.034, 0.034)),
    ((0.101, 0.101, 0.0), (0.13, 0.13, 0.029)),
)
PLATE_H = 0.0045

# Three blocks in a row, joined by bars with half widths of 10 mm and 6 mm.
ROW: tuple[Box, ...] = (
    ((0.0, -0.03, -0.03), (0.06, 0.03, 0.03)),
    ((0.06, -0.01, -0.01), (0.09, 0.01, 0.01)),
    ((0.09, -0.028, -0.028), (0.146, 0.028, 0.028)),
    ((0.146, -0.006, -0.006), (0.176, 0.006, 0.006)),
    ((0.176, -0.026, -0.026), (0.228, 0.026, 0.026)),
)


def _analyze(
    boxes: tuple[Box, ...], h: float, seed: int | None = None, *, bare: bool = False
) -> HotSpotAnalysis:
    mesh = t0.boxes_union_mesh(boxes)
    vertices = np.asarray(mesh.vertices)
    if seed is not None:
        vertices = Rotation.random(random_state=np.random.default_rng(seed)).apply(vertices)
    solid = SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)
    generated = generate_voxel_grid(solid, h)
    return find_hot_spots(distance_field_m(generated.grid if bare else generated))


@functools.cache
def _plate(seed: int) -> HotSpotComparison:
    """The plate, turned at random."""
    comparison = compare_hot_spots(
        _analyze(PLATE, PLATE_H, seed), _analyze(PLATE, PLATE_H / 2, seed)
    )
    assert comparison.agrees  # the check of the hot spots and necks sees nothing
    assert len(comparison.matches) == 4
    return comparison


@functools.cache
def _row(*, bare: bool = False) -> HotSpotComparison:
    return compare_hot_spots(_analyze(ROW, 0.004, bare=bare), _analyze(ROW, 0.002, bare=bare))


def _routes(comparison: HotSpotComparison, *risers: int) -> FeedingRouteComparison:
    return compare_feeding_routes(feeding_routes(comparison.coarse, risers), comparison)


def _zone(result: FeedingRouteComparison, zone: int) -> RouteComparison:
    (route,) = (route for route in result.routes if route.coarse.zone == zone)
    return route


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


@pytest.mark.parametrize(
    ("seed", "at_h", "at_half_h"),
    [
        (51, (4, 3), (4, 2, 1, 3)),  # both ways exist at h/2
        (13, (4, 1, 3), (4, 3)),  # zones 1 and 3 touch at h only: both ways exist at h
    ],
)
def test_a_route_that_turns_to_another_way_is_reported(
    seed: int, at_h: tuple[int, ...], at_half_h: tuple[int, ...]
) -> None:
    result = _routes(_plate(seed), 3)
    changed = _zone(result, 4)
    assert (changed.coarse.zones, changed.fine_zones) == (at_h, at_half_h)
    assert changed.agrees is False
    assert changed.equal_ways is True
    assert result.agrees is False
    assert changed.deficit_change_m is not None
    assert changed.limit_m is not None
    assert abs(changed.deficit_change_m) > changed.limit_m
    warning = changed.warning
    assert warning is not None
    assert warning in result.warnings
    assert warning.quantity == FEEDING_DEFICIT_CHANGE_QUANTITY
    assert warning.value == abs(changed.deficit_change_m)
    assert warning.valid_range is not None
    assert warning.valid_range.max == changed.limit_m
    for text in (
        "deficit of zone 4 is",
        f"{changed.coarse.max_deficit_m * 1e3:.2f} mm at h (route {' -> '.join(map(str, at_h))})",
        f"{changed.fine.max_deficit_m * 1e3:.2f} mm at h/2 "
        f"(route {' -> '.join(map(str, at_half_h))})",
        "the two ways are nearly equally wide",
        "plan for the larger deficit, or check on a finer grid",
    ):
        assert text in warning.message


def test_zones_that_touch_on_one_grid_only_are_named_as_the_cause() -> None:
    changed = _zone(_routes(_plate(3), 2), 3)
    assert (changed.coarse.zones, changed.fine_zones) == ((3, 1, 2), (3, 2))
    assert changed.agrees is False
    assert changed.equal_ways is None  # neither grid has both ways
    assert changed.one_grid_contacts == ((1, 3, "h"), (2, 3, "h/2"))
    assert changed.warning is not None
    assert "touch on one grid only: 1 and 3 only at h, 2 and 3 only at h/2" in (
        changed.warning.message
    )
    assert "nearly equally wide" not in changed.warning.message


def test_another_route_with_the_same_deficit_is_no_difference() -> None:
    result = _routes(_plate(13), 1)
    changed = [route for route in result.routes if not route.same_route]
    assert [(r.coarse.zones, r.fine_zones) for r in changed] == [((3, 1), (3, 4, 1))]
    assert result.agrees is True
    assert result.warnings == ()


def test_the_limit_comes_from_the_errors_of_both_grids() -> None:
    # Turned, so that the two grids give other deficits.
    comparison = compare_hot_spots(_analyze(ROW, 0.004, 1), _analyze(ROW, 0.002, 1))
    result = _routes(comparison, 1)
    assert result.agrees is True
    for route in result.routes:
        assert route.same_route
        assert route.deficit_change_m is not None
        assert route.limit_m is not None
        assert 0.0 < abs(route.deficit_change_m) < route.limit_m
        ranges = []
        rounding_m = 0.0
        for one, analysis in ((route.coarse, comparison.coarse), (route.fine, comparison.fine)):
            half_diagonal_m = math.hypot(*analysis.field.grid.spacing_m) / 2
            assert one.max_deficit_error_m is not None
            ranges.append(
                (one.max_deficit_m - half_diagonal_m, one.max_deficit_m + one.max_deficit_error_m)
            )
            rounding_m += max(
                sum(
                    analysis.field.rounding_rtol(r) * r
                    for r in (neck.far_peak_radius_m, neck.neck_radius_m)
                )
                for neck in one.necks
            )
        assert route.coarse_range_m == pytest.approx(ranges[0], rel=1e-12)
        assert route.fine_range_m == pytest.approx(ranges[1], rel=1e-12)
        # True deficits: the half size of the thickest block behind a bar minus that of the bar.
        true_m = {2: 0.018, 3: 0.020}[route.coarse.zone]
        for low, high in ranges:
            assert low <= true_m <= high
        larger, smaller = (0, 1) if route.deficit_change_m < 0 else (1, 0)
        deficits = (route.coarse.max_deficit_m, route.fine.max_deficit_m)
        assert route.limit_m == pytest.approx(
            (deficits[larger] - ranges[larger][0])
            + (ranges[smaller][1] - deficits[smaller])
            + rounding_m,
            rel=1e-12,
        )


def test_the_zones_and_the_risers_are_carried_over_by_the_matches() -> None:
    comparison = _row()
    new_label = {1: 2, 2: 3, 3: 1}
    turned = compare_hot_spots(comparison.coarse, _relabeled(comparison.fine, new_label))
    assert {m.coarse_zone: m.fine_zone for m in turned.matches} == new_label
    for risers in ((1,), (2,), (3,), (1, 3)):
        plain, result = _routes(comparison, *risers), _routes(turned, *risers)
        assert result.fine is not None
        assert result.fine.riser_zones == tuple(sorted(new_label[zone] for zone in risers))
        assert result.agrees is True
        assert len(result.routes) == 3 - len(risers)
        for route, same in zip(result.routes, plain.routes, strict=True):
            assert route.fine.zone == new_label[route.coarse.zone]
            assert route.same_route
            assert route.deficit_change_m == same.deficit_change_m
            assert route.limit_m == same.limit_m


@pytest.mark.parametrize("bare", [False, True])
@pytest.mark.parametrize("lost_on", ["h", "h/2"])
def test_a_zone_fed_on_one_grid_only_is_a_difference(lost_on: str, bare: bool) -> None:
    comparison = _row(bare=bare)
    side = "coarse" if lost_on == "h" else "fine"
    analysis = getattr(comparison, side)
    kept = dataclasses.replace(analysis, connections=analysis.connections[:1])
    grids = {"coarse": comparison.coarse, "fine": comparison.fine, side: kept}
    result = _routes(compare_hot_spots(grids["coarse"], grids["fine"]), 1)
    lost = _zone(result, 3)
    assert lost.agrees is False
    assert lost.deficit_change_m is None
    assert result.agrees is False
    warning = result.warnings[0]
    assert warning is lost.warning
    assert warning.quantity == FEEDING_FED_ON_ONE_GRID_QUANTITY
    assert f"zone 3 is fed at {'h/2' if lost_on == 'h' else 'h'} (route 3 -> 2 -> 1" in (
        warning.message
    )
    assert f"unfed at {lost_on}:" in warning.message


def test_a_zone_unfed_on_both_grids_agrees() -> None:
    result = _routes(_row())
    assert [route.agrees for route in result.routes] == [True, True, True]
    assert result.agrees is True


@pytest.mark.parametrize("risers", [(3,), (1, 3)])
def test_a_riser_zone_without_a_match_leaves_the_routes_unchecked(risers: tuple[int, ...]) -> None:
    comparison = _row()
    lost = dataclasses.replace(comparison, matches=comparison.matches[:2])
    result = _routes(lost, *risers)
    assert result.agrees is None
    assert result.routes == ()
    assert result.fine is None
    (warning,) = result.warnings
    assert warning.quantity == FEEDING_ROUTES_UNCHECKED_QUANTITY
    assert warning.value == 3 - len(risers)
    assert "the hot spot of riser zone 3 has no counterpart at h/2" in warning.message


def test_a_zone_without_a_match_is_listed() -> None:
    comparison = _row()
    result = _routes(dataclasses.replace(comparison, matches=comparison.matches[:2]), 1)
    assert [route.coarse.zone for route in result.routes] == [2]
    assert result.unmatched_zones == (3,)
    assert result.agrees is None


def test_the_deficit_is_not_checked_on_a_bare_field() -> None:
    result = _routes(_row(bare=True), 1)
    assert [route.agrees for route in result.routes] == [None, None]
    assert result.agrees is None
    (warning,) = result.warnings
    assert warning.quantity == FEEDING_ROUTES_UNCHECKED_QUANTITY
    assert warning.value == 2


def test_routes_of_other_zones_are_not_compared() -> None:
    comparison = _row()
    other = _relabeled(comparison.coarse, {1: 2, 2: 3, 3: 1})
    result = compare_feeding_routes(feeding_routes(other, [1]), comparison)
    assert result.agrees is None
    (warning,) = result.warnings
    assert "finds other hot spots at h than the analysis" in warning.message


def test_an_old_field_with_the_same_hot_spots_is_measured_again() -> None:
    comparison = _row()
    routes = feeding_routes(_analyze(ROW, 0.004, bare=True), [1])
    assert routes.routes[0].max_deficit_error_m is None
    result = compare_feeding_routes(routes, comparison)
    assert result.agrees is True
    assert [r.limit_m for r in result.routes] == [r.limit_m for r in _routes(comparison, 1).routes]


def test_the_provenance_is_json() -> None:
    result = _routes(_plate(13), 3)
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    assert record["agrees"] is False
    assert record["riser_zones"] == {"coarse": [3], "fine": [3]}
    (changed,) = (r for r in record["routes"] if r["zone"]["coarse"] == 4)
    assert changed["zones"] == {"coarse": [4, 1, 3], "fine": [4, 3]}
    assert changed["equal_ways"] is True
    assert changed["limit_m"] == _zone(result, 4).limit_m
    assert record["warnings"][0]["message"] == result.warnings[0].message
