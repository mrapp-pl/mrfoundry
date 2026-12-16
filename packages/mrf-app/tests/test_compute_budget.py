"""Tests of mrfoundry.app.compute_budget: the memory budget and the fit check."""

from typing import Any

import pytest

from mrfoundry.app.compute_budget import (
    MAXIMUM,
    CustomBudget,
    Fits,
    MemoryBudget,
    NeedsMoreMemory,
    TotalMemoryUnknown,
    check_fit,
    memory_budget,
)
from mrfoundry.app.hardware import CpuInfo, HardwareInfo, MemoryInfo

# Test inputs only, not physical constants: any sizes would do.
GIB = 1024**3
TOTAL_BYTES = 64 * GIB
RESERVE_BYTES = 4 * GIB


def _hardware(total_bytes: int | None, notes: tuple[str, ...] = ()) -> HardwareInfo:
    return HardwareInfo(
        cpu=CpuInfo(None, None, None, None),
        memory=MemoryInfo(total_bytes, None, None),
        opencl_devices=(),
        notes=notes,
    )


def _budget(budget_bytes: int) -> MemoryBudget:
    """A budget of exactly ``budget_bytes`` (the maximum mode with no reserve)."""
    result = memory_budget(_hardware(budget_bytes), reserve_bytes=0)
    assert isinstance(result, MemoryBudget)
    return result


# ---------------------------------------------------------------------------
# Maximum mode
# ---------------------------------------------------------------------------


def test_maximum_is_the_default_and_is_total_minus_reserve() -> None:
    result = memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=RESERVE_BYTES)

    assert result == MemoryBudget(
        budget_bytes=TOTAL_BYTES - RESERVE_BYTES,
        maximum_bytes=TOTAL_BYTES - RESERVE_BYTES,
        total_bytes=TOTAL_BYTES,
        reserve_bytes=RESERVE_BYTES,
        mode=MAXIMUM,
        warnings=(),
    )


def test_maximum_has_no_fixed_cap() -> None:
    huge_total_bytes = 4096 * GIB
    result = memory_budget(_hardware(huge_total_bytes), reserve_bytes=RESERVE_BYTES, mode=MAXIMUM)

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == huge_total_bytes - RESERVE_BYTES


def test_reserve_equal_to_total_gives_zero_and_a_warning() -> None:
    result = memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=TOTAL_BYTES)

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == 0
    assert len(result.warnings) == 1
    assert "not smaller than the total memory" in result.warnings[0]


def test_reserve_larger_than_total_gives_zero_and_a_warning() -> None:
    result = memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=TOTAL_BYTES + 1)

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == 0
    assert result.maximum_bytes == 0
    assert len(result.warnings) == 1
    assert "not smaller than the total memory" in result.warnings[0]


def test_reserve_larger_than_total_also_lowers_a_custom_budget_to_zero() -> None:
    result = memory_budget(
        _hardware(TOTAL_BYTES), reserve_bytes=2 * TOTAL_BYTES, mode=CustomBudget(GIB)
    )

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == 0
    assert len(result.warnings) == 2


# ---------------------------------------------------------------------------
# Custom mode
# ---------------------------------------------------------------------------


def test_custom_below_maximum_is_used_as_given() -> None:
    mode = CustomBudget(8 * GIB)
    result = memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=RESERVE_BYTES, mode=mode)

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == 8 * GIB
    assert result.maximum_bytes == TOTAL_BYTES - RESERVE_BYTES
    assert result.mode == mode
    assert result.warnings == ()


def test_custom_equal_to_maximum_is_used_without_warning() -> None:
    maximum_bytes = TOTAL_BYTES - RESERVE_BYTES
    result = memory_budget(
        _hardware(TOTAL_BYTES), reserve_bytes=RESERVE_BYTES, mode=CustomBudget(maximum_bytes)
    )

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == maximum_bytes
    assert result.warnings == ()


def test_custom_above_maximum_is_lowered_to_maximum_with_a_warning() -> None:
    maximum_bytes = TOTAL_BYTES - RESERVE_BYTES
    result = memory_budget(
        _hardware(TOTAL_BYTES), reserve_bytes=RESERVE_BYTES, mode=CustomBudget(maximum_bytes + 1)
    )

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == maximum_bytes
    assert len(result.warnings) == 1
    assert "above the maximum" in result.warnings[0]


def test_custom_zero_is_allowed() -> None:
    result = memory_budget(
        _hardware(TOTAL_BYTES), reserve_bytes=RESERVE_BYTES, mode=CustomBudget(0)
    )

    assert isinstance(result, MemoryBudget)
    assert result.budget_bytes == 0
    assert result.warnings == ()


# ---------------------------------------------------------------------------
# Missing total memory
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [MAXIMUM, CustomBudget(GIB)])
def test_missing_total_memory_gives_a_typed_result_with_the_notes(mode: Any) -> None:
    notes = ("GlobalMemoryStatusEx failed: the call returned FALSE",)
    result = memory_budget(_hardware(None, notes), reserve_bytes=RESERVE_BYTES, mode=mode)

    assert result == TotalMemoryUnknown(notes=notes)


# ---------------------------------------------------------------------------
# Invalid arguments
# ---------------------------------------------------------------------------


def test_negative_reserve_is_rejected() -> None:
    with pytest.raises(ValueError, match="reserve_bytes"):
        memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=-1)


def test_negative_custom_value_is_rejected() -> None:
    with pytest.raises(ValueError, match="requested_bytes"):
        memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=0, mode=CustomBudget(-1))


@pytest.mark.parametrize("reserve", [1.5, True, "1", None])
def test_reserve_that_is_not_an_int_is_rejected(reserve: Any) -> None:
    with pytest.raises(TypeError, match="reserve_bytes"):
        memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=reserve)


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(TypeError, match="mode"):
        memory_budget(_hardware(TOTAL_BYTES), reserve_bytes=0, mode="custom")  # type: ignore[arg-type]


def test_reserve_is_required() -> None:
    with pytest.raises(TypeError):
        memory_budget(_hardware(TOTAL_BYTES))  # type: ignore[call-arg]


def test_invalid_arguments_are_rejected_even_when_memory_is_unknown() -> None:
    with pytest.raises(ValueError, match="reserve_bytes"):
        memory_budget(_hardware(None), reserve_bytes=-1)


# ---------------------------------------------------------------------------
# Fit check
# ---------------------------------------------------------------------------


def test_estimate_below_budget_fits() -> None:
    assert check_fit(GIB - 1, _budget(GIB)) == Fits(spare_bytes=1)


def test_estimate_at_budget_fits() -> None:
    assert check_fit(GIB, _budget(GIB)) == Fits(spare_bytes=0)


def test_estimate_above_budget_needs_more() -> None:
    assert check_fit(GIB + 5, _budget(GIB)) == NeedsMoreMemory(shortfall_bytes=5)


def test_anything_but_zero_needs_more_in_a_zero_budget() -> None:
    assert check_fit(0, _budget(0)) == Fits(spare_bytes=0)
    assert check_fit(1, _budget(0)) == NeedsMoreMemory(shortfall_bytes=1)


def test_negative_estimate_is_rejected() -> None:
    with pytest.raises(ValueError, match="estimated_bytes"):
        check_fit(-1, _budget(GIB))


def test_estimate_that_is_not_an_int_is_rejected() -> None:
    with pytest.raises(TypeError, match="estimated_bytes"):
        check_fit(1.0, _budget(GIB))  # type: ignore[arg-type]
