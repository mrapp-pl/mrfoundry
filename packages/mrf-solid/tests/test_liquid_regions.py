"""Tests of the tracking of liquid regions during a run.

Most tests drive the observer directly with drawn states, so the expected regions can be read
off the drawing. In a drawing the rows run along x and the columns along y; there is one cell
along z. The materials are fictitious, with round values, and must not be copied into
data/materials.
"""

from __future__ import annotations

import dataclasses
import json
import math
import tracemalloc
from collections import deque
from collections.abc import Sequence
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial
from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh import MaterialCategory, MaterialDomain, MaterialEntry, MaterialTable
from mrfoundry.solid import (
    Adiabatic,
    InstantFill,
    IsolationCause,
    LiquidRegion,
    LiquidRegions,
    LiquidRegionsResult,
    ObservedRun,
    ObservedStep,
    ObserverReport,
    OuterConditions,
    RegionEnd,
    RegionOrigin,
    RunSettings,
    SolidificationResult,
    ThermalState,
    liquid_regions,
    simulate_solidification,
)
from mrfoundry.solid.run_setup import set_up_run

CASTING, RISER, GATING, SAND = 1, 2, 3, 4
TABLE = MaterialTable(
    (
        MaterialEntry(CASTING, "fictitious_alloy", MaterialCategory.CASTING),
        MaterialEntry(RISER, "fictitious_alloy", MaterialCategory.RISER),
        MaterialEntry(GATING, "fictitious_alloy", MaterialCategory.GATING),
        MaterialEntry(SAND, "fictitious_sand", MaterialCategory.SAND),
    )
)
IDS = {"C": CASTING, "R": RISER, "G": GATING, "s": SAND, " ": 0}

ORIGIN_M = (1.0, 2.0, 3.0)
SPACING_M = (0.01, 0.02, 0.03)
CELL_M3 = 6e-6

type Drawing = str | Sequence[str]


def entry(prop: str, unit: str, value: float | None = None, **extra: Any) -> dict[str, Any]:
    given: dict[str, Any] = {
        "property": prop,
        "unit": unit,
        "description": "Fictitious.",
        "confidence": "low",
        "origin": "literature",
        "source": {"bibtex_key": "Fixture2000", "page": "1"},
        **extra,
    }
    if value is not None:
        given |= {"value": value, "valid_range": {"min": 0.0, "max": math.inf, "unit": unit}}
    return given


def table(prop: str, unit: str, value: float) -> dict[str, Any]:
    return entry(prop, unit, temperature_k=[200.0, 1300.0], values=[value, value])


def material(name: str, *entries: dict[str, Any], **fields: Any) -> ResolvedMaterial:
    model = Material.model_validate(
        {
            "id": name,
            "description": "Fictitious material for tests, not a real one.",
            "properties": [e for e in entries if "value" in e],
            "tables": [e for e in entries if "values" in e],
            **fields,
        }
    )
    return ResolvedMaterial(
        model, {e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries}
    )


def materials() -> dict[str, ResolvedMaterial]:
    common = (
        entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0),
        table("specific_heat_j_per_kg_k", "J/(kg*K)", 100.0),
        table("thermal_conductivity_w_per_m_k", "W/(m*K)", 10.0),
    )
    given = [
        material(
            "fictitious_alloy",
            *common,
            entry("latent_heat_j_per_kg", "J/kg", 20000.0),
            entry("melting_temperature_k", "K", 800.0),
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        material("fictitious_sand", *common, kind="mold"),
        material(
            "fictitious_contact",
            entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1000.0),
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_sand",
        ),
    ]
    return {m.id: m for m in given}


def cells(drawing: Drawing) -> NDArray[Any]:
    """The characters of a drawing, shape (rows, columns, 1)."""
    rows = [drawing] if isinstance(drawing, str) else list(drawing)
    return np.array([list(row) for row in rows])[:, :, np.newaxis]


def observed_run(ids: NDArray[Any]) -> ObservedRun:
    domain = MaterialDomain(ids.astype(np.uint8), ORIGIN_M, SPACING_M, TABLE)
    setup = set_up_run(
        domain, materials(), InstantFill(1000.0, 300.0), OuterConditions(open_metal=Adiabatic())
    )
    return ObservedRun(
        domain=domain,
        alloy=setup.materials["fictitious_alloy"],
        problem=setup.problem,
        metal_table=setup.metal_table,
        metal_cells=np.flatnonzero(np.isin(domain.material_ids, TABLE.metal_ids)),
    )


def drive(
    ids: NDArray[Any], masks: Sequence[NDArray[np.bool_]], observer: LiquidRegions
) -> tuple[LiquidRegionsResult, tuple[RuleWarning, ...]]:
    """Show the observer steps of one second, from ``masks[0]`` at time zero.

    A solid cell has exactly the enthalpy at which the alloy is fully solid, a liquid cell the
    next larger number. Sand is far above both and cells outside the domain hold NaN, so a
    mistake there cannot pass. As in a run, two states share their memory in turn.
    """
    run = observed_run(ids)
    solid = run.metal_table.fully_solid_enthalpy_j_per_m3
    assert solid is not None
    buffers = [np.full(ids.shape, 7e77) for _ in range(2)]

    def write(into: NDArray[Any], mask: NDArray[np.bool_]) -> None:
        into[...] = np.where(mask, np.nextafter(solid, np.inf), solid)
        into[ids == SAND] = 1e30
        into[ids == 0] = np.nan

    observer.start(run)
    write(buffers[0], masks[0])
    for number, mask in enumerate(masks[1:]):
        old, new = buffers
        write(new, mask)
        observer.observe(
            ObservedStep(
                float(number), 1.0, number + 1.0, ThermalState(old, old), ThermalState(new, new)
            )
        )
        old[...] = 7e77
        buffers.reverse()
    buffers[0][...] = 7e77
    report = observer.finish()
    return observer.result, report.warnings


def track(
    bodies: Drawing, *states: Drawing, connectivity: int = 6, every_steps: int = 1
) -> LiquidRegionsResult:
    """Track drawn states: ``#`` is metal that is not fully solid."""
    drawn = cells(bodies)
    ids = np.vectorize(IDS.__getitem__)(drawn)
    masks = [cells(state) == "#" for state in states]
    return drive(ids, masks, LiquidRegions(connectivity=connectivity, every_steps=every_steps))[0]


def life(region: LiquidRegion) -> tuple[Any, ...]:
    """Origin, first time and cells, parents, end and its time."""
    return (
        region.origin,
        region.start_s,
        region.start_cell_count,
        region.parents,
        region.end,
        region.end_s,
    )


def isolations(region: LiquidRegion) -> list[tuple[Any, ...]]:
    """Cause, last time before, time, cells left and the time a riser cell was back."""
    return [
        (event.cause, event.seen_s, event.time_s, event.cell_count, event.fed_again_s)
        for event in region.isolations
    ]


START, SPLIT, MERGE, REMELT = RegionOrigin
NO_RISER, CUT_OFF, RISER_FROZE, REMELTED, INHERITED = IsolationCause
SOLID, HAS_SPLIT, MERGED = RegionEnd


# --- Labels ---------------------------------------------------------------------------------


def flood_fill(mask: NDArray[np.bool_], connectivity: int) -> NDArray[np.int32]:
    """Labels from 1 in the order of the lowest linear cell index, by a plain search."""
    offsets = [
        offset
        for offset in product((-1, 0, 1), repeat=3)
        if any(offset) and (connectivity == 26 or sum(map(abs, offset)) == 1)
    ]
    labels = np.zeros(mask.shape, dtype=np.int32)
    count = 0
    for start in np.ndindex(mask.shape):  # the order of the linear index
        if not mask[start] or labels[start]:
            continue
        count += 1
        labels[start] = count
        queue = deque([start])
        while queue:
            cell = queue.popleft()
            for offset in offsets:
                near = tuple(c + o for c, o in zip(cell, offset, strict=True))
                inside = all(0 <= n < size for n, size in zip(near, mask.shape, strict=True))
                if inside and mask[near] and not labels[near]:
                    labels[near] = count
                    queue.append(near)
    return labels


@pytest.mark.parametrize("connectivity", [6, 26])
@pytest.mark.parametrize("share", [0.05, 0.2, 0.35, 0.6])
def test_the_labels_are_those_of_a_plain_search_in_the_same_order(
    connectivity: int, share: float
) -> None:
    rng = np.random.default_rng(2181)
    for shape in [(9, 8, 7), (1, 12, 9), (12, 1, 9), (9, 12, 1), (3, 4, 20), (20, 4, 3)]:
        for _ in range(5):
            mask = rng.random(shape) < share
            labels, count = liquid_regions.label_regions(mask, connectivity)
            expected = flood_fill(mask, connectivity)
            np.testing.assert_array_equal(labels, expected)
            assert count == expected.max()


def test_a_region_that_is_joined_late_keeps_the_order_of_its_lowest_cell() -> None:
    # Read row by row, the outer comb begins before the bar inside it, although its two arms
    # are found to be one region only in the last row.
    mask = cells(["#...#", "#.#.#", "#.#.#", "#...#", "#####"]) == "#"
    labels, count = liquid_regions.label_regions(mask, 6)
    assert (count, labels[0, 0, 0], labels[0, 4, 0], labels[1, 2, 0]) == (2, 1, 1, 2)


@pytest.mark.parametrize(("connectivity", "expected"), [(6, 2), (26, 1)])
def test_cells_that_touch_at_an_edge_are_connected_only_with_26(
    connectivity: int, expected: int
) -> None:
    result = track(["CC", "CC"], ["#.", ".#"], ["..", ".."], connectivity=connectivity)
    assert len(result.regions) == expected
    assert result.connectivity == connectivity


# --- One region -----------------------------------------------------------------------------


def test_a_region_shrinks_and_its_last_cells_are_its_last_to_freeze_region() -> None:
    result = track("sCCCCCs", ".#####.", "..###..", "...##..", ".......", ".......")
    (region,) = result.regions
    assert life(region) == (START, 0.0, 5, (), SOLID, 3.0)
    assert region.start_volume_m3 == pytest.approx(5 * CELL_M3)
    # The middle of cell y = 3: 2 m and three and a half cells of 0.02 m.
    assert region.start_centroid_m == pytest.approx((1.005, 2.07, 3.015))
    last = region.last_to_freeze
    assert last is not None
    np.testing.assert_array_equal(last.cells, [3, 4])
    assert last.cell_count == 2
    assert last.volume_m3 == pytest.approx(2 * CELL_M3)
    assert last.centroid_m == pytest.approx((1.005, 2.08, 3.015))
    assert (last.seen_s, last.solid_by_s) == (2.0, 3.0)
    assert result.splits == ()
    assert result.end_time_s == 4.0


def test_the_linear_index_and_the_position_count_all_three_axes() -> None:
    ids = np.full((4, 5, 6), CASTING)
    first = np.zeros(ids.shape, dtype=np.bool_)
    first[2:4, 3:5, 1:4] = True
    last = np.zeros_like(first)
    last[3, 4, 2:4] = True
    result, _ = drive(ids, [first, last, np.zeros_like(first)], LiquidRegions())
    freezing = result.regions[0].last_to_freeze
    assert freezing is not None
    np.testing.assert_array_equal(freezing.cells, [3 * 30 + 4 * 6 + 2, 3 * 30 + 4 * 6 + 3])
    assert freezing.centroid_m == pytest.approx((1.035, 2.09, 3.09))
    with pytest.raises(ValueError, match="read-only"):
        freezing.cells[0] = 0


def test_sand_and_cells_outside_the_domain_are_never_liquid() -> None:
    # Two bodies with sand, and two with nothing, between them: neither joins them.
    result = track("CCsC CC", "##.#.##", ".......")
    assert [region.start_cell_count for region in result.regions] == [2, 1, 2]


def test_a_region_that_grows_stays_the_same_region() -> None:
    result = track("CCCCC", "#####", ".#...", ".###.", ".....")
    (region,) = result.regions
    assert life(region) == (START, 0.0, 5, (), SOLID, 3.0)
    assert region.last_to_freeze is not None
    assert region.last_to_freeze.cell_count == 3


# --- Splits ---------------------------------------------------------------------------------


def test_a_split_records_its_time_the_volumes_and_the_part_with_the_riser() -> None:
    result = track("CCCCCR", "######", "######", "##.###", "#...##", ".....#", "......")
    (split,) = result.splits
    assert (split.region, split.seen_s, split.time_s) == (0, 1.0, 2.0)
    assert result.regions[0].end is HAS_SPLIT
    assert result.regions[0].end_s == 2.0
    assert result.regions[0].last_to_freeze is None
    cold, fed = split.parts
    assert (cold, fed) == result.regions[1:]
    assert life(cold) == (SPLIT, 2.0, 2, (0,), SOLID, 4.0)
    assert life(fed) == (SPLIT, 2.0, 3, (0,), SOLID, 5.0)
    assert cold.start_volume_m3 == pytest.approx(2 * CELL_M3)
    assert fed.start_volume_m3 == pytest.approx(3 * CELL_M3)
    assert (cold.start_riser_cell_count, fed.start_riser_cell_count) == (0, 1)
    assert (cold.isolated, fed.isolated) == (True, False)
    assert isolations(cold) == [(CUT_OFF, 1.0, 2.0, 2, None)]
    assert fed.isolations == ()
    assert result.isolated_regions == (cold,)
    assert cold.last_to_freeze is not None
    np.testing.assert_array_equal(cold.last_to_freeze.cells, [0])


def test_gating_is_metal_but_no_riser() -> None:
    result = track("GGCRR", "#####", "##.##", ".....")
    assert [part.isolated for part in result.splits[0].parts] == [True, False]


def test_the_centroid_of_a_part_counts_from_the_corner_of_the_domain() -> None:
    # Sand around the metal, and solid metal around the parts.
    bodies = ["ssssssss", "sCCCCCCC", "sCCCCCCC"]
    states = [".#######"] * 3, ["........", "........", "..##.##."], ["........"] * 3
    first, second = track(bodies, *states).splits[0].parts
    # Row 2 and the columns 2 and 3, then 5 and 6.
    assert first.start_centroid_m == pytest.approx((1.025, 2.06, 3.015))
    assert second.start_centroid_m == pytest.approx((1.025, 2.12, 3.015))
    assert first.isolations[0].centroid_m == first.start_centroid_m


def test_a_region_can_fall_into_three_parts() -> None:
    result = track("CCCCCC", "######", "#.##.#", "......")
    (split,) = result.splits
    assert [part.start_cell_count for part in split.parts] == [1, 2, 1]


def test_two_regions_can_split_in_the_same_step() -> None:
    result = track(
        ["CCCC", "ssss", "CCCC"],
        ["####", "....", "####"],
        ["#.##", "....", "##.#"],
        ["....", "....", "...."],
    )
    first, second = result.splits
    assert (first.region, second.region) == (0, 1)
    assert [part.number for part in first.parts] == [2, 3]
    assert [part.number for part in second.parts] == [4, 5]
    assert [part.start_cell_count for part in first.parts + second.parts] == [1, 2, 2, 1]


def test_a_part_that_froze_before_it_was_seen_makes_no_split() -> None:
    # The left part is separate and gone within one step: only the shrinking can be seen.
    result = track("CCCCC", "#####", "...##", ".....")
    assert result.splits == ()
    assert len(result.regions) == 1


# --- Metal that melts again -----------------------------------------------------------------


def test_a_region_that_appears_while_another_one_vanishes_is_a_new_one() -> None:
    result = track("CCCCCR", "##....", "...##.", "......")
    gone, new = result.regions
    assert life(gone) == (START, 0.0, 2, (), SOLID, 1.0)
    assert life(new) == (REMELT, 1.0, 2, (), SOLID, 2.0)
    assert isolations(new) == [(REMELTED, 0.0, 1.0, 2, None)]
    assert result.splits == ()


def test_parts_that_join_again_become_one_new_region() -> None:
    result = track("CCCCR", "#####", "##.##", "#####", ".....")
    _, cold, fed, joined = result.regions
    assert life(cold) == (SPLIT, 1.0, 2, (0,), MERGED, 2.0)
    assert life(fed) == (SPLIT, 1.0, 2, (0,), MERGED, 2.0)
    assert life(joined) == (MERGE, 2.0, 5, (1, 2), SOLID, 3.0)
    assert cold.last_to_freeze is None
    # It holds a riser cell again; that the left part was isolated for a while stays recorded.
    assert not joined.isolated
    assert result.isolated_regions == (cold,)


def test_a_region_can_split_while_one_of_its_parts_joins_another_region() -> None:
    result = track("CCCCCCC", "####.##", "#.#####", ".......")
    left, right, part, joined = result.regions
    assert life(left)[4:] == (HAS_SPLIT, 1.0)
    assert life(right)[4:] == (MERGED, 1.0)
    assert life(part) == (SPLIT, 1.0, 1, (0,), SOLID, 2.0)
    assert life(joined) == (MERGE, 1.0, 5, (0, 1), SOLID, 2.0)
    (split,) = result.splits
    assert split.region == 0
    assert split.parts == (part, joined)


# --- Risers ---------------------------------------------------------------------------------


def test_a_body_without_a_riser_is_isolated_from_the_start() -> None:
    result = track("CCsCR", "##.##", "#..##", ".....")
    alone, fed = result.regions
    assert alone.origin is fed.origin is START
    # There is no earlier time at which it could have had a riser.
    assert isolations(alone) == [(NO_RISER, None, 0.0, 2, None)]
    assert not fed.isolated
    assert result.splits == ()


def test_a_region_is_isolated_once_its_riser_froze_without_a_split() -> None:
    # The riser is too small: it is solid while four, then two cells of the casting are not.
    result = track("CCCCRR", "######", "#####.", "#####.", "####..", ".##...", "......")
    (region,) = result.regions
    assert result.splits == ()
    assert life(region) == (START, 0.0, 6, (), SOLID, 5.0)
    assert result.isolated_regions == (region,)
    # One riser cell is enough to feed it, so nothing happens at time 1.
    assert isolations(region) == [(RISER_FROZE, 2.0, 3.0, 4, None)]
    (event,) = region.isolations
    assert event.volume_m3 == pytest.approx(4 * CELL_M3)
    # The middle of the cells y = 0 to 3.
    assert event.centroid_m == pytest.approx((1.005, 2.04, 3.015))


def test_a_single_cell_that_is_left_after_the_riser_froze_is_reported() -> None:
    (region,) = track("CCCR", "####", "#...", "....").regions
    assert isolations(region) == [(RISER_FROZE, 0.0, 1.0, 1, None)]


def test_a_riser_that_freezes_in_the_same_step_as_the_casting_leaves_no_isolated_region() -> None:
    (region,) = track("CCCR", "####", "..##", "....").regions
    assert region.isolations == ()
    assert not region.isolated


def test_a_split_in_the_step_in_which_the_riser_froze_cut_nothing_off() -> None:
    # No part holds a riser cell, so neither was cut off from one.
    result = track("CCCCR", "#####", "#.##.", ".....")
    assert result.regions[0].isolations == ()
    assert [isolations(part) for part in result.splits[0].parts] == [
        [(RISER_FROZE, 0.0, 1.0, 1, None)],
        [(RISER_FROZE, 0.0, 1.0, 2, None)],
    ]


def test_the_parts_of_an_isolated_region_were_isolated_before_they_separated() -> None:
    result = track("CCCCR", "#####", "####.", "#.##.", ".....")
    whole, *parts = result.regions
    assert isolations(whole) == [(RISER_FROZE, 0.0, 1.0, 4, None)]
    assert [isolations(part) for part in parts] == [
        [(INHERITED, 1.0, 2.0, 1, None)],
        [(INHERITED, 1.0, 2.0, 2, None)],
    ]
    # The parent leads to the event that took the riser away.
    assert [part.parents for part in parts] == [(0,), (0,)]


def test_a_merged_region_without_a_riser_is_isolated() -> None:
    # Two bodies that never had a riser: metal melts again between them.
    two = track("CCCCCR", "##.##.", "#####.", "......").regions[2]
    assert (two.origin, isolations(two)) == (MERGE, [(INHERITED, 0.0, 1.0, 5, None)])
    # One of the two had a riser, which is solid by the time they are one.
    last = track("CCCCCR", "##.###", "#####.", "......").regions[2]
    assert (last.origin, isolations(last)) == (MERGE, [(RISER_FROZE, 0.0, 1.0, 5, None)])


def test_a_riser_cell_that_melts_again_ends_the_isolation_but_does_not_erase_it() -> None:
    (region,) = track("CCR", "###", "##.", "##.", "###", "#..", "...").regions
    assert isolations(region) == [
        (RISER_FROZE, 0.0, 1.0, 2, 3.0),
        (RISER_FROZE, 3.0, 4.0, 1, None),
    ]
    assert region.isolated
    twice = track("CCR", "###", "##.", "###", "##.", "###", "...").regions[0]
    assert [event.fed_again_s for event in twice.isolations] == [2.0, 4.0]
    fed_at_last = track("CCR", "###", "##.", "###", "...")
    assert fed_at_last.isolated_regions == fed_at_last.regions
    assert [event.fed_again_s for event in fed_at_last.regions[0].isolations] == [2.0]
    grown = track("CCR", "##.", "###", "...").regions[0]
    assert isolations(grown) == [(NO_RISER, None, 0.0, 2, 1.0)]


def test_a_merged_region_was_cut_off_only_by_a_split_of_a_parent_with_a_riser() -> None:
    # Cells 1-3 never had a riser cell. They split, and one part reaches a riser cell that
    # melted, but that split took no riser away from the other part. This one merges with cells
    # 5-6, whose riser cell froze in the same step.
    regions = track("RCCCCCR", ".###.##", "##.###.", ".......").regions
    assert isolations(regions[0]) == [(NO_RISER, None, 0.0, 3, None)]
    assert regions[3].parents == (0, 1)
    assert isolations(regions[3]) == [(RISER_FROZE, 0.0, 1.0, 3, None)]


def test_labeling_every_second_step_finds_a_frozen_riser_later_and_with_less_left() -> None:
    states = ("CCCCR", "#####", "####.", "###..", ".#...", ".....")
    (fine,), (coarse,) = track(*states).regions, track(*states, every_steps=2).regions
    assert isolations(fine) == [(RISER_FROZE, 0.0, 1.0, 4, None)]
    assert isolations(coarse) == [(RISER_FROZE, 0.0, 2.0, 3, None)]
    # Frozen riser and solid casting between two labelings: the isolation is not seen.
    (missed,) = track("CCR", "###", "##.", "...", every_steps=2).regions
    assert missed.isolations == ()


# --- How often the regions are labeled ------------------------------------------------------


def test_labeling_every_second_step_sees_less() -> None:
    states = ("CCCCCCC", "#######", "###.###", "##...##", "#......", ".......", ".......")
    fine, coarse = track(*states), track(*states, every_steps=2)
    assert (fine.splits[0].seen_s, fine.splits[0].time_s) == (0.0, 1.0)
    assert (coarse.splits[0].seen_s, coarse.splits[0].time_s) == (0.0, 2.0)
    assert [part.start_cell_count for part in fine.splits[0].parts] == [3, 3]
    assert [part.start_cell_count for part in coarse.splits[0].parts] == [2, 2]
    # Finely the left part is last seen as one cell; coarsely both cells of time 2 remain.
    fine_last, coarse_last = fine.regions[1].last_to_freeze, coarse.regions[1].last_to_freeze
    assert fine_last is not None
    assert coarse_last is not None
    assert (fine_last.cell_count, fine_last.seen_s, fine_last.solid_by_s) == (1, 3.0, 4.0)
    assert (coarse_last.cell_count, coarse_last.seen_s, coarse_last.solid_by_s) == (2, 2.0, 4.0)


def test_the_end_of_the_run_is_always_labeled() -> None:
    result = track("CCC", "###", ".#.", "...", every_steps=5)
    (region,) = result.regions
    assert life(region)[4:] == (SOLID, 2.0)
    assert region.last_to_freeze is not None
    assert region.last_to_freeze.cell_count == 3
    assert (result.every_steps, result.end_time_s) == (5, 2.0)


def test_unchanged_cells_are_not_labeled_again_but_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    shapes = []
    label = liquid_regions.label_regions

    def spy(mask: NDArray[np.bool_], connectivity: int) -> tuple[NDArray[np.int32], int]:
        shapes.append(mask.shape)
        return label(mask, connectivity)

    monkeypatch.setattr(liquid_regions, "label_regions", spy)
    bodies = ["CCCCC"] * 4
    full, some, none = ["#####"] * 4, [".....", ".###.", "..#..", "....."], ["....."] * 4
    result = track(bodies, full, full, some, some, some, none, none)
    # Only the box around the liquid is labeled, and nothing where there is none.
    assert shapes == [(4, 5, 1), (2, 3, 1)]
    last = result.regions[0].last_to_freeze
    assert last is not None
    assert (last.seen_s, last.solid_by_s) == (4.0, 5.0)


# --- The end of the run and the report ------------------------------------------------------


def test_a_run_that_ends_with_liquid_left_says_so_and_invents_nothing() -> None:
    ids = np.array([CASTING] * 5).reshape(1, 5, 1)
    masks = [cells(state) == "#" for state in ("#####", "##.##", "#...#", "....#")]
    observer = LiquidRegions()
    result, warnings = drive(ids, masks, observer)
    open_region = result.regions[2]
    assert life(open_region) == (SPLIT, 1.0, 2, (0,), None, None)
    assert open_region.last_to_freeze is None
    assert result.regions[1].last_to_freeze is not None
    (warning,) = warnings
    assert warning.quantity == liquid_regions.OPEN_REGIONS_QUANTITY
    assert warning.value == pytest.approx(CELL_M3)
    assert "1 region" in warning.message
    assert "3 s" in warning.message


def test_an_isolated_region_is_a_result_and_no_warning() -> None:
    ids = np.array([CASTING] * 3).reshape(1, 3, 1)
    masks = [cells(state) == "#" for state in ("###", "#.#", "...")]
    result, warnings = drive(ids, masks, LiquidRegions())
    assert len(result.isolated_regions) == 3
    assert warnings == ()


def test_the_report_holds_the_settings_as_json() -> None:
    observer = LiquidRegions(connectivity=26, every_steps=4, name="corners")
    observer.start(observed_run(np.full((1, 2, 1), CASTING)))
    liquid = ThermalState(np.full((1, 2, 1), 1e30), np.zeros((1, 2, 1)))
    observer.observe(ObservedStep(0.0, 1.0, 1.0, liquid, liquid))
    provenance = observer.finish().provenance
    assert json.loads(json.dumps(provenance)) == {
        "name": "mrfoundry.solid.liquid_regions",
        "version": liquid_regions.LIQUID_REGIONS_VERSION,
        "connectivity": 26,
        "every_steps": 4,
    }
    assert observer.name == "corners"
    assert LiquidRegions().name == "liquid_regions"


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        ({"connectivity": 18}, ValueError),
        ({"connectivity": 6.0}, TypeError),
        ({"every_steps": 0}, ValueError),
        ({"every_steps": True}, TypeError),
        ({"every_steps": 1.5}, TypeError),
        ({"name": " "}, ValueError),
    ],
)
def test_settings_that_cannot_be_used_are_refused(
    settings: dict[str, Any], error: type[Exception]
) -> None:
    with pytest.raises(error, match=next(iter(settings))):
        LiquidRegions(**settings)


def test_an_alloy_without_a_fully_solid_enthalpy_is_refused() -> None:
    run = observed_run(np.full((1, 2, 1), CASTING))
    table = dataclasses.replace(run.metal_table, fully_solid_enthalpy_j_per_m3=None)
    with pytest.raises(ValueError, match="fictitious_alloy is fully solid is not known"):
        LiquidRegions().start(dataclasses.replace(run, metal_table=table))


def test_there_is_a_result_only_after_the_run_and_each_run_begins_anew() -> None:
    observer = LiquidRegions()
    with pytest.raises(RuntimeError, match="no complete run"):
        _ = observer.result
    ids = np.array([CASTING] * 3).reshape(1, 3, 1)
    masks = [cells(state) == "#" for state in ("###", "#.#", "...")]
    first, _ = drive(ids, masks, observer)
    second, _ = drive(ids, masks, observer)
    assert [life(region) for region in first.regions] == [life(r) for r in second.regions]
    observer.start(observed_run(ids))
    with pytest.raises(RuntimeError, match="no complete run"):
        _ = observer.result


# --- Against a plain tracker with sets ------------------------------------------------------


def plain_tracker(
    ids: NDArray[Any],
    masks: Sequence[NDArray[np.bool_]],
    times_s: Sequence[float],
    connectivity: int,
) -> tuple[list[Any], list[Any]]:
    """The regions and splits of the states ``masks`` at ``times_s``, in the form of ``found``."""
    regions: list[list[Any]] = []
    splits: list[list[Any]] = []
    alive: dict[int, frozenset[int]] = {}
    riser = set(np.flatnonzero(ids == RISER).tolist())
    seen_s = None
    for time_s, mask in zip(times_s, masks, strict=True):
        labels = flood_fill(mask, connectivity).reshape(-1)
        now: dict[int, frozenset[int]] = {}
        split_into: dict[int, list[int]] = {}
        parts = [
            frozenset(np.flatnonzero(labels == n).tolist()) for n in range(1, labels.max() + 1)
        ]
        touched = {n: [part for part in parts if part & old] for n, old in alive.items()}
        for part in parts:
            parents = sorted(n for n in alive if part in touched[n])
            if len(parents) == 1 and len(touched[parents[0]]) == 1:
                now[parents[0]] = part
                events = regions[parents[0]][-1]
                if alive[parents[0]] & riser and not part & riser:
                    events.append([RISER_FROZE, seen_s, time_s, len(part), None])
                elif part & riser and not alive[parents[0]] & riser:
                    events[-1][-1] = time_s
                continue
            number = len(regions)
            regions.append(
                [time_s, len(part), tuple(parents), len(part & riser), None, None, None, []]
            )
            if not part & riser:
                fed = [n for n in parents if alive[n] & riser]
                if seen_s is None:
                    cause = NO_RISER
                elif not parents:
                    cause = REMELTED
                elif not fed:
                    cause = INHERITED
                elif any(other & riser for n in fed for other in touched[n]):
                    cause = CUT_OFF
                else:
                    cause = RISER_FROZE
                regions[number][-1].append([cause, seen_s, time_s, len(part), None])
            now[number] = part
            for parent in parents:
                split_into.setdefault(parent, []).append(number)
        for n, old in alive.items():
            if n in now:
                continue
            end = [SOLID, MERGED][len(touched[n])] if len(touched[n]) < 2 else HAS_SPLIT
            regions[n][4:7] = [end, time_s, sorted(old) if end is SOLID else None]
            if end is HAS_SPLIT:
                splits.append([n, seen_s, time_s, split_into[n]])
        alive = now
        seen_s = time_s
    return regions, sorted(splits)


def found(result: LiquidRegionsResult) -> tuple[list[Any], list[Any]]:
    """Start, cells, parents, riser cells, end, its time, last cells and isolations of each
    region; region, times and parts of each split."""
    regions = [
        [
            region.start_s,
            region.start_cell_count,
            region.parents,
            region.start_riser_cell_count,
            region.end,
            region.end_s,
            None if region.last_to_freeze is None else region.last_to_freeze.cells.tolist(),
            [list(event) for event in isolations(region)],
        ]
        for region in result.regions
    ]
    splits = [
        [split.region, split.seen_s, split.time_s, [part.number for part in split.parts]]
        for split in result.splits
    ]
    return regions, sorted(splits)


def random_states(rng: np.random.Generator) -> list[tuple[NDArray[Any], list[Any]]]:
    """Material IDs and states that shrink, split, melt again and end solid."""
    shape = (6, 7, 5)
    cases = []
    for first, keep, melt in [(1, 0.7, 0.0), (0.1, 0.7, 0.05), (1, 0.5, 0.1), (0.2, 0.3, 0.03)]:
        ids = np.where(rng.random(shape) < 0.2, RISER, CASTING)
        ids[rng.random(shape) < 0.1] = SAND
        masks = [(ids != SAND) & (rng.random(shape) < first)]
        for _ in range(9):
            random = rng.random(shape)
            masks.append(np.where(masks[-1], random < keep, random < melt) & (ids != SAND))
        masks.append(np.zeros(shape, dtype=np.bool_))
        cases.append((ids, masks))
    return cases


@pytest.mark.parametrize("connectivity", [6, 26])
def test_random_states_are_tracked_like_sets_of_cells(connectivity: int) -> None:
    regions: list[LiquidRegion] = []
    for ids, masks in random_states(np.random.default_rng(7)):
        result, warnings = drive(ids, masks, LiquidRegions(connectivity=connectivity))
        assert warnings == ()
        assert found(result) == plain_tracker(ids, masks, range(len(masks)), connectivity)
        regions += result.regions
    # The states went through every way to begin, to end and to be isolated.
    assert {region.origin for region in regions} == set(RegionOrigin)
    assert {region.end for region in regions} == set(RegionEnd)
    assert {event.cause for region in regions for event in region.isolations} == set(IsolationCause)


def test_the_centroids_are_the_means_of_the_cell_centers() -> None:
    ids, masks = random_states(np.random.default_rng(3))[0]
    result, _ = drive(ids, masks, LiquidRegions())
    labels = flood_fill(masks[2], 6)
    begun = [region for region in result.regions if region.start_s == 2.0]
    assert len(begun) > 2
    centers = [
        np.array(ORIGIN_M) + (np.argwhere(labels == n).mean(axis=0) + 0.5) * np.array(SPACING_M)
        for n in range(1, labels.max() + 1)
    ]
    for region in begun:
        assert any(region.start_centroid_m == pytest.approx(center) for center in centers)
    assert len({region.start_centroid_m for region in begun}) == len(begun)


def test_with_6_there_are_at_any_one_time_no_fewer_regions_than_with_26() -> None:
    differ = 0
    for ids, masks in random_states(np.random.default_rng(11)):
        counts = []
        for connectivity in (6, 26):
            result, _ = drive(ids, masks, LiquidRegions(connectivity=connectivity))
            alive, isolated = [], []
            for time_s in range(len(masks)):
                here = [r for r in result.regions if r.start_s <= time_s < (r.end_s or math.inf)]
                alive.append(len(here))
                isolated.append(
                    sum(
                        any(
                            event.time_s <= time_s < (event.fed_again_s or math.inf)
                            for event in region.isolations
                        )
                        for region in here
                    )
                )
            counts.append((np.array(alive), np.array(isolated)))
        (more, more_isolated), (fewer, fewer_isolated) = counts
        assert np.all(more >= fewer)
        assert np.all(more_isolated >= fewer_isolated)
        differ += int(np.count_nonzero(more_isolated > fewer_isolated))
    assert differ > 0


def test_over_a_whole_run_26_can_give_more_isolated_regions_than_6() -> None:
    # Two bodies that touch at an edge. The right one has a riser cell, which freezes first.
    states = (["##..", "..##"], ["##..", "..#."], ["#...", "..#."], ["....", "...."])
    with_6 = track(["CCss", "ssCR"], *states).isolated_regions
    with_26 = track(["CCss", "ssCR"], *states, connectivity=26).isolated_regions
    assert [region.isolations[0].cause for region in with_6] == [NO_RISER, RISER_FROZE]
    # The whole, and then each of its two parts.
    assert [region.isolations[0].cause for region in with_26] == [
        RISER_FROZE,
        INHERITED,
        INHERITED,
    ]


# --- Whole runs -----------------------------------------------------------------------------


def dumbbell(sizes: tuple[int, int] = (6, 6), ends: tuple[int, int] = (CASTING, CASTING)) -> Any:
    """Two cubes of ``sizes`` cells joined along x by a neck of 2 x 2 x 4 cells, in sand."""
    pad, neck = 3, 4
    width = max(sizes) + 2 * pad
    ids = np.full((sum(sizes) + neck + 2 * pad, width, width), SAND, dtype=np.uint8)
    middle = slice(width // 2 - 1, width // 2 + 1)
    ids[pad + sizes[0] : pad + sizes[0] + neck, middle, middle] = CASTING
    for size, start, number in ((sizes[0], pad, ends[0]), (sizes[1], -pad - sizes[1], ends[1])):
        across = slice(width // 2 - size // 2, width // 2 + size // 2)
        ids[start : start + size, across, across] = number
    return ids


def simulate(ids: NDArray[Any], end_time_s: float = 1e4) -> tuple[Any, SolidificationResult]:
    observer = LiquidRegions()
    result = simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (0.01, 0.01, 0.01), TABLE),
        materials(),
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=end_time_s, stop_when_solid=True),
        observers=[observer],
    )
    return observer.result, result


def test_a_dumbbell_splits_when_its_neck_is_frozen_through() -> None:
    ids = dumbbell(ends=(CASTING, RISER))
    regions, run = simulate(ids)
    assert run.remelted_cells == 0
    (split,) = regions.splits
    # The liquid is cut at the cross section that is the first to be solid as a whole.
    metal = ids != SAND
    freezing_s = np.where(metal, run.solidification_time_s, 0.0)
    cut_s = freezing_s.max(axis=(1, 2))[3:-3].min()
    assert split.seen_s < cut_s <= split.time_s
    assert split.time_s - split.seen_s == pytest.approx(run.time_step.time_step_s)
    neck_s = freezing_s[9:13].max()
    assert 0.0 < split.time_s <= neck_s + run.time_step.time_step_s
    assert split.time_s < 0.5 * run.end_time_s  # long before the cubes are solid

    left, right = split.parts
    assert isolations(left) == [(CUT_OFF, split.seen_s, split.time_s, left.start_cell_count, None)]
    assert not right.isolated
    # Each part ends in the cells of its own half that froze last.
    for part, half in ((left, np.s_[:11]), (right, np.s_[11:])):
        last = part.last_to_freeze
        assert last is not None
        times = np.zeros_like(freezing_s)
        times[half] = freezing_s[half]
        assert times.reshape(-1)[last.cells].max() == times.max()
        assert last.seen_s < times.max() <= last.solid_by_s
        np.testing.assert_array_equal(last.cells, np.flatnonzero(times > last.seen_s))
    assert not any(w.quantity == liquid_regions.OPEN_REGIONS_QUANTITY for w in run.warnings)
    assert run.provenance["observers"]["liquid_regions"]["connectivity"] == 6


def test_a_riser_that_is_too_small_freezes_first_and_leaves_the_casting_isolated() -> None:
    # A riser of 2 x 4 x 4 cells on a face of a block of 8 x 8 x 8 cells, in sand.
    ids = np.full((16, 14, 14), SAND, dtype=np.uint8)
    ids[3:11, 3:11, 3:11] = CASTING
    ids[11:13, 5:9, 5:9] = RISER
    regions, run = simulate(ids)
    assert run.remelted_cells == 0
    assert regions.splits == ()
    (region,) = regions.regions
    (event,) = region.isolations
    assert event.cause is RISER_FROZE
    # The solver's own times say when the last riser cell was solid and what was left then.
    freezing_s = run.solidification_time_s
    assert event.seen_s is not None
    assert event.seen_s < freezing_s[ids == RISER].max() <= event.time_s
    left = freezing_s[ids == CASTING] > event.time_s
    assert event.cell_count == np.count_nonzero(left) > 0
    assert event.volume_m3 == pytest.approx(event.cell_count * 1e-6)
    # The numbers in the README of the package.
    assert (region.start_cell_count, event.cell_count) == (544, 244)
    assert event.time_s == pytest.approx(3.167, abs=5e-4)
    assert not any(w.quantity == liquid_regions.OPEN_REGIONS_QUANTITY for w in run.warnings)


class Masks:
    """Keeps the cells that are not solid at every step."""

    name = "masks"

    def start(self, run: ObservedRun) -> None:
        solid = run.metal_table.fully_solid_enthalpy_j_per_m3
        assert solid is not None
        self.solid_j_per_m3 = solid
        self.metal = np.isin(run.domain.material_ids, TABLE.metal_ids)
        self.times_s: list[float] = []
        self.masks: list[NDArray[np.bool_]] = []

    def observe(self, step: ObservedStep) -> None:
        if not self.masks:
            self._keep(step.start_s, step.old)
        self._keep(step.end_s, step.new)

    def _keep(self, time_s: float, state: ThermalState) -> None:
        self.times_s.append(time_s)
        self.masks.append(self.metal & (state.enthalpy_j_per_m3 > self.solid_j_per_m3))

    def finish(self) -> ObserverReport:
        return ObserverReport()


def test_a_run_with_remelting_is_tracked_with_both_connectivities_and_every_third_step() -> None:
    # Two bars that touch at an edge, with one cold sand cell at the end of the left one. It
    # freezes that end and lets it melt again; more sand at the far ends freezes all metal.
    ids = np.zeros((18, 6, 1), dtype=np.uint8)
    ids[1:9, 2] = CASTING
    ids[9:17, 3] = CASTING
    ids[13:17, 3] = RISER
    ids[8, 1] = SAND
    ids[1:3, 3:] = ids[14:17, :3] = SAND
    alloys = materials()
    alloys["fictitious_alloy"] = material(
        "fictitious_alloy",
        entry("density_solid_kg_per_m3", "kg/m3", 1000.0, at_temperature_k=300.0),
        table("specific_heat_j_per_kg_k", "J/(kg*K)", 100.0),
        table("thermal_conductivity_w_per_m_k", "W/(m*K)", 10.0),
        entry("latent_heat_j_per_kg", "J/kg", 2000.0),
        entry("melting_temperature_k", "K", 800.0),
        kind="alloy",
        family="cast_steel",
        thermal_model="cp_latent",
    )
    alloys["fictitious_contact"] = material(
        "fictitious_contact",
        entry("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", 1e6),
        kind="interface",
        alloy_id="fictitious_alloy",
        mold_id="fictitious_sand",
    )
    settings = [(6, 1), (26, 1), (6, 3), (26, 3)]
    observers = [LiquidRegions(connectivity=c, every_steps=k, name=f"{c}/{k}") for c, k in settings]
    seen = Masks()
    run = simulate_solidification(
        MaterialDomain(ids, (0.0, 0.0, 0.0), (0.002, 0.002, 0.002), TABLE),
        alloys,
        initial=InstantFill(1000.0, 300.0),
        settings=RunSettings(end_time_s=100.0, stop_when_solid=True),
        outer=OuterConditions(open_metal=Adiabatic()),
        observers=[*observers, seen],
    )
    assert run.remelted_cells > 0
    results = {}
    for (connectivity, every), observer in zip(settings, observers, strict=True):
        last = len(seen.masks) - 1
        steps = sorted({*range(0, last + 1, every), last})
        results[connectivity, every] = observer.result
        assert found(observer.result) == plain_tracker(
            ids, [seen.masks[i] for i in steps], [seen.times_s[i] for i in steps], connectivity
        )
    # With 26 the end that froze cuts the bars apart, and joins them when it melts again.
    assert [region.origin for region in results[26, 3].regions] == [START, SPLIT, SPLIT, MERGE]
    # The case tells the settings apart.
    assert len({str(found(result)) for result in results.values()}) == len(settings)


def test_a_symmetric_dumbbell_has_two_equal_parts() -> None:
    ids = dumbbell()
    regions, _ = simulate(ids)
    left, right = regions.splits[0].parts
    assert left.start_cell_count == right.start_cell_count
    assert left.end_s == right.end_s
    a, b = left.last_to_freeze, right.last_to_freeze
    assert a is not None
    assert b is not None
    assert a.cell_count == b.cell_count
    length_m = ids.shape[0] * 0.01
    assert a.centroid_m[0] == pytest.approx(length_m - b.centroid_m[0], abs=1e-12)
    assert a.centroid_m[1:] == pytest.approx(b.centroid_m[1:], abs=1e-12)


@pytest.mark.parametrize("order", [(1, 2, 0), (2, 0, 1), (1, 0, 2)])
def test_the_regions_do_not_depend_on_the_axes(order: tuple[int, int, int]) -> None:
    ids = dumbbell((4, 6), (RISER, CASTING))
    one, _ = simulate(ids)
    other, _ = simulate(np.ascontiguousarray(ids.transpose(order)))
    assert len(one.regions) == len(other.regions) == 3
    # The lowest linear index, and so the order of the parts, does depend on the axes: match
    # them by their place along the dumbbell.
    along = order.index(0)
    whole, *parts = one.regions
    other_parts = sorted(other.regions[1:], key=lambda part: part.start_centroid_m[along])
    for a, b in zip([whole, *parts], [other.regions[0], *other_parts], strict=True):
        assert life(a) == life(b)
        assert a.isolated == b.isolated
        assert b.start_centroid_m == pytest.approx([a.start_centroid_m[i] for i in order])
        if a.last_to_freeze is not None:
            assert b.last_to_freeze is not None
            assert a.last_to_freeze.cell_count == b.last_to_freeze.cell_count
            assert b.last_to_freeze.centroid_m == pytest.approx(
                [a.last_to_freeze.centroid_m[i] for i in order]
            )


def test_a_run_cut_off_early_warns_about_its_regions() -> None:
    regions, run = simulate(dumbbell(), end_time_s=0.2)
    assert [region.end for region in regions.regions] == [None]
    warning = next(w for w in run.warnings if w.quantity == liquid_regions.OPEN_REGIONS_QUANTITY)
    metal = run.domain.material_ids == CASTING
    left = np.count_nonzero(metal & np.isnan(run.solidification_time_s))
    assert warning.value == pytest.approx(left * 1e-6)


# --- the casting part of an isolated region, and the time of a step ------------------------


def casting_parts(region: LiquidRegion) -> list[tuple[int, Any]]:
    """Casting cells of each isolation, and the (row, column) of their center."""
    found = []
    for event in region.isolations:
        place = None
        if event.casting_center_m is not None:
            x, y, z = event.casting_center_m
            place = (round((x - 1.0) / 0.01 - 0.5, 6), round((y - 2.0) / 0.02 - 0.5, 6))
            assert z == pytest.approx(3.015)
        found.append((event.casting_cell_count, place))
    return found


def test_an_isolated_region_counts_its_casting_cells_without_the_gating() -> None:
    result = track("RCCCCCGG", "########", "#.######")
    [cut] = [region for region in result.regions if region.isolated]
    assert cut.isolations[0].cell_count == 6
    # Columns 2 to 5 are casting; their mean lies between 3 and 4, and the lower index wins.
    assert casting_parts(cut) == [(4, (0.0, 3.0))]


def test_an_isolated_region_of_gating_alone_has_no_casting_cell() -> None:
    result = track("RCCCGG", "######", "##..##")
    [cut] = [region for region in result.regions if region.isolated]
    assert casting_parts(cut) == [(0, None)]


def test_the_center_of_a_bent_region_lies_in_its_metal() -> None:
    bodies = ["CCCCCCC", "CssssCC", "CssssCC"]
    [region] = track(bodies, ["#######", "#....##", "#....##"], ["......."] * 3).regions
    [(count, place)] = casting_parts(region)
    assert count == 13
    # The mean is row 9/13, column 43/13: in the sand.
    assert place == (0.0, 3.0)


def test_each_region_of_one_labeling_has_its_own_casting_part() -> None:
    liquid = ["#########"] * 3
    result = track(["CCCsCCCCC", "sssssssss", "CsCCCsssR"], liquid, liquid)
    found = [casting_parts(region) for region in result.regions if region.isolated]
    assert found == [[(3, (0.0, 1.0))], [(5, (0.0, 6.0))], [(1, (2.0, 0.0))], [(3, (2.0, 3.0))]]


def test_a_riser_that_froze_leaves_the_casting_cells_of_that_time() -> None:
    [region] = track("RCCCC", "#####", "..###", "...#.").regions
    assert casting_parts(region) == [(3, (0.0, 3.0))]


@pytest.mark.parametrize("shape", [(2, 200, 200), (200, 2, 200), (200, 200, 2)])
def test_an_isolation_in_a_thin_plate_stays_within_the_stated_memory(
    shape: tuple[int, int, int],
) -> None:
    ids = np.full(shape, CASTING, dtype=np.uint8)
    along = 0 if shape[0] > 2 else 1
    np.moveaxis(ids, along, 0)[:4] = RISER
    late = ids == CASTING
    observer, run = LiquidRegions(), observed_run(ids)
    solid = run.metal_table.fully_solid_enthalpy_j_per_m3
    assert solid is not None
    states = [
        ThermalState(field, field)
        for field in (np.full(shape, solid + 1.0), np.where(late, solid + 1.0, solid))
    ]
    liquid_regions.label_regions(late, 6)  # loads SciPy, which would count otherwise
    tracemalloc.start()
    try:
        observer.start(run)
        observer.observe(ObservedStep(0.0, 1.0, 1.0, states[0], states[1]))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    observer.observe(ObservedStep(1.0, 1.0, 2.0, states[1], states[1]))
    observer.finish()
    assert peak <= observer.memory_bytes(run.domain)
    [region] = observer.result.regions
    assert region.isolations[0].casting_cell_count == np.count_nonzero(late)
    assert region.isolations[0].casting_center_m is not None


def test_the_time_of_a_step_is_measured_and_grows_with_the_labelings() -> None:
    ids = np.full((40, 40, 40), CASTING, dtype=np.uint8)
    ids[:, :, 30:] = RISER
    domain = MaterialDomain(ids, ORIGIN_M, SPACING_M, TABLE)
    each, seldom = LiquidRegions(), LiquidRegions(every_steps=1000)
    assert 0.0 < seldom.step_duration_s(domain) < each.step_duration_s(domain)
    with pytest.raises(RuntimeError):  # it is no run
        each.result  # noqa: B018


def test_a_domain_without_metal_takes_no_time() -> None:
    domain = MaterialDomain(np.full((2, 2, 2), SAND, dtype=np.uint8), ORIGIN_M, SPACING_M, TABLE)
    assert LiquidRegions().step_duration_s(domain) == 0.0
