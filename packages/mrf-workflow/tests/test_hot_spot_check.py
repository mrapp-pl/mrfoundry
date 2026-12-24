"""Tests of the comparison of hot spots with last-to-freeze regions.

The runs are not calculated: each test says which cells froze last and when. The castings are cubes
with an odd number of cells, so that the hot spot is the middle cell. On cells of 10 mm the
inscribed radius of a cube of 9 cells is 5 cells or 50 mm (from the middle cell to the first cell
center outside), so the tolerance is 25 mm. Half the sum of the diagonals of two such grids is
17.3 mm.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.mesh import (
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    VoxelGrid,
)
from mrfoundry.solid import LiquidRegion, LiquidRegionsResult, SolidificationResult
from mrfoundry.solid.liquid_regions import LastToFreeze, RegionEnd, RegionOrigin
from mrfoundry.solid.result import TimeStepRecord
from mrfoundry.workflow import Circumstance, HotSpotCheckResult, check_hot_spots
from mrfoundry.workflow import hot_spot_check as module

CASTING, SAND, CHILL, RISER, GATING = 1, 2, 3, 4, 5
TABLE = MaterialTable(
    (
        MaterialEntry(CASTING, "alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "chill", MaterialCategory.CHILL),
        MaterialEntry(RISER, "alloy", MaterialCategory.RISER),
        MaterialEntry(GATING, "alloy", MaterialCategory.GATING),
    )
)
CELL_M = 0.01
ORIGIN_M = (-0.05, 0.02, 1.0)
END_S = 100.0

type Cell = tuple[int, int, int]
type Last = tuple[Sequence[Cell], float, float]
"""The last cells of a region, when they were seen not solid, and when they were solid."""


def sand(*shape: int) -> NDArray[np.uint8]:
    return np.full(shape, SAND, dtype=np.uint8)


def block(low: Cell, size: int) -> tuple[slice, slice, slice]:
    i, j, k = low
    return slice(i, i + size), slice(j, j + size), slice(k, k + size)


def cube() -> NDArray[np.uint8]:
    """A cube of 9 cells; its middle cell is (7, 7, 7)."""
    ids = sand(15, 15, 15)
    ids[block((3, 3, 3), 9)] = CASTING
    return ids


def domain_of(ids: NDArray[np.uint8], cell_m: float = CELL_M) -> MaterialDomain:
    return MaterialDomain(ids, ORIGIN_M, (cell_m,) * 3, TABLE)


def hot_spots(ids: NDArray[np.uint8], cell_m: float = CELL_M) -> HotSpotAnalysis:
    return find_hot_spots(distance_field_m(VoxelGrid(ids == CASTING, ORIGIN_M, (cell_m,) * 3)))


def region(number: int, domain: MaterialDomain, last: Last | None) -> LiquidRegion:
    found = None
    if last is not None:
        cells, seen_s, solid_by_s = last
        linear = np.sort([int(np.ravel_multi_index(cell, domain.shape)) for cell in cells])
        center = np.asarray(ORIGIN_M) + (np.mean(cells, axis=0) + 0.5) * domain.spacing_m[0]
        x, y, z = center.tolist()
        volume_m3 = len(cells) * domain.cell_volume_m3
        found = LastToFreeze(linear, volume_m3, (x, y, z), seen_s, solid_by_s)
    return LiquidRegion(
        number=number,
        origin=RegionOrigin.START,
        parents=(),
        start_s=0.0,
        start_cell_count=1,
        start_volume_m3=domain.cell_volume_m3,
        start_centroid_m=(0.0, 0.0, 0.0),
        start_riser_cell_count=0,
        isolations=(),
        end=None if last is None else RegionEnd.SOLID,
        end_s=None if last is None else last[2],
        last_to_freeze=found,
    )


def liquid(
    domain: MaterialDomain, *last: Last | None, connectivity: int = 6
) -> LiquidRegionsResult:
    regions = tuple(region(number, domain, given) for number, given in enumerate(last))
    return LiquidRegionsResult(regions, (), END_S, connectivity, 1)


def run_of(domain: MaterialDomain, *given: LiquidRegionsResult) -> SolidificationResult:
    """A run whose last cells froze in the middle of the time given for them."""
    time_s = np.full(domain.shape, 0.5)
    for one in itertools.chain.from_iterable(result.regions for result in given):
        if one.last_to_freeze is not None:
            last = one.last_to_freeze
            time_s.reshape(-1)[last.cells] = (last.seen_s + last.solid_by_s) / 2.0
    return SolidificationResult(
        domain=domain,
        outputs=(),
        liquidus_time_s=np.zeros(domain.shape),
        solidification_time_s=time_s,
        remelted_cells=0,
        thermocouples=(),
        time_step=TimeStepRecord(0.1, 1.0, 0.1, None, 1000),
        end_time_s=END_S,
        assumptions=(),
        warnings=(),
        source_keys=(),
        provenance={},
    )


def check(ids: NDArray[np.uint8], *last: Last | None) -> HotSpotCheckResult:
    domain = domain_of(ids)
    given = liquid(domain, *last)
    return check_hot_spots(hot_spots(ids), run_of(domain, given), [given])


def quantities(found: HotSpotCheckResult) -> list[str]:
    return [warning.quantity for warning in found.warnings]


# --- the same place -------------------------------------------------------------------------


def test_metal_that_freezes_last_in_the_middle_agrees() -> None:
    found = check(cube(), ([(7, 7, 7)], 50.0, 51.0))
    (only,) = found.checks
    (pair,) = only.pairs
    assert (pair.zone, pair.region, pair.seen_s, pair.solid_by_s) == (1, 0, 50.0, 51.0)
    assert pair.distance_m == pytest.approx(0.0, abs=1e-12)
    assert pair.inscribed_radius_m == pytest.approx(0.05)
    assert pair.tolerance_m == pytest.approx(0.025)
    assert only.agrees
    assert found.warnings == ()
    assert found.connectivity_matters is None


@pytest.mark.parametrize(
    ("shift", "pairs"), [(1, [1, 1, 1]), (2, [0, 1, 1]), (3, [0, 0, 1]), (4, [0, 0, 1])]
)
def test_the_tolerance_is_half_the_inscribed_radius(shift: int, pairs: list[int]) -> None:
    # 12.5, 25 and 50 mm for half, once and twice the tolerance.
    (only,) = check(cube(), ([(7 + shift, 7, 7)], 50.0, 51.0)).checks
    assert [other.scale for other in only.sensitivity] == [0.5, 1.0, 2.0]
    assert [other.pairs for other in only.sensitivity] == pairs
    assert [other.hot_spots_left for other in only.sensitivity] == [1 - n for n in pairs]
    assert [other.regions_left for other in only.sensitivity] == [1 - n for n in pairs]
    assert len(only.pairs) == pairs[1]


def test_both_sides_of_a_disagreement_are_reported() -> None:
    found = check(cube(), ([(10, 7, 7), (11, 7, 7)], 50.0, 51.0))
    (only,) = found.checks
    (spot,), (left,) = only.unmatched_hot_spots, only.unmatched_regions
    assert (spot.zone, spot.nearest_region) == (1, 0)
    assert spot.nearest_distance_m == pytest.approx(0.03)  # to the nearest cell, not the mean
    assert (left.region, left.zone, left.nearest_zone, left.cell_count) == (0, 1, 1, 2)
    assert left.nearest_distance_m == pytest.approx(0.03)
    assert left.volume_m3 == pytest.approx(2e-6)
    assert left.solid_by_s == 51.0
    assert quantities(found) == [
        "hot_spots_without_last_to_freeze_region",
        "last_to_freeze_regions_without_hot_spot",
    ]
    assert not only.agrees


def test_a_small_hot_spot_has_the_tolerance_of_the_grids() -> None:
    ids = sand(9, 9, 9)
    ids[block((3, 3, 3), 3)] = CASTING  # inscribed radius 2 cells; half of it is 10 mm
    (corner,) = check(ids, ([(5, 5, 5)], 50.0, 51.0)).checks
    assert corner.pairs[0].tolerance_m == pytest.approx(0.01 * math.sqrt(3.0))
    assert corner.pairs[0].distance_m == pytest.approx(0.01 * math.sqrt(3.0))


def test_grids_with_other_cells() -> None:
    # The hot spots on cells of 5 mm: 18 across, so the hot spot lies half a cell off the middle.
    ids = cube()
    fine = np.repeat(np.repeat(np.repeat(ids, 2, 0), 2, 1), 2, 2)
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    (only,) = check_hot_spots(hot_spots(fine, 0.005), run_of(domain, given), [given]).checks
    assert only.pairs[0].distance_m == pytest.approx(0.0025 * math.sqrt(3.0))


def test_the_pairs_are_as_many_as_possible_and_then_the_nearest() -> None:
    random = np.random.default_rng(5)
    for _ in range(300):
        rows, columns = random.integers(1, 5, size=2)
        distance = random.integers(0, 9, size=(rows, columns)).astype(float)
        tolerance = random.integers(0, 9, size=rows).astype(float)
        best = (0, 0.0)
        for count in range(1, min(rows, columns) + 1):
            for chosen in itertools.combinations(range(rows), count):
                for partners in itertools.permutations(range(columns), count):
                    cells = list(zip(chosen, partners, strict=True))
                    if all(distance[i, j] <= tolerance[i] for i, j in cells):
                        best = max(best, (count, -sum(distance[c] for c in cells)))
        found = module._match(distance, tolerance)
        assert (len(found), -sum(distance[cell] for cell in found)) == best
        assert all(distance[i, j] <= tolerance[i] for i, j in found)


# --- order ----------------------------------------------------------------------------------


def two_cubes(second: int) -> NDArray[np.uint8]:
    """A cube of 9 cells and one of ``second`` cells, with much sand between them."""
    ids = sand(45, 15, 15)
    ids[block((3, 3, 3), 9)] = CASTING
    ids[block((30, 3, 3), second)] = CASTING
    return ids


@pytest.mark.parametrize(
    ("second", "large_s", "small_s", "conflicts", "agreements", "undecided"),
    [
        (5, (50.0, 51.0), (20.0, 21.0), (), 1, 0),
        (5, (20.0, 21.0), (50.0, 51.0), ((1, 2),), 0, 0),
        (5, (20.0, 21.0), (20.5, 21.5), (), 0, 1),  # may be the same time
        (9, (20.0, 21.0), (50.0, 51.0), (), 0, 1),  # the same size
    ],
)
def test_larger_hot_spots_should_freeze_later(
    second: int,
    large_s: tuple[float, float],
    small_s: tuple[float, float],
    conflicts: tuple[tuple[int, int], ...],
    agreements: int,
    undecided: int,
) -> None:
    middle = second // 2
    found = check(
        two_cubes(second),
        ([(7, 7, 7)], *large_s),
        ([(30 + middle, 3 + middle, 3 + middle)], *small_s),
    )
    (only,) = found.checks
    assert len(only.pairs) == 2
    assert only.order_conflicts == conflicts
    assert (only.order_agreements, only.order_undecided) == (agreements, undecided)
    assert only.agrees == (not conflicts)
    assert quantities(found) == ["hot_spot_order_conflicts"] * len(conflicts)


# --- circumstances --------------------------------------------------------------------------

AWAY: Last = ([(11, 7, 7)], 50.0, 51.0)
"""At the +x face of the cube, 40 mm from its middle and so 15 mm beyond the tolerance."""
FAR: Last = ([(11, 11, 7)], 50.0, 51.0)
"""At its edge, 56.6 mm from the middle: beyond what the grids leave open (25 + 17.3 mm)."""


def circumstances(ids: NDArray[np.uint8], *last: Last | None) -> tuple[set[str], set[str]]:
    (only,) = check(ids, *last).checks
    return (
        {str(c) for left in only.unmatched_hot_spots for c in left.circumstances},
        {str(c) for left in only.unmatched_regions for c in left.circumstances},
    )


def test_nothing_is_claimed_where_nothing_was_found() -> None:
    assert circumstances(cube(), FAR) == (set(), set())


def test_a_miss_by_less_than_the_grids_resolve() -> None:
    assert circumstances(cube(), AWAY) == ({"resolution"}, {"resolution"})


@pytest.mark.parametrize(
    ("material_id", "name", "area"),
    [
        (CHILL, "chill", "chill_area_m2"),
        (RISER, "riser", "riser_area_m2"),
        (GATING, "gating", "gating_area_m2"),
    ],
)
def test_what_touches_the_zone(material_id: int, name: str, area: str) -> None:
    ids = cube()
    ids[1:3, 4:6, 4:7] = material_id  # 2 x 3 cells touch the cube
    ids[12, 13, 13] = material_id  # and this one does not
    (only,) = check(ids, FAR).checks
    (spot,), (left,) = only.unmatched_hot_spots, only.unmatched_regions
    assert spot.circumstances == left.circumstances == (Circumstance(name),)
    assert getattr(spot.surroundings, area) == pytest.approx(6e-4)
    assert spot.surroundings.sand_gap_m is None
    assert left.surroundings == spot.surroundings


@pytest.mark.parametrize(("gap", "thin"), [(1, True), (9, True), (11, False)])
def test_thin_sand_between_two_bodies(gap: int, thin: bool) -> None:
    # Thin is less than the inscribed diameter, 10 cells.
    ids = sand(35, 15, 15)
    ids[block((3, 3, 3), 9)] = CASTING
    ids[block((12 + gap, 3, 3), 9)] = CASTING
    second: Last = ([(12 + gap, 11, 7)], 50.0, 51.0)
    (only,) = check(ids, FAR, second).checks
    found = [(left.circumstances, left.surroundings) for left in only.unmatched_hot_spots]
    found += [
        (left.circumstances, left.surroundings or found[0][1]) for left in only.unmatched_regions
    ]
    assert len(found) == 4
    for named, around in found:
        assert named == ((Circumstance.THIN_SAND,) if thin else ())
        assert around.sand_gap_m == pytest.approx(gap * CELL_M)


def test_the_thinnest_sand_against_a_walk_along_every_line() -> None:
    random = np.random.default_rng(3)
    for _ in range(20):
        ids = random.choice([CASTING, SAND, CHILL, RISER], p=[0.2, 0.6, 0.1, 0.1], size=(6, 5, 7))
        zones = np.where(ids == CASTING, random.integers(0, 4, size=ids.shape), 0).astype(np.int32)
        expected: dict[int, int] = {}
        for start in np.argwhere(zones > 0):
            for step in (*np.eye(3, dtype=int), *-np.eye(3, dtype=int)):
                at, gap = start + step, 0
                while all(at >= 0) and all(at < ids.shape) and ids[tuple(at)] == SAND:
                    at, gap = at + step, gap + 1
                inside = all(at >= 0) and all(at < ids.shape)
                if gap and inside and ids[tuple(at)] in (CASTING, RISER):
                    zone = int(zones[tuple(start)])
                    expected[zone] = min(gap, expected.get(zone, gap))
        around = module._surroundings(domain_of(ids.astype(np.uint8)), zones, 3)
        assert [a.sand_gap_m for a in around] == [
            pytest.approx(expected[zone] * CELL_M) if zone in expected else None
            for zone in (1, 2, 3)
        ]


def test_a_region_in_a_riser_that_the_hot_spots_do_not_know() -> None:
    ids = cube()
    ids = np.concatenate([ids, sand(8, 15, 15)])
    ids[12:20, 5:10, 5:10] = RISER
    (only,) = check(ids, ([(7, 7, 7)], 50.0, 51.0), ([(18, 7, 7)], 80.0, 81.0)).checks
    assert len(only.pairs) == 1
    (left,) = only.unmatched_regions
    assert (left.zone, left.surroundings) == (None, None)
    assert left.circumstances == (Circumstance.RISER,)


def test_a_second_region_at_one_hot_spot() -> None:
    found = circumstances(cube(), ([(7, 7, 7)], 50.0, 51.0), ([(9, 7, 7)], 40.0, 41.0))
    assert found == (set(), {"partner_taken"})


def test_a_hot_spot_whose_metal_froze_with_that_of_its_neighbor() -> None:
    (only,) = check(two_cubes(5), ([(7, 7, 7)], 50.0, 51.0)).checks
    (left,) = only.unmatched_hot_spots
    assert left.zone == 2
    assert left.circumstances == (Circumstance.FROZE_WITH_NEIGHBOR,)


def test_metal_that_is_not_solid_at_the_end() -> None:
    found = check(cube(), None)
    (only,) = found.checks
    (left,) = only.unmatched_hot_spots
    assert (left.nearest_region, left.nearest_distance_m) == (None, None)
    assert left.circumstances == (Circumstance.NOT_SOLID_AT_END,)
    assert only.regions_not_solid == 1
    assert not only.agrees
    assert quantities(found) == [
        "hot_spots_without_last_to_freeze_region",
        "hot_spot_check_regions_not_solid",
    ]


# --- connectivity ---------------------------------------------------------------------------


@pytest.mark.parametrize("differ", [False, True])
def test_both_connectivities(differ: bool) -> None:
    domain = domain_of(cube())
    middle: Last = ([(7, 7, 7)], 50.0, 51.0)
    extra: Last = ([(4, 4, 4)], 30.0, 31.0)
    # The same region has another number when a region that split came before it.
    faces = liquid(domain, middle, *([extra] if differ else []))
    corners = liquid(domain, None, middle, connectivity=26)
    corners = LiquidRegionsResult(corners.regions[1:], (), END_S, 26, 1)
    found = check_hot_spots(hot_spots(cube()), run_of(domain, faces, corners), [faces, corners])
    assert [one.connectivity for one in found.checks] == [6, 26]
    assert found.connectivity_matters is differ
    assert ("hot_spot_check_connectivity" in quantities(found)) is differ
    assert found.provenance["connectivity"] == [6, 26]
    assert json.loads(json.dumps(found.provenance)) == found.provenance


# --- refused --------------------------------------------------------------------------------


def moved(cells: int) -> NDArray[np.uint8]:
    return np.roll(cube(), cells, axis=0)


@pytest.mark.parametrize("cells", [-3, 3])
def test_a_shift_that_the_grids_can_explain_is_accepted(cells: int) -> None:
    # The difference is 3 cells thick: a radius of 2 cells, and the diagonals are 3.5 cells.
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    check_hot_spots(hot_spots(moved(cells)), run_of(domain, given), [given])


def test_another_casting_is_refused() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    run = run_of(domain, given)
    half = cube()
    half[3:7] = SAND  # 5 of 9 cells are left: the other 4 are a slab with a radius of 2 cells
    check_hot_spots(hot_spots(half), run, [given])
    far = sand(60, 15, 15)
    far[block((40, 3, 3), 9)] = CASTING
    for other in (hot_spots(far), hot_spots(cube(), 10.0)):  # elsewhere, and in millimeters
        with pytest.raises(ValueError, match="not of the same casting"):
            check_hot_spots(other, run, [given])


def test_metal_only_in_the_run_is_refused_unless_it_is_a_riser() -> None:
    ids = two_cubes(9)
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    with pytest.raises(ValueError, match="in the run and not in the grid of the hot spots"):
        check_hot_spots(hot_spots(cube()), run_of(domain, given), [given])
    ids[30:39][ids[30:39] == CASTING] = RISER
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    check_hot_spots(hot_spots(cube()), run_of(domain, given), [given])


def test_regions_of_another_run_are_refused() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    spots, run = hot_spots(cube()), run_of(domain, given)
    longer = LiquidRegionsResult(given.regions, (), END_S + 1.0, 6, 1)
    larger = liquid(domain_of(sand(40, 40, 40)), ([(39, 39, 39)], 50.0, 51.0))
    for other in (liquid(domain, ([(7, 7, 7)], 60.0, 61.0)), longer, larger):
        with pytest.raises(ValueError, match="not those of the run"):
            check_hot_spots(spots, run, [other])


def test_arguments_that_make_no_sense() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    spots, run = hot_spots(cube()), run_of(domain, given)
    refused: list[tuple[Any, Any, Any, type[Exception]]] = [
        (spots, run, [], ValueError),
        (spots, run, [given, given], ValueError),
        (spots, run, [None], TypeError),
        (spots, None, [given], TypeError),
        (None, run, [given], TypeError),
    ]
    for analysis, result, regions, error in refused:
        with pytest.raises(error):
            check_hot_spots(analysis, result, regions)
