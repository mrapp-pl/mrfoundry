"""Riser proposals on castings of boxes, against values calculated by hand.

Every input is made up for the tests; none is a recommended value. A box of a casting has flat walls
along the grid axes, so its volume and its surface are exact. Where a bar joins two blocks, the
length of the bar that belongs to a zone is taken from the volume of the zone, and its modulus is
then calculated from that length.
"""

from __future__ import annotations

import dataclasses
import math
import re
from typing import Any, cast

import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import FeedingAnalysis, FeedingRoute, NeckCheck, feeding_routes
from mrfoundry.analysis.modulus import (
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
)
from mrfoundry.analysis.zone_block import ZONE_BLOCK_MODULUS_QUANTITY
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import AnalysisWarning
from mrfoundry.rules.riser import CylindricalRiser, FeedVolumeCheck
from mrfoundry.workflow import (
    TOO_COARSE_GRID_REASON,
    FeedingZone,
    FeedingZoneAnalysis,
    ProposedRiser,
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
    bottom_cools=True,
    feed_efficiency=SourcedValue(0.2, ("key_efficiency",)),
    shrinkage=SourcedValue(0.05, ("key_shrinkage",)),
)
"""A riser on a neck: its bottom cools, so nothing is corrected for the contact."""
# D = M (4 r + n) / r with r = 1.5 and two cooling end faces: 8 M / 1.5; H = 8 M.
DIAMETER_PER_MODULUS = 8.0 / 1.5
HEIGHT_PER_MODULUS = 8.0
ON_ZONE = dataclasses.replace(INPUTS, bottom_cools=False)
"""A riser that stands on its zone with the whole base: M_R = 1.5 D / 7."""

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


def _size(riser: ProposedRiser) -> tuple[CylindricalRiser, FeedVolumeCheck]:
    assert riser.riser is not None
    assert riser.feed_volume is not None
    return riser.riser, riser.feed_volume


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
    """Cube of 40 mm: M = 40 / 6 mm, with the margin 8 mm, so D = 42.667 mm and H = 64 mm."""
    proposals = propose_risers(_zones(CUBE, 0.004), INPUTS)

    (riser,) = proposals.risers
    assert (riser.zone, riser.fed_zones, riser.sizing_zone) == (1, (1,), 1)
    assert riser.zone_modulus_m == pytest.approx(0.04 / 6.0)
    assert riser.fed_volume_m3 == pytest.approx(64e-6)
    assert riser.required_modulus_m == pytest.approx(0.008)
    assert _size(riser)[0].diameter_m == pytest.approx(0.128 / 3.0)
    assert _size(riser)[0].height_m == pytest.approx(0.064)
    assert _size(riser)[0].modulus_m == pytest.approx(0.008)
    assert _size(riser)[0].volume_m3 == pytest.approx(math.pi / 4.0 * (0.128 / 3.0) ** 2 * 0.064)
    # beta V_C / (eta - beta) = 0.05 x 64 / 0.15 cm3
    assert _size(riser)[1].minimum_riser_volume_m3 == pytest.approx(64e-6 / 3.0)
    assert _size(riser)[1].sufficient
    assert riser.decided_by == "modulus"
    assert riser.carrier_modulus_m == riser.zone_modulus_m
    assert riser.carrier_modulus_with_riser_m is None
    assert riser.source_keys == ("key_margin", "key_ratio", "key_efficiency", "key_shrinkage")
    assert proposals.unfed_zones == ()
    assert proposals.warnings == ()


def test_the_feed_volume_decides_the_size() -> None:
    """eta = 0.055: V_R = 0.05 x 64 / 0.005 = 640 cm3, so D = (4 V / (1.5 pi))^(1/3) = 81.6 mm."""
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(0.055, ("key",)))
    (riser,) = propose_risers(_zones(CUBE, 0.004), inputs).risers

    diameter_m = math.cbrt(4.0 * 640e-6 / (1.5 * math.pi))
    assert riser.decided_by == "feed volume"
    assert _size(riser)[1].sufficient
    assert _size(riser)[0].volume_m3 == pytest.approx(640e-6)
    assert _size(riser)[0].diameter_m == pytest.approx(diameter_m)
    assert _size(riser)[0].height_m == pytest.approx(1.5 * diameter_m)
    assert _size(riser)[0].modulus_m > riser.required_modulus_m
    assert riser.warnings == ()  # not the one about the smaller riser


@pytest.mark.parametrize("efficiency", [0.0500001, 0.051, 0.0537, 0.06, 0.0651, 0.0712])
def test_an_enlarged_riser_passes_the_feed_volume_check(efficiency: float) -> None:
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(efficiency, ("key",)))
    (riser,) = propose_risers(_zones(CUBE, 0.004), inputs).risers

    assert riser.decided_by == "feed volume"
    assert _size(riser)[1].sufficient
    assert _size(riser)[0].volume_m3 == pytest.approx(
        _size(riser)[1].minimum_riser_volume_m3, rel=1e-12
    )


def test_no_riser_volume_is_enough(thin_bar: FeedingZoneAnalysis) -> None:
    inputs = dataclasses.replace(INPUTS, feed_efficiency=SourcedValue(0.05, ("key",)))
    proposals = propose_risers(thin_bar, inputs)

    for riser in proposals.risers:
        assert riser.decided_by == "modulus"
        assert not _size(riser)[1].sufficient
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
    assert _size(riser)[0].diameter_m == pytest.approx(
        DIAMETER_PER_MODULUS * 1.2 * modulus_m, rel=1e-6
    )
    assert _size(riser)[0].height_m == pytest.approx(HEIGHT_PER_MODULUS * 1.2 * modulus_m, rel=1e-6)
    assert _size(riser)[1].minimum_riser_volume_m3 == pytest.approx(volume_m3 / 3.0)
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
        assert _size(riser)[0].diameter_m == pytest.approx(
            DIAMETER_PER_MODULUS * 1.2 * modulus_m, rel=1e-6
        )
        assert _size(riser)[0].height_m == pytest.approx(
            HEIGHT_PER_MODULUS * 1.2 * modulus_m, rel=1e-6
        )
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
    first, second = thin_bar.zones
    part = dataclasses.replace(
        thin_bar.moduli[0], modulus_m=0.02, volume_m3=0.002, cooling_area_m2=0.1
    )
    zones = dataclasses.replace(
        thin_bar, zones=(dataclasses.replace(first, thick_part=part), second)
    )
    riser = propose_risers(zones, INPUTS).risers[0]
    assert riser.zone_modulus_m == 0.02
    assert riser.fed_volume_m3 == first.volume_m3

    # On the zone, the base is taken from the surface of the thick part.
    riser = propose_risers(zones, ON_ZONE).risers[0]
    assert riser.riser is not None
    base_m2 = math.pi / 4.0 * _size(riser)[0].diameter_m ** 2
    assert riser.carrier_modulus_m == 0.02
    assert riser.carrier_modulus_with_riser_m == pytest.approx(0.002 / (0.1 - base_m2))
    assert _size(riser)[0].modulus_m == pytest.approx(1.2 * 0.002 / (0.1 - base_m2))


def test_the_analysis_gives_the_thick_part_of_a_zone_that_warns_about_it() -> None:
    """A cube of 60 mm with a plate of 8 mm all around it."""
    plate: Box = ((-0.04, -0.04, 0.026), (0.1, 0.1, 0.034))
    zones = _zones([((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)), plate], 0.002).zones
    warned = [
        next((w.value for w in z.warnings if w.quantity == ZONE_BLOCK_MODULUS_QUANTITY), None)
        for z in zones
    ]
    assert any(value is not None for value in warned)
    assert [z.thick_part and z.thick_part.modulus_m for z in zones] == warned


def _cube_with_ribs(thickness_m: float) -> FeedingZoneAnalysis:
    """A cube of 60 mm with 20 ribs, each midway between two voxel centers of the 10 mm grid."""
    boxes: list[Box] = [((0.0, 0.0, 0.0), (0.06, 0.06, 0.06))]
    for n in range(1, 6):
        low, high = 0.01 * n - thickness_m / 2, 0.01 * n + thickness_m / 2
        boxes += [
            ((0.06, low, 0.0), (0.09, high, 0.06)),
            ((-0.03, low, 0.0), (0.0, high, 0.06)),
            ((0.0, low, 0.06), (0.06, high, 0.09)),
            ((0.0, low, -0.03), (0.06, high, 0.0)),
        ]
    return _zones(boxes, 0.01)


def test_the_warning_about_unresolved_walls_sizes_the_riser() -> None:
    """The warning names a third of the inscribed radius, more than V/A and than the thick part."""
    analysis = _cube_with_ribs(0.0015)
    (zone,) = analysis.zones
    (walls,) = [w for w in zone.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY]
    assert zone.modulus_m is not None
    assert zone.thick_part is not None
    assert zone.thick_part.modulus_m is not None
    assert walls.value is not None
    assert walls.value == pytest.approx(0.025 / 3.0)
    assert walls.value > zone.thick_part.modulus_m > zone.modulus_m

    (riser,) = propose_risers(analysis, INPUTS).risers
    assert riser.zone_modulus_m == walls.value
    assert riser.fed_volume_m3 == zone.volume_m3
    assert riser.required_modulus_m == pytest.approx(1.2 * walls.value)

    # On the zone, the metal under the base is that of the thick part, not more: its surface on the
    # grid holds the roots of the ribs, so with the modulus of the warning it would be too much.
    (riser,) = propose_risers(analysis, ON_ZONE).risers
    assert riser.riser is not None
    volume_m3 = zone.thick_part.volume_m3
    assert volume_m3 < 0.95 * walls.value * zone.thick_part.cooling_area_m2
    base_m2 = math.pi / 4.0 * riser.riser.diameter_m**2
    with_riser_m = volume_m3 / (volume_m3 / walls.value - base_m2)
    assert riser.carrier_modulus_m == walls.value
    assert riser.carrier_modulus_with_riser_m == pytest.approx(with_riser_m)
    assert riser.riser.modulus_m == pytest.approx(1.2 * with_riser_m)


def _margin(value: float) -> SourcedValue:
    return SourcedValue(value, ("key_margin",))


def _warned(zone: FeedingZone, quantity: str, value: float | None) -> FeedingZone:
    warning = AnalysisWarning(
        code=WarningCode.LOW_CONFIDENCE, quantity=quantity, value=value, message="walls"
    )
    return dataclasses.replace(zone, warnings=(*zone.warnings, warning))


def test_the_modulus_of_the_warning_chooses_the_thickest_zone(
    thin_bar: FeedingZoneAnalysis,
) -> None:
    first, second = thin_bar.zones
    assert first.modulus_m is not None
    value_m = 2.0 * first.modulus_m
    warned = _warned(second, MODULUS_UNRESOLVED_WALLS_QUANTITY, value_m)
    proposals = propose_risers(dataclasses.replace(thin_bar, zones=(first, warned)), INPUTS)
    # The first riser is on zone 2, and the thin bar is the reason for the one on zone 1.
    assert set(propose_risers(thin_bar, INPUTS).blocked_by) == {2}
    assert set(proposals.blocked_by) == {1}
    assert proposals.risers[1].zone_modulus_m == value_m

    # Without a thick part, the metal is that of the zone.
    (riser,) = propose_risers(
        dataclasses.replace(
            thin_bar,
            zones=(first, _warned(second, MODULUS_UNRESOLVED_WALLS_QUANTITY, 0.0105)),
        ),
        dataclasses.replace(ON_ZONE, margin=_margin(1.0)),
        riser_zones=[2],
    ).risers
    assert riser.riser is not None
    base_m2 = math.pi / 4.0 * riser.riser.diameter_m**2
    assert riser.carrier_modulus_with_riser_m == pytest.approx(
        second.volume_m3 / (second.volume_m3 / 0.0105 - base_m2)
    )


@pytest.mark.parametrize(
    ("quantity", "value"),
    [(MODULUS_FOR_RISER_UNKNOWN_QUANTITY, 0.4), (MODULUS_UNRESOLVED_WALLS_QUANTITY, None)],
)
def test_a_zone_without_a_modulus_for_a_riser_gets_no_size(
    thin_bar: FeedingZoneAnalysis, quantity: str, value: float | None
) -> None:
    first, second = thin_bar.zones
    zones = dataclasses.replace(thin_bar, zones=(_warned(first, quantity, value), second))
    proposals = propose_risers(zones, INPUTS)

    assert [riser.zone for riser in proposals.risers] == [2]
    assert proposals.unfed_zones == (1,)
    assert proposals.zones_on_too_coarse_a_grid == (1,)
    with pytest.raises(ValueError, match=f"riser on zone 1 .*{re.escape(TOO_COARSE_GRID_REASON)}"):
        propose_risers(zones, INPUTS, riser_zones=[1])


def test_no_riser_on_a_grid_that_loses_the_ribs() -> None:
    analysis = _cube_with_ribs(0.003)
    (zone,) = analysis.zones
    assert zone.modulus_m is not None  # V/A, far too small for a riser
    assert MODULUS_FOR_RISER_UNKNOWN_QUANTITY in {w.quantity for w in zone.warnings}
    assert zone.thick_part is None
    with pytest.raises(ValueError, match=f"no riser can be .*{re.escape(TOO_COARSE_GRID_REASON)}"):
        propose_risers(analysis, INPUTS)


def _on_the_zone(area_m2: float, modulus_m: float, margin: float = 1.2) -> tuple[float, float]:
    """The roots of 1.5 D / 7 (1 - pi D^2 / (4 A)) = margin M, by bisection."""

    def short(diameter_m: float) -> bool:
        base_m2 = math.pi / 4.0 * diameter_m**2
        return 1.5 * diameter_m / 7.0 * (1.0 - base_m2 / area_m2) < margin * modulus_m

    best_m = math.sqrt(4.0 * area_m2 / (3.0 * math.pi))
    roots = []
    for bad_m in (0.0, 3.0 * best_m):
        good_m = best_m
        for _ in range(100):
            middle_m = 0.5 * (bad_m + good_m)
            bad_m, good_m = (middle_m, good_m) if short(middle_m) else (bad_m, middle_m)
        roots.append(good_m)
    return roots[0], roots[1]


def test_a_riser_on_the_zone_makes_up_for_the_surface_it_covers() -> None:
    """Block of 80 x 80 x 40 mm: V = 256 cm3, A = 256 cm2, M = 10 mm; D is 64.1 mm, not 56 mm."""
    (riser,) = propose_risers(
        _zones([((0.0, 0.0, 0.0), (0.08, 0.08, 0.04))], 0.004), ON_ZONE
    ).risers

    diameter_m, _ = _on_the_zone(0.0256, 0.01)
    with_riser_m = 256e-6 / (0.0256 - math.pi / 4.0 * diameter_m**2)
    assert riser.riser is not None
    assert riser.riser.diameter_m == pytest.approx(diameter_m)
    assert diameter_m == pytest.approx(0.0641, abs=5e-5)
    assert riser.riser.height_m == pytest.approx(1.5 * diameter_m)
    assert riser.carrier_modulus_m == pytest.approx(0.01)
    assert riser.carrier_modulus_with_riser_m == pytest.approx(with_riser_m)
    assert riser.zone_modulus_m == riser.carrier_modulus_with_riser_m
    assert riser.required_modulus_m == pytest.approx(1.2 * with_riser_m)
    assert riser.riser.modulus_m == pytest.approx(riser.required_modulus_m)
    assert (riser.decided_by, riser.no_size) == ("modulus", None)
    assert riser.source_keys == ("key_margin", "key_ratio", "key_efficiency", "key_shrinkage")


@pytest.mark.parametrize("margin", [1.2, 3.0])
def test_a_riser_with_no_cooling_end_face(margin: float) -> None:
    """The riser has D / 4. Block of 80 x 80 x 40 mm: A = 256 cm2, M = 10 mm."""
    zones = _zones([((0.0, 0.0, 0.0), (0.08, 0.08, 0.04))], 0.004)
    inputs = dataclasses.replace(ON_ZONE, top_cools=False, margin=SourcedValue(margin, ("key",)))
    (riser,) = propose_risers(zones, inputs).risers
    if margin > 2.0:
        assert riser.no_size == risers.NoRiserSize()
        return
    size, _ = _size(riser)
    base_m2 = math.pi / 4.0 * size.diameter_m**2
    assert size.diameter_m / 4.0 == pytest.approx(margin * 256e-6 / (0.0256 - base_m2))
    assert size.diameter_m < math.sqrt(4.0 * 0.0256 / (3.0 * math.pi))  # the smaller solution


def test_a_riser_without_a_size_keeps_the_warnings_about_the_inputs() -> None:
    inputs = RiserInputs(
        margin=SourcedValue(2.0, ()),
        margin_basis="modulus",
        chvorinov_exponent=None,
        height_to_diameter=SourcedValue(1.5, ()),
        top_cools=True,
        bottom_cools=False,
        feed_efficiency=SourcedValue(0.2, ()),
        shrinkage=SourcedValue(0.05, ()),
    )
    zones = _zones(CUBE, 0.004)
    missing = ["riser_modulus_margin", "riser_height_to_diameter", "riser_feed_efficiency"]
    (riser,) = propose_risers(zones, inputs).risers
    assert riser.riser is None
    assert [warning.quantity for warning in riser.warnings] == [*missing, "shrinkage"]

    # No riser volume is enough: that holds without a size too.
    inputs = dataclasses.replace(inputs, feed_efficiency=SourcedValue(0.04, ()))
    (riser,) = propose_risers(zones, inputs).risers
    assert [w.quantity for w in riser.warnings].count("riser_feed_volume_ratio") == 1


def test_no_diameter_keeps_the_margin_on_the_zone() -> None:
    """Cube of 40 mm: 1.5 D / 7 (1 - pi D^2 / 4 A) is at most 9.12 mm, or 1.368 times its M."""
    zones = _zones(CUBE, 0.004)
    for margin, sized in ((1.36, True), (1.38, False)):
        inputs = dataclasses.replace(ON_ZONE, margin=SourcedValue(margin, ("key",)))
        (riser,) = propose_risers(zones, inputs).risers
        assert (riser.riser is not None) is sized
        assert (riser.feed_volume is not None) is sized
        assert riser.no_size == (None if sized else risers.NoRiserSize())
        assert riser.fed_zones == (1,)
        if not sized:
            assert riser.carrier_modulus_with_riser_m is None
            assert riser.required_modulus_m == pytest.approx(margin * 0.04 / 6.0)


def test_the_feed_volume_can_ask_for_too_wide_a_base() -> None:
    """The cube allows 44.6 mm to 81.3 mm; 640 cm3 need 81.6 mm, and 400 cm3 need 69.8 mm."""
    zones = _zones(CUBE, 0.004)
    _, largest_m = _on_the_zone(0.0096, 0.04 / 6.0)
    for efficiency, volume_m3 in ((0.055, 640e-6), (0.058, 400e-6)):
        inputs = dataclasses.replace(ON_ZONE, feed_efficiency=SourcedValue(efficiency, ("key",)))
        (riser,) = propose_risers(zones, inputs).risers
        diameter_m = math.cbrt(4.0 * volume_m3 / (1.5 * math.pi))
        assert riser.decided_by == "feed volume"
        if diameter_m > largest_m:
            assert riser.riser is None
            assert riser.no_size is not None
            assert riser.no_size.needed_diameter_m == pytest.approx(diameter_m)
            assert riser.no_size.largest_diameter_m == pytest.approx(largest_m)
        else:
            assert riser.riser is not None
            assert riser.riser.diameter_m == pytest.approx(diameter_m)
            assert riser.riser.modulus_m > riser.required_modulus_m
            with_riser_m = 64e-6 / (0.0096 - math.pi / 4.0 * diameter_m**2)
            assert riser.carrier_modulus_with_riser_m == pytest.approx(with_riser_m)
    assert 0.0698 < largest_m < 0.0816


@pytest.mark.parametrize(("other_m", "sizing"), [(0.0255, 1), (0.027, 2), (0.06, 2)])
def test_only_the_zone_under_the_riser_is_corrected(
    fed_through_the_bar: FeedingZoneAnalysis,
    monkeypatch: pytest.MonkeyPatch,
    other_m: float,
    sizing: int,
) -> None:
    """The 120 mm cube has 21.0 mm alone, 25.5 mm under its riser; the other keeps its own."""
    large, small = fed_through_the_bar.zones
    zones = dataclasses.replace(
        fed_through_the_bar, zones=(large, dataclasses.replace(small, modulus_m=other_m))
    )
    monkeypatch.setattr(risers.NeckModuli, "feeds", property(lambda self: True))
    (riser,) = propose_risers(zones, ON_ZONE, riser_zones=[1]).risers
    assert large.modulus_m is not None
    smallest_m, largest_m = _on_the_zone(large.cooling_area_m2, large.modulus_m)
    needed_m = max(smallest_m, 7.0 / 1.5 * 1.2 * other_m)

    assert riser.fed_zones == (1, 2)
    assert riser.sizing_zone == sizing
    if needed_m > largest_m:
        assert riser.no_size is not None
        assert riser.no_size.needed_diameter_m == pytest.approx(needed_m)
        assert riser.decided_by == "modulus"
        return
    assert riser.riser is not None
    assert riser.riser.diameter_m == pytest.approx(needed_m)
    assert riser.riser.modulus_m == pytest.approx(riser.required_modulus_m)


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
