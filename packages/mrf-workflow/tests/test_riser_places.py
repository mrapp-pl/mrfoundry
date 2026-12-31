"""Places of the risers on simple castings, against positions calculated by hand."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.core.risers import RiserPlacement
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
    overlapping_risers,
    place_risers,
    propose_risers,
    riser_spec,
    riser_specs,
    risers_below_the_top,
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
    assert place.placement.base_m == pytest.approx((0.1, 0.1, 0.08))
    assert (place.placement.axis, place.offset_m) == (UP.up, 0.0)


@pytest.mark.parametrize(
    ("hot_spot_m", "base_m"),
    [((0.02, 0.1, 0.04), (0.05, 0.1)), ((0.19, 0.03, 0.04), (0.15, 0.05))],
)
def test_the_base_moves_until_it_lies_on_the_face(
    hot_spot_m: tuple[float, float, float], base_m: tuple[float, float]
) -> None:
    place = _place([PLATE], 0.1, hot_spot_m)
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((*base_m, 0.08), abs=8e-4)
    assert place.height_m == pytest.approx(0.04)
    assert place.offset_m == pytest.approx(math.dist(base_m, hot_spot_m[:2]), abs=8e-4)


def test_a_rib_and_a_boss_are_kept_clear() -> None:
    # A rib of 10 mm at x = 90 to 100 mm: the closest base of 60 mm touches its near side.
    rib: Box = ((0.09, 0.0, 0.08), (0.1, 0.2, 0.09))
    place = _place([PLATE, rib], 0.06, (0.096, 0.1, 0.04))
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.13, 0.1, 0.08), abs=8e-4)
    # The free strips are 90 mm and 100 mm wide.
    place = _place([PLATE, rib], 0.12)
    assert isinstance(place, NoRiserPlace)
    assert place.reason == "too wide"
    assert place.largest_diameter_m == pytest.approx(0.1, rel=8e-3)


def test_the_top_of_the_boss_is_a_face_too() -> None:
    boss: Box = ((0.06, 0.06, 0.08), (0.14, 0.14, 0.1))
    place = _place([PLATE, boss], 0.08)
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.1, 0.1, 0.1), abs=8e-4)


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
    assert place.placement.base_m == pytest.approx((0.14, 0.1, 0.08), abs=8e-4)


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
    assert wide.largest_diameter_m == pytest.approx(0.1, rel=8e-3)
    assert isinstance(narrow, RiserPlace)
    assert narrow.placement.base_m == pytest.approx((0.23, 0.05, 0.08), abs=1e-3)

    # With the hot spot of zone 2 the base for zone 1 still stands on the large cube.
    moved = _with(proposals, {1: 0.05, 2: 0.05}, second.position_m)
    place = place_risers(zones, mesh, moved, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.075, second.position_m[1], 0.1), abs=1e-3)


def test_the_whole_base_stands_on_the_zone_of_the_riser() -> None:
    """The metal of the plate belongs to another zone from x = 100 mm on."""
    mesh = _casting([PLATE])
    zones = _zones(mesh)
    spots = zones.hot_spots
    x_m = spots.field.grid.centers_m(0)[:, None, None]
    halves = np.where(spots.zones > 0, np.where(x_m < 0.1, 1, 2), 0).astype(np.int32)
    divided = dataclasses.replace(zones, hot_spots=dataclasses.replace(spots, zones=halves))
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.06}, (0.09, 0.1, 0.04))
    place = place_risers(divided, mesh, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.07, 0.1, 0.08), abs=2.4e-3)  # half a voxel


def test_a_small_base_does_not_stand_under_an_arm() -> None:
    # The arm covers x < 100 mm; a base of 30 mm would fit between its edges.
    arm: list[Box] = [
        ((0.0, 0.0, 0.08), (0.02, 0.2, 0.18)),
        ((0.0, 0.0, 0.18), (0.1, 0.2, 0.2)),
    ]
    mesh = _casting([PLATE, *arm])
    zones = _zones(mesh)
    proposals = propose_risers(zones, INPUTS, riser_zones=[1])
    place = place_risers(zones, mesh, _with(proposals, {1: 0.03}, (0.06, 0.1, 0.04)), UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.115, 0.1, 0.08), abs=8e-4)


def test_a_wall_thinner_than_a_cell_is_kept_clear() -> None:
    fin: Box = ((0.0901, 0.0, 0.08), (0.09011, 0.2, 0.09))
    mesh = _casting([PLATE, fin])
    zones = _zones(_casting([PLATE]))
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.06}, (0.1, 0.1, 0.04))
    place = place_risers(zones, mesh, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m == pytest.approx((0.12011, 0.1, 0.08), abs=8e-4)


@pytest.mark.parametrize("tip_down", [False, True])
def test_a_body_with_faces_through_the_plane_is_kept_clear(tip_down: bool) -> None:
    """A pyramid sunk in the plate; at the face of the plate it is 40 mm wide."""
    corners = np.array([(-0.04, -0.04), (0.04, -0.04), (0.04, 0.04), (-0.04, 0.04)]) + 0.1
    base_m, tip_m = (0.11, 0.05) if tip_down else (0.05, 0.11)
    points = np.vstack([np.column_stack([corners, np.full(4, base_m)]), [0.1, 0.1, tip_m]])
    faces = np.array([[0, 2, 1], [0, 3, 2], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    plate = _casting([PLATE])
    zones = _zones(plate)
    mesh = SurfaceMesh.from_arrays(
        np.vstack([plate.vertices_m, points]),
        np.vstack([plate.faces, (faces[:, ::-1] if tip_down else faces) + len(plate.vertices_m)]),
        merge_vertices=False,
    )
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.06}, (0.11, 0.1, 0.04))
    place = place_risers(zones, mesh, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    # Seen from above, the pyramid on its tip is 80 mm wide.
    x_m = 0.17 if tip_down else 0.15
    assert place.placement.base_m == pytest.approx((x_m, 0.1, 0.08), abs=8e-4)


def test_seams_between_touching_bodies_do_not_limit_the_base() -> None:
    """The plate as four strips of 50 mm that touch, each a closed body."""
    strips = [_casting([((x, 0.0, 0.0), (x + 0.05, 0.2, 0.08))]) for x in (0.0, 0.05, 0.1, 0.15)]
    points = np.concatenate([strip.vertices_m for strip in strips])
    faces = np.concatenate([strip.faces + 8 * n for n, strip in enumerate(strips)])
    mesh = SurfaceMesh.from_arrays(points, faces, merge_vertices=False)
    zones = _zones(mesh)
    assert len(zones.zones) == 1
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.12}, (0.1, 0.1, 0.04))
    place = place_risers(zones, mesh, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.offset_m == 0.0


def test_a_seam_with_rounded_corners_does_not_limit_the_base() -> None:
    """Two halves that touch, turned in plan, in the single precision of an STL file. The corners on
    the seam differ, so that rounding opens gaps between the halves."""
    seam_y = np.linspace(0.2, 0.0, 9)
    outlines = [
        np.array([(0.0, 0.0), (0.1, 0.0), (0.1, 0.2), (0.0, 0.2)]),
        np.array([(0.2, 0.0), (0.2, 0.2), *((0.1, y) for y in seam_y)]),
    ]
    points, faces, count = [], [], 0
    for outline in outlines:
        n = len(outline)
        for z in (0.0, 0.08):
            points.append(np.column_stack([outline, np.full(n, z)]))
        for k in range(1, n - 1):
            faces += [
                (count, count + k + 1, count + k),
                (count + n, count + n + k, count + n + k + 1),
            ]
        for k in range(n):
            a, b = count + k, count + (k + 1) % n
            faces += [(a, b, b + n), (a, b + n, a + n)]
        count += 2 * n
    for angle in np.linspace(0.1, 1.4, 6):
        cos, sin = math.cos(angle), math.sin(angle)
        turn = np.array([(cos, -sin, 0.0), (sin, cos, 0.0), (0.0, 0.0, 1.0)])
        shift = np.array([4.88, 4.93, 0.0])
        turned = (np.concatenate(points) @ turn.T + shift).astype(np.float32).astype(np.float64)
        mesh = SurfaceMesh.from_arrays(turned, np.array(faces), merge_vertices=False)
        zones = _zones(mesh)
        x, y, z = turn @ (0.1, 0.1, 0.04) + shift
        proposals = _with(propose_risers(zones, INPUTS), {1: 0.12}, (x, y, z))
        place = place_risers(zones, mesh, proposals, UP)[1]
        assert isinstance(place, RiserPlace)
        assert place.offset_m == 0.0


def test_the_place_closest_in_space_is_taken() -> None:
    """A block stands on the plate: its top is 100 mm above the hot spot, the plate 40 mm."""
    mesh = _casting([PLATE, ((0.0, 0.0, 0.08), (0.1, 0.2, 0.14))])
    zones = _zones(mesh)
    proposals = propose_risers(zones, INPUTS, riser_zones=[1])
    for x_m, base_m in ((0.016, (0.016, 0.1, 0.14)), (0.05, (0.115, 0.1, 0.08))):
        place = place_risers(zones, mesh, _with(proposals, {1: 0.03}, (x_m, 0.1, 0.04)), UP)[1]
        assert isinstance(place, RiserPlace)
        assert place.placement.base_m == pytest.approx(base_m, abs=8e-4)


def test_a_triangle_without_an_area_does_not_limit_the_base() -> None:
    """A corner on the diagonal of the top face, with the triangle that closes the seam."""
    mesh = _casting([PLATE])
    top = np.all(mesh.triangles_m[:, :, 2] == 0.08, axis=1)
    first, second = mesh.faces[top]
    a, b = np.intersect1d(first, second)
    middle = len(mesh.vertices_m)
    points = np.vstack([mesh.vertices_m, 0.5 * (mesh.vertices_m[a] + mesh.vertices_m[b])])
    n = next(n for n in range(3) if first[n] not in (a, b))
    corner, start, end = np.roll(first, -n)
    split = [[corner, start, middle], [corner, middle, end], [middle, start, end]]
    faces = np.vstack([mesh.faces[~top], [second], split])
    capped = SurfaceMesh.from_arrays(points, faces, merge_vertices=False)
    assert capped.is_watertight
    zones = _zones(mesh)
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.12}, (0.1, 0.1, 0.04))
    place = place_risers(zones, capped, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    assert place.offset_m == 0.0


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
    assert place.placement.axis == up.up
    assert place.placement.base_m == pytest.approx(
        tuple(turn @ np.array([0.05, 0.1, 0.08])), abs=8e-4
    )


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


def test_the_spec_of_a_placed_riser() -> None:
    mesh = _casting([PLATE])
    zones = _zones(mesh)
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.06}, (0.1, 0.1, 0.04))
    place = place_risers(zones, mesh, proposals, UP)[1]
    assert isinstance(place, RiserPlace)
    (riser,) = proposals.risers
    assert riser.riser is not None
    spec = riser_spec(riser, place, "blind")
    assert (spec.id, spec.kind) == ("zone_1", "blind")
    assert spec.dimensions.body_d_m == 0.06
    assert spec.dimensions.body_h_m == riser.riser.height_m
    assert spec.dimensions.neck is None
    assert spec.placement == place.placement
    assert spec.sources == ()
    with pytest.raises(ValueError, match="zone 1 has no size"):
        riser_spec(dataclasses.replace(riser, riser=None), place, "open")


def test_the_specs_hold_the_placed_risers_only() -> None:
    mesh = _casting(THIN_BAR)
    zones = _zones(mesh, 0.0025)
    proposals = _with(propose_risers(zones, INPUTS), {1: 0.2, 2: 0.04})
    places = place_risers(zones, mesh, proposals, UP)
    assert isinstance(places[1], NoRiserPlace)
    assert isinstance(places[2], RiserPlace)
    assert riser_specs(proposals, places, "open") == (
        riser_spec(proposals.risers[1], places[2], "open"),
    )


@pytest.mark.parametrize(
    ("beside_m", "rise_m", "overlap"),
    [
        (0.049, 0.0, True),
        (0.051, 0.0, False),  # radii of 20 mm and 30 mm
        (0.01, 0.059, True),  # the first riser is 60 mm high
        (0.01, 0.061, False),
        (0.01, -0.089, True),  # the second one 90 mm
        (0.01, -0.091, False),
    ],
)
def test_risers_that_share_a_volume(beside_m: float, rise_m: float, overlap: bool) -> None:
    mesh = _casting(THIN_BAR)
    proposals = _with(propose_risers(_zones(mesh, 0.0025), INPUTS), {1: 0.04, 2: 0.06})
    heights_m = {1: 0.06, 2: 0.09}

    def with_height(riser: ProposedRiser) -> ProposedRiser:
        assert riser.riser is not None
        size = riser.riser.model_copy(update={"height_m": heights_m[riser.zone]})
        return dataclasses.replace(riser, riser=size)

    proposals = dataclasses.replace(
        proposals, risers=tuple(with_height(riser) for riser in proposals.risers)
    )
    # The axis is oblique, so that the distances are not those along the coordinates.
    axis = np.array([0.0, 0.6, 0.8])
    across = np.array([0.0, 0.8, -0.6])
    base = np.array([0.3, 0.2, 0.1])

    def place(point: np.ndarray) -> RiserPlace:
        x, y, z = (float(value) for value in point)
        placement = RiserPlacement(base_m=(x, y, z), axis=(0.0, 0.6, 0.8))
        return RiserPlace(placement, offset_m=0.0, height_m=0.0)

    places = {1: place(base), 2: place(base + beside_m * across + rise_m * axis)}
    assert overlapping_risers(proposals, places) == (((1, 2),) if overlap else ())
    assert overlapping_risers(proposals, {1: places[1], 2: NoRiserPlace("no flat face")}) == ()


@pytest.mark.parametrize(("wall_m", "below"), [(0.169, False), (0.171, True)])
def test_a_riser_that_ends_below_the_casting(wall_m: float, below: bool) -> None:
    mesh = _casting([PLATE, ((0.2, 0.0, 0.0), (0.21, 0.2, wall_m))])
    zones = _zones(mesh)
    proposals = _with(propose_risers(zones, INPUTS, riser_zones=[1]), {1: 0.06}, (0.1, 0.1, 0.04))
    (riser,) = proposals.risers
    assert riser.riser is not None
    # On the plate, 80 mm high, a riser of 90 mm ends at 170 mm.
    size = riser.riser.model_copy(update={"height_m": 0.09})
    proposals = dataclasses.replace(proposals, risers=(dataclasses.replace(riser, riser=size),))
    places = place_risers(zones, mesh, proposals, UP)
    place = places[1]
    assert isinstance(place, RiserPlace)
    assert place.placement.base_m[2] == pytest.approx(0.08)
    assert risers_below_the_top(proposals, places, mesh) == ((1,) if below else ())
