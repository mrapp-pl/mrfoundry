"""Riser proposals on castings of boxes, against values calculated by hand.

Every input is made up for the tests; none is a recommended value. A box of a casting has flat walls
along the grid axes, so its volume and its surface are exact. Where a bar joins two blocks, the
length of the bar that belongs to a zone is taken from the volume of the zone, and its modulus is
then calculated from that length.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any, cast

import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, NeckCheck, feeding_routes
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import (
    FeedingZoneAnalysis,
    RiserInputs,
    SourcedValue,
    analyze_hot_spots,
    propose_risers,
    risers,
)

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

INPUTS = RiserInputs(
    margin=SourcedValue(1.2, ("key_margin",)),
    margin_basis="modulus",
    chvorinov_exponent=None,
    height_to_diameter=SourcedValue(1.5, ("key_ratio",)),
    top_cools=True,
    bottom_cools=False,
    feed_efficiency=SourcedValue(0.2, ("key_efficiency",)),
    shrinkage=SourcedValue(0.05, ("key_shrinkage",)),
)
# D = M (4 r + n) / r with r = 1.5 and one cooling end face: 7 M / 1.5; H = 7 M.
DIAMETER_PER_MODULUS = 7.0 / 1.5
HEIGHT_PER_MODULUS = 7.0

CUBE: list[Box] = [((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))]
# Cubes of 120 mm and 80 mm joined by a bar of 72 mm x 72 mm x 60 mm. The bar as a round one has
# a modulus of 36 / 2 = 18 mm, more than the 80 mm cube: it feeds the cube.
FED_THROUGH_THE_BAR: list[Box] = [
    ((0.0, 0.0, 0.0), (0.12, 0.12, 0.12)),
    ((0.12, 0.024, 0.024), (0.18, 0.096, 0.096)),
    ((0.18, 0.02, 0.02), (0.26, 0.1, 0.1)),
]
# Cubes of 100 mm and 60 mm joined by a bar of 20 mm x 20 mm x 100 mm, with a modulus of 5 mm.
THIN_BAR: list[Box] = [
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
]


def _zones(boxes: list[Box], spacing_m: float) -> FeedingZoneAnalysis:
    solid = t0.boxes_union_mesh(boxes)
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    return analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, spacing_m)), mesh)


def _cube_with_bar_modulus_m(edge_m: float, bar_m: float, volume_m3: float) -> float:
    """``V / A`` of a cube with the length of a square bar that makes up the rest of the volume."""
    length_m = (volume_m3 - edge_m**3) / bar_m**2
    area_m2 = 6.0 * edge_m**2 - bar_m**2 + 4.0 * bar_m * length_m
    return volume_m3 / area_m2


@pytest.fixture(scope="module")
def fed_through_the_bar() -> FeedingZoneAnalysis:
    return _zones(FED_THROUGH_THE_BAR, 0.002)


@pytest.fixture(scope="module")
def thin_bar() -> FeedingZoneAnalysis:
    return _zones(THIN_BAR, 0.0025)


def test_one_zone_gets_the_riser_calculated_by_hand() -> None:
    """Cube of 40 mm: M = 40 / 6 mm, with the margin 8 mm, so D = 37.333 mm and H = 56 mm."""
    proposals = propose_risers(_zones(CUBE, 0.004), INPUTS)

    (riser,) = proposals.risers
    assert (riser.zone, riser.fed_zones, riser.sizing_zone) == (1, (1,), 1)
    assert riser.zone_modulus_m == pytest.approx(0.04 / 6.0)
    assert riser.fed_volume_m3 == pytest.approx(64e-6)
    assert riser.required_modulus_m == pytest.approx(0.008)
    assert riser.riser.diameter_m == pytest.approx(0.112 / 3.0)
    assert riser.riser.height_m == pytest.approx(0.056)
    assert riser.riser.modulus_m == pytest.approx(0.008)
    assert riser.riser.volume_m3 == pytest.approx(math.pi / 4.0 * (0.112 / 3.0) ** 2 * 0.056)
    # beta V_C / (eta - beta) = 0.05 x 64 / 0.15 cm3
    assert riser.feed_volume.minimum_riser_volume_m3 == pytest.approx(64e-6 / 3.0)
    assert riser.feed_volume.sufficient
    assert riser.decided_by == "modulus"
    assert riser.source_keys == ("key_margin", "key_ratio", "key_efficiency", "key_shrinkage")
    assert proposals.unfed_zones == ()
    assert proposals.warnings == ()


def test_the_feed_volume_decides_the_size() -> None:
    """eta = 0.055: V_R = 0.05 x 64 / 0.005 = 640 cm3, so D = (4 V / (1.5 pi))^(1/3) = 81.6 mm."""
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(0.055, ("key",)))
    (riser,) = propose_risers(_zones(CUBE, 0.004), inputs).risers

    diameter_m = math.cbrt(4.0 * 640e-6 / (1.5 * math.pi))
    assert riser.decided_by == "feed volume"
    assert riser.feed_volume.sufficient
    assert riser.riser.volume_m3 == pytest.approx(640e-6)
    assert riser.riser.diameter_m == pytest.approx(diameter_m)
    assert riser.riser.height_m == pytest.approx(1.5 * diameter_m)
    assert riser.riser.modulus_m > riser.required_modulus_m
    assert riser.warnings == ()  # not the one about the smaller riser


@pytest.mark.parametrize("efficiency", [0.0500001, 0.051, 0.0537, 0.06, 0.0651, 0.0712])
def test_an_enlarged_riser_passes_the_feed_volume_check(efficiency: float) -> None:
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(efficiency, ("key",)))
    (riser,) = propose_risers(_zones(CUBE, 0.004), inputs).risers

    assert riser.decided_by == "feed volume"
    assert riser.feed_volume.sufficient
    assert riser.riser.volume_m3 == pytest.approx(
        riser.feed_volume.minimum_riser_volume_m3, rel=1e-12
    )


def test_no_riser_volume_is_enough(thin_bar: FeedingZoneAnalysis) -> None:
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(0.05, ("key",)))
    proposals = propose_risers(thin_bar, inputs)

    for riser in proposals.risers:
        assert riser.decided_by == "modulus"
        assert not riser.feed_volume.sufficient
        (warning,) = riser.warnings
        assert warning.code is WarningCode.OUT_OF_RANGE
        assert warning.message.startswith(f"riser on zone {riser.zone}: the riser can give")
        assert warning in proposals.warnings


def test_a_zone_behind_a_thick_neck_is_fed(fed_through_the_bar: FeedingZoneAnalysis) -> None:
    """One riser for both zones: sized by the larger modulus and fed volume of the casting."""
    proposals = propose_risers(fed_through_the_bar, INPUTS)

    (riser,) = proposals.risers
    assert (riser.zone, riser.fed_zones, riser.sizing_zone) == (1, (1, 2), 1)
    volume_m3 = 0.12**3 + 0.072**2 * 0.06 + 0.08**3
    assert riser.fed_volume_m3 == pytest.approx(volume_m3)
    large, small = fed_through_the_bar.zones
    modulus_m = _cube_with_bar_modulus_m(0.12, 0.072, large.volume_m3)
    assert riser.zone_modulus_m == pytest.approx(modulus_m, rel=1e-6)
    assert _cube_with_bar_modulus_m(0.08, 0.072, small.volume_m3) < 0.018
    assert riser.riser.diameter_m == pytest.approx(DIAMETER_PER_MODULUS * 1.2 * modulus_m, rel=1e-6)
    assert riser.riser.height_m == pytest.approx(HEIGHT_PER_MODULUS * 1.2 * modulus_m, rel=1e-6)
    assert riser.feed_volume.minimum_riser_volume_m3 == pytest.approx(volume_m3 / 3.0)
    assert riser.decided_by == "modulus"
    assert proposals.unfed_zones == ()
    assert proposals.warnings == proposals.routes.warnings
    assert len(proposals.warnings) == 1  # the Heuvers criterion compares radii
    # The half thickness of the bar is 36 mm; the grid can give up to a voxel diagonal less.
    neck = riser.fed_through[2]
    assert (neck.near_zone, neck.far_zone, neck.zone) == (1, 2, 2)
    assert 0.018 - 0.002 * math.sqrt(3.0) / 2.0 <= neck.neck_modulus_m <= 0.018
    assert neck.zone_modulus_m == small.modulus_m
    assert proposals.blocked_by == {}


def test_a_riser_on_the_smaller_zone_is_sized_by_the_larger_one() -> None:
    """A bar of 112 mm (28 mm as a round one) feeds the 120 mm cube from the 116 mm one."""
    boxes: list[Box] = [
        ((0.0, 0.0, 0.0), (0.12, 0.12, 0.12)),
        ((0.12, 0.01, 0.01), (0.18, 0.11, 0.11)),
        ((0.18, 0.002, 0.002), (0.296, 0.118, 0.118)),
    ]
    zones = _zones(boxes, 0.002)
    assert len(zones.zones) == 2
    (riser,) = propose_risers(zones, INPUTS, riser_zones=[2]).risers

    large, small = zones.zones
    assert large.modulus_m is not None
    assert small.modulus_m is not None
    sizing = 1 if large.modulus_m > small.modulus_m else 2
    assert (riser.zone, riser.fed_zones, riser.sizing_zone) == (2, (1, 2), sizing)
    assert riser.zone_modulus_m == max(large.modulus_m, small.modulus_m)


def test_two_zones_with_a_thin_neck_need_two_risers(thin_bar: FeedingZoneAnalysis) -> None:
    proposals = propose_risers(thin_bar, INPUTS)

    assert [riser.zone for riser in proposals.risers] == [1, 2]
    assert proposals.unfed_zones == ()
    assert proposals.warnings == ()
    for riser, zone, edge_m in zip(proposals.risers, thin_bar.zones, (0.1, 0.06), strict=True):
        assert riser.fed_zones == (zone.zone,)
        modulus_m = _cube_with_bar_modulus_m(edge_m, 0.02, zone.volume_m3)
        assert riser.zone_modulus_m == pytest.approx(modulus_m, rel=1e-6)
        assert riser.riser.diameter_m == pytest.approx(
            DIAMETER_PER_MODULUS * 1.2 * modulus_m, rel=1e-6
        )
        assert riser.riser.height_m == pytest.approx(HEIGHT_PER_MODULUS * 1.2 * modulus_m, rel=1e-6)
        assert riser.fed_volume_m3 == zone.volume_m3
        assert riser.position_m == zone.position_m
        assert riser.fed_through == {}
    neck = proposals.blocked_by[2]  # the first riser has no such neck
    assert list(proposals.blocked_by) == [2]
    assert (neck.near_zone, neck.far_zone, neck.zone) == (1, 2, 2)
    assert neck.neck_modulus_m <= 0.005  # the round bar in the 20 mm bar
    assert neck.zone_modulus_m == thin_bar.zones[1].modulus_m


def test_separate_bodies_have_a_riser_each() -> None:
    boxes: list[Box] = [CUBE[0], ((0.06, 0.0, 0.0), (0.09, 0.03, 0.03))]
    proposals = propose_risers(_zones(boxes, 0.0025), INPUTS)

    assert [riser.fed_zones for riser in proposals.risers] == [(1,), (2,)]
    assert proposals.risers[1].zone_modulus_m == pytest.approx(0.005)


def test_chosen_zones_leave_the_others_without_feed(thin_bar: FeedingZoneAnalysis) -> None:
    proposals = propose_risers(thin_bar, INPUTS, riser_zones=[2])

    assert [riser.zone for riser in proposals.risers] == [2]
    assert proposals.risers[0].fed_zones == (2,)
    assert proposals.unfed_zones == (1,)
    assert proposals.blocked_by[1].zone == 1
    assert any("zone 1 has no riser" in warning.message for warning in proposals.warnings)


def test_the_thick_part_of_a_zone_sizes_its_riser(thin_bar: FeedingZoneAnalysis) -> None:
    """The modulus of the thick part, but the volume of the whole zone."""
    warning = AnalysisWarning(
        code="out_of_range", message="thick part", quantity=ZONE_BLOCK_MODULUS_QUANTITY, value=0.02
    )
    first, second = thin_bar.zones
    zones = dataclasses.replace(
        thin_bar, zones=(dataclasses.replace(first, warnings=(warning,)), second)
    )
    riser = propose_risers(zones, INPUTS).risers[0]

    assert riser.zone_modulus_m == 0.02
    assert riser.fed_volume_m3 == first.volume_m3


def test_a_zone_without_a_modulus_is_listed_as_not_fed(thin_bar: FeedingZoneAnalysis) -> None:
    first, second = thin_bar.zones
    zones = dataclasses.replace(
        thin_bar, zones=(first, dataclasses.replace(second, modulus_m=None))
    )
    proposals = propose_risers(zones, INPUTS)

    assert [riser.zone for riser in proposals.risers] == [1]
    assert proposals.unfed_zones == (2,)
    with pytest.raises(ValueError, match="zone 2 has no modulus"):
        propose_risers(zones, INPUTS, riser_zones=[2])
    none = dataclasses.replace(
        zones, zones=tuple(dataclasses.replace(zone, modulus_m=None) for zone in zones.zones)
    )
    with pytest.raises(ValueError, match="no feeding zone has a modulus"):
        propose_risers(none, INPUTS)


def test_the_margin_on_the_time_and_missing_sources(thin_bar: FeedingZoneAnalysis) -> None:
    """Four times the time with the exponent 2 is twice the modulus."""
    inputs = dataclasses.replace(
        INPUTS,
        margin=SourcedValue(4.0, ()),
        margin_basis="time",
        chvorinov_exponent=SourcedValue(2.0, ()),
    )
    proposals = propose_risers(thin_bar, inputs)

    for riser in proposals.risers:
        assert riser.required_modulus_m == pytest.approx(2.0 * riser.zone_modulus_m)
    missing = [w.quantity for w in proposals.warnings if w.code is WarningCode.MISSING_SOURCE]
    assert missing == ["riser_time_margin", "chvorinov_exponent"]  # once, not once per riser


def test_riser_zones_that_are_not_valid(thin_bar: FeedingZoneAnalysis) -> None:
    with pytest.raises(ValueError, match="riser_zones is empty"):
        propose_risers(thin_bar, INPUTS, riser_zones=[])
    with pytest.raises(ValueError, match="3"):
        propose_risers(thin_bar, INPUTS, riser_zones=[3])


@pytest.mark.parametrize(
    ("uncertainty_m", "count"), [(0.0, 1), (0.0039, 1), (0.0041, 2), (0.036, 2), (None, 2)]
)
def test_an_uncertain_neck_counts_with_its_smallest_radius(
    fed_through_the_bar: FeedingZoneAnalysis,
    monkeypatch: pytest.MonkeyPatch,
    uncertainty_m: float | None,
    count: int,
) -> None:
    """A neck of 36 mm behind which a zone with a modulus of 16 mm lies: 32 mm is the limit."""
    large, small = fed_through_the_bar.zones
    zones = dataclasses.replace(
        fed_through_the_bar, zones=(large, dataclasses.replace(small, modulus_m=0.016))
    )

    def with_uncertainty(*args: Any, **kwargs: Any) -> FeedingAnalysis:
        routes = feeding_routes(*args, **kwargs)
        return dataclasses.replace(
            routes,
            routes=tuple(
                dataclasses.replace(
                    route,
                    necks=tuple(
                        dataclasses.replace(
                            neck, neck_radius_m=0.036, neck_radius_uncertainty_m=uncertainty_m
                        )
                        for neck in route.necks
                    ),
                )
                for route in routes.routes
            ),
        )

    monkeypatch.setattr("mrfoundry.workflow.risers.feeding_routes", with_uncertainty)
    proposals = propose_risers(zones, INPUTS)
    assert len(proposals.risers) == count
    if uncertainty_m is None:
        neck = proposals.blocked_by[2]
        assert not neck.bound_known
        assert neck.neck_modulus_m == pytest.approx(0.018)  # as measured, not 0


def test_the_neck_closest_to_blocking_a_fed_zone_is_named() -> None:
    """Ratios of 0.021 / 0.02 and 0.0205 / 0.01: the neck with the larger modulus is closer."""
    modulus_m = {1: 0.03, 2: 0.02, 3: 0.01}
    necks = risers._neck_moduli(_route((3, 2, 1), (0.041, 0.042)), modulus_m)
    assert all(neck.feeds for neck in necks)
    assert risers._closest(necks) is necks[1]


def _route(zones: tuple[int, ...], radii_m: tuple[float, ...], **more: Any) -> FeedingRoute:
    """A route from the first zone to a riser on the last one, with necks of exact radii."""
    return FeedingRoute(
        zone=zones[0],
        riser_zone=zones[-1],
        zones=zones,
        necks=tuple(
            NeckCheck(
                near_zone=near,
                far_zone=far,
                neck_radius_m=radius_m,
                near_index=(0, 0, 0),
                far_index=(0, 0, 1),
                position_m=(0.0, 0.0, 0.0),
                far_peak_zone=far,
                far_peak_radius_m=radius_m,
                deficit_m=0.0,
                neck_radius_uncertainty_m=0.0,
            )
            for far, near, radius_m in zip(zones[:-1], zones[1:], radii_m, strict=True)
        ),
        bottleneck_radius_m=min(radii_m),
        max_deficit_m=0.0,
        inversion=None,
        inversion_m=0.0,
        warnings=(),
        **more,
    )


def _routes(route: FeedingRoute) -> FeedingAnalysis:
    return FeedingAnalysis(
        analysis=cast(Any, None),
        riser_zones=(1,),
        routes=(route,),
        inversion_tolerance_m=0.0,
        warnings=(),
    )


@pytest.mark.parametrize(
    ("moduli_m", "radii_m", "blocking"),
    [
        # Zone 3 to zone 2 to the riser on zone 1; a neck of radius r has the modulus r / 2.
        ((0.02, 0.01, 0.01), (0.020, 0.020), None),
        ((0.02, 0.01, 0.01), (0.019, 0.020), (2, 3, 3)),
        ((0.02, 0.01, 0.01), (0.020, 0.019), (1, 2, 3)),  # the second neck counts too
        ((0.02, 0.008, 0.01), (0.020, 0.018), (1, 2, 3)),  # for zone 3, not only for zone 2
        ((0.02, 0.012, 0.01), (0.020, 0.022), (1, 2, 2)),  # and for the thicker zone on the way
        ((0.02, 0.012, 0.01), (0.020, 0.024), None),
        ((0.02, 0.01, 0.01), (0.010, 0.010), (2, 3, 3)),  # the first of two
    ],
)
def test_every_neck_must_outlast_all_zones_behind_it(
    moduli_m: tuple[float, float, float],
    radii_m: tuple[float, float],
    blocking: tuple[int, int, int] | None,
) -> None:
    modulus_m = dict(enumerate(moduli_m, start=1))
    routes = _routes(_route((3, 2, 1), radii_m))

    assert (3 in risers._feeders(routes, modulus_m)) == (blocking is None)
    neck = risers._blocking_necks(routes, modulus_m).get(3)
    assert (None if neck is None else (neck.near_zone, neck.far_zone, neck.zone)) == blocking


def test_a_riser_does_not_feed_across_a_gap() -> None:
    """The same route with and without a gap; a gap is not the fault of a neck."""
    route = _route((2, 1), (0.05,))
    across = dataclasses.replace(route, gaps=(cast(Any, object()),))
    modulus_m = {1: 0.02, 2: 0.01}
    for given, fed in ((route, True), (across, False)):
        routes = _routes(given)
        assert (2 in risers._feeders(routes, modulus_m)) is fed
        assert risers._blocking_necks(routes, modulus_m) == {}
    thin = dataclasses.replace(across, necks=_route((2, 1), (0.001,)).necks)
    assert risers._blocking_necks(_routes(thin), modulus_m) == {}  # the gap is the reason
