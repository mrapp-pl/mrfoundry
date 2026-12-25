"""Feeding routes across a gap that the grid joined, and near bodies that it kept apart (#2681).

All solids are boxes, so the gaps and their places are known. The voxel edge is 4 mm. A gap of
0.2 mm is closed where no voxel center lies in it, as in these models. One of 5 mm always holds a
layer of centers and is below the two voxel edges up to which bodies are near.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from mrfoundry.analysis.body_gaps import RouteGap
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import (
    FEEDING_ACROSS_GAP_QUANTITY,
    FEEDING_HEUVERS_DEFICIT_QUANTITY,
    FEEDING_UNFED_ZONE_QUANTITY,
    FeedingAnalysis,
    _gaps_along,
    feeding_routes,
)
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

H = 0.004
Box = tuple[tuple[float, float, float], tuple[float, float, float]]

# A cube of 100 mm and one of 60 mm, joined by a bar of 20 mm x 20 mm.
DUMBBELL: tuple[Box, ...] = (
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)


def _analyze(*bodies: tuple[Box, ...]) -> HotSpotAnalysis:
    """The hot spots of a model of separate bodies, each a union of boxes."""
    parts = [t0.boxes_union_mesh(boxes) for boxes in bodies]
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts)])
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([np.asarray(p.faces) + o for p, o in zip(parts, offsets[:-1], strict=True)]),
        merge_vertices=False,
    )
    return find_hot_spots(distance_field_m(generate_voxel_grid(mesh, H)))


def _zone_near(analysis: HotSpotAnalysis, point_m: tuple[float, float, float]) -> int:
    away = [np.linalg.norm(np.subtract(s.position_m, point_m)) for s in analysis.hot_spots]
    return int(np.argmin(away)) + 1


def _without_gaps(analysis: HotSpotAnalysis, risers: tuple[int, ...]) -> FeedingAnalysis:
    """The routes as they are when no mesh tells the bodies apart."""
    bare = dataclasses.replace(analysis.field, surface_mesh=None)
    return feeding_routes(dataclasses.replace(analysis, field=bare), risers)


def _assert_same_numbers(feeding: FeedingAnalysis, bare: FeedingAnalysis) -> None:
    for route, other in zip(feeding.routes, bare.routes, strict=True):
        assert other.gaps == ()
        assert other.kept_apart is None
        assert dataclasses.replace(route, gaps=(), kept_apart=None, warnings=()) == (
            dataclasses.replace(other, warnings=())
        )


def test_a_neck_in_the_gap_between_two_cubes() -> None:
    """Two blocks of about 40 mm, 0.2 mm apart in x, face each other over 12 mm in y: the neck of
    the route is that contact, and its middle is at y = 34 mm, z = 20 mm."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),),
        (((0.0402, 0.028, 0.0), (0.0822, 0.068, 0.04)),),
    )
    assert len(analysis.hot_spots) == 2
    feeding = feeding_routes(analysis, [1])
    (route,) = feeding.routes
    assert route.zones == (2, 1)
    (gap,) = route.gaps
    assert gap.zones == (2, 1)
    assert gap.gap_m == pytest.approx(2e-4, rel=0.01)
    assert gap.place_m[0] == pytest.approx(0.0401, abs=H)
    assert gap.place_m[1:] == pytest.approx((0.034, 0.02), abs=H)
    (warning,) = route.warnings
    assert warning.quantity == FEEDING_ACROSS_GAP_QUANTITY
    assert warning.value == route.max_deficit_m
    assert "0.2 mm at (" in warning.message
    assert "at the neck between zones 2 and 1" in warning.message
    assert "merge them in CAD" in warning.message
    assert "pad the necks" not in warning.message
    _assert_same_numbers(feeding, _without_gaps(analysis, (1,)))


def test_a_riser_joined_across_a_gap_inside_its_zone() -> None:
    """A riser of 100 mm x 100 mm stands 0.2 mm above the large cube. The two are one zone, so no
    neck lies in the gap, but the route to this zone ends behind it."""
    riser: tuple[Box, ...] = (((0.0, 0.0, 0.1002), (0.1, 0.1, 0.2)),)
    analysis = _analyze(DUMBBELL, riser)
    large = _zone_near(analysis, (0.05, 0.05, 0.1))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    feeding = feeding_routes(analysis, [large])
    route = feeding.route(small)
    assert route is not None
    (gap,) = route.gaps
    assert gap.zones == (large,)
    assert gap.gap_m == pytest.approx(2e-4, rel=0.01)
    assert gap.place_m == pytest.approx((0.05, 0.05, 0.1), abs=H)
    (warning,) = route.warnings
    assert warning.quantity == FEEDING_ACROSS_GAP_QUANTITY
    assert f"in zone {large}" in warning.message
    record = route.to_provenance()
    assert record["gaps"] == [gap.to_provenance()]
    _assert_same_numbers(feeding, _without_gaps(analysis, (large,)))


@pytest.mark.parametrize("height", [0.0, -0.01])
def test_a_riser_that_touches_or_overlaps_is_one_body_with_the_casting(height: float) -> None:
    riser: tuple[Box, ...] = (((0.01, 0.01, 0.1 + height), (0.09, 0.09, 0.2)),)
    analysis = _analyze(DUMBBELL, riser)
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    riser_zone = _zone_near(analysis, (0.05, 0.05, 0.1))
    route = feeding_routes(analysis, [riser_zone]).route(small)
    assert route is not None
    assert route.gaps == ()
    assert [w.quantity for w in route.warnings] == [FEEDING_HEUVERS_DEFICIT_QUANTITY]
    assert "pad the necks" in route.warnings[0].message


def test_an_unfed_zone_names_the_riser_that_the_grid_kept_apart() -> None:
    """Three cubes of 40 mm in a column, 5 mm apart. The riser is on the uppermost one."""
    cubes = [(((0.0, 0.0, z), (0.04, 0.04, z + 0.04)),) for z in (0.0, 0.045, 0.09)]
    analysis = _analyze(*cubes)
    low, middle, high = (_zone_near(analysis, (0.02, 0.02, z)) for z in (0.02, 0.065, 0.11))
    feeding = feeding_routes(analysis, [high])
    near = feeding.route(middle)
    assert near is not None
    assert near.kept_apart is not None
    assert (near.kept_apart.zone, near.kept_apart.has_riser) == (high, True)  # not the lower cube
    assert near.kept_apart.gap_m == pytest.approx(5e-3, rel=0.01)
    assert near.kept_apart.place_m == pytest.approx((0.02, 0.02, 0.0875), abs=H)
    (warning,) = near.warnings
    assert warning.quantity == FEEDING_UNFED_ZONE_QUANTITY
    assert f"the body of riser zone {high} is 5 mm away" in warning.message
    far = feeding.route(low)
    assert far is not None
    assert far.kept_apart is not None
    assert (far.kept_apart.zone, far.kept_apart.has_riser) == (middle, False)
    assert f"zone {middle}, without a riser, is 5 mm away" in far.warnings[0].message
    assert far.to_provenance()["kept_apart"] == far.kept_apart.to_provenance()
    _assert_same_numbers(feeding, _without_gaps(analysis, (high,)))


def test_a_far_body_is_not_named() -> None:
    """9 mm are more than two voxel edges."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),), (((0.0, 0.0, 0.049), (0.04, 0.04, 0.089)),)
    )
    (route,) = feeding_routes(analysis, [1]).routes
    assert route.kept_apart is None
    assert route.warnings[0].message.endswith("it is not fed")


def test_each_gap_of_a_route_is_given_once_and_in_order() -> None:
    """The contact of one gap can lie at a neck and in the zones next to it: the neck is given."""

    def gap(zones: tuple[int, ...], x: float) -> RouteGap:
        return RouteGap(zones, 2e-4, (x, 0.0, 0.0))

    gaps_at = {
        (3,): (gap((3,), 1.0),),
        (3, 2): (gap((3, 2), 1.0),),
        (2,): (gap((2,), 1.0), gap((2,), 2.0)),
        (1,): (gap((1,), 2.0),),
        (7,): (gap((7,), 3.0),),
    }
    assert _gaps_along((3, 2, 1), gaps_at) == (gap((3, 2), 1.0), gap((2,), 2.0))
    assert _gaps_along((1,), {}) == ()
