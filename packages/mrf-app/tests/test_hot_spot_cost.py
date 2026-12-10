"""Indicative cost of the hot spot step (docs/measurements/hot-spots.md, table "Result")."""

import pytest

from mrfoundry.app.hot_spot_cost import (
    BLOCK_ONLY_MAX_VOXELS,
    CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
    CONVERGENCE_MEASURED_VOXELS_RANGE,
    CONVERGENCE_MEMORY_BYTES_PER_VOXEL,
    CONVERGENCE_TIME_RANGE_S,
    CONVERGENCE_WARNING_VOXELS,
    DEFAULT_MEMORY_BYTES_PER_VOXEL,
    DEFAULT_TIME_WARNING_VOXELS,
    MEASURED_VOXELS_RANGE,
    TIME_RANGE_AT_WARNING_S,
    convergence_check_cost,
    hot_spot_step_cost,
)

MIB = 1024 * 1024


def test_defaults_are_the_measurement_page_values() -> None:
    assert DEFAULT_TIME_WARNING_VOXELS == 5_000_000
    assert DEFAULT_MEMORY_BYTES_PER_VOXEL == 592
    assert TIME_RANGE_AT_WARNING_S == (5.66, 12.50)
    # Every shape of the table: smallest row .. smallest of the shapes' largest rows (plate).
    assert MEASURED_VOXELS_RANGE == (1_009_714, 5_023_517)
    assert BLOCK_ONLY_MAX_VOXELS == 10_091_250


def test_convergence_memory_per_voxel_is_the_measured_977() -> None:
    # docs/measurements/hot-spots.md, "Re-measured after #377 and #378 (2026-12-08)", cloud
    # table "--step convergence", row tilted_plate 1 009 714: 977 B per inside voxel at h
    # (data/after-377-378-2026-12-08/cloud_hs_conv.json).
    assert CONVERGENCE_MEMORY_BYTES_PER_VOXEL == 977
    assert convergence_check_cost(1_009_714).memory_estimate_bytes == 1_009_714 * 977


def test_time_range_covers_every_measured_row_at_or_above_the_threshold() -> None:
    # Medians of the table rows with >= 5e6 inside voxels: block 1e7, cylinder 5e6, plate 5e6.
    low, high = TIME_RANGE_AT_WARNING_S
    for measured_s in (5.66, 9.65, 12.50):
        assert low <= measured_s <= high


def test_memory_estimate_is_not_below_any_measured_peak_in_the_table() -> None:
    # (inside voxels, measured peak in MiB) of all nine rows of the table. The old
    # 240 B/voxel gave 231 MiB for the 1.0e6 cylinder, which measured 570 MiB.
    rows = [
        (1_021_650, 137),
        (3_000_000, 296),
        (10_091_250, 700),
        (1_009_714, 220),
        (3_023_973, 509),
        (5_023_517, 752),
        (1_010_137, 570),
        (3_023_308, 682),
        (5_037_498, 828),
    ]
    for voxels, peak_mib in rows:
        assert hot_spot_step_cost(voxels).memory_estimate_bytes >= peak_mib * MIB


def test_below_threshold_does_not_warn_and_gives_no_time() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS - 1)
    assert not cost.warn
    assert cost.time_range_s is None


def test_at_threshold_warns_with_the_measured_time_range() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS)
    assert cost.warn
    assert cost.time_range_s == (5.66, 12.50)
    assert cost.memory_estimate_bytes == 5_000_000 * 592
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


# -- convergence check: docs/measurements/hot-spots.md, "Result: --step convergence" ------

# (inside voxels at h, median total s, Peak +MiB) of the ten rows of the table.
CONVERGENCE_ROWS = [
    (105_105, 0.61, 42),
    (305_970, 1.56, 140),
    (1_021_650, 4.41, 475),
    (3_000_000, 14.82, 1442),
    (102_383, 2.12, 114),
    (304_249, 5.65, 268),
    (1_009_714, 20.37, 896),
    (101_913, 1.98, 185),
    (306_621, 4.94, 431),
    (1_010_137, 18.39, 1064),
]


def test_convergence_defaults_are_the_measurement_page_values() -> None:
    assert CONVERGENCE_TIME_RANGE_S == (4.41, 20.37)
    assert CONVERGENCE_MEASURED_VOXELS_RANGE == (105_105, 1_009_714)
    assert CONVERGENCE_BLOCK_ONLY_MAX_VOXELS == 3_000_000
    assert CONVERGENCE_WARNING_VOXELS == 625_000  # 5e6 at h/2 divided by 2**3


def test_convergence_time_range_covers_the_rows_from_1e6_at_h() -> None:
    low, high = CONVERGENCE_TIME_RANGE_S
    for voxels, seconds, _mib in CONVERGENCE_ROWS:
        if voxels >= 1_000_000:
            assert low <= seconds <= high


# (inside voxels at h, "B/voxel at h") of the rows from 1.0e6 at h of the current cloud table
# "--step convergence" (docs/measurements/hot-spots.md, "Re-measured after #377 and #378
# (2026-12-08)"): block, block, tilted_plate, tilted_cylinder.
CLOUD_CONVERGENCE_BYTES_PER_VOXEL_FROM_1E6 = [
    (1_021_650, 599),
    (3_000_000, 512),
    (1_009_714, 977),
    (1_010_137, 967),
]


def test_convergence_memory_estimate_is_not_below_a_measured_figure_from_1e6_at_h() -> None:
    # The page rounds B/voxel to whole bytes (tilted_plate: 977.18 in the raw data), so the
    # comparison is with the page's figure per voxel, not with the rounded MiB peak.
    for voxels, bytes_per_voxel in CLOUD_CONVERGENCE_BYTES_PER_VOXEL_FROM_1E6:
        assert convergence_check_cost(voxels).memory_estimate_bytes >= voxels * bytes_per_voxel


def test_convergence_cost_is_far_below_the_hot_spot_step_estimate_at_h_over_2() -> None:
    # The audit case: 1 009 714 voxels at h. The step table over-stated it about 5 to 9 times.
    voxels = 1_009_714
    check = convergence_check_cost(voxels)
    step_at_h2 = hot_spot_step_cost(voxels * 8)
    assert check.memory_estimate_bytes < step_at_h2.memory_estimate_bytes / 4
    assert check.time_range_s == (4.41, 20.37)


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
