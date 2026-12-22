"""Decide how much memory a heavy computation may use, and whether an estimate fits.

:func:`memory_budget` takes the result of :func:`mrfoundry.app.hardware.detect_hardware` and a
mode and returns the memory budget in bytes:

- ``"maximum"`` (the default for solver runs): the total physical memory minus a reserve for
  the operating system and other programs. There is no fixed cap.
- :class:`CustomBudget`: a value the user gave, used as given but never above ``"maximum"``.

The reserve is a required argument with no default: its measured value will come from
``data/constants/`` (AGENTS.md rule 2), so no number lives in this module.

When the hardware result does not report the total memory, :func:`memory_budget` returns
:class:`TotalMemoryUnknown` instead of guessing. When the reserve or a custom value cannot be
honored, the budget says so in :attr:`MemoryBudget.warnings` (AGENTS.md rule 11).

:func:`check_fit` compares an estimated byte count with a budget and returns :class:`Fits` or
:class:`NeedsMoreMemory`.

Everything here is a pure function on its arguments: nothing is read from the computer. All
sizes are in bytes (``_bytes`` suffix, AGENTS.md rule 1).
"""

from dataclasses import dataclass
from typing import Literal

from mrfoundry.app.hardware import HardwareInfo

# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------

MAXIMUM: Literal["maximum"] = "maximum"
"""Mode: the total physical memory minus the reserve."""


@dataclass(frozen=True)
class CustomBudget:
    """Mode: a budget the user gave, used as given but never above the ``"maximum"`` mode."""

    requested_bytes: int
    """The budget asked for, in bytes; must not be negative."""


BudgetMode = Literal["maximum"] | CustomBudget
"""A budget mode: :data:`MAXIMUM` or a :class:`CustomBudget`."""


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MemoryBudget:
    """The memory a heavy computation may use."""

    budget_bytes: int
    """The budget: never negative and never above :attr:`maximum_bytes`."""

    maximum_bytes: int
    """The ``"maximum"`` budget: :attr:`total_bytes` minus :attr:`reserve_bytes`, at least 0."""

    total_bytes: int
    """The total physical memory the hardware result reported."""

    reserve_bytes: int
    """The reserve kept free for the operating system and other programs."""

    mode: BudgetMode
    """The mode the budget was computed for."""

    warnings: tuple[str, ...]
    """Why the budget differs from what was asked, in plain text (for the log and the UI).

    Empty when the reserve fits in the total memory and a custom value was used as given.
    """


@dataclass(frozen=True)
class TotalMemoryUnknown:
    """No budget: the hardware result does not report the total physical memory."""

    notes: tuple[str, ...]
    """The hardware result's notes (:attr:`HardwareInfo.notes`).

    They may explain why the memory is unknown, but they also hold processor and OpenCL
    failures, and they can be empty when the operating system simply does not report the
    total memory.
    """


@dataclass(frozen=True)
class Fits:
    """The estimate fits in the budget."""

    spare_bytes: int
    """Budget left after the estimate; 0 when the estimate equals the budget."""


@dataclass(frozen=True)
class NeedsMoreMemory:
    """The estimate does not fit in the budget."""

    shortfall_bytes: int
    """How many bytes more than the budget the estimate needs; always positive."""


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------


def memory_budget(
    hardware: HardwareInfo, *, reserve_bytes: int, mode: BudgetMode = MAXIMUM
) -> MemoryBudget | TotalMemoryUnknown:
    """Return the memory budget of a heavy computation on the computer ``hardware`` describes.

    Args:
        hardware: the result of :func:`mrfoundry.app.hardware.detect_hardware`.
        reserve_bytes: memory kept free for the operating system and other programs. Required,
            with no default: the measured value comes from ``data/constants/``.
        mode: :data:`MAXIMUM` (the total memory minus the reserve) or a :class:`CustomBudget`
            (its value, but never above :data:`MAXIMUM`).

    Returns:
        The budget, or :class:`TotalMemoryUnknown` when ``hardware`` does not report the total
        physical memory. When the reserve is not smaller than the total memory the budget is 0 and
        a custom value above the maximum is lowered to it; both add a line to
        :attr:`MemoryBudget.warnings`.

    Raises:
        TypeError: ``reserve_bytes`` or a custom value is not an ``int`` (``bool`` included),
            or ``mode`` is not a known mode.
        ValueError: ``reserve_bytes`` or a custom value is negative.
    """
    _check_byte_count("reserve_bytes", reserve_bytes)
    if isinstance(mode, CustomBudget):
        _check_byte_count("CustomBudget.requested_bytes", mode.requested_bytes)
    elif mode != MAXIMUM:
        raise TypeError(f"unknown memory budget mode: {mode!r}")

    total_bytes = hardware.memory.total_bytes
    if total_bytes is None:
        return TotalMemoryUnknown(notes=hardware.notes)

    warnings: list[str] = []
    maximum_bytes = total_bytes - reserve_bytes
    if maximum_bytes <= 0:
        warnings.append(
            f"the reserve of {reserve_bytes} bytes is not smaller than the total memory of "
            f"{total_bytes} bytes; the budget is 0 bytes"
        )
        maximum_bytes = 0

    budget_bytes = maximum_bytes
    if isinstance(mode, CustomBudget):
        if mode.requested_bytes > maximum_bytes:
            warnings.append(
                f"the requested budget of {mode.requested_bytes} bytes is above the maximum "
                f"of {maximum_bytes} bytes (total memory minus the reserve); the maximum is used"
            )
        else:
            budget_bytes = mode.requested_bytes

    return MemoryBudget(
        budget_bytes=budget_bytes,
        maximum_bytes=maximum_bytes,
        total_bytes=total_bytes,
        reserve_bytes=reserve_bytes,
        mode=mode,
        warnings=tuple(warnings),
    )


def check_fit(estimated_bytes: int, budget: MemoryBudget) -> Fits | NeedsMoreMemory:
    """Return whether a computation estimated to need ``estimated_bytes`` fits in ``budget``.

    An estimate equal to the budget fits.

    Raises:
        TypeError: ``estimated_bytes`` is not an ``int`` (``bool`` included).
        ValueError: ``estimated_bytes`` is negative.
    """
    _check_byte_count("estimated_bytes", estimated_bytes)
    if estimated_bytes <= budget.budget_bytes:
        return Fits(spare_bytes=budget.budget_bytes - estimated_bytes)
    return NeedsMoreMemory(shortfall_bytes=estimated_bytes - budget.budget_bytes)


def _check_byte_count(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int number of bytes, not {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} must not be negative, got {value}")
