"""Validity ranges, rule warnings and results that carry them (rule 11 in AGENTS.md).

A value computed outside the range where its rule or constant is valid is never returned
silently: it comes back inside a :class:`Result` together with a :class:`RuleWarning`.
:func:`is_normal_positive` is the shared check that a positive input or computed value is
a finite, normal float and not a subnormal one that has lost precision.
"""

from __future__ import annotations

import math
import sys
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mrfoundry.core.units import is_si_unit

__all__ = [
    "Result",
    "RuleWarning",
    "ValidityRange",
    "WarningCode",
    "check_range",
    "is_normal_positive",
]


_DIMENSIONLESS_UNIT = "1"
"""SI unit of a dimensionless quantity; messages leave it out after a number."""


class WarningCode(StrEnum):
    """Machine-readable kind of a :class:`RuleWarning`."""

    OUT_OF_RANGE = "out_of_range"
    """The value lies outside the validity range."""
    NON_FINITE = "non_finite"
    """The value is NaN or infinite."""
    MISSING_SOURCE = "missing_source"
    """The value depends on a constant whose source is still ``TODO(source)``."""
    LOW_CONFIDENCE = "low_confidence"
    """The value depends on data of low confidence or on a default value (ADR 0010)."""
    INGATE_VELOCITY_EXCEEDED = "ingate_velocity_exceeded"
    """The metal velocity at an ingate is above the velocity limit (ADR 0016)."""
    UNVERIFIED_THRESHOLD = "unverified_threshold"
    """The result uses a limit with no verified source for this alloy family (ADR 0016)."""
    NO_VELOCITY_REDUCER = "no_velocity_reducer"
    """A naturally pressurized gating system has no filter, vortex element or trap."""
    FILTER_FREE_FALL = "filter_free_fall"
    """A filter in a top-gated system, with the metal falling freely behind it."""
    FILTER_REQUIRES_SPRUE_CHOKE = "filter_requires_sprue_choke"
    """A filter in a gating system whose choke is not at the sprue bottom."""
    SERIES_RUNNER_SPLIT = "series_runner_split"
    """Several ingates on a one-side series runner: the even flow split may be optimistic."""


class ValidityRange(BaseModel):
    """Closed interval ``[min, max]`` in an SI unit where a rule or constant is valid.

    Use ``-inf`` or ``inf`` for an open side.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    min: float
    max: float
    unit: str = Field(min_length=1)

    @field_validator("min", "max")
    @classmethod
    def _not_nan(cls, bound: float) -> float:
        if math.isnan(bound):
            raise ValueError("a range bound must not be NaN")
        return bound

    @field_validator("unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError(f"range min {self.min} is greater than max {self.max}")
        return self

    def contains(self, value: float) -> bool:
        """Return whether ``value`` lies inside the closed range. NaN is never inside."""
        return self.min <= value <= self.max

    def format_bounds(self) -> str:
        """Return the range for a message: ``"[min, max] unit"``, e.g. ``"[0.0, 1.0] m"``.

        The dimensionless unit ``"1"`` is left out, because it would read as a digit
        (``[1.0, inf] 1``). An open side prints as ``-inf`` or ``inf``.
        """
        return f"[{self.min}, {self.max}]{self.unit_suffix()}"

    def unit_suffix(self) -> str:
        """Return ``" unit"`` to write after a number in :attr:`unit`, or ``""`` for ``"1"``.

        Messages that print a value next to :meth:`format_bounds` use it, so the value
        and the range follow the same rule.
        """
        return "" if self.unit == _DIMENSIONLESS_UNIT else f" {self.unit}"

    def check(self, value: float, *, quantity: str) -> RuleWarning | None:
        """Return a warning when ``value`` (in :attr:`unit`) is outside the range, else ``None``.

        The message names the unit after each number, except the dimensionless unit
        ``"1"``, which would read as a digit (``0.9 1``); the range is written by
        :meth:`format_bounds`.

        Args:
            value: value to check, in :attr:`unit`.
            quantity: name of the checked quantity for the message, e.g. ``"modulus_m"``.
        """
        suffix = self.unit_suffix()
        if not math.isfinite(value):
            return RuleWarning(
                code=WarningCode.NON_FINITE,
                quantity=quantity,
                value=value,
                valid_range=self,
                message=f"{quantity} = {value}{suffix} is not a finite number",
            )
        if self.contains(value):
            return None
        return RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=quantity,
            value=value,
            valid_range=self,
            message=(
                f"{quantity} = {value}{suffix} is outside the validity range {self.format_bounds()}"
            ),
        )


class RuleWarning(BaseModel):
    """A warning attached to a result, e.g. a value outside its validity range."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: WarningCode
    message: str = Field(min_length=1)
    quantity: str = Field(min_length=1)
    value: float | None = None
    valid_range: ValidityRange | None = None


class Result[T](BaseModel):
    """A value with its SI unit, warnings and the source keys (BibTeX) it depends on.

    ``Result`` is immutable. Use :meth:`with_warnings` and :meth:`with_source_keys` to derive
    a new result.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: T
    unit: str = Field(min_length=1)
    warnings: tuple[RuleWarning, ...] = ()
    source_keys: tuple[str, ...] = ()

    @field_validator("unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @property
    def has_warnings(self) -> bool:
        """Whether the result carries at least one warning."""
        return bool(self.warnings)

    def with_warnings(self, *warnings: RuleWarning) -> Self:
        """Return a copy with ``warnings`` appended."""
        return self.model_copy(update={"warnings": (*self.warnings, *warnings)})

    def with_source_keys(self, *source_keys: str) -> Self:
        """Return a copy with new ``source_keys`` appended, keeping order and no duplicates."""
        merged = tuple(dict.fromkeys((*self.source_keys, *source_keys)))
        return self.model_copy(update={"source_keys": merged})


def check_range(
    value: float,
    *,
    unit: str,
    valid_range: ValidityRange,
    quantity: str,
    source_keys: tuple[str, ...] = (),
) -> Result[float]:
    """Wrap ``value`` in a :class:`Result`, with a warning when it is outside ``valid_range``.

    Raises:
        ValueError: if ``unit`` differs from ``valid_range.unit`` (no implicit conversion).
    """
    if unit != valid_range.unit:
        raise ValueError(
            f"unit {unit!r} of {quantity} does not match the validity range unit "
            f"{valid_range.unit!r}"
        )
    warning = valid_range.check(value, quantity=quantity)
    warnings = () if warning is None else (warning,)
    return Result[float](value=value, unit=unit, warnings=warnings, source_keys=source_keys)


def is_normal_positive(value: float) -> bool:
    """Return whether ``value`` is a positive, finite and normal float.

    A subnormal float is nonzero but below the smallest normal float: it has fewer
    significant bits, so a value that underflowed into that range has lost precision.
    Rules use this check to reject such inputs and results instead of returning them
    silently. Zero, negative numbers, NaN and infinities are not normal positive either.
    """
    # sys.float_info.min is the smallest positive normal float, a property of the float
    # type (IEEE 754 binary64), not a physical constant, so it is not a magic number under
    # rule 2 of AGENTS.md.
    return math.isfinite(value) and value >= sys.float_info.min
