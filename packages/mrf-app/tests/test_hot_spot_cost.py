"""Indicative cost of the hot spot step (docs/measurements/hot-spots.md:102-110)."""

import pytest

from mrfoundry.app.hot_spot_cost import (
    DEFAULT_MEMORY_BYTES_PER_VOXEL,
    DEFAULT_TIME_WARNING_VOXELS,
    TIME_AT_WARNING_VOXELS_S,
    hot_spot_step_cost,
)


def test_defaults_are_the_measurement_page_values() -> None:
    assert DEFAULT_TIME_WARNING_VOXELS == 5_000_000
    assert DEFAULT_MEMORY_BYTES_PER_VOXEL == 240
    assert TIME_AT_WARNING_VOXELS_S == 10.0


def test_below_threshold_does_not_warn_and_gives_no_time() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS - 1)
    assert not cost.warn
    assert cost.time_lower_bound_s is None


def test_at_threshold_warns_with_time_lower_bound() -> None:
    cost = hot_spot_step_cost(DEFAULT_TIME_WARNING_VOXELS)
    assert cost.warn
    assert cost.time_lower_bound_s == 10.0
    assert cost.memory_upper_bytes == 5_000_000 * 240


def test_zero_voxels() -> None:
    cost = hot_spot_step_cost(0)
    assert (cost.inside_voxels, cost.memory_upper_bytes, cost.warn) == (0, 0, False)
    assert cost.time_lower_bound_s is None


def test_thresholds_are_parameters() -> None:
    cost = hot_spot_step_cost(100, time_warning_voxels=100, memory_bytes_per_voxel=8)
    assert cost.warn
    assert cost.memory_upper_bytes == 800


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
