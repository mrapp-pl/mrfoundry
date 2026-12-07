"""Indicative cost of the hot spot step (docs/measurements/hot-spots.md, table "Result")."""

import pytest

from mrfoundry.app.hot_spot_cost import (
    BLOCK_ONLY_MAX_VOXELS,
    DEFAULT_MEMORY_BYTES_PER_VOXEL,
    DEFAULT_TIME_WARNING_VOXELS,
    MEASURED_VOXELS_RANGE,
    TIME_RANGE_AT_WARNING_S,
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
