"""Tests of feeding routes and the Heuvers check on the feeding-zone graph."""

from __future__ import annotations

import dataclasses
import itertools
import json
import math
from typing import Any

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis import feeding as feeding_module
from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.feeding import (
    FEEDING_ACROSS_GAP_QUANTITY,
    FEEDING_HEUVERS_DEFICIT_QUANTITY,
    FEEDING_METHOD,
    FEEDING_METHOD_VERSION,
    FEEDING_RISER_POSITION,
    FEEDING_UNFED_ZONE_QUANTITY,
    FeedingRoute,
    NeckCheck,
    _casting_warnings,
    deficit_error_mm,
    feeding_routes,
)
from mrfoundry.analysis.hot_spots import (
    HotSpotAnalysis,
    ZoneConnection,
    _neck_uncertainties_m,
    find_hot_spots,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import Alignment, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.alignment import AXES, PlanePlacement, ReferencePlane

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


# A stepped taper of 60, 40 and 20 mm square sections, 40 mm long each, without a neck: one
# hot spot, one zone.
TAPER = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.01, 0.01), (0.1, 0.05, 0.05)),
    ((0.1, 0.02, 0.02), (0.14, 0.04, 0.04)),
)
# A ring of four 60 mm cubes in the corners of a square, joined by 60 mm long bars of 30,
# 20, 15 and 10 mm square section: necks of 15 mm (cube at x = y = 0 to cube at x = 0.12),
# 10 mm (x = y = 0 to y = 0.12), 7.5 mm (x = 0.12 to x = y = 0.12) and 5 mm (y = 0.12 to
# x = y = 0.12).
RING = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.12, 0.0, 0.0), (0.18, 0.06, 0.06)),
    ((0.0, 0.12, 0.0), (0.06, 0.18, 0.06)),
    ((0.12, 0.12, 0.0), (0.18, 0.18, 0.06)),
    ((0.06, 0.015, 0.015), (0.12, 0.045, 0.045)),
    ((0.02, 0.06, 0.02), (0.04, 0.12, 0.04)),
    ((0.1425, 0.06, 0.0225), (0.1575, 0.12, 0.0375)),
    ((0.06, 0.145, 0.025), (0.12, 0.155, 0.035)),
)


def _zone_at_xy(analysis: HotSpotAnalysis, x_min: float, y_min: float) -> int:
    """Label of the zone whose hot spot lies in the 60 mm cube at ``(x_min, y_min)``."""
    (zone,) = [
        s.zone
        for s in analysis.hot_spots
        if x_min <= s.position_m[0] <= x_min + 0.06 and y_min <= s.position_m[1] <= y_min + 0.06
    ]
    return zone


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
    assert "isolated hot spot" in warning.message
    assert "own riser" in warning.message
    assert "chill" in warning.message
    assert "thicker" not in warning.message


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
    assert route_3.max_deficit_m == max(far.deficit_m, near.deficit_m)
    # The route of the middle block is the end of the route of the last one.
    assert route_2.necks == (near,)
    for neck in route_3.necks:
        _assert_neck_voxels(analysis, neck)
    # Both routes have the neck at the riser as their worst one: one warning for both.
    for route in feeding.routes:
        _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
    (warning,) = feeding.warnings
    assert warning.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY
    assert warning.value == near.deficit_m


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
    assert record["inversion_tolerance_m"] == analysis.min_prominence_m
    assert record["riser_zones"] == [1]
    assert record["riser_position"] == FEEDING_RISER_POSITION
    assert [route["status"] for route in record["routes"]] == ["fed", "fed"]

    # The warnings are recorded with the shape of the hot spot provenance (rule 11):
    # code, quantity, value and message.
    def recorded(warnings: tuple[RuleWarning, ...]) -> list[dict[str, Any]]:
        return [
            {
                "code": WarningCode.OUT_OF_RANGE.value,
                "quantity": FEEDING_HEUVERS_DEFICIT_QUANTITY,
                "value": warning.value,
                "message": warning.message,
            }
            for warning in warnings
        ]

    assert len(first.warnings) == 1  # both zones have the same worst neck
    assert record["warnings"] == recorded(first.warnings)
    for route, route_record in zip(first.routes, record["routes"], strict=True):
        assert len(route.warnings) == 1
        assert route_record["warnings"] == recorded(route.warnings)


def test_unfed_zone_warnings_are_recorded_in_the_provenance() -> None:
    feeding = feeding_routes(_analyze(TWO_BODIES), {1})

    record = feeding.to_provenance()
    (warning,) = record["warnings"]
    assert warning == {
        "code": WarningCode.OUT_OF_RANGE.value,
        "quantity": FEEDING_UNFED_ZONE_QUANTITY,
        "value": feeding.warnings[0].value,
        "message": feeding.warnings[0].message,
    }
    (route,) = record["routes"]
    assert route["status"] == "unfed"
    assert route["warnings"] == [warning]
    assert json.loads(json.dumps(record)) == record


def _reference_route_records(
    analysis: HotSpotAnalysis, riser_zones: tuple[int, ...]
) -> list[dict[str, Any]]:
    """The route records of the first version of :func:`feeding_routes`, which built every
    neck check of every route on its own, without the warnings: the reference that the
    routes must still match.

    Only the per-route neck construction, which #714 changed, is written out here. The
    riser labels, the feeding forest, the neck voxels and the inversion come from the
    module's own helpers, which #714 left unchanged, so this reference does not guard a
    later change to those helpers."""
    risers = feeding_module._riser_zone_labels(riser_zones, len(analysis.hot_spots))
    radius = {spot.zone: spot.inscribed_radius_m for spot in analysis.hot_spots}
    parent, tree = feeding_module._feeding_forest(analysis, risers)
    grid = analysis.field.grid
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)

    def center(index: tuple[int, int, int]) -> np.ndarray:
        return np.asarray(origin + (np.asarray(index, dtype=np.float64) + 0.5) * spacing)

    def triple(flat: int) -> tuple[int, int, int]:
        i, j, k = np.unravel_index(flat, grid.shape)
        return (int(i), int(j), int(k))

    connections = {(c.zone_a, c.zone_b): c for c in analysis.connections}
    records: list[dict[str, Any]] = []
    for zone in range(1, len(analysis.hot_spots) + 1):
        if zone in risers:
            continue
        if zone not in parent:
            records.append(
                {
                    "zone": zone,
                    "status": "unfed",
                    "riser_zone": None,
                    "zones": [zone],
                    "bottleneck_radius_m": None,
                    "bottleneck_radius_uncertainty_m": None,
                    "bottleneck_radius_uncertainty_above_m": None,
                    "max_deficit_m": 0.0,
                    "max_deficit_error_m": None,
                    "inversion": None,
                    "inversion_m": 0.0,
                    "undecided_inversion": None,
                    "undecided_inversion_m": 0.0,
                    "gaps": [],
                    "kept_apart": None,
                    "necks": [],
                }
            )
            continue
        path = [zone]
        while path[-1] not in risers:
            path.append(parent[path[-1]])
        necks: list[dict[str, Any]] = []
        peak = path[0]
        for far, near in itertools.pairwise(path):
            if radius[far] > radius[peak] or (radius[far] == radius[peak] and far < peak):
                peak = far
            edge = (min(far, near), max(far, near))
            (first, second) = feeding_module._neck_voxels(analysis, {edge: tree[edge]})[edge]
            far_flat, near_flat = (first, second) if far < near else (second, first)
            far_index, near_index = triple(far_flat), triple(near_flat)
            midpoint = (center(far_index) + center(near_index)) / 2
            necks.append(
                {
                    "near_zone": near,
                    "far_zone": far,
                    "neck_radius_m": tree[edge],
                    "near_index": list(near_index),
                    "far_index": list(far_index),
                    "position_m": [float(v) for v in midpoint],
                    "far_peak_zone": peak,
                    "far_peak_radius_m": radius[peak],
                    "deficit_m": max(0.0, radius[peak] - tree[edge]),
                    "deficit_error_m": feeding_module._deficit_error_m(analysis, connections[edge]),
                    "neck_radius_uncertainty_m": connections[edge].neck_radius_uncertainty_m,
                    "neck_radius_uncertainty_above_m": connections[
                        edge
                    ].neck_radius_uncertainty_above_m,
                    "connection_shown": connections[edge].connection_shown,
                }
            )
        excess, excess_m = feeding_module._largest_excess(tuple(path), radius)
        real = excess_m > feeding_module._inversion_tolerance_m(analysis)
        narrowest = min(necks, key=lambda n: n["neck_radius_m"])
        records.append(
            {
                "zone": zone,
                "status": "fed",
                "riser_zone": path[-1],
                "zones": path,
                "bottleneck_radius_m": narrowest["neck_radius_m"],
                "bottleneck_radius_uncertainty_m": narrowest["neck_radius_uncertainty_m"],
                "bottleneck_radius_uncertainty_above_m": narrowest[
                    "neck_radius_uncertainty_above_m"
                ],
                "max_deficit_m": max(n["deficit_m"] for n in necks),
                "max_deficit_error_m": _route_error(necks),
                "inversion": list(excess) if excess and real else None,
                "inversion_m": excess_m if real else 0.0,
                "undecided_inversion": list(excess) if excess and not real else None,
                "undecided_inversion_m": 0.0 if real else excess_m,
                "gaps": [],
                "kept_apart": None,
                "necks": necks,
            }
        )
    return records


def _route_error(necks: list[dict[str, Any]]) -> float | None:
    if necks[0]["deficit_error_m"] is None:
        return None
    worst: float = max(n["deficit_m"] for n in necks)
    return float(max(n["deficit_m"] + n["deficit_error_m"] for n in necks) - worst)


def _without_warnings(record: dict[str, Any]) -> dict[str, Any]:
    routes = [{k: v for k, v in route.items() if k != "warnings"} for route in record["routes"]]
    return {k: v for k, v in record.items() if k != "warnings"} | {"routes": routes}


@pytest.mark.parametrize("mesh", [DUMBBELL, TWO_BODIES, CHAIN, TWO_WAYS, RING])
def test_the_routes_match_the_reference_for_every_set_of_risers(mesh: SurfaceMesh) -> None:
    """Sharing the neck checks between routes (#714) leaves every route record as it was:
    only the warnings were added to the provenance."""
    analysis = _analyze(mesh)
    labels = range(1, len(analysis.hot_spots) + 1)
    for size in range(len(labels) + 1):
        for risers in itertools.combinations(labels, size):
            record = _without_warnings(feeding_routes(analysis, risers).to_provenance())
            assert record["routes"] == _reference_route_records(analysis, risers)
            assert set(record) == {
                "method",
                "version",
                "hot_spot_method",
                "hot_spot_method_version",
                "min_prominence_m",
                "inversion_tolerance_m",
                "riser_zones",
                "riser_position",
                "routes",
                "riser_gaps",
            }


CUBE_VOXELS = 5
"""Edge of the cubes of :func:`_cube_chain`, in voxels."""


def _cube_chain(cubes: int) -> HotSpotAnalysis:
    """A row of ``cubes`` equal cubes joined by bars of one voxel section: one zone per
    cube, numbered from the cube at ``x = 0``."""
    bar = 2
    mask = np.zeros(
        (cubes * (CUBE_VOXELS + bar) - bar + 2, CUBE_VOXELS + 2, CUBE_VOXELS + 2), dtype=bool
    )
    middle = 1 + CUBE_VOXELS // 2
    for cube in range(cubes):
        start = 1 + cube * (CUBE_VOXELS + bar)
        mask[start : start + CUBE_VOXELS, 1:-1, 1:-1] = True
        mask[start + CUBE_VOXELS : start + CUBE_VOXELS + bar, middle, middle] = cube < cubes - 1
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    analysis = find_hot_spots(distance_field_m(grid))
    assert len(analysis.hot_spots) == cubes
    assert analysis.zones[middle, middle, middle] == 1
    return analysis


def test_routes_along_a_long_chain_share_their_neck_checks() -> None:
    """#714: every route of a chain of zones passes the necks of all the shorter ones. The
    routes share one neck check per neck and far peak, and the voxels and the position of
    every neck are found once, so the work per neck does not grow with the routes through
    it."""
    cubes = 300
    analysis = _cube_chain(cubes)
    assert len({spot.inscribed_radius_m for spot in analysis.hot_spots}) == 1

    # The riser on zone 1: the far peak of every neck is its far zone (ties go to the
    # smaller label), so every neck has a single check shared by all the routes through it.
    feeding = feeding_routes(analysis, {1})
    necks = [neck for route in feeding.routes for neck in route.necks]
    assert len(necks) == cubes * (cubes - 1) // 2
    assert len({id(neck) for neck in necks}) == cubes - 1
    for shorter, route in itertools.pairwise(feeding.routes):
        assert all(a is b for a, b in zip(route.necks[1:], shorter.necks, strict=True))

    # The riser on the last zone: the far peak is the fed zone of each route, so the checks
    # differ, but they share the voxels and the position of their neck.
    feeding = feeding_routes(analysis, {cubes})
    necks = [neck for route in feeding.routes for neck in route.necks]
    assert len({(n.far_zone, n.near_zone, n.far_peak_zone) for n in necks}) == len(necks)
    for attribute in ("near_index", "far_index", "position_m"):
        assert len({id(getattr(neck, attribute)) for neck in necks}) == cubes - 1


@pytest.mark.parametrize(
    ("mesh", "zone_count"), [(DUMBBELL, 2), (CHAIN, 3), (TWO_WAYS, 3), (RING, 4)]
)
def test_every_fed_zone_is_an_isolated_hot_spot(mesh: SurfaceMesh, zone_count: int) -> None:
    """The first neck of every route is thinner than the fed hot spot by more than the hot
    spot threshold, whatever zones carry the risers, so every fed zone gets the Heuvers
    warning (module docstring)."""
    analysis = _analyze(mesh)
    assert len(analysis.hot_spots) == zone_count
    labels = range(1, zone_count + 1)
    for size in range(1, zone_count):
        for risers in itertools.combinations(labels, size):
            feeding = feeding_routes(analysis, risers)
            assert len(feeding.routes) == zone_count - size
            for route in feeding.routes:
                assert route.fed
                assert route.necks[0].deficit_m > analysis.min_prominence_m
                _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
                assert route.warnings[0].value == route.max_deficit_m
            # One warning for each worst neck, its value the largest deficit there.
            deficits: dict[tuple[int, int], float] = {}
            for route in feeding.routes:
                neck = max(route.necks, key=lambda check: check.deficit_m)
                key = (neck.far_zone, neck.near_zone)
                deficits[key] = max(deficits.get(key, 0.0), route.max_deficit_m)
            assert [w.value for w in feeding.warnings] == list(deficits.values())


def test_zones_behind_the_same_worst_neck_get_one_warning() -> None:
    # Issue #3204. With the riser on the smallest block, both others are fed through its neck of
    # 10 mm radius: 40 mm too thin for the first block, 20 mm for the second.
    analysis = _analyze(CHAIN)
    feeding = feeding_routes(analysis, {3})
    first, second = feeding.routes
    for route in feeding.routes:  # every route keeps its own
        _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
        assert route.warnings[0].message.startswith(f"zone {route.zone} has no riser of its own")

    (warning,) = feeding.warnings
    assert warning.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY
    assert warning.value == first.max_deficit_m > second.max_deficit_m
    message = warning.message
    assert message.startswith("zones 1, 2 have no riser of their own and are isolated hot spots")
    assert "from the riser on zone 3" in message
    assert "the same for all of them, between zones 2 and 3 at voxel" in message
    assert f"against up to {_radius(analysis, 1) * 1e3:.2f} mm of hot spot 1" in message
    # Only the route of the first block has another neck. Both lead to a thinner riser zone.
    assert "; on the route of zone 1 other necks are too thin as well" in message
    excess_mm = (_radius(analysis, 1) - _radius(analysis, 3)) * 1e3
    assert (
        "; on all of these routes a zone farther from the riser is thicker than a nearer one, by "
        f"up to {excess_mm:.2f} mm (zone 1 against zone 3), so padding the necks alone is not "
        "enough"
    ) in message
    assert "measures thicker" not in message
    assert f"pad the necks on their routes by up to {first.max_deficit_m * 1e3:.2f} mm" in message
    assert "can be larger" not in message  # the field of a bare grid has no bound


def test_the_warning_for_a_neck_names_the_routes_with_an_undecided_inversion() -> None:
    # As above, but the first two blocks measure only a little thicker than the riser zone.
    analysis = _analyze(CHAIN)
    riser_m = _radius(analysis, 3)
    analysis = _with_radius(analysis, 1, riser_m + 0.0004)
    analysis = _with_radius(analysis, 2, riser_m + 0.0002)
    (warning,) = feeding_routes(analysis, {3}).warnings
    assert (
        "; on all of these routes a zone farther from the riser measures thicker than a nearer "
        "one, by up to 0.40 mm (zone 1 against zone 3), too little for this voxel grid"
    ) in warning.message
    assert "is thicker than a nearer one" not in warning.message


def _neck(far: int, near: int, deficit_mm: float) -> NeckCheck:
    return NeckCheck(
        near_zone=near,
        far_zone=far,
        neck_radius_m=0.005,
        near_index=(1, 0, 0),
        far_index=(0, 0, 0),
        position_m=(0.0, 0.0, 0.0),
        far_peak_zone=far,
        far_peak_radius_m=0.005 + deficit_mm * 1e-3,
        deficit_m=deficit_mm * 1e-3,
    )


def _made_route(
    zone: int, *necks: NeckCheck, quantity: str = FEEDING_HEUVERS_DEFICIT_QUANTITY, **more: Any
) -> FeedingRoute:
    """A route to the riser on zone 9 whose own warning says only which zone it is about."""
    deficit_m = max(neck.deficit_m for neck in necks)
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=deficit_m, message=f"own {zone}"
    )
    return FeedingRoute(
        zone=zone,
        riser_zone=9,
        zones=(zone, 9),
        necks=necks,
        bottleneck_radius_m=0.005,
        max_deficit_m=deficit_m,
        inversion=None,
        inversion_m=0.0,
        warnings=(warning,),
        **more,
    )


def test_the_list_for_the_casting_joins_only_what_belongs_together() -> None:
    shared, other = _neck(8, 9, 4.0), _neck(7, 9, 4.0)
    routes = [
        _made_route(1, other),
        _made_route(2, _neck(2, 8, 1.0), shared, max_deficit_error_m=0.0005),
        # Across a gap: padding does not help, though the worst neck is the same.
        _made_route(3, shared, quantity=FEEDING_ACROSS_GAP_QUANTITY),
        _made_route(4, _neck(8, 9, 6.0), max_deficit_error_m=0.0001),
        _made_route(5, _neck(5, 9, 4.0), other),  # equal deficits: the first neck is the worst
        _made_route(6, _neck(6, 8, 0.0), shared, undecided_inversion=(6, 9)),
        _made_route(8, _neck(8, 9, 3.0), _neck(1, 9, 2.0), max_deficit_error_m=0.0002),
    ]
    listed = _casting_warnings(routes, 0.00217)
    assert [w.message for w in listed if w.message.startswith("own")] == ["own 1", "own 3", "own 5"]
    # At the place of the first of its zones.
    joined = listed[1]
    assert len(listed) == 4
    assert joined.value == 0.006
    assert joined.message.startswith("zones 2, 4, 6, 8 have no riser of their own")
    assert "; on the routes of zones 2, 8 other necks are too thin as well" in joined.message
    # A difference that reads 0.00 mm is not named, as in the warning of one zone.
    assert "measures thicker" not in joined.message
    # Every route has a bound of its own: 4 + 0.5 mm, 6 + 0.1 mm and 3 + 0.2 mm.
    error_mm = deficit_error_mm(0.006 + 0.0001 - 0.006)
    assert joined.message.endswith(f"by at most {error_mm:.2f} mm)")


def test_the_warning_for_a_neck_names_the_shorter_list_of_zones() -> None:
    neck = _neck(8, 9, 4.0)
    unclear = [
        _made_route(zone, neck, undecided_inversion=(zone, 9), undecided_inversion_m=zone * 1e-4)
        for zone in (2, 3, 5)
    ]
    (warning,) = _casting_warnings([_made_route(1, neck), *unclear], 0.00217)
    assert (
        "; on all of these routes except that of zone 1 a zone farther from the riser "
        "measures thicker than a nearer one, by up to 0.50 mm (zone 5 against zone 9), too little "
        "for this voxel grid to tell which is thicker (limit 2.17 mm); if it is thicker, padding "
        "the necks alone is not enough"
    ) in warning.message
    assert "can be larger" not in warning.message  # no route has a bound


def _with_radius(analysis: HotSpotAnalysis, zone: int, radius_m: float) -> HotSpotAnalysis:
    """The analysis with the inscribed radius of the hot spot of ``zone`` replaced: a case
    that :func:`find_hot_spots` cannot produce."""
    spots = tuple(
        dataclasses.replace(spot, inscribed_radius_m=radius_m) if spot.zone == zone else spot
        for spot in analysis.hot_spots
    )
    return dataclasses.replace(analysis, hot_spots=spots)


def test_a_neck_as_thick_as_the_hot_spot_behind_it_gives_no_warning() -> None:
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    neck_m = _neck_radius(analysis, big, small)
    feeding = feeding_routes(_with_radius(analysis, small, neck_m), {big})

    (route,) = feeding.routes
    assert route.max_deficit_m == 0.0
    assert route.monotone
    assert route.warnings == ()
    assert not feeding.has_warnings


HALF_DIAGONAL = math.hypot(H, H, H) / 2


@pytest.mark.parametrize("threshold_m", [0.5 * H, 2 * H, 6 * H])
def test_the_inversion_tolerance_is_the_error_of_a_radius_not_the_threshold(
    threshold_m: float,
) -> None:
    """Issue #2524: a larger threshold hid an inversion that the grid can tell."""
    field = distance_field_m(generate_voxel_grid(DUMBBELL, H))
    analysis = find_hot_spots(field, min_prominence_m=threshold_m)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    small_m = _radius(analysis, small)
    assert feeding_routes(analysis, {small}).inversion_tolerance_m == HALF_DIAGONAL

    # Thicker by just more than the tolerance: an inversion.
    beyond = feeding_routes(_with_radius(analysis, big, small_m + 1.01 * HALF_DIAGONAL), {small})
    (route,) = beyond.routes
    assert route.inversion == (big, small)
    assert route.inversion_m == pytest.approx(1.01 * HALF_DIAGONAL)
    assert route.undecided_inversion is None
    assert route.undecided_inversion_m == 0.0
    assert "is thicker than zone" in route.warnings[0].message

    # By just less: undecided, recorded and named.
    within = feeding_routes(_with_radius(analysis, big, small_m + 0.99 * HALF_DIAGONAL), {small})
    (route,) = within.routes
    assert route.monotone
    assert route.inversion_m == 0.0
    assert route.undecided_inversion == (big, small)
    assert route.undecided_inversion_m == pytest.approx(0.99 * HALF_DIAGONAL)
    record = route.to_provenance()
    assert record["undecided_inversion"] == [big, small]
    assert record["undecided_inversion_m"] == route.undecided_inversion_m
    _single_warning(route, FEEDING_HEUVERS_DEFICIT_QUANTITY)
    message = route.warnings[0].message
    assert "is thicker than zone" not in message
    assert f"measures {0.99 * HALF_DIAGONAL * 1e3:.2f} mm thicker than zone {small}" in message
    assert f"(limit {HALF_DIAGONAL * 1e3:.2f} mm)" in message


@pytest.mark.parametrize("excess_m", [-H, 0.0, 1e-9])
def test_no_undecided_inversion_is_named_without_a_readable_difference(excess_m: float) -> None:
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    equal = _with_radius(analysis, big, _radius(analysis, small) + excess_m)
    (route,) = feeding_routes(equal, {small}).routes
    assert route.monotone
    assert (route.undecided_inversion is None) == (excess_m <= 0.0)
    assert "thicker" not in route.warnings[0].message


@pytest.mark.parametrize("threshold_m", [H, 6 * H])
def test_on_a_bare_grid_the_inversion_tolerance_is_at_most_a_voxel_diagonal(
    threshold_m: float,
) -> None:
    """A larger threshold must not call a difference of several voxels too small to tell."""
    analysis = _analyze(DUMBBELL, min_prominence_m=threshold_m)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    small_m = _radius(analysis, small)
    assert analysis.field.reference is not DistanceReference.SURFACE
    limit_m = min(threshold_m, math.hypot(H, H, H))

    within = feeding_routes(_with_radius(analysis, big, small_m + 0.9 * limit_m), {small})
    assert within.inversion_tolerance_m == pytest.approx(limit_m)
    assert within.routes[0].inversion is None
    assert within.routes[0].undecided_inversion == (big, small)
    beyond = feeding_routes(_with_radius(analysis, big, small_m + 1.1 * limit_m), {small})
    assert beyond.routes[0].inversion == (big, small)
    assert beyond.routes[0].undecided_inversion is None


def test_a_pin_thinner_than_the_journal_behind_it_is_an_inversion_on_a_coarse_grid() -> None:
    """Issue #2524: a journal fed through a pin 5 mm thinner in radius. At 3 mm spacing the
    difference is below the voxel diagonal (5.2 mm), and it was not reported."""
    crank = _boxes(
        ((0.0, 0.0, 0.0), (0.06, 0.05, 0.05)),
        ((0.06, 0.02, 0.02), (0.1, 0.03, 0.03)),
        ((0.1, 0.005, 0.005), (0.15, 0.045, 0.045)),
    )
    spacing_m = 0.003
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(crank, spacing_m)))
    journal = _zone_at(analysis, 0.0, 0.06)
    pin = _zone_at(analysis, 0.1, 0.15)
    (route,) = feeding_routes(analysis, {pin}).routes
    assert route.inversion == (journal, pin)
    assert route.inversion_m < analysis.min_prominence_m
    assert abs(route.inversion_m - 0.005) <= math.hypot(*(3 * [spacing_m])) / 2


def test_a_riser_zone_is_fed_at_its_hot_spot() -> None:
    """A stepped taper without a neck is one zone: with the riser on it there is nothing to
    route, wherever on the taper the riser sits (module docstring, "Riser position")."""
    analysis = _analyze(TAPER)
    assert len(analysis.hot_spots) == 1
    feeding = feeding_routes(analysis, [1])

    assert feeding.routes == ()
    assert not feeding.has_warnings
    assert feeding.to_provenance()["riser_position"] == FEEDING_RISER_POSITION


def test_the_widest_route_may_go_around_a_direct_neck_to_the_riser_zone() -> None:
    """The documented, not yet validated, choice of the widest path (module docstring,
    step 2): the block next to the riser zone is routed through the two other blocks,
    whose necks are all wider than its own direct neck."""
    analysis = _analyze(RING)
    near, right = _zone_at_xy(analysis, 0.0, 0.0), _zone_at_xy(analysis, 0.12, 0.0)
    riser, other = _zone_at_xy(analysis, 0.0, 0.12), _zone_at_xy(analysis, 0.12, 0.12)
    feeding = feeding_routes(analysis, {riser})

    route = feeding.route(other)
    assert route is not None
    assert route.zones == (other, right, near, riser)
    assert route.bottleneck_radius_m == _neck_radius(analysis, other, right)
    assert route.bottleneck_radius_m > _neck_radius(analysis, other, riser)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_non_finite_hot_spot_radius_is_refused(bad: float) -> None:
    # max(0, nan - neck) is 0, so a NaN radius would silently give no deficit and no warning.
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    small = _zone_at(analysis, 0.2, 0.26)
    with pytest.raises(ValueError, match=f"inscribed radius of zone {small}"):
        feeding_routes(_with_radius(analysis, small, bad), {big})


def test_a_neck_radius_that_is_not_on_the_zone_boundary_is_refused() -> None:
    analysis = _analyze(DUMBBELL)
    big = _zone_at(analysis, 0.0, 0.1)
    (connection,) = analysis.connections
    wrong = dataclasses.replace(connection, neck_radius_m=connection.neck_radius_m + 1e-6)
    broken = dataclasses.replace(analysis, connections=(wrong,))
    with pytest.raises(ValueError, match="is not the smaller distance of any voxel pair"):
        feeding_routes(broken, {big})


def _two_spheres(neck_m: float, sphere_m: float, axis: tuple[float, float, float]) -> SurfaceMesh:
    """Two spheres that meet in a circle of radius ``neck_m`` around the origin."""
    half = math.sqrt(sphere_m**2 - neck_m**2)
    angles = np.linspace(math.asin(neck_m / sphere_m), math.pi, 60)
    profile = [(sphere_m * math.sin(a), half - sphere_m * math.cos(a)) for a in angles]
    profile[-1] = (0.0, half + sphere_m)
    below = [(r, -z) for r, z in reversed(profile)]
    # In millimeters: trimesh merges vertices closer than 1e-8.
    line = np.array(below + profile[1:]) * 1e3
    solid = trimesh.creation.revolve(line, sections=128)
    solid.merge_vertices()
    solid.update_faces(solid.nondegenerate_faces())
    solid.remove_unreferenced_vertices()
    if solid.volume < 0:
        solid.invert()
    rotation, _ = Rotation.align_vectors([axis], [[0.0, 0.0, 1.0]])
    vertices = rotation.apply(np.asarray(solid.vertices) / 1e3)
    return SurfaceMesh.from_arrays(vertices, np.asarray(solid.faces), merge_vertices=False)


@pytest.mark.parametrize("axis", [(0.0, 0.0, 1.0), (0.0, 1.0, 1.0), (1.0, 1.0, 1.0)])
@pytest.mark.parametrize("placement", list(PlanePlacement))
def test_the_true_deficit_is_within_the_grid_error(
    axis: tuple[float, float, float], placement: PlanePlacement
) -> None:
    # The neck has no length, and with voxel faces at the origin two voxel centers straddle it
    # along (1, 1, 1): the reported neck is 9 % too large, so the reported deficit is too small.
    neck_m, sphere_m, h = 0.002, 0.006, 0.001
    planes = tuple(ReferencePlane(a, a, 0.0, placement) for a in AXES)
    grid = generate_voxel_grid(
        _two_spheres(neck_m, sphere_m, axis), h, alignment=Alignment(planes=planes)
    )
    analysis = find_hot_spots(distance_field_m(grid))
    assert analysis.field.reference is DistanceReference.SURFACE
    (route,) = feeding_routes(analysis, [1]).routes
    (neck,) = route.necks
    if placement is PlanePlacement.VOXEL_FACES and axis == (1.0, 1.0, 1.0):
        assert neck.neck_radius_m > 1.08 * neck_m

    assert neck.deficit_error_m is not None
    assert route.max_deficit_error_m == pytest.approx(neck.deficit_error_m)
    true_deficit_m = sphere_m - neck_m
    assert neck.deficit_m <= true_deficit_m * (1 + 1e-6)
    assert true_deficit_m <= neck.deficit_m + neck.deficit_error_m
    half_diagonal_m = math.sqrt(3) / 2 * h
    # The part of the neck alone, without that of the hot spot.
    assert neck.neck_radius_m - neck_m <= neck.deficit_error_m - half_diagonal_m
    assert half_diagonal_m < neck.deficit_error_m < 2 * half_diagonal_m
    (warning,) = route.warnings
    assert warning.value == neck.deficit_m
    error_text = warning.message.split("by at most ")[1].removesuffix(" mm)")
    assert 0.0 <= float(error_text) - neck.deficit_error_m * 1e3 < 0.01 + 1e-9


def test_a_bare_grid_names_no_grid_error() -> None:
    generated = generate_voxel_grid(DUMBBELL, H)
    analysis = find_hot_spots(distance_field_m(generated.grid))
    (route,) = feeding_routes(analysis, [1]).routes
    assert route.max_deficit_error_m is None
    assert route.necks[0].deficit_error_m is None
    assert "at most" not in route.warnings[0].message


def test_the_grid_error_on_voxels_of_unequal_edges() -> None:
    # Edges of 2, 3 and 6 mm: a diagonal of 7 mm. Neck radius 12.5 mm: sqrt(12.5^2 - 3.5^2) = 12.
    grid = VoxelGrid(
        mask=np.ones((3, 3, 3), dtype=bool),
        origin_m=(0.0, 0.0, 0.0),
        spacing_m=(0.002, 0.003, 0.006),
    )
    field = DistanceField(
        grid=grid, values_m=np.full((3, 3, 3), 0.0125), reference=DistanceReference.SURFACE
    )
    analysis = find_hot_spots(field)
    neck = ZoneConnection(1, 2, 0.0125, *_neck_uncertainties_m(field, 0.0125, 0.0125))
    assert feeding_module._deficit_error_m(analysis, neck) == pytest.approx(0.0035 + 0.0005)


def test_the_grid_error_of_a_neck_thinner_than_half_a_diagonal() -> None:
    generated = generate_voxel_grid(DUMBBELL, H)
    analysis = find_hot_spots(distance_field_m(generated))
    half_diagonal_m = math.hypot(*generated.grid.spacing_m) / 2
    radius_m = half_diagonal_m / 2
    neck = ZoneConnection(
        1, 2, radius_m, *_neck_uncertainties_m(analysis.field, radius_m, radius_m)
    )
    error_m = feeding_module._deficit_error_m(analysis, neck)
    assert error_m == pytest.approx(1.5 * half_diagonal_m)


def test_the_error_of_a_route_covers_all_its_necks() -> None:
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(CHAIN, H)))
    route = feeding_routes(analysis, [_zone_at(analysis, 0.0, 0.1)]).routes[-1]
    assert len(route.necks) == 2
    errors = [neck.deficit_error_m for neck in route.necks]
    assert route.max_deficit_error_m is not None
    for neck, error_m in zip(route.necks, errors, strict=True):
        assert error_m is not None
        covered_m = route.max_deficit_m + route.max_deficit_error_m
        assert neck.deficit_m + error_m <= covered_m * (1 + 1e-12)
    # The true deficits, 10 mm and 15 mm.
    assert route.max_deficit_m + route.max_deficit_error_m >= 0.015
