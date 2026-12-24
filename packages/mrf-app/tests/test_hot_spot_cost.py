"""Indicative cost of the hot spot step (docs/measurements/hot-spots.md, tables "Result" and
"Windows, step" of the 2026-12-08 re-measurement; for the convergence check the section
"Convergence step with the exact distance field (2026-12-24)")."""

import math

import pytest

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR
from mrfoundry.app import hot_spot_cost
from mrfoundry.app.hot_spot_cost import (
    BLOCK_ONLY_MAX_VOXELS,
    BYTES_PER_GIB,
    CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
    CONVERGENCE_MEASURED_VOXELS_RANGE,
    CONVERGENCE_MEMORY_BYTES_PER_VOXEL,
    CONVERGENCE_TIME_RANGE_S,
    CONVERGENCE_WARNING_VOXELS,
    DEFAULT_MEMORY_BYTES_PER_VOXEL,
    DEFAULT_TIME_WARNING_VOXELS,
    MEASURED_VOXELS_RANGE,
    REFINEMENT_VOXEL_FACTOR,
    TIME_RANGE_AT_WARNING_S,
    convergence_check_cost,
    hot_spot_step_cost,
)

MIB = 1024 * 1024


def test_defaults_are_the_measurement_page_values() -> None:
    assert DEFAULT_TIME_WARNING_VOXELS == 5_000_000
    # Second measurement (docs/measurements/hot-spots.md, "Re-measured after #377 and #378
    # (2026-12-08)", table "Windows, step"): "The highest B/voxel of the table is now 88.2
    # and the time range of the rows at or above 5e6 inside voxels is 4.62 to 10.37 s".
    assert DEFAULT_MEMORY_BYTES_PER_VOXEL == 88.2
    assert TIME_RANGE_AT_WARNING_S == (4.62, 10.37)
    # Every shape of the table: smallest row .. smallest of the shapes' largest rows (plate).
    assert MEASURED_VOXELS_RANGE == (1_009_714, 5_023_517)
    assert BLOCK_ONLY_MAX_VOXELS == 10_091_250


def test_convergence_memory_per_voxel_is_the_measured_figure_rounded_up() -> None:
    # docs/measurements/hot-spots.md, "Convergence step with the exact distance field
    # (2026-12-24)", four threads, tilted_cylinder 1 010 137: 1410.9 B per inside
    # voxel at h, rounded up to a whole byte.
    assert CONVERGENCE_MEMORY_BYTES_PER_VOXEL == 1411
    assert convergence_check_cost(1_010_137).memory_estimate_bytes == 1_010_137 * 1411


def test_time_range_covers_every_measured_row_at_or_above_the_threshold() -> None:
    # Medians of the second measurement's rows with >= 5e6 inside voxels: block 1e7,
    # cylinder 5e6, plate 5e6.
    low, high = TIME_RANGE_AT_WARNING_S
    for measured_s in (4.62, 8.19, 10.37):
        assert low <= measured_s <= high


def test_memory_estimate_is_not_below_any_measured_peak_in_the_table() -> None:
    # (inside voxels, median peak in MiB) of all nine rows of the second measurement's table
    # "Windows, step". The page rounds the peaks to whole MiB and the B/voxel to 0.1 (the
    # raw value of the cylinder at 1.0e6 is 88.21), so the estimate may fall short of a
    # rounded peak by at most half a MiB (the cylinder at 1.0e6: 84.97 MiB against 85).
    rows = [
        (1_021_650, 37),
        (3_000_000, 105),
        (10_091_250, 351),
        (1_009_714, 69),
        (3_023_973, 201),
        (5_023_517, 335),
        (1_010_137, 85),
        (3_023_308, 202),
        (5_037_498, 334),
    ]
    for voxels, peak_mib in rows:
        assert hot_spot_step_cost(voxels).memory_estimate_bytes >= (peak_mib - 0.5) * MIB


def test_memory_estimate_is_a_whole_number_of_bytes() -> None:
    # 88.2 B per voxel: the estimate is rounded to whole bytes.
    cost = hot_spot_step_cost(1_010_137)
    assert isinstance(cost.memory_estimate_bytes, int)
    assert cost.memory_estimate_bytes == 89_094_083


def test_below_threshold_does_not_warn_and_gives_no_time() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS - 1)
    assert not cost.warn
    assert cost.time_range_s is None


def test_at_threshold_warns_with_the_measured_time_range() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS)
    assert cost.warn
    assert cost.time_range_s == (4.62, 10.37)
    assert cost.memory_estimate_bytes == 441_000_000  # 5e6 x 88.2 B
    assert not cost.outside_measured_range


def test_zero_voxels_is_outside_the_measured_range() -> None:
    cost = hot_spot_step_cost(0)
    assert (cost.inside_voxels, cost.memory_estimate_bytes, cost.warn) == (0, 0, False)
    assert cost.time_range_s is None
    assert cost.outside_measured_range


@pytest.mark.parametrize(
    ("voxels", "outside"),
    [
        (MEASURED_VOXELS_RANGE[0] - 1, True),
        (MEASURED_VOXELS_RANGE[0], False),
        (MEASURED_VOXELS_RANGE[1], False),
        (5_037_498, True),  # tilted cylinder row: the plate was not measured that far
        (MEASURED_VOXELS_RANGE[1] + 1, True),
    ],
)
def test_measured_range_flag(voxels: int, outside: bool) -> None:
    assert hot_spot_step_cost(voxels).outside_measured_range is outside


def test_band_above_the_tilted_shapes_is_flagged_block_only() -> None:
    # 8e6 was measured only for no shape; only the block reached 1.0e7. It must not read as
    # "in range" with the time range of the tilted rows.
    cost = hot_spot_step_cost(8_000_000)
    assert cost.outside_measured_range
    assert cost.only_block_measured
    for voxels in (MEASURED_VOXELS_RANGE[1] + 1, BLOCK_ONLY_MAX_VOXELS):
        assert hot_spot_step_cost(voxels).only_block_measured
    for voxels in (MEASURED_VOXELS_RANGE[1], BLOCK_ONLY_MAX_VOXELS + 1, 0):
        assert not hot_spot_step_cost(voxels).only_block_measured


def test_thresholds_are_parameters() -> None:
    cost = hot_spot_step_cost(100, time_warning_voxels=100, memory_bytes_per_voxel=8)
    assert cost.warn
    assert cost.memory_estimate_bytes == 800


@pytest.mark.parametrize("bad", [-1, -5_000_000])
def test_negative_voxels_rejected(bad: int) -> None:
    with pytest.raises(ValueError, match="must be"):
        hot_spot_step_cost(bad)


@pytest.mark.parametrize(
    "kwargs",
    [{"time_warning_voxels": 0}, {"time_warning_voxels": -1}, {"memory_bytes_per_voxel": 0}],
)
def test_bad_thresholds_rejected(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="must be"):
        hot_spot_step_cost(10, **kwargs)


# -- convergence check: docs/measurements/hot-spots.md, "Convergence step with the exact
# distance field (2026-12-24)" -------------------------------------------------------------

# (inside voxels at h, median total s, "B/voxel at h") of the rows of the two tables, four
# threads and then one: block, tilted_plate, tilted_cylinder, block 3e6. Both constants
# come from these rows.
CONVERGENCE_ROWS = [
    (105_105, 0.55, 684.0),
    (305_970, 1.63, 674.0),
    (1_021_650, 4.57, 678.9),
    (102_383, 1.59, 1477.4),
    (304_249, 4.27, 1195.3),
    (1_009_714, 14.21, 1272.6),
    (101_913, 2.62, 1297.3),
    (306_621, 6.69, 1205.3),
    (1_010_137, 24.18, 1410.9),
    (3_000_000, 13.88, 545.4),
    (105_105, 0.70, 684.0),
    (305_970, 1.84, 750.2),
    (1_021_650, 5.78, 667.3),
    (102_383, 1.86, 1364.1),
    (304_249, 4.87, 1178.8),
    (1_009_714, 15.75, 1378.4),
    (101_913, 4.26, 1298.0),
    (306_621, 11.66, 1223.0),
    (1_010_137, 40.48, 1397.9),
    (3_000_000, 16.52, 544.6),
]
CONVERGENCE_ROWS_FROM_1E6 = [row for row in CONVERGENCE_ROWS if row[0] >= 1_000_000]


def test_convergence_defaults_are_the_measurement_page_values() -> None:
    assert CONVERGENCE_TIME_RANGE_S == (4.57, 40.48)
    assert CONVERGENCE_MEASURED_VOXELS_RANGE == (105_105, 1_009_714)
    assert CONVERGENCE_BLOCK_ONLY_MAX_VOXELS == 3_000_000
    assert CONVERGENCE_WARNING_VOXELS == 625_000  # 5e6 at h/2 divided by 2**3


def test_convergence_time_range_covers_the_rows_from_1e6_at_h() -> None:
    low, high = CONVERGENCE_TIME_RANGE_S
    # The range is exactly the (min, max) of those rows, not only a cover of them.
    from_1e6 = [seconds for _voxels, seconds, _bytes in CONVERGENCE_ROWS_FROM_1E6]
    assert (low, high) == (min(from_1e6), max(from_1e6))


def test_convergence_memory_estimate_is_not_below_a_measured_figure_from_1e6_at_h() -> None:
    for voxels, _seconds, bytes_per_voxel in CONVERGENCE_ROWS_FROM_1E6:
        assert convergence_check_cost(voxels).memory_estimate_bytes >= voxels * bytes_per_voxel
    # The constant is the highest of those figures rounded up, not only a bound above them.
    highest = max(
        bytes_per_voxel for _voxels, _seconds, bytes_per_voxel in CONVERGENCE_ROWS_FROM_1E6
    )
    assert math.ceil(highest) == CONVERGENCE_MEMORY_BYTES_PER_VOXEL


def test_convergence_cost_uses_its_own_figures_not_the_step_estimate_at_h_over_2() -> None:
    # The audit case: 1 009 714 voxels at h. The check is estimated from its own measured
    # 1411 B per voxel at h, not from the hot spot step at h/2 (8 x 88.2 = 705.6 B per voxel
    # at h in the second measurement): the check also builds the grids and distance fields,
    # which the step measurement does not include.
    voxels = 1_009_714
    check = convergence_check_cost(voxels)
    step_at_h2 = hot_spot_step_cost(voxels * 8)
    assert check.memory_estimate_bytes == voxels * 1411
    assert check.time_range_s == (4.57, 40.48)
    # The step at h/2 would now under-state the check by half: 705.6 against 1411 B.
    assert step_at_h2.memory_estimate_bytes < 0.51 * check.memory_estimate_bytes


def test_convergence_cost_warns_from_the_threshold() -> None:
    below = convergence_check_cost(CONVERGENCE_WARNING_VOXELS - 1)
    assert not below.warn
    assert below.time_range_s is None
    at = convergence_check_cost(CONVERGENCE_WARNING_VOXELS)
    assert at.warn
    assert at.time_range_s == CONVERGENCE_TIME_RANGE_S
    assert (
        at.memory_estimate_bytes == CONVERGENCE_WARNING_VOXELS * CONVERGENCE_MEMORY_BYTES_PER_VOXEL
    )


@pytest.mark.parametrize(
    ("voxels", "outside", "block_only"),
    [
        (CONVERGENCE_MEASURED_VOXELS_RANGE[0] - 1, True, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[0], False, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[1], False, False),
        (CONVERGENCE_MEASURED_VOXELS_RANGE[1] + 1, True, True),
        (CONVERGENCE_BLOCK_ONLY_MAX_VOXELS, True, True),
        (CONVERGENCE_BLOCK_ONLY_MAX_VOXELS + 1, True, False),
    ],
)
def test_convergence_measured_range_flags(voxels: int, outside: bool, block_only: bool) -> None:
    cost = convergence_check_cost(voxels)
    assert cost.outside_measured_range is outside
    assert cost.only_block_measured is block_only


def test_convergence_cost_rejects_bad_arguments() -> None:
    with pytest.raises(ValueError, match="must be"):
        convergence_check_cost(-1)
    with pytest.raises(ValueError, match="must be"):
        convergence_check_cost(10, warning_voxels=0)
    with pytest.raises(ValueError, match="must be"):
        convergence_check_cost(10, memory_bytes_per_voxel=0)


def test_the_text_conversion_factors_are_their_definitions() -> None:
    # One definition for the CLI note and the window's question (issue #664).
    assert BYTES_PER_GIB == 1024**3
    assert REFINEMENT_VOXEL_FACTOR == REFINEMENT_FACTOR**3
    assert {"BYTES_PER_GIB", "REFINEMENT_VOXEL_FACTOR"} <= set(hot_spot_cost.__all__)
