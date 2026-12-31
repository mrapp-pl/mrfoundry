"""Feeding routes across a gap that the grid joined, and near bodies that it kept apart (#2681).

All solids are boxes, so the gaps and their places are known. The voxel edge is 4 mm. A gap of
0.2 mm is closed where no voxel center lies in it, as in these models. One of 5 mm always holds a
layer of centers and is below the two voxel edges up to which bodies are near.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.body_gaps import (
    _UNKNOWN,
    RouteGap,
    _body_of,
    _body_of_box,
    body_of_cells,
    kept_apart_neighbors,
    mesh_bodies,
    with_far_risers,
    zone_nearest,
)
from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.feeding import (
    FEEDING_ACROSS_GAP_QUANTITY,
    FEEDING_HEUVERS_DEFICIT_QUANTITY,
    FEEDING_RISER_GAP_QUANTITY,
    FEEDING_UNFED_ZONE_QUANTITY,
    FeedingAnalysis,
    _across_gap_text,
    _gaps_along,
    deficit_error_mm,
    feeding_routes,
)
from mrfoundry.analysis.feeding_convergence import (
    FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY,
    FEEDING_DEFICIT_CHANGE_QUANTITY,
    FEEDING_FED_ON_ONE_GRID_QUANTITY,
    FEEDING_GAP_ON_ONE_GRID_QUANTITY,
    _route_warning,
    compare_feeding_routes,
)
from mrfoundry.analysis.hot_spot_convergence import compare_hot_spots
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.near_bodies import MAX_LISTED_PAIRS, NearBodies, near_bodies
from mrfoundry.project import ProvenanceStep

H = 0.004
Box = tuple[tuple[float, float, float], tuple[float, float, float]]

# A cube of 100 mm and one of 60 mm, joined by a bar of 20 mm x 20 mm.
DUMBBELL: tuple[Box, ...] = (
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)


# The same with a cube of 40 mm behind the second one, on a thinner bar of 12 mm x 12 mm.
CHAIN: tuple[Box, ...] = (
    *DUMBBELL,
    ((0.26, 0.044, 0.044), (0.32, 0.056, 0.056)),
    ((0.32, 0.03, 0.03), (0.36, 0.07, 0.07)),
)


def _mesh(*bodies: tuple[Box, ...]) -> SurfaceMesh:
    """A model of separate bodies, each a union of boxes."""
    parts = [t0.boxes_union_mesh(boxes) for boxes in bodies]
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts)])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([np.asarray(p.faces) + o for p, o in zip(parts, offsets[:-1], strict=True)]),
        merge_vertices=False,
    )


def _analyze(*bodies: tuple[Box, ...]) -> HotSpotAnalysis:
    return find_hot_spots(distance_field_m(generate_voxel_grid(_mesh(*bodies), H)))


def _zone_near(analysis: HotSpotAnalysis, point_m: tuple[float, float, float]) -> int:
    away = [np.linalg.norm(np.subtract(s.position_m, point_m)) for s in analysis.hot_spots]
    return int(np.argmin(away)) + 1


def _without_gaps(analysis: HotSpotAnalysis, risers: tuple[int, ...]) -> FeedingAnalysis:
    """The routes as they are when no mesh tells the bodies apart."""
    bare = dataclasses.replace(analysis.field, surface_mesh=None)
    return feeding_routes(dataclasses.replace(analysis, field=bare), risers)


def _places_mm(message: str) -> list[tuple[float, ...]]:
    """The places that a message gives, in millimeters."""
    found = re.findall(r"at \((-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\) mm", message)
    return [tuple(float(value) for value in place) for place in found]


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
    assert _places_mm(warning.message) == [pytest.approx((40.1, 34.0, 20.0), abs=4.0)]
    assert "at the neck between zones 2 and 1" in warning.message
    assert "merge them in CAD" in warning.message
    assert "pad the necks" not in warning.message
    _assert_same_numbers(feeding, _without_gaps(analysis, (1,)))


def test_a_riser_joined_across_a_gap_inside_its_zone() -> None:
    """A riser of 100 mm x 100 mm x 140 mm stands 0.2 mm above the large cube. The two are one zone
    with its hot spot in the riser, and the route must cross the gap to get there."""
    riser: tuple[Box, ...] = (((0.0, 0.0, 0.1002), (0.1, 0.1, 0.24)),)
    analysis = _analyze(DUMBBELL, riser)
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    (large,) = {1, 2} - {small}
    position_m = analysis.hot_spots[large - 1].position_m
    feeding = feeding_routes(analysis, [large])
    route = feeding.route(small)
    assert route is not None
    named = route.gaps if position_m[2] > 0.1002 else feeding.riser_gaps
    (gap,) = named
    assert gap.zones == (large,)
    assert gap.gap_m == pytest.approx(2e-4, rel=0.01)
    assert gap.place_m == pytest.approx((0.05, 0.05, 0.1), abs=2 * H)
    assert len(route.gaps) + len(feeding.riser_gaps) == 1
    _assert_same_numbers(feeding, _without_gaps(analysis, (large,)))


# Bodies 0.2 mm from the dumbbell or its riser zone that no route has to cross: behind the small
# cube, beside the bar, beside the large cube, and a plate below all of it.
@pytest.mark.parametrize(
    "lug",
    [
        ((0.2602, 0.04, 0.04), (0.2762, 0.06, 0.06)),
        ((0.14, 0.0602, 0.04), (0.16, 0.0802, 0.06)),
        ((0.04, 0.1002, 0.04), (0.06, 0.1202, 0.06)),
        ((0.0, 0.0, -0.0162), (0.26, 0.1, -0.0002)),
    ],
)
def test_a_body_beside_the_route_keeps_the_advice_to_pad_the_necks(lug: Box) -> None:
    analysis = _analyze(DUMBBELL, (lug,))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    route = feeding_routes(analysis, [large]).route(small)
    assert route is not None
    assert route.gaps == ()
    assert [w.quantity for w in route.warnings] == [FEEDING_HEUVERS_DEFICIT_QUANTITY]
    assert "pad the necks" in route.warnings[0].message


def test_a_way_out_of_a_body_and_back_into_it_crosses_two_gaps() -> None:
    """The bar of the dumbbell is broken over 20 mm and bridged by a web of 4 mm only. Another body
    fills the break, 0.2 mm from both ends: the route is as wide as the bar only through it."""
    broken: tuple[Box, ...] = (
        DUMBBELL[0],
        ((0.1, 0.04, 0.04), (0.14, 0.06, 0.06)),
        ((0.1, 0.04, 0.06), (0.2, 0.06, 0.064)),
        ((0.16, 0.04, 0.04), (0.2, 0.06, 0.06)),
        DUMBBELL[2],
    )
    filler: Box = ((0.1402, 0.04, 0.04), (0.1598, 0.06, 0.0598))
    analysis = _analyze(broken, (filler,))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    route = feeding_routes(analysis, [large]).route(small)
    assert route is not None
    # Both ends of the filler are one pair of bodies, which is given once.
    (gap,) = route.gaps
    assert gap.gap_m == pytest.approx(2e-4, rel=0.01)
    assert gap.place_m[1:] == pytest.approx((0.05, 0.05), abs=0.012)
    assert [w.quantity for w in route.warnings] == [FEEDING_ACROSS_GAP_QUANTITY]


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
    assert f"riser zone {high} lies behind a gap of 5 mm at" in warning.message
    assert _places_mm(warning.message) == [pytest.approx((20.0, 20.0, 87.5), abs=4.0)]
    far = feeding.route(low)
    assert far is not None
    assert far.kept_apart is not None
    assert (far.kept_apart.zone, far.kept_apart.has_riser) == (middle, False)
    assert (
        f"zone {middle}, without a riser, lies behind a gap of 5 mm at" in far.warnings[0].message
    )
    assert far.to_provenance()["kept_apart"] == far.kept_apart.to_provenance()
    _assert_same_numbers(feeding, _without_gaps(analysis, (high,)))


def test_a_riser_that_does_not_touch_is_named_when_every_zone_has_a_riser() -> None:
    """A block with a riser 0.2 mm above it and one 5 mm above. The height of 84 mm gives voxel
    centers at 38 and 42 mm: none in the first gap from 40 mm up, one in the second. Both risers
    are chosen, so there is no route."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.12, 0.04, 0.04)),),
        (((0.0, 0.0, 0.0402), (0.04, 0.04, 0.0802)),),
        (((0.08, 0.0, 0.045), (0.12, 0.04, 0.084)),),
    )
    zones = tuple(range(1, len(analysis.hot_spots) + 1))
    feeding = feeding_routes(analysis, zones)
    assert feeding.routes == ()
    gaps = {round(gap.gap_m * 1e3, 1): gap for gap in feeding.riser_gaps}
    assert sorted(gaps) == [0.2, 5.0]
    assert gaps[0.2].joined
    assert gaps[0.2].place_m == pytest.approx((0.02, 0.02, 0.0401), abs=H)
    assert not gaps[5.0].joined
    assert gaps[5.0].place_m == pytest.approx((0.1, 0.02, 0.0425), abs=H)
    apart = _zone_near(analysis, (0.1, 0.02, 0.065))
    assert apart in gaps[5.0].zones
    assert len(gaps[5.0].zones) == 2
    assert [w.quantity for w in feeding.warnings] == [FEEDING_RISER_GAP_QUANTITY] * 2
    assert [w.value for w in feeding.warnings] == [gap.gap_m for gap in feeding.riser_gaps]
    text = " ".join(w.message for w in feeding.warnings)
    places = {round(p[0], -1): p for p in _places_mm(text)}
    assert places == {
        20.0: pytest.approx((20.0, 20.0, 40.1), abs=4.0),
        100.0: pytest.approx((100.0, 20.0, 42.5), abs=4.0),
    }
    low, high = gaps[5.0].zones
    assert f"zones {low} and {high} lie on the two sides of a gap between two separate" in text
    assert "0.2 mm at (" in text
    assert "which the voxel grid joined" in text
    assert "5 mm at (" in text
    assert "which the voxel grid keeps apart" in text
    record = feeding.to_provenance()
    assert record["riser_gaps"] == [gap.to_provenance() for gap in feeding.riser_gaps]
    # With only the far riser chosen, the zone below it is unfed and names the gap itself.
    alone = feeding_routes(analysis, [apart])
    assert alone.riser_gaps == ()
    assert all(route.kept_apart is not None for route in alone.routes)


def test_a_second_riser_that_does_not_touch_is_named_though_the_zone_is_fed() -> None:
    """One riser is drawn in one piece with the block, the other stands 5 mm above it."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.12, 0.04, 0.04)), ((0.0, 0.0, 0.04), (0.04, 0.04, 0.084))),
        (((0.08, 0.0, 0.045), (0.12, 0.04, 0.084)),),
    )
    touching = _zone_near(analysis, (0.02, 0.02, 0.06))
    apart = _zone_near(analysis, (0.1, 0.02, 0.065))
    feeding = feeding_routes(analysis, sorted({touching, apart}))
    assert all(route.kept_apart is None and not route.gaps for route in feeding.routes)
    (gap,) = feeding.riser_gaps
    assert apart in gap.zones
    assert touching in gap.zones
    assert not gap.joined
    assert gap.gap_m == pytest.approx(0.005)
    assert [w.quantity for w in feeding.warnings].count(FEEDING_RISER_GAP_QUANTITY) == 1


@pytest.mark.parametrize("gap_mm", [9.0, 60.0])
def test_a_riser_is_named_however_far_it_stands(gap_mm: float) -> None:
    """Both gaps are wider than two voxel edges. Whether the riser touches does not depend on the
    grid, so a gap of 2 mm is not lost on a fine one either."""
    top = 0.04 + gap_mm * 1e-3
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),), (((0.0, 0.0, top), (0.04, 0.04, top + 0.04)),)
    )
    riser = _zone_near(analysis, (0.02, 0.02, top + 0.02))
    feeding = feeding_routes(analysis, [riser])
    (route,) = feeding.routes
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (riser, True)
    assert route.kept_apart.gap_m == pytest.approx(gap_mm * 1e-3, rel=0.01)
    assert route.kept_apart.place_m == pytest.approx((0.02, 0.02, (0.04 + top) / 2), abs=H)
    assert f"lies behind a gap of {gap_mm:g} mm at" in route.warnings[0].message
    assert feeding.riser_gaps == ()
    # Without any riser there is none to name.
    for other in feeding_routes(analysis, []).routes:
        assert other.kept_apart is None
        assert other.warnings[0].message.endswith("it is not fed")
    # Two castings with a riser each: no zone waits for the other riser.
    assert feeding_routes(analysis, [1, 2]).warnings == ()


def test_every_riser_far_from_the_casting_is_named() -> None:
    """Two risers 9 mm above a block: the unfed zone names the one, the other has its own line."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.12, 0.04, 0.04)),),
        (((0.0, 0.0, 0.049), (0.04, 0.04, 0.089)),),
        (((0.08, 0.0, 0.05), (0.12, 0.04, 0.09)),),
    )
    left, right = (_zone_near(analysis, (x, 0.02, 0.07)) for x in (0.02, 0.1))
    block = _zone_near(analysis, (0.06, 0.02, 0.02))
    feeding = feeding_routes(analysis, [left, right])
    route = feeding.route(block)
    assert route is not None
    assert route.kept_apart is not None
    assert route.kept_apart.zone == left
    assert route.kept_apart.gap_m == pytest.approx(0.009)
    (gap,) = feeding.riser_gaps
    assert gap.zones == tuple(sorted((block, right)))
    assert gap.gap_m == pytest.approx(0.01)
    assert not gap.joined


@pytest.mark.parametrize("gap_mm", [5.0, 20.0])
def test_padding_is_not_advised_without_the_riser_that_does_not_touch(gap_mm: float) -> None:
    """The small cube of the dumbbell is fed through the thin bar, though its own riser stands
    above it."""
    base = 0.08 + gap_mm * 1e-3
    analysis = _analyze(DUMBBELL, (((0.2, 0.02, base), (0.26, 0.08, base + 0.08)),))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    riser = _zone_near(analysis, (0.23, 0.05, base + 0.04))
    feeding = feeding_routes(analysis, [large, riser])
    route = feeding.route(small)
    assert route is not None
    assert route.zones == (small, large)
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (riser, True)
    assert route.kept_apart.gap_m == pytest.approx(gap_mm * 1e-3, rel=0.01)
    (warning,) = feeding.warnings
    assert warning.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY
    reason = warning.message.index(f"riser zone {riser} lies behind a gap of {gap_mm:g} mm at")
    assert reason < warning.message.index("if the gap is meant, give the zone its own riser, pad")
    _assert_same_numbers(feeding, _without_gaps(analysis, (large, riser)))
    # When the block is no riser, padding is the advice as before.
    alone = feeding_routes(analysis, [large]).route(small)
    assert alone is not None
    assert alone.kept_apart is None
    assert ": give the zone its own riser, pad" in alone.warnings[0].message


def _imported(analysis: HotSpotAnalysis, deflection_m: float) -> HotSpotAnalysis:
    """``analysis`` as if its model came from a STEP file with facets of this error."""
    field = analysis.field
    assert field.surface_mesh is not None
    step = ProvenanceStep(
        name="import",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters={"reader_linear_deflection_m": deflection_m},
    )
    mesh = field.surface_mesh.with_import("mm", step)
    return dataclasses.replace(analysis, field=dataclasses.replace(field, surface_mesh=mesh))


CUBE: Box = ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))
ABOVE: Box = ((0.0, 0.0, 0.045), (0.04, 0.04, 0.085))


@pytest.mark.parametrize(
    ("bodies", "risers", "quantity"),
    [
        (((CUBE,), (ABOVE,)), (1,), FEEDING_UNFED_ZONE_QUANTITY),
        (
            ((CUBE,), (ABOVE,)),
            (1, 2),
            FEEDING_RISER_GAP_QUANTITY,
        ),
        (
            ((CUBE,), (((0.0402, 0.028, 0.0), (0.0822, 0.068, 0.04)),)),
            (1,),
            FEEDING_ACROSS_GAP_QUANTITY,
        ),
        (
            (DUMBBELL, (((0.2, 0.02, 0.085), (0.26, 0.08, 0.165)),)),
            ((0.05, 0.05, 0.05), (0.23, 0.05, 0.125)),
            FEEDING_HEUVERS_DEFICIT_QUANTITY,
        ),
    ],
)
def test_every_text_about_a_gap_says_when_it_counts_as_contact(
    bodies: tuple[tuple[Box, ...], ...], risers: tuple[Any, ...], quantity: str
) -> None:
    """The modulus takes a gap no wider than the error of the facets for contact. Next to that, "no
    metal flows across it" alone would seem to contradict it."""
    analysis = _analyze(*bodies)
    zones = [zone if isinstance(zone, int) else _zone_near(analysis, zone) for zone in risers]
    note = (
        "; where a gap is at most 6 mm wide, the error of the facets of this model, the modulus "
        "takes it for contact: its surface does not count as cooling surface, but no metal flows "
        "across it"
    )
    plain, narrow = (
        next(
            warning.message
            for warning in feeding_routes(model, zones).warnings
            if warning.quantity == quantity
        )
        for model in (analysis, _imported(analysis, 0.006))
    )
    assert note not in plain
    assert narrow.count(note) == 1
    assert narrow.replace(note, "") == plain
    finer = feeding_routes(_imported(analysis, 1e-4), zones)
    assert plain in [warning.message for warning in finer.warnings]


@pytest.mark.parametrize("gap_mm", [5.0, 20.0])
def test_each_zone_names_the_riser_that_stands_at_it(gap_mm: float) -> None:
    """A large cube with a small one on each side, each under a riser of its own at equal gaps, and
    a third riser farther above the right one. The right zone must not name the left riser."""
    base = 0.08 + gap_mm * 1e-3

    def over(low_x: float, z: float) -> tuple[Box, ...]:
        return (((low_x, 0.02, z), (low_x + 0.06, 0.08, z + 0.08)),)

    casting = (
        *DUMBBELL,
        ((-0.1, 0.04, 0.04), (0.0, 0.06, 0.06)),
        ((-0.16, 0.02, 0.02), (-0.1, 0.08, 0.08)),
    )
    beside = (((0.2, 0.09 + gap_mm * 1e-3, 0.02), (0.26, 0.16, 0.08)),)
    analysis = _analyze(casting, over(-0.16, base), over(0.2, base), beside)
    at = {
        name: _zone_near(analysis, place)
        for name, place in {
            "large": (0.05, 0.05, 0.05),
            "left": (-0.13, 0.05, 0.05),
            "right": (0.23, 0.05, 0.05),
            "left riser": (-0.13, 0.05, base + 0.04),
            "right riser": (0.23, 0.05, base + 0.04),
            "side riser": (0.23, 0.13, 0.05),
        }.items()
    }
    assert len(set(at.values())) == 6
    risers = [zone for name, zone in at.items() if name == "large" or "riser" in name]
    feeding = feeding_routes(analysis, risers)
    for side in ("left", "right"):
        route = feeding.route(at[side])
        assert route is not None
        assert route.kept_apart is not None
        assert route.kept_apart.zone == at[f"{side} riser"]
    # The third riser is left for a line of its own. No gap is named twice.
    (gap,) = feeding.riser_gaps
    assert gap.zones == tuple(sorted((at["right"], at["side riser"])))
    assert len(feeding.warnings) == 3


def test_a_far_riser_is_named_at_the_nearest_casting_only() -> None:
    """Two unfed cubes, a riser 12 mm above the one, the other 60 mm to the side. The riser belongs
    to the first; the second, with nothing near, names the nearest riser as well."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),),
        (((0.1, 0.0, 0.0), (0.14, 0.04, 0.04)),),
        (((0.0, 0.0, 0.052), (0.04, 0.04, 0.092)),),
    )
    first, second, riser = (
        _zone_near(analysis, p)
        for p in ((0.02, 0.02, 0.02), (0.12, 0.02, 0.02), (0.02, 0.02, 0.07))
    )
    feeding = feeding_routes(analysis, [riser])
    gaps_m = []
    for zone in (first, second):
        route = feeding.route(zone)
        assert route is not None
        assert route.kept_apart is not None
        assert route.kept_apart.zone == riser
        gaps_m.append(route.kept_apart.gap_m)
    assert gaps_m == pytest.approx([0.012, np.hypot(0.06, 0.012)], rel=0.01)
    assert feeding.riser_gaps == ()


def test_only_the_missing_pairs_are_added_to_the_near_ones() -> None:
    """A riser 5 mm above a block is near already, so no far pair is measured for it. A plate too
    thin for a voxel beside the other riser has no zone and does not count as near."""
    block, near, foil, far = (
        (((0.0, 0.0, 0.0), (0.12, 0.04, 0.04)),),
        (((0.0, 0.0, 0.045), (0.04, 0.04, 0.085)),),
        (((0.08, 0.0, 0.0605), (0.12, 0.04, 0.061)),),
        (((0.08, 0.0, 0.065), (0.12, 0.04, 0.105)),),
    )
    analysis = _analyze(block, near, foil, far)
    field = analysis.field
    label = mesh_bodies(field)
    assert label is not None
    assert field.surface_mesh is not None
    body_of_zone = body_of_cells(field, label, [spot.index for spot in analysis.hot_spots])
    assert sorted(body_of_zone) == [0, 1, 3]
    risers = {zone for zone, body in enumerate(body_of_zone, start=1) if body in (1, 3)}
    pairs = near_bodies(field.surface_mesh, field.grid, label)
    assert {pair.bodies for pair in pairs} == {(0, 1), (2, 3)}
    added = with_far_risers(field, label, pairs, body_of_zone, risers)[len(pairs) :]
    assert [pair.bodies for pair in added] == [(0, 3)]
    assert added[0].gap_m == pytest.approx(0.025, rel=0.01)


def test_two_castings_with_a_riser_each_do_not_name_each_other() -> None:
    moved = tuple(((x, y + 0.13, z), (u, v + 0.13, w)) for (x, y, z), (u, v, w) in DUMBBELL)
    analysis = _analyze(DUMBBELL, moved)
    risers = [_zone_near(analysis, (0.05, y, 0.05)) for y in (0.05, 0.18)]
    feeding = feeding_routes(analysis, risers)
    assert len(feeding.routes) == 2
    assert all(route.fed and route.kept_apart is None for route in feeding.routes)
    assert feeding.riser_gaps == ()


def test_a_thin_plate_does_not_hide_the_riser_behind_it() -> None:
    """The plate next to the unfed cube has no voxel and so no zone."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),),
        (((0.0, 0.0, 0.0445), (0.04, 0.04, 0.045)),),
        (
            ((0.1, 0.0, 0.0), (0.14, 0.04, 0.04)),
            ((0.14, 0.01, 0.01), (0.24, 0.03, 0.03)),
            ((0.24, -0.01, -0.01), (0.3, 0.05, 0.05)),
        ),
    )
    cube = _zone_near(analysis, (0.02, 0.02, 0.02))
    riser = _zone_near(analysis, (0.27, 0.02, 0.02))
    route = feeding_routes(analysis, [riser]).route(cube)
    assert route is not None
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (riser, True)
    assert route.kept_apart.gap_m == pytest.approx(0.06, rel=0.01)


def test_the_zone_nearest_to_a_place_is_that_of_a_full_search() -> None:
    analysis = _analyze(DUMBBELL, (((0.1, 0.0, 0.12), (0.2, 0.06, 0.18)),))
    grid = analysis.field.grid
    centers_m = np.stack(
        np.meshgrid(*(grid.centers_m(axis) for axis in range(3)), indexing="ij"), axis=-1
    )
    rng = np.random.default_rng(7)
    low_m, high_m = centers_m[0, 0, 0], centers_m[-1, -1, -1]
    wanted = sorted({int(z) for z in np.unique(analysis.zones)} - {0})
    assert len(wanted) == 3
    for place_m in rng.uniform(low_m, high_m, (200, 3)):
        away = np.linalg.norm(centers_m - place_m, axis=-1)
        least = [float(away[analysis.zones == zone].min()) for zone in wanted]
        place = (float(place_m[0]), float(place_m[1]), float(place_m[2]))
        found = zone_nearest(analysis.field, analysis.zones, wanted, place)
        assert found == wanted[int(np.argmin(least))]


def test_each_gap_of_a_route_is_given_once_and_in_order() -> None:
    """A route can cross the gap between the same two bodies twice: the one at a neck is given."""

    def gap(zones: tuple[int, ...], body: int) -> RouteGap:
        return RouteGap(zones, 2e-4, (0.0, 0.0, 0.0), (0, body))

    after = {
        3: (gap((3,), 1), gap((3, 2), 2)),
        2: (gap((2, 1), 1), gap((1,), 3), gap((1,), 2)),
        7: (gap((7,), 4),),
    }
    assert _gaps_along((3, 2, 1), after) == (gap((3, 2), 2), gap((2, 1), 1), gap((1,), 3))
    assert _gaps_along((1,), {}) == ()


def test_a_zone_cut_off_by_a_gap_on_the_fine_grid_only_names_the_gap() -> None:
    """Two cubes with a gap from x = 40 to 40.9 mm: voxels of 2 mm have centers at 39 and 41 mm and
    join them, voxels of 1 mm have one at 40.5 mm."""
    mesh = _mesh(
        (((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)),), (((0.0409, 0.028, 0.0), (0.082, 0.068, 0.04)),)
    )
    grids = [find_hot_spots(distance_field_m(generate_voxel_grid(mesh, h))) for h in (0.002, 0.001)]
    comparison = compare_feeding_routes(feeding_routes(grids[0], [1]), compare_hot_spots(*grids))
    (route,) = comparison.routes
    assert route.coarse.gaps
    assert route.fine.kept_apart is not None
    assert route.warning is not None
    assert route.warning.quantity == FEEDING_GAP_ON_ONE_GRID_QUANTITY
    assert route.warning.value == pytest.approx(0.0009, rel=0.01)
    assert "joins at h and keeps apart at h/2; if they form one casting" in route.warning.message
    # A gap that both grids join is not the reason, and neither is one of unknown bodies.
    (gap,) = route.coarse.gaps
    for joined in (frozenset({gap.bodies}), None):
        other = _route_warning(route, joined)
        assert other is not None
        assert other.quantity == FEEDING_FED_ON_ONE_GRID_QUANTITY


def test_a_zone_cut_off_by_a_gap_on_the_coarse_grid_only_names_the_gap() -> None:
    """Two cubes with a gap from x = 40.6 to 41.4 mm: voxels of 2 mm have a center at 41 mm in it,
    voxels of 1 mm have centers at 40.5 and 41.5 mm and join the cubes."""
    mesh = _mesh(
        (((0.0, 0.0, 0.0), (0.0406, 0.04, 0.04)),), (((0.0414, 0.028, 0.0), (0.082, 0.068, 0.04)),)
    )
    grids = [find_hot_spots(distance_field_m(generate_voxel_grid(mesh, h))) for h in (0.002, 0.001)]
    comparison = compare_feeding_routes(feeding_routes(grids[0], [1]), compare_hot_spots(*grids))
    (route,) = comparison.routes
    assert not route.coarse.fed
    assert route.fine.gaps
    assert route.warning is not None
    assert route.warning.quantity == FEEDING_GAP_ON_ONE_GRID_QUANTITY
    assert route.warning.value == pytest.approx(0.0008, rel=0.01)
    assert "joins at h/2 and keeps apart at h; if they form one casting" in route.warning.message
    # The widest of several gaps is the one to look at first.
    (gap,) = route.fine.gaps
    wide = dataclasses.replace(gap, gap_m=0.003, bodies=(7, 8))
    more = dataclasses.replace(route, fine=dataclasses.replace(route.fine, gaps=(gap, wide)))
    widest = _route_warning(more, frozenset())
    assert widest is not None
    assert widest.value == 0.003


def test_a_route_across_many_gaps_lists_the_first_and_counts_the_rest() -> None:
    gaps = tuple(
        RouteGap((1,), 1e-4 * k, (0.01 * k, 0.0, 0.0), (0, k))
        for k in range(1, MAX_LISTED_PAIRS + 4)
    )
    whole = _across_gap_text((2, 1), gaps[:MAX_LISTED_PAIRS], 0.0)
    assert len(_places_mm(whole)) == MAX_LISTED_PAIRS
    assert "more" not in whole
    text = _across_gap_text((2, 1), gaps, 0.0)
    assert "takes it for contact" not in text
    assert "takes it for contact" in _across_gap_text((2, 1), gaps, 1.5e-4)  # the first one only
    assert _places_mm(text) == _places_mm(whole)
    assert "; and 3 more):" in text
    assert f"leads across {MAX_LISTED_PAIRS + 3} gaps" in text


def test_bodies_that_a_third_one_joins_can_have_their_neck_at_an_edge_of_voxels() -> None:
    """Two blocks, 0.2 mm apart in x and in y, face each other only across an edge. A plate 0.2 mm
    below both makes one piece of them on the grid, so the hot spot analysis finds a neck at the
    edge. No way leads through metal."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.024, 0.024, 0.024)),),
        (((0.0242, 0.0242, 0.0), (0.0562, 0.0562, 0.024)),),
        (((0.0, 0.0, -0.0042), (0.032, 0.032, -0.0002)),),
    )
    small = _zone_near(analysis, (0.012, 0.012, 0.012))
    large = _zone_near(analysis, (0.04, 0.04, 0.012))
    assert small != large
    feeding = feeding_routes(analysis, [large])
    route = feeding.route(small)
    assert route is not None
    assert route.gaps
    assert [w.quantity for w in route.warnings] == [FEEDING_ACROSS_GAP_QUANTITY]
    _assert_same_numbers(feeding, _without_gaps(analysis, (large,)))


def test_a_voxel_in_the_box_of_one_body_only_lies_in_that_body() -> None:
    """The nearest triangle, which the boxes save, gives the same body. The third body reaches into
    the box of the dumbbell, so there the search is still needed."""
    field = _analyze(
        DUMBBELL,
        (((0.0, 0.0, -0.0302), (0.1, 0.1, -0.0002)),),
        (((0.13, 0.02, 0.0602), (0.17, 0.08, 0.1202)),),
    ).field
    body_of_face = mesh_bodies(field)
    assert body_of_face is not None
    solid = np.argwhere(field.grid.mask)
    boxed = _body_of_box(field, body_of_face)[tuple(solid.T)]
    known = boxed != _UNKNOWN
    np.testing.assert_array_equal(boxed[known], _body_of(field, body_of_face, solid[known]))
    assert set(np.unique(boxed[known])) == {0, 1, 2}
    assert not known.all()


def test_the_zones_named_are_those_at_the_gap() -> None:
    """A block 5 mm above the small cube of the dumbbell, far from the large one."""
    analysis = _analyze(DUMBBELL, (((0.21, 0.03, 0.085), (0.25, 0.07, 0.125)),))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    block = _zone_near(analysis, (0.23, 0.05, 0.105))
    route = feeding_routes(analysis, [large, small]).route(block)
    assert route is not None
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (small, True)
    # A riser anywhere in the piece comes before the zone at the gap.
    route = feeding_routes(analysis, [large]).route(block)
    assert route is not None
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (large, True)
    # The small cube is fed through the bar, so its own warning names the gap to the block.
    feeding = feeding_routes(analysis, [large, block])
    route = feeding.route(small)
    assert route is not None
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.has_riser) == (block, True)
    assert feeding.riser_gaps == ()
    (gap,) = feeding_routes(analysis, [large, small, block]).riser_gaps
    assert set(gap.zones) == {small, block}


def test_bodies_beside_each_other_on_both_sides_of_a_neck_do_not_put_it_in_a_gap() -> None:
    """A plate 0.2 mm below the whole dumbbell touches both zones at their neck. The neck runs
    through the bar, so the grid is not even searched for another way."""
    analysis = _analyze(DUMBBELL, (((0.08, 0.036, 0.0238), (0.22, 0.064, 0.0398)),))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    small = _zone_near(analysis, (0.23, 0.05, 0.05))
    route = feeding_routes(analysis, [large]).route(small)
    assert route is not None
    assert route.necks[0].position_m[0] == pytest.approx(0.15, abs=0.06)
    assert route.gaps == ()
    assert [w.quantity for w in route.warnings] == [FEEDING_HEUVERS_DEFICIT_QUANTITY]


def _near(
    first: int, second: int, gap_mm: float, *, faces: int = 0, through_others: bool = False
) -> NearBodies:
    return NearBodies((first, second), faces, (0.0, 0.0, 0.0), gap_mm * 1e-3, through_others)


def _first(zones: Collection[int], place_m: tuple[float, float, float]) -> int:
    return min(zones)


def test_the_kept_apart_body_is_a_riser_first_and_then_the_nearest_one() -> None:
    """Zone n + 1 has its hot spot in body n; zone 1 is unfed."""
    zones = [0, 1, 2]
    pairs = [_near(0, 1, 1.0), _near(0, 2, 3.0)]
    with_riser = kept_apart_neighbors(pairs, zones, [1], {3}, _first)[1]
    assert (with_riser.zone, with_riser.has_riser, with_riser.bodies) == (3, True, (0, 2))
    nearest = kept_apart_neighbors(pairs, zones, [1], set(), _first)[1]
    assert (nearest.zone, nearest.has_riser, nearest.gap_m) == (2, False, 1e-3)


def test_a_thin_body_without_a_zone_is_not_named_as_kept_apart() -> None:
    assert kept_apart_neighbors([_near(0, 1, 1.0)], [0], [1], set(), _first) == {}


@pytest.mark.parametrize("through_others", [False, True])
def test_the_bodies_that_the_grid_joins_count_as_one_when_it_keeps_another_apart(
    through_others: bool,
) -> None:
    """Body 1 stands next to the unfed zone 1 and is joined to body 2, which carries the riser."""
    joined = _near(1, 2, 0.2, faces=0 if through_others else 5, through_others=through_others)
    near = kept_apart_neighbors([_near(0, 1, 4.0), joined], [0, 1, 2], [1], {3}, _first)[1]
    assert (near.zone, near.has_riser, near.bodies) == (3, True, (0, 1))
    # Joined to the body of the zone itself, it is not apart from it.
    assert kept_apart_neighbors([joined], [0, 1, 2], [2], {3}, _first) == {}


def test_a_route_across_two_gaps_gives_both_from_the_zone_to_the_riser() -> None:
    """Two blocks on a plate, all 0.2 mm apart in z: the route from one block to the other goes
    down into the plate and up again."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.16, 0.04, 0.02)),),
        (((0.0, 0.0, 0.0202), (0.04, 0.04, 0.0602)),),
        (((0.11, 0.0, 0.0202), (0.16, 0.04, 0.0702)),),
    )
    left = _zone_near(analysis, (0.02, 0.02, 0.04))
    right = _zone_near(analysis, (0.135, 0.02, 0.045))
    route = feeding_routes(analysis, [right]).route(left)
    assert route is not None
    assert [round(gap.place_m[0] > 0.08) for gap in route.gaps] == [0, 1]
    assert all(gap.gap_m == pytest.approx(2e-4, rel=0.01) for gap in route.gaps)
    assert "leads across 2 gaps between separate bodies" in route.warnings[0].message


CHAIN_GAP_M = 2e-4


def chain_of_blocks(seed: int) -> list[Box]:
    """Three to five blocks of 20 mm to 60 mm in random directions, each 0.2 mm from the one before
    it and at least 10 mm from all others. They begin away from the origin."""
    rng = np.random.default_rng(seed)
    low = rng.uniform(-0.1, 0.1, 3)
    blocks = [(low, low + rng.uniform(0.02, 0.06, 3))]
    length = int(rng.integers(3, 6))
    while len(blocks) < length:
        low, high = blocks[-1]
        size = rng.uniform(0.02, 0.06, 3)
        axis = int(rng.integers(3))
        # They face each other over at least 60 % of the smaller one.
        share = np.minimum(size, high - low)
        start = rng.uniform(low + 0.6 * share - size, high - 0.6 * share)
        start[axis] = (
            high[axis] + CHAIN_GAP_M if rng.random() < 0.5 else low[axis] - CHAIN_GAP_M - size[axis]
        )
        free = all(
            np.any((start >= other[1] + 0.01) | (start + size <= other[0] - 0.01))
            for other in blocks[:-1]
        )
        if free:
            blocks.append((start, start + size))
    return [(tuple(low.tolist()), tuple(high.tolist())) for low, high in blocks]


@pytest.mark.parametrize("seed", [6, 7, 8, 9, 10, 12, 19, 22, 23, 26, 124, 146, 261])
def test_a_route_along_a_chain_of_blocks_names_every_gap_it_crosses(seed: int) -> None:
    """The way from one block to another is the only one there is, so the gaps on it, their order
    and the faces they lie between follow from the drawing."""
    blocks = chain_of_blocks(seed)
    analysis = _analyze(*((block,) for block in blocks))
    corners_m = np.array(blocks)
    # A gap that holds a voxel center stays open on the grid.
    apart = set()
    for k in range(1, len(blocks)):
        low, high = corners_m[k - 1 : k + 1, 0].max(axis=0), corners_m[k - 1 : k + 1, 1].min(axis=0)
        (axis,) = np.flatnonzero(low > high)
        centers_m = np.asarray(analysis.field.grid.centers_m(int(axis)))
        # Not so near to a face that the tiny shift of the sampled points decides.
        assert np.abs(centers_m[:, None] - [high[axis], low[axis]]).min() > 1e-5
        if np.any((centers_m > high[axis]) & (centers_m < low[axis])):
            apart.add((k - 1, k))
    hot_m = np.array([spot.position_m for spot in analysis.hot_spots])
    outside_m = np.maximum(corners_m[:, 0] - hot_m[:, None], hot_m[:, None] - corners_m[:, 1])
    block_of = np.argmin(outside_m.max(axis=2), axis=1)
    zones = range(1, len(hot_m) + 1)
    routes = [
        (riser, route) for riser in zones for route in feeding_routes(analysis, [riser]).routes
    ]
    assert len(routes) == len(zones) * (len(zones) - 1) > 0
    for riser, route in routes:
        start, end = int(block_of[route.zones[0] - 1]), int(block_of[riser - 1])
        step = 1 if start < end else -1
        crossed = [(min(k, k + step), max(k, k + step)) for k in range(start, end, step)]
        if broken := [pair for pair in crossed if pair in apart]:
            assert not route.fed
            assert route.kept_apart is not None
            assert route.kept_apart.bodies in broken
            assert route.kept_apart.gap_m == pytest.approx(CHAIN_GAP_M, rel=0.01)
            continue
        assert route.fed
        assert [gap.bodies for gap in route.gaps] == crossed
        for gap in route.gaps:
            assert gap.gap_m == pytest.approx(CHAIN_GAP_M, rel=0.01)
            # Where the two blocks face each other, across the axis of the gap.
            two = corners_m[list(gap.bodies)]
            low, high = two[:, 0].max(axis=0), two[:, 1].min(axis=0)
            (axis,) = np.flatnonzero(low > high)
            place_m = np.array(gap.place_m)
            assert place_m[axis] == pytest.approx(0.5 * (low + high)[axis], abs=0.75 * H)
            across = np.delete(np.arange(3), axis)
            assert np.all(place_m[across] > low[across])
            assert np.all(place_m[across] < high[across])
            steps = [route.zones.index(zone) for zone in gap.zones]
            assert steps in ([steps[0]], [steps[0], steps[0] + 1])
        named = [w.quantity == FEEDING_ACROSS_GAP_QUANTITY for w in route.warnings]
        assert any(named) == bool(route.gaps)


def test_a_riser_far_from_a_plate_joined_to_the_casting_is_measured_from_the_plate() -> None:
    """The thin plate on the block has no hot spot of its own, and the grid joins it to the block.
    The riser stands 20 mm from the plate and 26.2 mm from the block, and nearer to another block
    on its other side. Each of the two blocks names it with its own gap."""
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),),
        (((0.0, 0.0, 0.05 + CHAIN_GAP_M), (0.05, 0.05, 0.0562)),),
        (((0.0, 0.0, 0.0762), (0.05, 0.05, 0.1262)),),
        (((0.0, 0.0, 0.1382), (0.05, 0.05, 0.1882)),),
    )
    assert len(analysis.hot_spots) == 3
    casting, riser, other = (_zone_near(analysis, (0.025, 0.025, z)) for z in (0.02, 0.1, 0.16))
    feeding = feeding_routes(analysis, [riser])
    beside, route = feeding.route(other), feeding.route(casting)
    assert beside is not None
    assert beside.kept_apart is not None
    assert beside.kept_apart.bodies == (2, 3)
    assert beside.kept_apart.gap_m == pytest.approx(0.012, rel=0.01)
    assert route is not None
    assert route.kept_apart is not None
    assert (route.kept_apart.zone, route.kept_apart.bodies) == (riser, (1, 2))
    assert route.kept_apart.gap_m == pytest.approx(0.02, rel=0.01)
    assert route.kept_apart.place_m == pytest.approx((0.025, 0.025, 0.0662), abs=H)
    (warning,) = route.warnings
    assert f"riser zone {riser} lies behind a gap of 20 mm at" in warning.message


def test_the_gap_at_the_only_other_piece_is_given_once() -> None:
    """The first two blocks meet over a part of their faces, with a riser on the lower one. The
    third block, a riser, stands 5 mm above them: less than two voxel edges, so its gap is a near
    one already."""
    side = 0.04
    top = side + CHAIN_GAP_M + side
    analysis = _analyze(
        (((0.0, 0.0, 0.0), (side, side, side)),),
        (((0.02, 0.0, side + CHAIN_GAP_M), (0.02 + side, side, top)),),
        (((0.02, 0.0, top + 0.005), (0.02 + side, side, top + 0.005 + side)),),
    )
    assert len(analysis.hot_spots) == 3
    low = _zone_near(analysis, (0.02, 0.02, 0.02))
    high = _zone_near(analysis, (0.04, 0.02, top + 0.025))
    gaps = feeding_routes(analysis, sorted((low, high))).riser_gaps
    (gap,) = [gap for gap in gaps if not gap.joined]
    assert high in gap.zones
    assert gap.gap_m == pytest.approx(0.005, rel=0.01)


def test_the_place_of_a_gap_is_the_middle_of_a_long_contact() -> None:
    """The contact of two long bars is equally wide along its middle line. The place given is the
    middle of that line, not one of its ends."""
    low = (0.3, 0.2, 0.1)
    bars = [
        (low, (0.5, 0.24, 0.14)),
        ((0.3, 0.24 + CHAIN_GAP_M, 0.1), (0.5, 0.3, 0.14)),
    ]
    analysis = _analyze(*((bar,) for bar in bars))
    (gap,) = feeding_routes(analysis, [1]).riser_gaps
    assert gap.joined
    assert gap.place_m == pytest.approx((0.4, 0.2401, 0.12), abs=1.01 * H)


@pytest.mark.parametrize("on", ["h", "h/2"])
def test_a_changed_deficit_of_a_route_across_a_gap_does_not_advise_padding(on: str) -> None:
    """The dumbbell is one body and agrees on both grids; the deficits and the gap are set here."""
    mesh = _mesh(DUMBBELL)
    grids = [find_hot_spots(distance_field_m(generate_voxel_grid(mesh, h))) for h in (H, H / 2)]
    (agreeing,) = compare_feeding_routes(
        feeding_routes(grids[0], [1]), compare_hot_spots(*grids)
    ).routes
    assert agreeing.agrees
    gap = (RouteGap((2, 1), 2e-4, (0.0, 0.0, 0.0), (0, 1)),)
    changed = dataclasses.replace(
        agreeing,
        coarse=dataclasses.replace(agreeing.coarse, max_deficit_m=0.01),
        fine=dataclasses.replace(agreeing.fine, max_deficit_m=0.02),
        limit_m=0.001,
    )
    plain = _route_warning(changed)
    assert plain is not None
    assert plain.quantity == FEEDING_DEFICIT_CHANGE_QUANTITY
    assert plain.message.endswith("plan for at least the larger deficit, or check on a finer grid")
    across = (
        dataclasses.replace(changed, coarse=dataclasses.replace(changed.coarse, gaps=gap))
        if on == "h"
        else dataclasses.replace(changed, fine=dataclasses.replace(changed.fine, gaps=gap))
    )
    warning = _route_warning(across)
    assert warning is not None
    assert warning.quantity == FEEDING_DEFICIT_CHANGE_ACROSS_GAP_QUANTITY
    assert (warning.value, warning.valid_range) == (plain.value, plain.valid_range)
    assert f"the route at {on} leads across a gap" in warning.message
    assert "plan for at least the larger deficit" not in warning.message


@pytest.mark.parametrize("depth", [6.0, 0.0])
def test_bodies_joined_by_way_of_a_third_one_in_two_voxel_parts_name_the_gap(depth: float) -> None:
    """The voxels of the third body hang together only at an edge, so the hot spot analysis joins
    the blocks and near_bodies does not. There is no way through metal, and no padding helps."""

    def box(low: tuple[float, ...], high: tuple[float, ...]) -> Box:
        (x0, y0, z0), (x1, y1, z1) = (tuple(v * 1e-3 for v in end) for end in (low, high))
        return (x0, y0, z0), (x1, y1, z1)

    top = -2.2 - depth  # of the second part of the third body
    mesh = _mesh(
        (box((0, 0, 0), (24, 24, 24)),),
        (box((24.2, 24.2, -2 - depth), (56, 56, 24)),),
        (
            box((0, 0, top), (12, 24, -0.2)),
            box((0, 23.9, 2 * top + 0.4), (56, 56, top + 0.1)),
        ),
    )
    grid = generate_voxel_grid(mesh, spacing_m=(0.004, 0.004, 0.002))
    analysis = find_hot_spots(distance_field_m(grid))
    assert len(analysis.hot_spots) > 1
    for riser in range(1, len(analysis.hot_spots) + 1):
        for route in feeding_routes(analysis, [riser]).routes:
            assert route.gaps
            assert all("padding" not in w.message for w in route.warnings)


@pytest.mark.parametrize("spacing_mm", [2.0, 3.0, 4.0, 6.0])
def test_a_face_on_a_plane_of_voxel_centers_does_not_put_its_voxels_in_another_body(
    spacing_mm: float,
) -> None:
    """The center of such a voxel can lie a rounding error outside its own body. The box of the
    bracket around the body holds it, so that box alone must not decide."""
    h = spacing_mm * 1e-3
    for k in range(4, 12):
        z = (k + 0.5) * h
        body: tuple[Box, ...] = (
            ((0.0, 0.0, z), (8 * h, 8 * h, z + 7 * h)),
            ((7.9 * h, h, z), (13.1 * h, 7 * h, z + 0.8 * h)),
            ((13 * h, 0.0, z), (23 * h, 10 * h, z + 9 * h)),
        )
        bracket: tuple[Box, ...] = (
            ((-3 * h, -3 * h, 0.0), (26 * h, 13 * h, (k - 2) * h)),
            ((13 * h, 10 * h + 2e-4, 0.0), (26 * h, 13 * h, (k + 12) * h)),
        )
        field = distance_field_m(generate_voxel_grid(_mesh(body, bracket), spacing_m=h))
        body_of_face = mesh_bodies(field)
        assert body_of_face is not None
        solid = np.argwhere(field.grid.mask)
        boxed = _body_of_box(field, body_of_face)[tuple(solid.T)]
        exact = np.array(body_of_cells(field, body_of_face, [tuple(cell) for cell in solid]))
        known = boxed >= 0
        assert known.any()
        np.testing.assert_array_equal(boxed[known], exact[known])


def test_the_warning_for_a_neck_states_the_largest_deficit_the_grid_allows() -> None:
    """The riser on the small cube feeds both others through the same neck (issue #3204)."""
    analysis = _analyze(CHAIN)
    feeding = feeding_routes(analysis, [_zone_near(analysis, (0.34, 0.05, 0.05))])
    assert len(feeding.routes) == 2
    (warning,) = feeding.warnings
    assert warning.value == max(route.max_deficit_m for route in feeding.routes)
    bounds = []
    for route in feeding.routes:
        assert route.max_deficit_error_m is not None
        bounds.append(route.max_deficit_m + route.max_deficit_error_m)
    assert warning.message.endswith(
        "(because of the voxel grid the deficit on these routes can be larger, by at most "
        f"{deficit_error_mm(max(bounds) - warning.value):.2f} mm)"
    )


def test_the_warning_for_a_neck_leaves_out_a_zone_next_to_a_riser_that_does_not_touch() -> None:
    """When a riser stands 5 mm above the large cube, the advice for that zone is another one."""
    analysis = _analyze(CHAIN, (((0.0, 0.0, 0.105), (0.1, 0.1, 0.205)),))
    large = _zone_near(analysis, (0.05, 0.05, 0.05))
    middle = _zone_near(analysis, (0.23, 0.05, 0.05))
    small = _zone_near(analysis, (0.34, 0.05, 0.05))
    above = _zone_near(analysis, (0.05, 0.05, 0.155))

    alone = feeding_routes(analysis, [small])
    assert [w.quantity for w in alone.warnings].count(FEEDING_HEUVERS_DEFICIT_QUANTITY) == 1

    both = feeding_routes(analysis, [small, above])
    assert [route.zone for route in both.routes] == sorted((large, middle))
    assert [route.zone for route in both.routes if route.kept_apart is not None] == [large]
    assert both.warnings == tuple(w for route in both.routes for w in route.warnings)
