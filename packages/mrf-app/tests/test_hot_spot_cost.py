"""Indicative cost of the hot spot step and of the convergence check
(docs/measurements/hot-spots.md, sections "Box and metal (2026-12-25)", "The window and its
child process (2026-12-28)", "Times of the window (2026-12-28)" and "Times of the step after #2977
and #2982 (2026-12-29)")."""

import inspect
import json
import math
import statistics
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR
from mrfoundry.app import hot_spot_cost
from mrfoundry.app.hot_spot_cost import (
    BLOCK_ONLY_MAX_CELLS,
    BLOCK_ONLY_MAX_VOXELS,
    BYTES_PER_GIB,
    CONVERGENCE_BLOCK_ONLY_MAX_CELLS,
    CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
    CONVERGENCE_MEASURED_MAX_CELLS,
    CONVERGENCE_MEASURED_VOXELS_RANGE,
    CONVERGENCE_TIME_RANGE_S,
    CONVERGENCE_WARNING_CELLS,
    CONVERGENCE_WARNING_VOXELS,
    CONVERGENCE_WINDOW_TIME_RANGE_S,
    MEASURED_MAX_CELLS,
    MEASURED_VOXELS_RANGE,
    REFINEMENT_VOXEL_FACTOR,
    TIME_RANGE_AT_WARNING_S,
    WARNING_CELLS,
    WARNING_VOXELS,
    WINDOW_TIME_RANGE_AT_WARNING_S,
    HotSpotCost,
    convergence_check_cost,
    hot_spot_step_cost,
)

MIB = 1024 * 1024
DATA = Path(__file__).parents[3] / "docs" / "measurements" / "data"
STEP_TIMES = DATA / "step-times-2026-12-29"

# Rows of the tables of the page: shape, voxels in the metal, cells of the box, median time in
# s, largest added memory of the 3 runs in MiB (rounded up to 0.1).
Row = tuple[str, int, int, float, float]
STEP_ROWS: list[Row] = [
    ("block", 1_021_650, 1_086_264, 0.65, 53.3),
    ("block", 3_000_000, 3_131_808, 1.52, 71.4),
    ("block", 5_041_316, 5_227_200, 2.51, 153.8),
    ("block", 10_091_250, 10_385_704, 5.07, 350.0),
    ("block", 30_163_104, 30_772_444, 14.76, 1105.1),
    ("tilted_plate", 1_009_714, 4_468_156, 1.95, 56.2),
    ("tilted_plate", 3_023_973, 13_238_784, 5.25, 244.4),
    ("tilted_plate", 5_023_517, 21_917_348, 8.59, 412.4),
    ("tilted_plate", 10_022_951, 43_506_960, 17.07, 848.0),
    ("tilted_cylinder", 1_010_137, 4_553_440, 2.06, 105.8),
    ("tilted_cylinder", 3_023_308, 13_476_650, 5.38, 234.5),
    ("tilted_cylinder", 5_037_498, 22_365_200, 8.34, 423.7),
    ("tilted_cylinder", 10_033_651, 44_351_142, 15.90, 795.0),
    ("housing", 1_588_685, 9_392_200, 5.86, 188.7),
    ("housing", 5_062_202, 29_693_118, 13.34, 463.1),
    ("housing_turned", 1_004_897, 27_157_634, 11.41, 423.6),
    ("housing_turned", 1_574_253, 42_427_212, 17.14, 693.0),
    ("housing_turned", 3_006_773, 80_760_966, 30.33, 1354.6),
    ("plate_80_bosses", 1_009_206, 9_650_330, 7.25, 147.3),
    ("plate_80_bosses", 5_015_329, 47_368_776, 24.12, 800.9),
    ("plate_80_bosses_fine", 5_029_102, 47_368_776, 81.59, 737.5),
]
# The same for the check: counts at h, four threads and then one.
CONVERGENCE_ROWS: list[Row] = [
    ("block", 305_970, 335_160, 1.50, 213.7),
    ("block", 642_600, 690_184, 3.16, 451.5),
    ("block", 1_021_650, 1_086_264, 4.97, 689.5),
    ("block", 3_000_000, 3_131_808, 13.44, 1683.6),
    ("tilted_plate", 304_249, 1_372_800, 4.49, 396.0),
    ("tilted_plate", 635_082, 2_827_440, 9.52, 724.3),
    ("tilted_plate", 1_009_714, 4_468_156, 14.92, 1111.7),
    ("tilted_cylinder", 306_621, 1_407_132, 4.89, 395.0),
    ("tilted_cylinder", 634_162, 2_875_904, 9.69, 734.0),
    ("tilted_cylinder", 1_010_137, 4_553_440, 16.89, 1127.4),
    ("housing_turned", 126_440, 3_486_000, 10.69, 812.9),
    ("housing_turned", 302_727, 8_262_306, 25.46, 1843.6),
    ("plate_80_bosses", 304_076, 2_949_408, 10.62, 699.4),
    ("plate_80_bosses", 1_009_206, 9_650_330, 35.96, 2197.5),
    ("plate_80_bosses_fine", 638_611, 6_118_000, 46.52, 1439.3),
    ("block", 305_970, 335_160, 1.82, 213.2),
    ("block", 642_600, 690_184, 3.75, 448.4),
    ("block", 1_021_650, 1_086_264, 5.78, 693.4),
    ("block", 3_000_000, 3_131_808, 16.32, 1677.8),
    ("tilted_plate", 304_249, 1_372_800, 4.93, 365.9),
    ("tilted_plate", 635_082, 2_827_440, 10.27, 726.2),
    ("tilted_plate", 1_009_714, 4_468_156, 15.66, 1112.7),
    ("tilted_cylinder", 306_621, 1_407_132, 6.26, 375.0),
    ("tilted_cylinder", 634_162, 2_875_904, 12.80, 736.7),
    ("tilted_cylinder", 1_010_137, 4_553_440, 21.70, 1124.3),
    ("housing_turned", 126_440, 3_486_000, 11.19, 810.1),
    ("housing_turned", 302_727, 8_262_306, 26.70, 1839.5),
    ("plate_80_bosses", 304_076, 2_949_408, 12.04, 703.1),
    ("plate_80_bosses", 1_009_206, 9_650_330, 41.38, 2197.4),
]
# Section "The window and its child process (2026-12-28)": model, voxels in the metal, cells of the
# box, largest memory in MiB that the window and its child process added together in 3 runs.
WindowRow = tuple[str, int, int, float]
WINDOW_STEP_ROWS: list[WindowRow] = [
    ("tiny", 6_175, 8_505, 148.7),
    ("block_5e6", 5_069_638, 5_256_240, 392.6),
    ("block_3e7", 30_233_088, 30_843_512, 1600.0),
    ("plate_5e6", 5_062_423, 22_069_308, 795.8),
    ("plate_1e7", 10_076_709, 43_746_801, 1342.8),
    ("housing_42e6", 1_578_820, 42_549_834, 1244.5),
    ("housing_81e6", 3_020_222, 81_120_360, 2285.9),
    ("large_step", 4_971_628, 46_957_680, 1307.6),
    ("large_stl", 4_985_214, 46_957_680, 1486.1),
    ("large_bodies", 4_984_236, 46_957_680, 1682.5),
]
# The same for the check: counts at h.
WINDOW_CONVERGENCE_ROWS: list[WindowRow] = [
    ("tiny", 6_175, 8_505, 140.4),
    ("block_625k", 635_460, 682_682, 589.0),
    ("block_1e6", 1_029_000, 1_093_968, 794.7),
    ("block_3e6_h", 3_000_000, 3_131_808, 1819.4),
    ("plate_1e6", 1_022_183, 4_524_760, 1571.7),
    ("housing_8e6", 305_706, 8_344_314, 2698.1),
    ("usual_stl", 1_011_040, 8_273_265, 2741.2),
    ("usual_bodies", 1_010_964, 8_273_265, 2660.8),
    ("large_step_1e6", 1_017_165, 9_726_600, 3074.8),
]
# The figures of issue #2892, another session on the same kind of machine: 3 runs, check 5.
ISSUE_STEP_ROWS: list[WindowRow] = [
    ("80 bosses, STEP", 4_971_628, 46_957_680, 1319),
    ("80 bosses, STL", 4_985_214, 46_957_680, 1487),
    ("81 bodies, STL", 4_984_236, 46_957_680, 1682),
]
ISSUE_CONVERGENCE_ROWS: list[WindowRow] = [
    ("12 bosses, STL", 1_011_040, 8_273_265, 2688),
    ("13 bodies, STL", 1_010_964, 8_273_265, 2669),
]
SHAPES_OF_EVERY_SIZE = ("block", "tilted_plate", "tilted_cylinder")


def _with_cost_of(cost: HotSpotCost, other: HotSpotCost) -> HotSpotCost:
    return replace(
        cost,
        memory_estimate_bytes=other.memory_estimate_bytes,
        time_range_s=other.time_range_s,
    )


def _largest(rows: list[Row], shape: str) -> int:
    return max(voxels for name, voxels, *_ in rows if name == shape)


@pytest.mark.parametrize("row", STEP_ROWS, ids=lambda row: f"{row[0]}-{row[1]}")
def test_step_memory_estimate_is_not_below_the_largest_run(row: Row) -> None:
    _shape, voxels, cells, _seconds, peak_mib = row
    estimate = hot_spot_step_cost(voxels, cells=cells).memory_estimate_bytes
    # The peak is rounded up to 0.1 MiB, so 0.1 MiB is allowed for that.
    assert (peak_mib - 0.1) * MIB <= estimate <= 2.5 * peak_mib * MIB


@pytest.mark.parametrize("row", CONVERGENCE_ROWS, ids=lambda row: f"{row[0]}-{row[1]}")
def test_convergence_memory_estimate_is_not_below_the_largest_run(row: Row) -> None:
    _shape, voxels, cells, _seconds, peak_mib = row
    estimate = convergence_check_cost(voxels, cells_at_h=cells).memory_estimate_bytes
    assert (peak_mib - 0.1) * MIB <= estimate <= 1.45 * peak_mib * MIB


@pytest.mark.parametrize(
    ("voxels", "cells", "peak_mib"),
    [(642_600, 690_184, 455.1), (648_000, 695_888, 460.1), (126_440, 3_486_000, 817.9)],
)
def test_the_margin_covers_the_repeated_runs(voxels: int, cells: int, peak_mib: float) -> None:
    # The runs of the check that went above the fit without its 10 % (``repeat_*.json``).
    estimate = convergence_check_cost(voxels, cells_at_h=cells).memory_estimate_bytes
    assert 1.05 * peak_mib * MIB <= estimate


@pytest.mark.parametrize("row", WINDOW_STEP_ROWS + ISSUE_STEP_ROWS, ids=lambda row: row[0])
def test_the_window_estimate_of_the_step_covers_window_and_child(row: WindowRow) -> None:
    _model, voxels, cells, peak_mib = row
    cost = hot_spot_step_cost(voxels, cells=cells, in_child_process=True)
    assert peak_mib * MIB <= cost.memory_estimate_bytes <= 1.45 * peak_mib * MIB


@pytest.mark.parametrize(
    "row", WINDOW_CONVERGENCE_ROWS + ISSUE_CONVERGENCE_ROWS, ids=lambda row: row[0]
)
def test_the_window_estimate_of_the_check_covers_window_and_child(row: WindowRow) -> None:
    _model, voxels, cells, peak_mib = row
    cost = convergence_check_cost(voxels, cells_at_h=cells, in_child_process=True)
    assert peak_mib * MIB <= cost.memory_estimate_bytes <= 1.4 * peak_mib * MIB


def test_one_process_and_the_window_with_its_child_have_different_estimates() -> None:
    """Issue #2892: the figures of one process are below what the window and its child add.

    The command runs the check in its own process and keeps those figures.
    """
    for _model, voxels, cells, peak_mib in ISSUE_STEP_ROWS:
        one = hot_spot_step_cost(voxels, cells=cells)
        window = hot_spot_step_cost(voxels, cells=cells, in_child_process=True)
        assert one.memory_estimate_bytes == cells * 18 + voxels * 42
        assert one.memory_estimate_bytes < peak_mib * MIB <= window.memory_estimate_bytes
        # Only the memory and the time depend on the process.
        assert window.time_range_s == WINDOW_TIME_RANGE_AT_WARNING_S
        assert one.time_range_s == TIME_RANGE_AT_WARNING_S
        assert _with_cost_of(window, one) == one
    for _model, voxels, cells, peak_mib in ISSUE_CONVERGENCE_ROWS:
        one = convergence_check_cost(voxels, cells_at_h=cells)
        window = convergence_check_cost(voxels, cells_at_h=cells, in_child_process=True)
        assert one.memory_estimate_bytes == cells * 250 + voxels * 543
        assert one.memory_estimate_bytes < peak_mib * MIB <= window.memory_estimate_bytes
        assert window.time_range_s == CONVERGENCE_WINDOW_TIME_RANGE_S
        assert one.time_range_s == CONVERGENCE_TIME_RANGE_S
        assert _with_cost_of(window, one) == one


def test_the_thin_housing_is_asked_about_and_gets_the_memory_of_its_box() -> None:
    # Issue #2619: 4 % of the box is metal. By the voxels in the metal alone the estimate was
    # 132 MiB and the window did not ask.
    cost = hot_spot_step_cost(1_574_253, cells=42_427_212)
    assert cost.warn
    assert cost.memory_estimate_bytes == 42_427_212 * 18 + 1_574_253 * 42  # 791 MiB
    assert not cost.outside_measured_range


def test_the_plate_with_bosses_below_the_voxel_limit_is_asked_about() -> None:
    # Issue #2688: 4.97 million voxels in the metal, just below 5 million, and a step of 81 s.
    cost = hot_spot_step_cost(4_970_000, cells=47_000_000)
    assert cost.warn
    assert cost.time_range_s == TIME_RANGE_AT_WARNING_S


def test_both_counts_raise_the_estimate() -> None:
    def step(voxels: int, cells: int) -> int:
        return hot_spot_step_cost(voxels, cells=cells).memory_estimate_bytes

    def check(voxels: int, cells: int) -> int:
        return convergence_check_cost(voxels, cells_at_h=cells).memory_estimate_bytes

    for estimate in (step, check):
        base = estimate(1_000_000, 2_000_000)
        assert estimate(1_000_001, 2_000_000) > base
        assert estimate(1_000_000, 2_000_001) > base


def test_the_cells_of_the_box_have_no_default() -> None:
    # A caller that forgets them would get the estimate of issue #2619 back.
    empty = inspect.Parameter.empty
    assert inspect.signature(hot_spot_step_cost).parameters["cells"].default is empty
    assert inspect.signature(convergence_check_cost).parameters["cells_at_h"].default is empty


def test_step_time_range_is_that_of_the_rows_from_a_limit_on() -> None:
    rows = json.loads((STEP_TIMES / "one_process.json").read_text(encoding="utf-8"))
    times = {
        (row["shape"], row["inside_voxels"]): statistics.median(row["seconds"])
        for row in rows
        if row["job"] == "hot"
        and (row["inside_voxels"] >= WARNING_VOXELS or row["cells"] >= WARNING_CELLS)
    }
    # The rows of the older table at or above a limit, measured again.
    assert set(times) == {
        (shape, voxels)
        for shape, voxels, cells, _seconds, _peak in STEP_ROWS
        if voxels >= WARNING_VOXELS or cells >= WARNING_CELLS
    }
    assert (min(times.values()), max(times.values())) == TIME_RANGE_AT_WARNING_S


def test_convergence_time_range_is_that_of_the_rows_from_1e6_at_h() -> None:
    times = [seconds for _shape, voxels, _cells, seconds, _peak in CONVERGENCE_ROWS if voxels > 1e6]
    assert (min(times), max(times)) == CONVERGENCE_TIME_RANGE_S
    # The texts say that many triangles take longer, even with fewer voxels: this is that shape.
    longer = {
        shape
        for shape, voxels, _cells, seconds, _peak in CONVERGENCE_ROWS
        if voxels < 1e6 and seconds > CONVERGENCE_TIME_RANGE_S[1]
    }
    assert longer == {"plate_80_bosses_fine"}


def _window_medians(job: str) -> tuple[list[float], list[float]]:
    """Medians of the rows under the rule of the range: of its session, and of the other one.

    The other session measured the memory, before the step became faster. It has no row of the
    check on one thread.
    """
    folder = STEP_TIMES if job == "hot" else DATA / "window-times-2026-12-28"
    text = (folder / "times.json").read_text(encoding="utf-8")
    session = [(row, row["seconds"]) for row in json.loads(text)]
    other = []
    for path in sorted((DATA / "window-and-child-2026-12-28").glob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        other.append((row, [run["seconds"] for run in row["runs"]]))

    def under_the_rule(row: dict[str, Any]) -> bool:
        if row["job"] != job:
            return False
        if job == "hot":
            return bool(row["inside_voxels"] >= WARNING_VOXELS or row["cells"] >= WARNING_CELLS)
        return bool(row["inside_voxels"] > 1e6 and row["triangles"] <= 8332)

    first, second = (
        [statistics.median(seconds) for row, seconds in rows if under_the_rule(row)]
        for rows in (session, other)
    )
    return first, second


@pytest.mark.parametrize(
    ("job", "time_range_s", "rows", "other_rows"),
    [
        ("hot", WINDOW_TIME_RANGE_AT_WARNING_S, 9, 9),
        ("conv", CONVERGENCE_WINDOW_TIME_RANGE_S, 10, 5),
    ],
)
def test_window_time_ranges_are_those_of_the_raw_data(
    job: str, time_range_s: tuple[float, float], rows: int, other_rows: int
) -> None:
    # Issue #2920: the range of one process ended below what the window took.
    session, other = _window_medians(job)
    assert (len(session), len(other)) == (rows, other_rows)
    assert (min(session), max(session)) == time_range_s
    if job == "hot":
        # The other session is older than the changes that made the step faster.
        assert min(other) > time_range_s[0]
        assert max(other) > time_range_s[1]
        return
    # Rows of two computers are not mixed in one range. No median of the faster one is above it;
    # only the block, its shortest row, is below, by less than half a second.
    assert max(other) <= time_range_s[1]
    below = [seconds for seconds in other if seconds < time_range_s[0]]
    assert below == [min(other)]
    assert time_range_s[0] - below[0] < 0.5


def test_measured_sizes_are_those_of_the_rows() -> None:
    for rows, voxel_range, max_cells, block_voxels, block_cells in (
        (
            STEP_ROWS,
            MEASURED_VOXELS_RANGE,
            MEASURED_MAX_CELLS,
            BLOCK_ONLY_MAX_VOXELS,
            BLOCK_ONLY_MAX_CELLS,
        ),
        (
            CONVERGENCE_ROWS,
            CONVERGENCE_MEASURED_VOXELS_RANGE,
            CONVERGENCE_MEASURED_MAX_CELLS,
            CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
            CONVERGENCE_BLOCK_ONLY_MAX_CELLS,
        ),
    ):
        smallest = min(voxels for _shape, voxels, *_ in rows)
        assert voxel_range == (smallest, min(_largest(rows, s) for s in SHAPES_OF_EVERY_SIZE))
        assert max_cells == max(row[2] for row in rows)
        assert block_voxels == max(row[1] for row in rows) == _largest(rows, "block")
        assert block_cells == next(row[2] for row in rows if row[1] == block_voxels)


def test_the_limits_of_the_check_are_those_of_the_step_at_h_over_2() -> None:
    assert (WARNING_VOXELS, WARNING_CELLS) == (5_000_000, 20_000_000)
    assert CONVERGENCE_WARNING_VOXELS * REFINEMENT_VOXEL_FACTOR == WARNING_VOXELS
    assert CONVERGENCE_WARNING_CELLS * REFINEMENT_VOXEL_FACTOR == WARNING_CELLS


@pytest.mark.parametrize(
    ("voxels", "cells", "metal", "box"),
    [
        (WARNING_VOXELS, WARNING_CELLS - 1, True, False),
        (WARNING_VOXELS - 1, WARNING_CELLS, False, True),
        (WARNING_VOXELS, WARNING_CELLS, True, True),
        (WARNING_VOXELS - 1, WARNING_CELLS - 1, False, False),
    ],
)
def test_the_cost_says_which_size_reached_its_limit(
    voxels: int, cells: int, metal: bool, box: bool
) -> None:
    cost = hot_spot_step_cost(voxels, cells=cells)
    assert (cost.many_inside_voxels, cost.many_cells) == (metal, box)


@pytest.mark.parametrize(
    ("voxels", "cells", "warn"),
    [
        (WARNING_VOXELS - 1, WARNING_CELLS - 1, False),
        (WARNING_VOXELS, WARNING_VOXELS, True),
        (1, WARNING_CELLS, True),
    ],
)
def test_step_warns_from_either_limit(voxels: int, cells: int, warn: bool) -> None:
    cost = hot_spot_step_cost(voxels, cells=cells)
    assert cost.warn is warn
    assert cost.time_range_s == (TIME_RANGE_AT_WARNING_S if warn else None)
    assert (cost.inside_voxels, cost.cells) == (voxels, cells)


@pytest.mark.parametrize(
    ("voxels", "cells", "warn"),
    [
        (CONVERGENCE_WARNING_VOXELS - 1, CONVERGENCE_WARNING_CELLS - 1, False),
        (CONVERGENCE_WARNING_VOXELS, CONVERGENCE_WARNING_VOXELS, True),
        (1, CONVERGENCE_WARNING_CELLS, True),
    ],
)
def test_convergence_warns_from_either_limit(voxels: int, cells: int, warn: bool) -> None:
    cost = convergence_check_cost(voxels, cells_at_h=cells)
    assert cost.warn is warn
    assert cost.time_range_s == (CONVERGENCE_TIME_RANGE_S if warn else None)
    assert (cost.inside_voxels, cost.cells) == (voxels, cells)


@pytest.mark.parametrize(
    ("voxels", "cells", "outside", "block_only"),
    [
        (MEASURED_VOXELS_RANGE[0] - 1, 5_000_000, True, False),
        (MEASURED_VOXELS_RANGE[0], 5_000_000, False, False),
        (MEASURED_VOXELS_RANGE[1], MEASURED_MAX_CELLS, False, False),
        (MEASURED_VOXELS_RANGE[1], MEASURED_MAX_CELLS + 1, True, False),
        (MEASURED_VOXELS_RANGE[1] + 1, BLOCK_ONLY_MAX_CELLS, True, True),
        # As many voxels as the block had, in a larger box: no shape like this was measured.
        (MEASURED_VOXELS_RANGE[1] + 1, BLOCK_ONLY_MAX_CELLS + 1, True, False),
        (BLOCK_ONLY_MAX_VOXELS, BLOCK_ONLY_MAX_CELLS, True, True),
        (BLOCK_ONLY_MAX_VOXELS + 1, BLOCK_ONLY_MAX_CELLS, True, False),
        (0, 0, True, False),
    ],
)
def test_step_measured_range_flags(
    voxels: int, cells: int, outside: bool, block_only: bool
) -> None:
    cost = hot_spot_step_cost(voxels, cells=cells)
    assert cost.outside_measured_range is outside
    assert cost.only_block_measured is block_only


@pytest.mark.parametrize(
    ("voxels", "cells", "outside", "block_only"),
    [
        (CONVERGENCE_MEASURED_VOXELS_RANGE[0] - 1, 3_000_000, True, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[0], 3_000_000, False, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[1], CONVERGENCE_MEASURED_MAX_CELLS, False, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[1], CONVERGENCE_MEASURED_MAX_CELLS + 1, True, False),
        (CONVERGENCE_BLOCK_ONLY_MAX_VOXELS, CONVERGENCE_BLOCK_ONLY_MAX_CELLS, True, True),
        (CONVERGENCE_BLOCK_ONLY_MAX_VOXELS, CONVERGENCE_BLOCK_ONLY_MAX_CELLS + 1, True, False),
        (CONVERGENCE_BLOCK_ONLY_MAX_VOXELS + 1, CONVERGENCE_BLOCK_ONLY_MAX_CELLS, True, False),
    ],
)
def test_convergence_measured_range_flags(
    voxels: int, cells: int, outside: bool, block_only: bool
) -> None:
    cost = convergence_check_cost(voxels, cells_at_h=cells)
    assert cost.outside_measured_range is outside
    assert cost.only_block_measured is block_only


def test_the_limits_are_parameters() -> None:
    assert hot_spot_step_cost(100, cells=200, warning_voxels=100).warn
    assert hot_spot_step_cost(100, cells=200, warning_cells=200).warn
    assert convergence_check_cost(100, cells_at_h=200, warning_voxels=100).warn
    assert convergence_check_cost(100, cells_at_h=200, warning_cells=200).warn


@pytest.mark.parametrize(
    ("voxels", "cells", "limits"),
    [
        (-1, 10, {}),
        (10, 9, {}),  # the box holds the metal
        (10, 10, {"warning_voxels": 0}),
        (10, 10, {"warning_cells": -1}),
    ],
)
def test_bad_arguments_are_rejected(voxels: int, cells: int, limits: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="must be"):
        hot_spot_step_cost(voxels, cells=cells, **limits)
    with pytest.raises(ValueError, match="must be"):
        convergence_check_cost(voxels, cells_at_h=cells, **limits)


def test_the_text_conversion_factors_are_their_definitions() -> None:
    # One definition for the CLI note and the window's question (issue #664).
    assert BYTES_PER_GIB == 1024**3
    assert math.isclose(REFINEMENT_VOXEL_FACTOR, REFINEMENT_FACTOR**3)
    assert {"BYTES_PER_GIB", "REFINEMENT_VOXEL_FACTOR"} <= set(hot_spot_cost.__all__)
