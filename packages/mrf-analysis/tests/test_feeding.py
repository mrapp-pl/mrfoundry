"""Tests of feeding routes and the Heuvers check on the feeding-zone graph."""

from __future__ import annotations

import json

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import (
    FEEDING_HEUVERS_DEFICIT_QUANTITY,
    FEEDING_METHOD,
    FEEDING_METHOD_VERSION,
    FEEDING_UNFED_ZONE_QUANTITY,
    FeedingAnalysis,
    FeedingRoute,
    NeckCheck,
    feeding_routes,
)
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

H = 0.0025
"""Grid spacing of the tests, in meters."""


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _analyze(mesh: SurfaceMesh, **kwargs: float) -> HotSpotAnalysis:
    grid = generate_voxel_grid(mesh, H).grid
    return find_hot_spots(distance_field_m(grid), **kwargs)


# The solids of tests/test_hot_spots.py. Two cubes (100 mm and 60 mm) joined by a
# 20 mm x 20 mm bar: two hot spots, one neck.
DUMBBELL = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)
# Two separate cubes (50 mm and 40 mm): two bodies.
TWO_BODIES = _boxes(((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.1, 0.0, 0.0), (0.14, 0.04, 0.04)))

# Three cubes of decreasing size (100, 60 and 40 mm) in a row, joined by bars of 30 and
# 20 mm square section: necks of 15 and 10 mm.
CHAIN = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.035, 0.035), (0.16, 0.065, 0.065)),
    ((0.16, 0.02, 0.02), (0.22, 0.08, 0.08)),
    ((0.22, 0.04, 0.04), (0.27, 0.06, 0.06)),
    ((0.27, 0.03, 0.03), (0.31, 0.07, 0.07)),
)
# A 40 mm cube between two 60 mm cubes: a 10 mm bar to the left one and a 20 mm bar to the
# right one.
TWO_WAYS = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.025, 0.025), (0.1, 0.035, 0.035)),
    ((0.1, 0.01, 0.01), (0.14, 0.05, 0.05)),
    ((0.14, 0.02, 0.02), (0.18, 0.04, 0.04)),
    ((0.18, 0.0, 0.0), (0.24, 0.06, 0.06)),
)


def _zone_at(analysis: HotSpotAnalysis, x_min: float, x_max: float) -> int:
    """Label of the zone whose hot spot lies in ``x_min <= x <= x_max``."""
    (zone,) = [s.zone for s in analysis.hot_spots if x_min <= s.position_m[0] <= x_max]
    return zone


def _radius(analysis: HotSpotAnalysis, zone: int) -> float:
    return analysis.hot_spots[zone - 1].inscribed_radius_m


def _neck_radius(analysis: HotSpotAnalysis, a: int, b: int) -> float:
    (radius,) = [c.neck_radius_m for c in analysis.connections if {c.zone_a, c.zone_b} == {a, b}]
    return radius


def _assert_neck_voxels(analysis: HotSpotAnalysis, neck: NeckCheck) -> None:
    """The neck voxels neighbor each other, lie in their zones and give the neck radius."""
    zones = analysis.zones
    values = analysis.field.values_m
    assert zones[neck.near_index] == neck.near_zone
    assert zones[neck.far_index] == neck.far_zone
    step = np.abs(np.subtract(neck.near_index, neck.far_index))
    assert step.max() == 1
    assert min(values[neck.near_index], values[neck.far_index]) == neck.neck_radius_m
    assert neck.neck_radius_m == _neck_radius(analysis, neck.near_zone, neck.far_zone)
    grid = analysis.field.grid
    origin = np.asarray(grid.origin_m)
    spacing = np.asarray(grid.spacing_m)
    centers = [origin + (np.asarray(i) + 0.5) * spacing for i in (neck.near_index, neck.far_index)]
    np.testing.assert_allclose(neck.position_m, (centers[0] + centers[1]) / 2)


def _single_warning(route: FeedingRoute, quantity: str) -> None:
    (warning,) = route.warnings
    assert warning.quantity == quantity
    assert warning.code == WarningCode.OUT_OF_RANGE


def test_riser_on_the_big_cube_feeds_the_small_one_through_the_bar() -> None:
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    feeding = feeding_routes(analysis, {big})

    assert feeding.riser_zones == (big,)
    assert feeding.route(big) is None
    (route,) = feeding.routes
    assert route.zone == small
    assert route.fed
    assert route.riser_zone == big
    assert route.zones == (small, big)
    (neck,) = route.necks
    neck_m = _neck_radius(analysis, big, small)
    assert route.bottleneck_radius_m == neck_m
    assert abs(neck_m - 0.01) <= H / 2
    assert (neck.far_zone, neck.near_zone) == (small, big)
    assert neck.far_peak_zone == small
    assert neck.deficit_m == pytest.approx(_radius(analysis, small) - neck_m)
    assert abs(neck.deficit_m - 0.02) <= H
    assert neck.violated
    assert route.max_deficit_m == neck.deficit_m
    # The small cube is farther from the riser and thinner: monotone.
    assert route.monotone
    assert route.inversion is None
    assert route.inversion_m == 0.0
    # The neck is on the bar, near its axis.
    x, y, z = neck.position_m
    assert 0.1 < x < 0.2
    assert abs(y - 0.05) <= H
    assert abs(z - 0.05) <= H
    _assert_neck_voxels(analysis, neck)
    _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
    (warning,) = feeding.warnings
    assert warning.value == neck.deficit_m
    assert warning.valid_range is not None
    assert warning.valid_range.max == feeding.tolerance_m


def test_riser_on_the_small_cube_feeds_the_big_one_against_heuvers() -> None:
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    feeding = feeding_routes(analysis, [small])

    (route,) = feeding.routes
    assert route.zone == big
    assert route.zones == (big, small)
    (neck,) = route.necks
    neck_m = _neck_radius(analysis, big, small)
    assert neck.deficit_m == pytest.approx(_radius(analysis, big) - neck_m)
    assert abs(neck.deficit_m - 0.04) <= H
    assert neck.violated
    # The big cube is farther from the riser and thicker than the riser zone.
    assert not route.monotone
    assert route.inversion == (big, small)
    assert route.inversion_m == pytest.approx(_radius(analysis, big) - _radius(analysis, small))
    _assert_neck_voxels(analysis, neck)
    _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
    assert "thicker" in route.warnings[0].message


def test_chain_of_decreasing_blocks_is_monotone_with_deficits_at_each_neck() -> None:
    analysis = _analyze(CHAIN)
    first = _zone_at(analysis, 0.0, 0.1)
    second = _zone_at(analysis, 0.16, 0.22)
    third = _zone_at(analysis, 0.27, 0.31)
    assert (first, second, third) == (1, 2, 3)
    feeding = feeding_routes(analysis, {first})

    assert [route.zone for route in feeding.routes] == [second, third]
    route_2, route_3 = feeding.routes
    assert route_2.zones == (second, first)
    assert route_3.zones == (third, second, first)
    assert route_2.monotone
    assert route_3.monotone
    neck_12 = _neck_radius(analysis, first, second)
    neck_23 = _neck_radius(analysis, second, third)
    assert abs(neck_12 - 0.015) <= H / 2
    assert abs(neck_23 - 0.01) <= H / 2
    assert route_3.bottleneck_radius_m == min(neck_12, neck_23)

    far, near = route_3.necks
    assert (far.far_zone, far.near_zone) == (third, second)
    assert (near.far_zone, near.near_zone) == (second, first)
    assert far.deficit_m == pytest.approx(_radius(analysis, third) - neck_23)
    # The thickest section behind the second neck is the middle block.
    assert near.far_peak_zone == second
    assert near.deficit_m == pytest.approx(_radius(analysis, second) - neck_12)
    assert far.violated
    assert near.violated
    assert route_3.max_deficit_m == max(far.deficit_m, near.deficit_m)
    # The route of the middle block is the end of the route of the last one.
    assert route_2.necks == (near,)
    for neck in route_3.necks:
        _assert_neck_voxels(analysis, neck)
    assert len(feeding.warnings) == 2
    assert {w.quantity for w in feeding.warnings} == {FEEDING_HEUVERS_DEFICIT_QUANTITY}


def test_chain_with_the_riser_on_the_smallest_block_is_not_monotone() -> None:
    analysis = _analyze(CHAIN)
    feeding = feeding_routes(analysis, {3})

    route_1, route_2 = feeding.routes
    assert route_1.zones == (1, 2, 3)
    assert route_2.zones == (2, 3)
    # The far peak of the neck next to the riser is the largest block, two zones away.
    near = route_1.necks[-1]
    assert near.far_peak_zone == 1
    assert near.deficit_m == pytest.approx(_radius(analysis, 1) - _neck_radius(analysis, 2, 3))
    assert route_1.inversion == (1, 3)
    assert route_2.inversion == (2, 3)


def test_the_route_takes_the_widest_neck() -> None:
    analysis = _analyze(TWO_WAYS)
    left = _zone_at(analysis, 0.0, 0.06)
    middle = _zone_at(analysis, 0.1, 0.14)
    right = _zone_at(analysis, 0.18, 0.24)
    feeding = feeding_routes(analysis, {left, right})

    (route,) = feeding.routes
    assert route.zone == middle
    # The bar to the right is 20 mm wide, the one to the left 10 mm.
    assert route.riser_zone == right
    assert route.zones == (middle, right)
    assert route.bottleneck_radius_m == _neck_radius(analysis, middle, right)
    assert route.bottleneck_radius_m > _neck_radius(analysis, middle, left)


def test_the_route_may_pass_through_a_wider_neck_to_a_farther_riser() -> None:
    analysis = _analyze(TWO_WAYS)
    left = _zone_at(analysis, 0.0, 0.06)
    middle = _zone_at(analysis, 0.1, 0.14)
    right = _zone_at(analysis, 0.18, 0.24)
    feeding = feeding_routes(analysis, {right})

    route_left = feeding.route(left)
    assert route_left is not None
    assert route_left.zones == (left, middle, right)
    assert route_left.bottleneck_radius_m == _neck_radius(analysis, left, middle)
    # The left cube is as thick as the riser zone and thicker than the middle one.
    assert route_left.inversion == (left, middle)


def test_a_body_without_a_riser_is_unfed() -> None:
    analysis = _analyze(TWO_BODIES)
    feeding = feeding_routes(analysis, {1})

    (route,) = feeding.routes
    assert route.zone == 2
    assert not route.fed
    assert route.riser_zone is None
    assert route.zones == (2,)
    assert route.necks == ()
    assert route.bottleneck_radius_m is None
    assert route.max_deficit_m == 0.0
    assert feeding.unfed_zones == (2,)
    _single_warning(route, FEEDING_UNFED_ZONE_QUANTITY)
    assert route.warnings[0].value == _radius(analysis, 2)
    assert feeding.warnings == route.warnings

    other = feeding_routes(analysis, {2})
    assert other.unfed_zones == (1,)


def test_without_risers_every_zone_is_unfed() -> None:
    analysis = _analyze(DUMBBELL)
    feeding = feeding_routes(analysis, ())

    assert feeding.unfed_zones == (1, 2)
    assert [w.quantity for w in feeding.warnings] == [FEEDING_UNFED_ZONE_QUANTITY] * 2


def test_zones_with_a_riser_have_no_route() -> None:
    analysis = _analyze(DUMBBELL)
    feeding = feeding_routes(analysis, {1, 2})

    assert feeding.routes == ()
    assert feeding.route(1) is None
    assert feeding.route(2) is None
    assert not feeding.has_warnings


@pytest.mark.parametrize("riser", [0, -1, 3, 99])
def test_an_invalid_riser_zone_is_refused(riser: int) -> None:
    analysis = _analyze(DUMBBELL)
    with pytest.raises(ValueError, match="riser zone"):
        feeding_routes(analysis, {1, riser})


@pytest.mark.parametrize("riser", [1.0, "1", True, None])
def test_a_riser_zone_that_is_not_an_integer_is_refused(riser: object) -> None:
    analysis = _analyze(DUMBBELL)
    with pytest.raises(TypeError, match="integer zone label"):
        feeding_routes(analysis, [riser])  # type: ignore[list-item]


def test_numpy_integer_riser_zones_are_accepted() -> None:
    analysis = _analyze(DUMBBELL)
    feeding = feeding_routes(analysis, np.array([1], dtype=np.int32))
    assert feeding.riser_zones == (1,)


def test_feeding_routes_takes_a_hot_spot_analysis() -> None:
    with pytest.raises(TypeError, match="HotSpotAnalysis"):
        feeding_routes(object(), {1})  # type: ignore[arg-type]


def test_routes_are_deterministic_and_serializable() -> None:
    analysis = _analyze(CHAIN)
    first = feeding_routes(analysis, [1])
    again = feeding_routes(analysis, [1, 1])
    fresh = feeding_routes(_analyze(CHAIN), (1,))

    record = first.to_provenance()
    assert record == again.to_provenance() == fresh.to_provenance()
    assert first.routes == again.routes
    assert first.warnings == again.warnings
    assert json.loads(json.dumps(record)) == record
    assert record["method"] == FEEDING_METHOD
    assert record["version"] == FEEDING_METHOD_VERSION
    assert record["tolerance_m"] == analysis.min_prominence_m
    assert record["riser_zones"] == [1]
    assert [route["status"] for route in record["routes"]] == ["fed", "fed"]


def test_tolerance_is_the_hot_spot_threshold() -> None:
    analysis = _analyze(DUMBBELL, min_prominence_m=2 * H)
    feeding = feeding_routes(analysis, {1})

    assert isinstance(feeding, FeedingAnalysis)
    assert feeding.tolerance_m == 2 * H
    (route,) = feeding.routes
    # A deficit of about 20 mm is far above a tolerance of 5 mm.
    assert route.necks[0].violated
