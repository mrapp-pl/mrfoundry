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
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spot_convergence import position_reach_m
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots
from mrfoundry.core.validity import WarningCode
from mrfoundry.mesh import (
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    VoxelGrid,
)
from mrfoundry.solid import (
    Adiabatic,
    LiquidRegion,
    LiquidRegionsResult,
    OuterConditions,
    Side,
    SolidificationResult,
    SymmetryPlane,
)
from mrfoundry.solid.liquid_regions import (
    LIQUID_REGIONS_VERSION,
    LastToFreeze,
    RegionEnd,
    RegionOrigin,
)
from mrfoundry.solid.result import TimeStepRecord
from mrfoundry.workflow import Circumstance, HotSpotCheckResult, Verdict, check_hot_spots
from mrfoundry.workflow import hot_spot_check as module

CASTING, SAND, CHILL, RISER, GATING, SLEEVE = 1, 2, 3, 4, 5, 6
TABLE = MaterialTable(
    (
        MaterialEntry(CASTING, "alloy", MaterialCategory.CASTING),
        MaterialEntry(SAND, "sand", MaterialCategory.SAND),
        MaterialEntry(CHILL, "chill", MaterialCategory.CHILL),
        MaterialEntry(RISER, "alloy", MaterialCategory.RISER),
        MaterialEntry(GATING, "alloy", MaterialCategory.GATING),
        MaterialEntry(SLEEVE, "sleeve", MaterialCategory.SLEEVE),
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
    # Within 2.5 cells of the middle there are 1 + 6 + 12 + 8 + 6 + 24 + 24 = 81 of 729 cells.
    assert pair.covered_share == pytest.approx(81 / 729)
    assert pair.tested
    assert replace(pair, covered_share=0.5).tested
    assert not replace(pair, covered_share=0.51).tested
    assert not replace(pair, extended=True).tested
    assert not replace(pair, limited_by_grid=True).tested
    assert pair.circumstances == ()
    assert only.verdict is Verdict.AGREES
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


def test_only_a_miss_beyond_what_the_grids_leave_open_is_a_disagreement() -> None:
    # The tolerance is 25 mm and the grids leave 17.3 mm open on both sides of it.
    verdicts = [
        check(cube(), ([(7 + shift, 7 + other, 7)], 50.0, 51.0)).checks[0].verdict
        for shift, other in ((0, 0), (1, 0), (2, 0), (4, 0), (3, 3), (4, 2))
    ]
    assert verdicts == [
        Verdict.AGREES,  # 0 mm
        Verdict.UNDECIDED,  # 10 mm
        Verdict.UNDECIDED,  # 20 mm
        Verdict.UNDECIDED,  # 40 mm
        Verdict.DISAGREES,  # 42.4 mm
        Verdict.DISAGREES,  # 44.7 mm
    ]


@pytest.mark.parametrize("second", [(8, 7, 7), (8, 8, 7), (10, 7, 7)])
def test_a_second_region_near_the_hot_spot_is_no_disagreement(second: Cell) -> None:
    # A single cell can freeze apart from the rest, only because the walls are voxels.
    (only,) = check(cube(), ([(7, 7, 7)], 50.0, 51.0), ([second], 49.0, 50.0)).checks
    assert (len(only.pairs), len(only.unmatched_regions)) == (1, 1)
    assert only.verdict is Verdict.UNDECIDED


def test_two_equal_hot_spots_in_one_region_that_was_labeled_too_seldom() -> None:
    (only,) = check(two_cubes(9), ([(7, 7, 7), (34, 7, 7)], 10.0, 90.0)).checks
    (left,) = only.unmatched_hot_spots
    assert left.circumstances == (Circumstance.PARTNER_TAKEN,)
    assert only.verdict is Verdict.UNDECIDED


def test_a_small_hot_spot_has_the_tolerance_of_the_grids() -> None:
    ids = sand(9, 9, 9)
    ids[block((3, 3, 3), 3)] = CASTING  # inscribed radius 2 cells; half of it is 10 mm
    found = check(ids, ([(5, 5, 5)], 50.0, 51.0))
    (corner,) = found.checks
    assert corner.pairs[0].tolerance_m == pytest.approx(0.01 * math.sqrt(3.0))
    assert corner.pairs[0].distance_m == pytest.approx(0.01 * math.sqrt(3.0))
    # Even its corner is within the tolerance, so the pair shows nothing.
    assert corner.pairs[0].covered_share == 1.0
    assert not corner.pairs[0].tested
    assert corner.verdict is Verdict.UNDECIDED
    assert quantities(found) == ["hot_spot_check_untested_pairs"]


def test_a_hot_spot_smaller_than_the_reach_of_the_cells_is_never_a_clear_pair() -> None:
    ids = sand(11, 11, 11)
    ids[block((3, 3, 3), 5)] = CASTING  # inscribed radius 30 mm; half of it is below 17.3 mm
    (only,) = check(ids, ([(5, 5, 5)], 50.0, 51.0)).checks
    assert only.pairs[0].distance_m == pytest.approx(0.0, abs=1e-12)
    assert only.pairs[0].covered_share == pytest.approx(27 / 125)  # the 3 x 3 x 3 in the middle
    assert only.pairs[0].limited_by_grid
    assert only.verdict is Verdict.UNDECIDED


def test_the_covered_share_counts_only_the_cells_of_the_zone() -> None:
    # A small cube in the opening of a U, so inside the box around the zones of the U.
    ids = sand(31, 31, 13)
    ids[3:28, 3:28, 3:10] = CASTING
    ids[10:21, 10:28, 3:10] = SAND
    ids[block((13, 18, 4), 5)] = CASTING
    spots = hot_spots(ids)
    places = [np.array([spot.position_m]) for spot in spots.hot_spots]
    limits = np.full(len(places), 0.08)
    shares = module._covered_shares(spots, places, limits)
    others = 0
    for spot, place, share in zip(spots.hot_spots, places, shares.tolist(), strict=True):
        cells = np.argwhere(spots.zones > 0)
        away_m = np.linalg.norm(np.array(ORIGIN_M) + (cells + 0.5) * CELL_M - place[0], axis=1)
        own = spots.zones[tuple(cells.T)] == spot.zone
        assert share == pytest.approx(np.mean(away_m[own] <= 0.08))
        low, high = cells[own].min(axis=0), cells[own].max(axis=0)
        others += int(np.count_nonzero(np.all((cells >= low) & (cells <= high), axis=1) & ~own))
    assert others > 0  # otherwise the test shows nothing


def test_grids_with_other_cells() -> None:
    # The hot spots on cells of 5 mm: 18 across, so 8 cells share the middle, and the reported
    # position is one of them. The distance is that to the middle.
    ids = cube()
    fine = np.repeat(np.repeat(np.repeat(ids, 2, 0), 2, 1), 2, 2)
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    (only,) = check_hot_spots(hot_spots(fine, 0.005), run_of(domain, given), [given]).checks
    assert only.pairs[0].distance_m == pytest.approx(0.0, abs=1e-12)


def test_a_grid_that_begins_elsewhere_keeps_the_places_and_volumes_of_the_run() -> None:
    # The hot spots on cells of 5 mm in a box that begins 20 mm further along x and 10 mm along y.
    ids = cube()
    fine = np.repeat(np.repeat(np.repeat(ids[2:, 1:], 2, 0), 2, 1), 2, 2)
    x, y, z = ORIGIN_M
    grid = VoxelGrid(fine == CASTING, (x + 0.02, y + 0.01, z), (0.005,) * 3)
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0), FAR)
    found = check_hot_spots(find_hot_spots(distance_field_m(grid)), run_of(domain, given), [given])
    (only,) = found.checks
    assert only.pairs[0].region == 0
    assert only.pairs[0].distance_m == pytest.approx(0.0, abs=1e-12)
    (left,) = only.unmatched_regions
    assert left.nearest_distance_m == pytest.approx(0.04 * math.sqrt(2.0))
    assert left.volume_m3 == pytest.approx(1e-6)  # one cell of the run
    assert found.provenance["hot_spot_grid_origin_m"] == pytest.approx([x + 0.02, y + 0.01, z])
    assert found.provenance["run_origin_m"] == list(ORIGIN_M)
    assert found.provenance["hot_spot_grid_spacing_m"] == [0.005] * 3
    assert found.provenance["run_spacing_m"] == [CELL_M] * 3


@pytest.mark.parametrize(
    ("width", "tolerance_m"),
    [
        (3, (0.005 + 0.01) * math.sqrt(3.0) / 2.0),  # a cube: half of both diagonals
        (17, 0.01 * math.sqrt(3.0) / 2.0),  # a plate: half the diagonal of the run
    ],
)
def test_the_least_tolerance_with_other_cells(width: int, tolerance_m: float) -> None:
    # 30 mm thick, the hot spots on 5 mm: the inscribed radius is 15 mm in the voxels, and half of
    # it is less than either of the two.
    ids = sand(width + 6, width + 6, 9)
    ids[3 : 3 + width, 3 : 3 + width, 3:6] = CASTING
    fine = np.repeat(np.repeat(np.repeat(ids, 2, 0), 2, 1), 2, 2)
    domain = domain_of(ids)
    middle = 3 + width // 2
    given = liquid(domain, ([(middle, middle, 4)], 50.0, 51.0))
    (only,) = check_hot_spots(hot_spots(fine, 0.005), run_of(domain, given), [given]).checks
    (pair,) = only.pairs
    assert pair.inscribed_radius_m == pytest.approx(0.015)
    assert pair.extended is (width == 17)
    assert pair.tolerance_m == pytest.approx(tolerance_m)


@pytest.mark.parametrize(("shift", "limited"), [(1, False), (2, True)])
def test_the_reach_of_the_cells_is_that_of_both_grids(shift: int, limited: bool) -> None:
    # Hot spots on 2.5 mm and the run on 10 mm: half of both diagonals is 10.8 mm, and half the
    # radius 22.5 mm. So 10 mm is clearly a pair and 20 mm is not. With twice the coarse grid the
    # reach would be 17.3 mm, and 10 mm would not be clear.
    ids = cube()
    fine = np.repeat(np.repeat(np.repeat(ids, 4, 0), 4, 1), 4, 2)
    domain = domain_of(ids)
    given = liquid(domain, ([(7 + shift, 7, 7)], 50.0, 51.0))
    (only,) = check_hot_spots(hot_spots(fine, 0.0025), run_of(domain, given), [given]).checks
    assert only.pairs[0].tolerance_m == pytest.approx(only.pairs[0].inscribed_radius_m / 2.0)
    assert only.pairs[0].limited_by_grid is limited


def test_a_mirrored_casting_gives_the_same_result() -> None:
    # A cube of 10 cells; the middle lies between two cells of 10 mm.
    ids = sand(16, 16, 16)
    ids[block((3, 3, 3), 10)] = CASTING
    for last, mirrored in (((9, 7, 8), (6, 7, 8)), ((10, 7, 8), (5, 7, 8))):
        (one,), (other,) = (check(ids, ([cell], 50.0, 51.0)).checks for cell in (last, mirrored))
        assert one.sensitivity == other.sensitivity
        assert one.verdict is other.verdict
        if one.pairs:
            assert one.pairs[0].distance_m == pytest.approx(0.01 * math.sqrt(1.5**2 + 0.5))
            assert one.pairs[0].distance_m == pytest.approx(other.pairs[0].distance_m)


def test_the_place_of_a_hot_spot_is_the_middle_of_its_highest_cells_only() -> None:
    # A boss of 3 x 3 cells on the +x face. The cell (6, 7, 7) is 4 cells from the sand behind the
    # -x face; its mirror image (8, 7, 7) is sqrt(4^2 + 2^2) = 4.5 cells from that beside the boss.
    # The middle cell is 5 cells from the sand and still the only one so far away.
    ids = cube()
    ids[12:14, 6:9, 6:9] = CASTING
    (only,) = check(ids, ([(7, 7, 7)], 50.0, 51.0)).checks
    assert only.pairs[0].inscribed_radius_m == pytest.approx(0.05)
    assert only.pairs[0].distance_m == pytest.approx(0.0, abs=1e-12)


def test_only_the_cells_that_were_solid_last_count() -> None:
    # Labeled once, the region still had 81 cells; one at the surface was solid last.
    domain = domain_of(cube())
    slab = [(i, j, 7) for i in range(3, 12) for j in range(3, 12)]
    given = liquid(domain, (slab, 10.0, 90.0))
    run = run_of(domain, given)
    time_s = run.solidification_time_s.copy()
    time_s[11, 11, 7] = 60.0
    time_s[11, 10, 7] = 59.95  # less than a time step earlier: it may be the same time
    late = replace(run, solidification_time_s=time_s)
    (only,) = check_hot_spots(hot_spots(cube()), late, [given]).checks
    assert only.pairs == ()
    assert only.unmatched_regions[0].nearest_distance_m == pytest.approx(0.05)
    (even,) = check_hot_spots(hot_spots(cube()), run, [given]).checks
    assert even.pairs[0].distance_m == pytest.approx(0.0, abs=1e-12)
    assert even.pairs[0].farthest_m == pytest.approx(0.04 * math.sqrt(2.0))


@pytest.mark.parametrize(("shift", "limited"), [(0, False), (1, True), (2, True)])
def test_a_pair_that_the_grids_decide_says_so(shift: int, limited: bool) -> None:
    # The tolerance is 25 mm and the grids leave 17.3 mm open: only below 7.7 mm is it clear.
    (only,) = check(cube(), ([(7 + shift, 7, 7)], 50.0, 51.0)).checks
    assert only.pairs[0].limited_by_grid is limited


@pytest.mark.parametrize("size", range(2, 13))
@pytest.mark.parametrize("cells_m", [(0.01, 0.01, 0.01), (0.01, 0.02, 0.03)])
def test_a_cube_is_a_point_and_a_bar_is_not(size: int, cells_m: tuple[float, ...]) -> None:
    # Of the same outer size on both grids, so that only the cells differ.
    shape = [max(1, round(size * 0.03 / step)) for step in cells_m]
    for longer, extended in ((1, False), (6, True)):
        mask = np.pad(np.ones((shape[0] * longer, *shape[1:]), dtype=bool), 1)
        x, y, z = cells_m
        analysis = find_hot_spots(distance_field_m(VoxelGrid(mask, ORIGIN_M, (x, y, z))))
        assert len(analysis.hot_spots) == 1
        reach_m = position_reach_m(analysis)[0]
        compact_m = module.COMPACT_REACH_DIAGONALS * math.hypot(*cells_m)
        assert (reach_m > max(compact_m, analysis.hot_spots[0].inscribed_radius_m)) is extended


def test_a_plate_has_a_whole_middle_plane() -> None:
    # 11 cells thick: the inscribed radius is 60 mm. The position region is the middle plane with
    # one layer on each side: 5 cells deep, a diagonal of 1.7 below 6. The tolerance is 30 mm less
    # that diagonal.
    ids = sand(41, 41, 17)
    ids[3:38, 3:38, 3:14] = CASTING
    (inside,) = check(ids, ([(12, 28, 8)], 50.0, 51.0), ([(28, 12, 8)], 50.0, 51.0)).checks
    (pair,), (left,) = inside.pairs, inside.unmatched_regions
    assert pair.extended
    assert pair.tolerance_m == pytest.approx(0.03 - 0.01 * math.sqrt(3.0))
    assert not pair.tested
    # Two places in the plane, and nothing that speaks against the geometry.
    assert inside.verdict is Verdict.UNDECIDED
    assert pair.distance_m == pytest.approx(0.0, abs=1e-12)
    assert left.circumstances == (Circumstance.EXTENDED, Circumstance.PARTNER_TAKEN)
    (skin,) = check(ids, ([(12, 28, 13)], 50.0, 51.0)).checks
    assert skin.unmatched_regions[0].nearest_distance_m == pytest.approx(0.04)
    assert skin.verdict is Verdict.DISAGREES
    named = (Circumstance.EXTENDED,)
    assert skin.unmatched_hot_spots[0].circumstances == named
    assert skin.unmatched_regions[0].circumstances == named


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


def test_a_region_that_melted_is_a_partner_only_where_no_other_one_is_left() -> None:
    random = np.random.default_rng(6)
    for _ in range(300):
        rows, columns = random.integers(1, 5, size=2)
        distance = random.integers(0, 9, size=(rows, columns)).astype(float)
        tolerance = random.integers(0, 9, size=rows).astype(float)
        melted = random.random(columns) < 0.5
        best = (0, 0, 0.0)
        for count in range(1, min(rows, columns) + 1):
            for chosen in itertools.combinations(range(rows), count):
                for partners in itertools.permutations(range(columns), count):
                    cells = list(zip(chosen, partners, strict=True))
                    if all(distance[i, j] <= tolerance[i] for i, j in cells):
                        again = sum(int(melted[j]) for j in partners)
                        best = max(best, (count, -again, -sum(distance[c] for c in cells)))
        found = module._match(distance, tolerance, melted)
        again = sum(int(melted[j]) for _, j in found)
        assert (len(found), -again, -sum(distance[cell] for cell in found)) == best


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
        (7, (20.0, 21.0), (50.0, 51.0), (), 0, 1),  # 10 mm apart, less than a diagonal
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
    assert (only.verdict is Verdict.DISAGREES) == bool(conflicts)
    named = [(w.value, w.code) for w in found.warnings if w.quantity == "hot_spot_order_conflicts"]
    assert named == [(1.0, WarningCode.OUT_OF_RANGE)] * len(conflicts)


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
        (SLEEVE, "sleeve", "sleeve_area_m2"),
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


UNEVEN_M = (0.01, 0.02, 0.05)


def test_what_touches_a_zone_against_a_walk_from_every_cell() -> None:
    random = np.random.default_rng(3)
    for _ in range(40):
        ids = random.choice(
            [CASTING, SAND, CHILL, RISER, GATING], p=[0.06, 0.8, 0.06, 0.04, 0.04], size=(9, 8, 10)
        ).astype(np.uint8)
        zones = np.where(ids == CASTING, random.integers(0, 4, size=ids.shape), 0).astype(np.int32)
        area_m2 = {(zone, other): 0.0 for zone in (1, 2, 3) for other in (CHILL, RISER, GATING)}
        for start in np.argwhere(zones > 0):
            zone = int(zones[tuple(start)])
            for axis, sign in itertools.product(range(3), (1, -1)):
                step = sign * np.eye(3, dtype=int)[axis]
                at = start + step
                if (
                    all(at >= 0)
                    and all(at < ids.shape)
                    and ids[tuple(at)] in (CHILL, RISER, GATING)
                ):
                    area_m2[zone, int(ids[tuple(at)])] += math.prod(UNEVEN_M) / UNEVEN_M[axis]
        domain = MaterialDomain(ids, ORIGIN_M, UNEVEN_M, TABLE)
        for zone, around in enumerate(module._surroundings(domain, zones, 3), start=1):
            assert around.chill_area_m2 == pytest.approx(area_m2[zone, CHILL])
            assert around.riser_area_m2 == pytest.approx(area_m2[zone, RISER])
            assert around.gating_area_m2 == pytest.approx(area_m2[zone, GATING])


def test_the_values_of_another_grid_against_a_lookup_of_every_cell() -> None:
    random = np.random.default_rng(7)
    for _ in range(50):
        own, other = (
            VoxelGrid(
                np.ones(tuple(random.integers(2, 7, size=3)), dtype=bool),
                tuple(random.uniform(-0.05, 0.05, size=3).tolist()),
                tuple(random.uniform(0.01, 0.04, size=3).tolist()),
            )
            for _ in range(2)
        )
        values = random.integers(1, 100, size=other.shape)
        found = module._values_at(own, other, values)
        for cell in itertools.product(*(range(n) for n in own.shape)):
            at = []
            for axis in range(3):
                center = own.origin_m[axis] + (cell[axis] + 0.5) * own.spacing_m[axis]
                at.append(math.floor((center - other.origin_m[axis]) / other.spacing_m[axis]))
            inside = all(0 <= i < n for i, n in zip(at, other.shape, strict=True))
            assert found[cell] == (values[tuple(at)] if inside else 0)


@pytest.mark.parametrize("shift_m", [-0.006, -0.003, 0.0, 0.003, 0.006])
@pytest.mark.parametrize("cell_m", [0.01, 0.015, 0.02])
def test_a_chill_is_found_on_grids_that_do_not_line_up(shift_m: float, cell_m: float) -> None:
    # The whole face of the cube, 9 x 9 cells of 1 cm2, touches the chill on the grid of the run.
    ids = cube()
    ids[1:3, 3:12, 3:12] = CHILL
    domain = domain_of(ids)
    count = math.ceil(0.17 / cell_m)
    centers = [o - 0.01 + shift_m + (np.arange(count) + 0.5) * cell_m for o in ORIGIN_M]
    axes = [(c > o + 0.03) & (c < o + 0.12) for c, o in zip(centers, ORIGIN_M, strict=True)]
    mask = axes[0][:, None, None] & axes[1][None, :, None] & axes[2][None, None, :]
    x, y, z = (o - 0.01 + shift_m for o in ORIGIN_M)
    analysis = find_hot_spots(distance_field_m(VoxelGrid(mask, (x, y, z), (cell_m,) * 3)))
    given = liquid(domain, ([(11, 11, 11)], 50.0, 51.0))
    (only,) = check_hot_spots(analysis, run_of(domain, given), [given]).checks
    (left,) = only.unmatched_regions
    assert left.zone == 1
    assert left.surroundings is not None
    assert left.surroundings.chill_area_m2 == pytest.approx(81e-4)
    assert Circumstance.CHILL in left.circumstances


def test_metal_of_the_run_far_from_every_zone_has_no_zone() -> None:
    # A fin of one cell, too thin for the grid of the hot spots. Its cells have the zone of the
    # cube only up to what the two grids leave open, 17.3 mm.
    ids = sand(20, 15, 15)
    ids[:15] = cube()
    spots = hot_spots(ids)
    ids[12:18, 7, 7] = CASTING
    domain = domain_of(ids)
    given = liquid(domain, ([(12, 7, 7)], 50.0, 51.0), ([(17, 7, 7)], 50.0, 51.0))
    (only,) = check_hot_spots(spots, run_of(domain, given), [given]).checks
    assert [(left.region, left.zone) for left in only.unmatched_regions] == [(0, 1), (1, None)]


@pytest.mark.parametrize("cells_m", [(1.0, 1.0, 1.0), (1.0, 1.0, 2.0), (1.0, 1.0, 4.0)])
@pytest.mark.parametrize("round_hole", [False, True])
def test_the_width_of_a_turned_slot_and_of_a_turned_round_hole(
    cells_m: tuple[float, float, float], round_hole: bool
) -> None:
    # The true width is known. A line along a grid axis is longer in a slot, and shorter at the
    # edge of a hole. Voxels move each side by at most half a diagonal.
    random = np.random.default_rng(7)
    step_m = np.array(cells_m)
    turns = [np.eye(3)] + [np.linalg.qr(random.normal(size=(3, 3)))[0] for _ in range(12)]
    for turn in turns:
        width_m = random.uniform(3.0, 14.0) * math.sqrt(max(cells_m))
        count = np.ceil((width_m + 24.0) * 1.5 / step_m).astype(int)
        nx, ny, nz = count.tolist()
        centers_m = (
            np.moveaxis(np.indices((nx, ny, nz)), 0, -1) * step_m - (count - 1) * step_m / 2.0
        )
        x, y, z = np.moveaxis(centers_m @ turn, -1, 0)
        half_m = width_m / 2.0
        metal = (np.abs(x) < half_m + 8.0) & (np.abs(y) < half_m + 8.0) & (np.abs(z) < 12.0)
        metal &= (np.hypot(x, y) if round_hole else np.abs(x)) >= half_m
        ids = np.where(metal, CASTING, SAND).astype(np.uint8)
        domain = MaterialDomain(ids, ORIGIN_M, cells_m, TABLE)
        (around,) = module._surroundings(domain, metal.astype(np.int32), 1)
        assert around.sand_gap_m == pytest.approx(width_m, abs=math.hypot(*cells_m))


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_the_width_of_a_slot_across_cells_with_uneven_edges(axis: int) -> None:
    shape = [5, 5, 5]
    shape[axis] = 12
    metal = np.ones(shape, dtype=bool)
    np.moveaxis(metal, axis, 0)[4:7] = False  # 3 cells wide
    ids = np.where(metal, CASTING, SAND).astype(np.uint8)
    domain = MaterialDomain(ids, ORIGIN_M, UNEVEN_M, TABLE)
    (around,) = module._surroundings(domain, metal.astype(np.int32), 1)
    assert around.sand_gap_m == pytest.approx(3 * UNEVEN_M[axis])


@pytest.mark.parametrize("width", [*range(3, 25), 32, 40, 60])
def test_the_width_of_a_round_hole_along_an_axis(width: int) -> None:
    # With an even number of cells no cell is on the axis, and the one opposite is farther away.
    x = np.arange(width + 12) - (width + 11) / 2.0
    metal = np.repeat((np.hypot(x[:, None], x) >= width / 2.0)[:, :, None], 5, axis=2)
    ids = np.where(metal, CASTING, SAND).astype(np.uint8)
    (around,) = module._surroundings(domain_of(ids), metal.astype(np.int32), 1)
    assert around.sand_gap_m == pytest.approx(width * CELL_M, abs=CELL_M * math.sqrt(2.0))


def test_the_sand_between_two_edges_is_as_wide_as_at_the_edges() -> None:
    # Two wedges whose edges of one cell point at each other, 3 cells apart: the sand gets wider
    # to both sides, so the middle between the edges is its narrowest place.
    x, y, _ = np.indices((19, 11, 5))
    metal = np.abs(x - 9) >= 2 + np.abs(y - 5)
    ids = np.where(metal, CASTING, SAND).astype(np.uint8)
    (around,) = module._surroundings(domain_of(ids), metal.astype(np.int32), 1)
    assert around.sand_gap_m == pytest.approx(3 * CELL_M)


def test_only_the_face_between_casting_and_riser_is_the_area_of_the_riser() -> None:
    # The grid of the hot spots held the riser too, so its cells are in the zone.
    ids = sand(10, 7, 7)
    ids[2:5, 2:5, 2:5] = CASTING
    ids[5:8, 2:5, 2:5] = RISER
    zones = ((ids == CASTING) | (ids == RISER)).astype(np.int32)
    (around,) = module._surroundings(domain_of(ids), zones, 1)
    assert around.riser_area_m2 == pytest.approx(9e-4)


def test_a_chill_in_the_middle_of_the_sand_separates_the_two_sides() -> None:
    ids = sand(35, 15, 15)
    ids[block((3, 3, 3), 9)] = CASTING
    ids[block((17, 3, 3), 9)] = CASTING
    for middle, expected in ((SAND, 0.05), (CHILL, None)):
        ids[14, :, :] = middle
        zones = np.where(ids == CASTING, 1, 0).astype(np.int32)
        (around,) = module._surroundings(domain_of(ids), zones, 1)
        assert around.sand_gap_m == (None if expected is None else pytest.approx(expected))


@pytest.mark.parametrize("gap", [1, 2, 3, 4])
def test_the_narrowest_sand_between_two_balls_and_none_around_one(gap: int) -> None:
    x, y, z = np.indices((52, 25, 25)) - 12.0
    ball = np.sqrt(x**2 + y**2 + z**2) < 8.5
    both = ball | np.roll(ball, 17 + gap, axis=0)
    for metal, expected in ((ball, None), (both, gap * CELL_M)):
        ids = np.where(metal, CASTING, SAND).astype(np.uint8)
        (around,) = module._surroundings(domain_of(ids), metal.astype(np.int32), 1)
        assert around.sand_gap_m == (None if expected is None else pytest.approx(expected))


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
    # The other hot spot is far from it, and that changes nothing.
    middles: list[Last] = [([cell], 50.0, 51.0) for cell in ((7, 7, 7), (34, 7, 7))]
    (only,) = check(two_cubes(9), *middles, ([(9, 7, 7)], 40.0, 41.0)).checks
    assert only.unmatched_regions[0].circumstances == (Circumstance.PARTNER_TAKEN,)
    assert only.verdict is Verdict.UNDECIDED


def test_a_region_partly_in_the_riser_and_partly_in_the_gating_names_both() -> None:
    ids = np.concatenate([cube(), sand(8, 15, 15)])
    ids[12:16, 5:10, 5:10] = RISER
    ids[16:20, 5:10, 5:10] = GATING
    (only,) = check(ids, ([(7, 7, 7)], 50.0, 51.0), ([(15, 7, 7), (16, 7, 7)], 80.0, 81.0)).checks
    assert only.unmatched_regions[0].circumstances == (Circumstance.RISER, Circumstance.GATING)


def test_a_hot_spot_whose_metal_froze_with_that_of_its_neighbor() -> None:
    (only,) = check(two_cubes(5), ([(7, 7, 7)], 50.0, 51.0)).checks
    (left,) = only.unmatched_hot_spots
    assert left.zone == 2
    assert left.circumstances == (Circumstance.NONE_IN_ZONE,)


@pytest.mark.parametrize("last_cells_there", [False, True])
def test_a_region_that_reaches_into_the_zone_of_a_hot_spot(last_cells_there: bool) -> None:
    # Most of the region is in zone 1; one cell in zone 2, beyond its tolerance, is enough.
    cells = [(7, 7, 7), (7, 7, 8), (7, 7, 6)] + [(30, 3, 3)] * last_cells_there
    (only,) = check(two_cubes(9), (cells, 50.0, 51.0)).checks
    (left,) = only.unmatched_hot_spots
    assert (left.zone, left.nearest_region) == (2, 0)
    froze = () if last_cells_there else (Circumstance.NONE_IN_ZONE,)
    assert only.verdict is Verdict.DISAGREES
    assert left.circumstances == froze


def test_the_second_zone_is_reported_with_its_own_numbers() -> None:
    ids = two_cubes(7)
    ids[28:30, 4:6, 4:6] = CHILL
    far_corner: Last = ([(36, 9, 9), (36, 9, 8), (29, 13, 13)], 50.0, 51.0)
    (only,) = check(ids, ([(7, 7, 7)], 60.0, 61.0), None, far_corner).checks
    (spot,), (left,) = only.unmatched_hot_spots, only.unmatched_regions
    assert (spot.zone, spot.nearest_region) == (2, 2)
    assert spot.inscribed_radius_m == pytest.approx(0.04)
    assert (left.region, left.zone, left.nearest_zone) == (2, 2, 2)
    # The middle is the cell (33, 6, 6), so the nearest cell is 3, 3 and 2 cells away.
    assert spot.nearest_distance_m == pytest.approx(CELL_M * math.sqrt(22.0))
    assert left.nearest_distance_m == pytest.approx(CELL_M * math.sqrt(22.0))
    assert left.surroundings == spot.surroundings
    assert spot.surroundings.chill_area_m2 == pytest.approx(4e-4)


def test_two_hot_spots_at_one_region() -> None:
    # Two cubes of 9 cells, 1 cell apart, and one region between them within neither tolerance;
    # then twice the tolerance reaches it from both, but only one can have it.
    ids = sand(25, 15, 15)
    ids[block((3, 3, 3), 9)] = CASTING
    ids[block((13, 3, 3), 9)] = CASTING
    (only,) = check(ids, ([(11, 7, 7)], 50.0, 51.0)).checks
    assert [(o.pairs, o.hot_spots_left, o.regions_left) for o in only.sensitivity] == [
        (0, 2, 1),
        (0, 2, 1),
        (1, 1, 0),
    ]


def test_every_warning_counts_what_it_names() -> None:
    # In the first of two equal cubes: a pair, two regions at edges, and two more at edges whose
    # metal melted again. Nothing froze last in the second cube, and three regions stay liquid.
    corners = [([cell], 50.0, 51.0) for cell in ((11, 11, 7), (3, 3, 7))]
    early = [([cell], 20.0, 21.0) for cell in ((11, 3, 7), (3, 11, 7))]
    late = {(11, 3, 7): 60.0, (3, 11, 7): 60.0}
    middle: Last = ([(7, 7, 7)], 50.0, 51.0)
    found = remelted(two_cubes(9), late, middle, *corners, *early, None, None, None)
    assert {warning.quantity: warning.value for warning in found.warnings} == {
        "hot_spots_without_last_to_freeze_region": 1.0,
        "last_to_freeze_regions_without_hot_spot": 2.0,
        "hot_spot_check_regions_melted_again": 2.0,
        "hot_spot_check_regions_not_solid": 3.0,
    }
    assert {warning.code for warning in found.warnings} == {WarningCode.OUT_OF_RANGE}


def test_one_pair_that_shows_nothing_leaves_the_comparison_undecided() -> None:
    # Two pairs, and the grids decide the one that is 10 mm off.
    found = check(two_cubes(9), ([(8, 7, 7)], 50.0, 51.0), ([(34, 7, 7)], 50.0, 51.0))
    (warning,) = found.warnings
    assert (warning.quantity, warning.value) == ("hot_spot_check_untested_pairs", 1.0)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert [pair.tested for pair in found.checks[0].pairs] == [False, True]
    assert found.checks[0].verdict is Verdict.UNDECIDED


def test_metal_that_is_not_solid_at_the_end() -> None:
    found = check(cube(), None)
    (only,) = found.checks
    (left,) = only.unmatched_hot_spots
    assert (left.nearest_region, left.nearest_distance_m) == (None, None)
    assert left.circumstances == (Circumstance.NOT_SOLID_AT_END,)
    assert only.regions_not_solid == 1
    assert only.verdict is Verdict.UNDECIDED
    assert quantities(found) == [
        "hot_spots_without_last_to_freeze_region",
        "hot_spot_check_regions_not_solid",
    ]


def test_a_region_that_is_not_solid_beside_one_that_is() -> None:
    (only,) = check(cube(), FAR, None).checks
    (spot,), (left,) = only.unmatched_hot_spots, only.unmatched_regions
    assert spot.circumstances == left.circumstances == (Circumstance.NOT_SOLID_AT_END,)
    assert only.verdict is Verdict.DISAGREES  # a region is where no hot spot is
    (half,) = check(cube(), ([(7, 7, 7)], 50.0, 51.0), None).checks
    assert half.verdict is Verdict.UNDECIDED


def test_metal_labeled_too_seldom_to_see_a_region_of_its_own() -> None:
    # Both cubes were in one region at its only labeling; the second was solid 30 s earlier.
    ids = two_cubes(9)
    domain = domain_of(ids)
    given = liquid(domain, ([(7, 7, 7), (34, 7, 7)], 10.0, 90.0))
    run = run_of(domain, given)
    time_s = run.solidification_time_s.copy()
    time_s[34, 7, 7] = 20.0
    early = replace(run, solidification_time_s=time_s)
    (only,) = check_hot_spots(hot_spots(ids), early, [given]).checks
    (left,) = only.unmatched_hot_spots
    assert (left.zone, left.circumstances) == (2, (Circumstance.NOT_SEPARATED,))
    assert only.verdict is Verdict.UNDECIDED


def test_a_chill_at_a_pair_is_reported() -> None:
    ids = cube()
    ids[1:3, 3:12, 3:12] = CHILL
    (only,) = check(ids, ([(8, 7, 7)], 50.0, 51.0)).checks
    assert only.pairs[0].circumstances == (Circumstance.CHILL,)


@pytest.mark.parametrize("late_s", [90.0, math.nan])
def test_metal_that_melted_again_after_its_region_was_solid(late_s: float) -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7), (7, 7, 8)], 50.0, 51.0))
    run = run_of(domain, given)
    time_s = run.solidification_time_s.copy()
    time_s[7, 7, 8] = late_s
    later = replace(run, solidification_time_s=time_s, remelted_cells=1)
    (only,) = check_hot_spots(hot_spots(cube()), later, [given]).checks
    assert (len(only.pairs), only.pairs[0].solid_by_s) == (1, 51.0)
    with pytest.raises(ValueError, match="1 last cells were solid later than their regions"):
        check_hot_spots(hot_spots(cube()), replace(later, remelted_cells=0), [given])
    # The same metal in a later region: one of the two is left over.
    twice = liquid(
        domain, ([(7, 7, 7), (7, 7, 8)], 50.0, 51.0), ([(7, 7, 8)], late_s - 0.5, late_s + 0.5)
    )
    if not math.isnan(late_s):
        (only,) = check_hot_spots(hot_spots(cube()), later, [twice]).checks
        (left,) = only.unmatched_regions
        assert left.region == 1
        assert left.circumstances == (Circumstance.PARTNER_TAKEN,)
        assert only.verdict is Verdict.UNDECIDED


def test_a_cell_that_was_solid_within_a_time_step_did_not_melt_again() -> None:
    # Solid at 50.5 s, and its region at 50.45 s: the times are good to one time step, 0.1 s.
    domain = domain_of(cube())
    run = run_of(domain, liquid(domain, ([(7, 7, 7)], 50.0, 51.0), FAR))
    near = liquid(domain, ([(7, 7, 7)], 50.0, 50.45), ([(11, 11, 7)], 50.0, 50.45))
    (only,) = check_hot_spots(hot_spots(cube()), run, [near]).checks
    assert only.pairs[0].tested
    assert only.unmatched_regions[0].circumstances == ()


def test_a_left_over_region_that_melted_again_says_so() -> None:
    domain = domain_of(cube())
    given = liquid(domain, FAR)
    run = run_of(domain, given)
    time_s = run.solidification_time_s.copy()
    time_s[11, 11, 7] = 90.0
    later = replace(run, solidification_time_s=time_s, remelted_cells=1)
    (only,) = check_hot_spots(hot_spots(cube()), later, [given]).checks
    both = (Circumstance.MELTED_AGAIN, Circumstance.ALL_MELTED_AGAIN)
    assert only.unmatched_regions[0].circumstances == both


def remelted(
    ids: NDArray[np.uint8], late: dict[Cell, float], *last: Last | None
) -> HotSpotCheckResult:
    """The comparison when the cells of ``late`` were solid for good only at those times."""
    domain = domain_of(ids)
    given = liquid(domain, *last)
    run = run_of(domain, given)
    time_s = run.solidification_time_s.copy()
    for cell, at_s in late.items():
        time_s[cell] = at_s
    later = replace(run, solidification_time_s=time_s, remelted_cells=len(late))
    return check_hot_spots(hot_spots(ids), later, [given])


def test_an_edge_that_froze_first_and_melted_again_is_no_disagreement() -> None:
    # The edge was solid at 20 s, melted and was part of the metal that froze last in the middle.
    early: Last = ([(11, 11, 7)], 20.0, 21.0)
    final: Last = ([(7, 7, 7)], 89.5, 90.5)
    found = remelted(cube(), {(11, 11, 7): 60.0}, early, final)
    (only,) = found.checks
    assert [pair.region for pair in only.pairs] == [1]
    assert Circumstance.ALL_MELTED_AGAIN in only.unmatched_regions[0].circumstances
    assert only.verdict is Verdict.UNDECIDED
    assert quantities(found) == ["hot_spot_check_regions_melted_again"]
    # A second cell of the region that stayed solid did freeze last at the edge.
    early = ([(11, 11, 7), (11, 11, 8)], 20.0, 21.0)
    (part,) = remelted(cube(), {(11, 11, 7): 60.0}, early, final).checks
    assert part.unmatched_regions[0].circumstances == (Circumstance.MELTED_AGAIN,)
    assert part.verdict is Verdict.DISAGREES


def test_the_region_that_froze_for_good_is_the_partner_and_gives_the_order() -> None:
    # The middle of the large cube is solid at 20 s, melts and is solid for good at 79 s, after
    # the small cube.
    small: Last = ([(32, 5, 5)], 49.5, 50.5)
    early: Last = ([(7, 7, 7)], 20.0, 21.0)
    late = {(7, 7, 7): 79.0}
    (only,) = remelted(two_cubes(5), late, early, small, ([(7, 7, 7)], 78.5, 79.5)).checks
    assert [pair.region for pair in only.pairs] == [2, 1]
    assert (only.order_conflicts, only.order_agreements) == ((), 1)
    # Even when the final region is farther away.
    (off,) = remelted(two_cubes(5), late, early, small, ([(8, 7, 7)], 78.5, 79.5)).checks
    assert [pair.region for pair in off.pairs] == [2, 1]
    # Without it the early region is the only partner, but it shows nothing.
    found = remelted(two_cubes(5), late, early, small)
    (alone,) = found.checks
    assert [pair.region for pair in alone.pairs] == [0, 1]
    assert not alone.pairs[0].tested
    assert (alone.order_conflicts, alone.order_undecided) == ((), 1)
    assert alone.verdict is Verdict.UNDECIDED
    values = {warning.quantity: warning.value for warning in found.warnings}
    assert values["hot_spot_check_regions_melted_again"] == 1.0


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
    codes = [w.code for w in found.warnings if w.quantity == "hot_spot_check_connectivity"]
    assert codes == [WarningCode.OUT_OF_RANGE] * differ
    assert found.provenance["connectivity"] == [6, 26]
    record = found.to_provenance()
    assert json.loads(json.dumps(record, allow_nan=False)) == record
    assert record["liquid_regions_version"] == LIQUID_REGIONS_VERSION
    assert record["min_prominence_m"] == hot_spots(cube()).min_prominence_m
    assert [one["verdict"] for one in record["checks"]] == [
        "disagrees" if differ else "agrees",
        "agrees",
    ]
    assert record["checks"][1]["pairs"][0]["region"] == 1
    assert len(record["warnings"]) == len(found.warnings)


def test_one_last_cell_more_is_no_difference_between_the_connectivities() -> None:
    domain = domain_of(cube())
    faces = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    corners = liquid(domain, ([(7, 7, 7), (8, 8, 7)], 50.0, 51.0), connectivity=26)
    found = check_hot_spots(hot_spots(cube()), run_of(domain, faces, corners), [faces, corners])
    assert found.connectivity_matters is False


@pytest.mark.parametrize(
    ("faces", "corners"),
    [
        # Verdict, pairs and conflicts are the same each time; the rest is not.
        ([([(11, 11, 7)], 50.0, 51.0)], [([(11, 11, 7)], 50.0, 51.0), ([(3, 3, 7)], 40.0, 41.0)]),
        ([([(8, 7, 7)], 50.0, 51.0)], [([(9, 7, 7)], 50.0, 51.0)]),  # 10 and 20 mm: half is 12.5
    ],
)
def test_another_finding_with_the_same_verdict_is_a_difference(
    faces: list[Last], corners: list[Last]
) -> None:
    domain = domain_of(cube())
    six, more = liquid(domain, *faces), liquid(domain, *corners, connectivity=26)
    found = check_hot_spots(hot_spots(cube()), run_of(domain, six, more), [six, more])
    assert found.checks[0].verdict is found.checks[1].verdict
    assert found.connectivity_matters is True


# --- half a casting -------------------------------------------------------------------------

CUT = "hot_spot_check_zones_at_cut_face"


def check_cut(
    ids: NDArray[np.uint8],
    *last: Last,
    sides: Sequence[Side],
    cell_m: float = CELL_M,
    spots: HotSpotAnalysis | None = None,
) -> HotSpotCheckResult:
    """The check for a run with planes of symmetry on these sides of its box."""
    domain = domain_of(ids, cell_m)
    given = liquid(domain, *last)
    outer = OuterConditions({side: SymmetryPlane() for side in sides})
    run = replace(run_of(domain, given), provenance={"outer": outer.to_provenance()})
    return check_hot_spots(hot_spots(ids, cell_m) if spots is None else spots, run, [given])


def disagreements(found: HotSpotCheckResult) -> list[str]:
    return [warning.message for warning in found.warnings if warning.quantity != CUT]


def test_the_whole_cube_has_no_cut_face() -> None:
    ids = sand(32, 32, 32)
    ids[block((4, 4, 4), 24)] = CASTING
    last = [(i, j, k) for i in (15, 16) for j in (15, 16) for k in (15, 16)]
    found = check_cut(ids, (last, 81.8, 81.9), sides=[], cell_m=0.0025)
    # 30 mm in the voxels. analyze_casting_model with the exact surface of the 60 mm cube has 28.8.
    assert found.checks[0].pairs[0].inscribed_radius_m == pytest.approx(0.03, rel=1e-6)
    assert found.checks[0].verdict is Verdict.AGREES
    assert found.warnings == ()


@pytest.mark.parametrize("side", [side for side in Side if side is not Side.OUTSIDE])
def test_half_a_cube_warns_about_its_cut_face(side: Side) -> None:
    axis, upper = "xyz".index(side[0]), side.endswith("max")
    ids = sand(16, 32, 32)
    ids[:12, 4:28, 4:28] = CASTING  # 24 cells of 2.5 mm, cut in half
    last = np.zeros(ids.shape, dtype=bool)
    last[0, 15:17, 15:17] = True  # as in a calculated run of the half
    ids, last = (np.moveaxis(a[::-1] if upper else a, 0, axis).copy() for a in (ids, last))
    cells = [(int(i), int(j), int(k)) for i, j, k in np.argwhere(last)]
    found = check_cut(ids, (cells, 81.8, 81.9), sides=[side], cell_m=0.0025)
    without = check_cut(ids, (cells, 81.8, 81.9), sides=[], cell_m=0.0025)
    (spot,) = found.checks[0].unmatched_hot_spots
    # 15 mm in the voxels; analyze_casting_model with the exact surface has 13.7.
    assert spot.inscribed_radius_m == pytest.approx(0.015, rel=1e-6)
    assert found.checks[0].verdict is without.checks[0].verdict is Verdict.DISAGREES
    assert found.warnings[:-1] == without.warnings
    warning = found.warnings[-1]
    assert (warning.quantity, warning.value) == (CUT, 1.0)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert f"plane of symmetry ({side.value})" in warning.message
    assert "hot spot 1 touches it" in warning.message
    assert CUT not in quantities(without)


def test_a_plate_cut_along_its_middle_warns_although_nothing_disagrees() -> None:
    ids = sand(6, 32, 32)
    ids[:2, 4:28, 4:28] = CASTING  # half of a plate of 4 cells
    last = [(0, j, k) for j in (15, 16) for k in (15, 16)]
    found = check_cut(ids, (last, 5.0, 5.1), sides=[Side.X_MIN], cell_m=0.0025)
    assert found.checks[0].verdict is not Verdict.DISAGREES
    assert quantities(found)[-1] == CUT


def two_cubes_with_a_neck() -> NDArray[np.uint8]:
    """Cubes of 13 cells of 5 mm with a neck of 9 x 9 x 4 cells; the plane is at cell 18."""
    ids = sand(36, 19, 19)
    ids[3:16, 3:16, 3:16] = CASTING
    ids[20:33, 3:16, 3:16] = CASTING
    ids[16:20, 5:14, 5:14] = CASTING
    return ids


def test_the_cut_is_not_blamed_for_a_disagreement_that_the_whole_has_too() -> None:
    whole = two_cubes_with_a_neck()
    last = [(17, 9, 9), (18, 9, 9)], 80.0, 81.0
    entire = check_cut(whole, last, sides=[], cell_m=0.005)
    half = check_cut(whole[18:], ([(0, 9, 9)], 80.0, 81.0), sides=[Side.X_MIN], cell_m=0.005)
    assert entire.checks[0].verdict is half.checks[0].verdict is Verdict.DISAGREES
    assert not any("cut" in message or "cause" in message for message in disagreements(half))
    (warning,) = (warning for warning in half.warnings if warning.quantity == CUT)
    assert "cause" not in warning.message
    assert CUT not in quantities(entire)


def test_only_hot_spots_whose_zone_touches_the_cut_face_are_named() -> None:
    ids = sand(33, 24, 24)
    ids[:9, 3:21, 3:21] = CASTING
    ids[block((21, 8, 8), 9)] = CASTING  # apart from the half, and with the smaller radius
    at_cut, apart = sorted(hot_spots(ids).hot_spots, key=lambda spot: spot.position_m[0])
    last = ([(4, 12, 12)], 80.0, 81.0), ([(25, 12, 12)], 50.0, 51.0)
    found = check_cut(ids, *last, sides=[Side.X_MIN])
    assert {pair.zone for pair in found.checks[0].pairs} == {at_cut.zone, apart.zone}
    assert found.warnings[-1].value == 1.0
    assert f"hot spot {at_cut.zone} touches" in found.warnings[-1].message


def test_a_quarter_names_the_zones_at_both_planes_in_numeric_order() -> None:
    ids = sand(17, 21, 37)
    ids[block((10, 0, 1), 5)] = CASTING  # at the plane across y only
    for j, k in itertools.product((7, 14), range(1, 36, 7)):
        ids[block((0, j, k), 5)] = CASTING  # ten more at the plane across x only
    found = check_cut(ids, ([(2, 9, 3)], 50.0, 51.0), sides=[Side.X_MIN, Side.Y_MIN])
    warning = found.warnings[-1]
    assert (warning.quantity, warning.value) == (CUT, 11.0)
    assert "plane of symmetry (x_min, y_min)" in warning.message
    assert "hot spot 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 touches" in warning.message


def test_no_zone_at_the_plane_gives_no_warning() -> None:
    found = check_cut(cube(), ([(7, 7, 7)], 50.0, 51.0), sides=[Side.X_MIN, Side.Z_MAX])
    assert found.warnings == ()
    # One layer of sand before the plane.
    assert check_cut(cube()[2:], ([(5, 7, 7)], 50.0, 51.0), sides=[Side.X_MIN]).warnings == ()
    assert check_cut(cube()[:13], ([(7, 7, 7)], 50.0, 51.0), sides=[Side.X_MAX]).warnings == ()


def test_a_cut_face_across_long_cells_is_found() -> None:
    # Cells of 10 x 10 x 20 mm and the plane of symmetry at the upper end along z.
    ids = cube()[:, :, :8]
    cells_m = (CELL_M, CELL_M, 2 * CELL_M)
    domain = MaterialDomain(ids, ORIGIN_M, cells_m, TABLE)
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    outer = OuterConditions({Side.Z_MAX: SymmetryPlane()})
    run = replace(run_of(domain, given), provenance={"outer": outer.to_provenance()})
    spots = find_hot_spots(distance_field_m(VoxelGrid(ids == CASTING, ORIGIN_M, cells_m)))
    assert CUT in quantities(check_hot_spots(spots, run, [given]))


def test_a_side_with_another_condition_is_no_cut_face() -> None:
    ids = cube()[7:]
    domain = domain_of(ids)
    given = liquid(domain, ([(0, 7, 7)], 50.0, 51.0))
    outer = OuterConditions({Side.X_MIN: Adiabatic()})
    run = replace(run_of(domain, given), provenance={"outer": outer.to_provenance()})
    assert CUT not in quantities(check_hot_spots(hot_spots(ids), run, [given]))


@pytest.mark.parametrize("upper", [False, True])
@pytest.mark.parametrize(("beyond", "warns"), [(0, True), (1, True), (2, False)])
def test_metal_beyond_the_plane_has_no_cut_face(upper: bool, beyond: int, warns: bool) -> None:
    # Two layers more are within what the grids explain, so these hot spots are not refused.
    ids = cube()
    part = slice(None, 12 - beyond) if upper else slice(3 + beyond, None)
    x, y, z = ORIGIN_M
    spots = find_hot_spots(
        distance_field_m(
            VoxelGrid(ids == CASTING, (x - (part.start or 0) * CELL_M, y, z), (CELL_M,) * 3)
        )
    )
    middle = 7 - (part.start or 0)
    side = Side.X_MAX if upper else Side.X_MIN
    found = check_cut(ids[part], ([(middle, 7, 7)], 50.0, 51.0), sides=[side], spots=spots)
    assert (CUT in quantities(found)) is warns


def test_hot_spots_of_the_whole_are_refused_for_a_run_of_the_half() -> None:
    last = [(0, 7, 7)], 50.0, 51.0
    x, y, z = ORIGIN_M
    whole = find_hot_spots(
        distance_field_m(VoxelGrid(cube() == CASTING, (x - 0.07, y, z), (CELL_M,) * 3))
    )
    for sides, message in (
        ([Side.X_MIN], r"symmetry \(x_min\) and the hot spots .* a run of the whole casting"),
        ([Side.Y_MIN], "not of the same casting"),
        ([], "not of the same casting"),
    ):
        with pytest.raises(ValueError, match=message):
            check_cut(cube()[7:], last, sides=sides, spots=whole)


# --- provenance -----------------------------------------------------------------------------


def test_the_provenance_tells_the_inputs_apart() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    run = replace(run_of(domain, given), provenance={"sand": "one"})
    record = check_hot_spots(hot_spots(cube()), run, [given]).provenance
    grid = hot_spots(cube()).field.grid
    assert record["hot_spot_grid_mask_sha256"] == grid.mask_sha256
    assert record["run_material_ids_sha256"] == domain.material_ids_sha256
    assert record["hot_spot_grid_origin_m"] == record["run_origin_m"] == list(ORIGIN_M)
    assert record["hot_spot_grid_spacing_m"] == record["run_spacing_m"] == [CELL_M] * 3
    assert record["distance_reference"] == distance_field_m(grid).reference.value
    assert record["run"] == {"sand": "one"}
    exact = hot_spots(cube())
    field = replace(exact.field, reference=DistanceReference.SURFACE)
    other = check_hot_spots(replace(exact, field=field), run, [given]).provenance
    assert other["distance_reference"] == DistanceReference.SURFACE.value


# --- refused --------------------------------------------------------------------------------


def moved(cells: int, origin_m: float) -> HotSpotAnalysis:
    """The cube ``cells`` further along x, on a grid that begins ``origin_m`` further."""
    x, y, z = ORIGIN_M
    mask = np.roll(cube(), cells, axis=0) == CASTING
    return find_hot_spots(distance_field_m(VoxelGrid(mask, (x + origin_m, y, z), (CELL_M,) * 3)))


@pytest.mark.parametrize("cells", [-3, -2, 2, 3])
def test_how_much_of_a_shift_the_grids_can_explain(cells: int) -> None:
    # 3 layers hold a radius of 2 cells. One diagonal is 1.7 cells, that of both grids 3.5.
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    run = run_of(domain, given)
    check_hot_spots(moved(cells, 0.004), run, [given])
    if abs(cells) == 2:
        check_hot_spots(moved(cells, 0.0), run, [given])
    else:
        with pytest.raises(ValueError, match="not of the same casting"):
            check_hot_spots(moved(cells, 0.0), run, [given])


@pytest.mark.parametrize(
    ("shift_m", "cell_m", "coincide"),
    [
        ((0.0, 0.0, 0.0), 0.01, True),
        ((0.03, 0.0, -0.02), 0.01, True),
        ((0.0, 0.003, 0.0), 0.01, False),
        ((0.0, 0.0, -0.003), 0.01, False),
        ((0.0, 0.0, 0.0), 0.005, False),
    ],
)
def test_only_grids_whose_cells_are_the_same_boxes_coincide(
    shift_m: tuple[float, float, float], cell_m: float, coincide: bool
) -> None:
    # The origin is no multiple of the cells.
    x, y, z = 0.004, 0.021, 1.0
    dx, dy, dz = shift_m
    mask = np.ones((3, 3, 3), dtype=bool)
    one = VoxelGrid(mask, (x, y, z), (0.01,) * 3)
    other = VoxelGrid(mask, (x + dx, y + dy, z + dz), (cell_m,) * 3)
    assert module._cells_coincide(one, other) is coincide


def test_another_casting_is_refused() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    run = run_of(domain, given)
    thin, beside = sand(30, 15, 15), sand(30, 15, 15)
    thin[5:8, 3:12, 3:12] = CASTING  # too thin for the sphere, but no cell is shared
    beside[20:23, 3:12, 3:12] = CASTING
    wall = domain_of(thin)
    in_wall = liquid(wall, ([(6, 7, 7)], 50.0, 51.0))
    with pytest.raises(ValueError, match="share no metal"):
        check_hot_spots(hot_spots(beside), run_of(wall, in_wall), [in_wall])
    far = sand(60, 15, 15)
    far[7, 7, 7] = CASTING  # so that they share a cell
    far[block((40, 3, 3), 9)] = CASTING
    for other in (hot_spots(far), hot_spots(cube(), 10.0)):  # another cube, and millimeters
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
    # The cell was solid at 50.5 s. The times are good to one time step, 0.1 s.
    for other, reason in (
        (liquid(domain, ([(7, 7, 7)], 50.7, 51.7)), "region 0 was not solid at 50.7 s"),
        (liquid(domain, ([(7, 7, 7)], 49.3, 50.3)), "solid later than their regions"),
        (longer, "they end at 101 s"),
        (larger, "outside of its grid"),
    ):
        with pytest.raises(ValueError, match=f"not those of the run: .*{reason}"):
            check_hot_spots(spots, run, [other])
    # One cell that was solid too early, at 50.5 s, is enough.
    late_s = run.solidification_time_s.copy()
    late_s[7, 7, 8] = 51.0
    both = liquid(domain, ([(7, 7, 7), (7, 7, 8)], 50.8, 51.8))
    with pytest.raises(ValueError, match=r"region 0 was not solid at 50\.8 s"):
        check_hot_spots(spots, replace(run, solidification_time_s=late_s), [both])
    for near in ((50.55, 51.0), (50.0, 50.45)):
        check_hot_spots(spots, run, [liquid(domain, ([(7, 7, 7)], *near))])


def test_arguments_that_make_no_sense() -> None:
    domain = domain_of(cube())
    given = liquid(domain, ([(7, 7, 7)], 50.0, 51.0))
    spots, run = hot_spots(cube()), run_of(domain, given)
    refused: list[tuple[Any, Any, Any, type[Exception]]] = [
        (spots, run, [], ValueError),
        (spots, run, [given, given], ValueError),
        (spots, run, [given, replace(given, connectivity=26, every_steps=2)], ValueError),
        (spots, run, [None], TypeError),
        (spots, None, [given], TypeError),
        (None, run, [given], TypeError),
    ]
    for analysis, result, regions, error in refused:
        with pytest.raises(error):
            check_hot_spots(analysis, result, regions)
