"""Places of the risers on simple castings, against positions calculated by hand."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow import (
    FeedingZoneAnalysis,
    NoRiserPlace,
    NoRiserSize,
    ProposedRiser,
    RiserInputs,
    RiserPlace,
    RiserProposals,
    SourcedValue,
    analyze_hot_spots,
    place_risers,
    propose_risers,
)

Box = tuple[tuple[float, float, float], tuple[float, float, float]]
UP = MoldOrientation.from_axis("+z")
INPUTS = RiserInputs(
    margin=SourcedValue(1.0, ()),
    margin_basis="modulus",
    chvorinov_exponent=None,
    height_to_diameter=SourcedValue(1.5, ()),
    top_cools=True,
    bottom_cools=False,
    feed_efficiency=SourcedValue(0.2, ()),
    shrinkage=SourcedValue(0.0, ()),
)
PLATE: Box = ((0.0, 0.0, 0.0), (0.2, 0.2, 0.08))
THIN_BAR: list[Box] = [
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
]


def _casting(boxes: list[Box], turn: np.ndarray | None = None) -> SurfaceMesh:
    solid = t0.boxes_union_mesh(boxes)
    points = solid.vertices if turn is None else solid.vertices @ turn.T
    return SurfaceMesh.from_arrays(points, solid.faces, merge_vertices=False)


def _zones(mesh: SurfaceMesh, spacing_m: float = 0.004) -> FeedingZoneAnalysis:
    return analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, spacing_m)), mesh)


def _with(
    proposals: RiserProposals,
    diameters_m: dict[int, float],
    hot_spot_m: tuple[float, float, float] | None = None,
) -> RiserProposals:
    """The risers with other diameters, and with the hot spot moved."""

    def changed(riser: ProposedRiser) -> ProposedRiser:
        assert riser.riser is not None
        size = riser.riser.model_copy(update={"diameter_m": diameters_m[riser.zone]})
        position_m = riser.position_m if hot_spot_m is None else hot_spot_m
        return dataclasses.replace(riser, riser=size, position_m=position_m)

    return dataclasses.replace(proposals, risers=tuple(changed(r) for r in proposals.risers))


def _place(
    boxes: list[Box], diameter_m: float, hot_spot_m: tuple[float, float, float] = (0.1, 0.1, 0.04)
) -> RiserPlace | NoRiserPlace:
    """The place of a riser on a casting with one zone."""
    mesh = _casting(boxes)
    zones = _zones(mesh)
    proposals = propose_risers(zones, INPUTS)
    assert len(proposals.risers) == 1
    ((_, place),) = place_risers(
        zones, mesh, _with(proposals, {1: diameter_m}, hot_spot_m), UP
    ).items()
    return place


def test_a_riser_stands_over_the_hot_spot() -> None:
    place = _place([PLATE], 0.12)
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((0.1, 0.1, 0.08))
    assert (place.axis, place.offset_m) == (UP.up, 0.0)


@pytest.mark.parametrize(
    ("hot_spot_m", "base_m"),
    [((0.02, 0.1, 0.04), (0.05, 0.1)), ((0.19, 0.03, 0.04), (0.15, 0.05))],
)
def test_the_base_moves_until_it_lies_on_the_face(
    hot_spot_m: tuple[float, float, float], base_m: tuple[float, float]
) -> None:
    place = _place([PLATE], 0.1, hot_spot_m)
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((*base_m, 0.08), abs=2e-4)
    assert place.offset_m == pytest.approx(math.dist(base_m, hot_spot_m[:2]), abs=2e-4)


def test_a_rib_and_a_boss_are_kept_clear() -> None:
    # A rib of 10 mm at x = 90 to 100 mm: the closest base of 60 mm touches its near side.
    rib: Box = ((0.09, 0.0, 0.08), (0.1, 0.2, 0.09))
    place = _place([PLATE, rib], 0.06, (0.096, 0.1, 0.04))
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((0.13, 0.1, 0.08), abs=2e-4)
    # The free strips are 90 mm and 100 mm wide.
    place = _place([PLATE, rib], 0.12)
    assert isinstance(place, NoRiserPlace)
    assert place.reason == "too wide"
    assert place.largest_diameter_m == pytest.approx(0.1, rel=2e-3)


def test_the_top_of_the_boss_is_a_face_too() -> None:
    boss: Box = ((0.06, 0.06, 0.08), (0.14, 0.14, 0.1))
    place = _place([PLATE, boss], 0.08)
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((0.1, 0.1, 0.1), abs=2e-4)


def test_nothing_may_be_above_the_base() -> None:
    # An arm 100 mm above the plate covers its half with x < 100 mm.
    arm: list[Box] = [
        ((0.0, 0.0, 0.08), (0.02, 0.2, 0.18)),
        ((0.0, 0.0, 0.18), (0.1, 0.2, 0.2)),
    ]
    mesh = _casting([PLATE, *arm])
    zones = _zones(mesh)
    proposals = propose_risers(zones, INPUTS, riser_zones=[1])
    place = place_risers(zones, mesh, _with(proposals, {1: 0.08}, (0.08, 0.1, 0.04)), UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((0.14, 0.1, 0.08), abs=2e-4)


def test_each_riser_stands_on_its_own_zone_or_has_a_reason() -> None:
    mesh = _casting(THIN_BAR)
    zones = _zones(mesh, 0.0025)
    proposals = propose_risers(zones, dataclasses.replace(INPUTS, margin=SourcedValue(1.2, ())))
    first, second = proposals.risers
    assert first.riser is not None
    assert first.riser.diameter_m > 0.1  # wider than the cube of 100 mm
    places = place_risers(zones, mesh, proposals, UP)
    wide, narrow = places[1], places[2]
    assert isinstance(wide, NoRiserPlace)
    assert wide.largest_diameter_m == pytest.approx(0.1, rel=2e-3)
    assert isinstance(narrow, RiserPlace)
    assert narrow.base_m == pytest.approx((0.23, 0.05, 0.08), abs=1e-3)

    # With the hot spot of zone 2 the base for zone 1 still stands on the large cube.
    moved = _with(proposals, {1: 0.05, 2: 0.05}, second.position_m)
    place = place_risers(zones, mesh, moved, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.base_m == pytest.approx((0.075, second.position_m[1], 0.1), abs=1e-3)


def test_two_risers_keep_clear_of_each_other() -> None:
    """Two cubes of 60 mm with 20 mm between them, joined by a bar flush with their tops."""
    boxes: list[Box] = [
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.04), (0.08, 0.04, 0.06)),
        ((0.08, 0.0, 0.0), (0.14, 0.06, 0.06)),
    ]
    mesh = _casting(boxes)
    zones = _zones(mesh, 0.002)
    proposals = propose_risers(zones, INPUTS, riser_zones=[1, 2])
    middle = _with(proposals, {1: 0.05, 2: 0.04}, (0.07, 0.03, 0.03))
    first, second = (place_risers(zones, mesh, middle, UP)[zone] for zone in (1, 2))
    assert isinstance(first, RiserPlace)
    assert isinstance(second, RiserPlace)
    assert math.dist(first.base_m[:2], second.base_m[:2]) >= 0.045 - 1e-4


def test_a_turned_casting_gives_the_turned_place() -> None:
    """The mold top along a direction that is no axis of the model."""
    axis = np.array([1.0, 2.0, 2.0]) / 3.0
    turn = np.stack([[2.0, 1.0, -2.0], [-2.0, 2.0, -1.0], [1.0, 2.0, 2.0]]) / 3.0
    turn = turn.T  # the third column is the axis
    mesh = _casting([PLATE], turn)
    zones = _zones(mesh)
    spot = turn @ np.array([0.02, 0.1, 0.04])
    proposals = _with(
        propose_risers(zones, INPUTS), {1: 0.1}, (float(spot[0]), float(spot[1]), float(spot[2]))
    )
    up = MoldOrientation(up=(float(axis[0]), float(axis[1]), float(axis[2])))
    place = place_risers(zones, mesh, proposals, up)[1]
    assert isinstance(place, RiserPlace)
    assert place.axis == up.up
    assert place.base_m == pytest.approx(tuple(turn @ np.array([0.05, 0.1, 0.08])), abs=2e-4)


def test_no_flat_face() -> None:
    solid = t0.boxes_union_mesh([((-0.05, -0.05, -0.05), (0.05, 0.05, 0.05))])
    turn = np.array([[1.0, 0.0, 0.0], [0.0, 0.8, -0.6], [0.0, 0.6, 0.8]])
    mesh = SurfaceMesh.from_arrays(solid.vertices @ turn.T, solid.faces, merge_vertices=False)
    zones = _zones(mesh)
    places = place_risers(zones, mesh, propose_risers(zones, INPUTS), UP)
    assert places == {1: NoRiserPlace("no flat face")}


def test_risers_without_a_place_to_look_for() -> None:
    mesh = _casting([PLATE])
    zones = _zones(mesh)
    on_a_neck = propose_risers(zones, dataclasses.replace(INPUTS, bottom_cools=True))
    assert place_risers(zones, mesh, on_a_neck, UP) == {1: NoRiserPlace("on a neck")}
    (riser,) = propose_risers(zones, INPUTS).risers
    without = dataclasses.replace(
        on_a_neck, risers=(dataclasses.replace(riser, riser=None, no_size=NoRiserSize()),)
    )
    assert place_risers(zones, mesh, without, UP) == {1: NoRiserPlace("no size")}
