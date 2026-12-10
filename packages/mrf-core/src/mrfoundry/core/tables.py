"""Piecewise-linear tables over one variable, in pure Python (no NumPy).

A :class:`PiecewiseLinearTable` holds points ``(x_i, y_i)`` with ``x`` finite and strictly
increasing and ``y`` finite. Between two points it interpolates linearly; at a point it returns
that point's value exactly. It never extrapolates: outside ``[x_0, x_n]`` :meth:`evaluate`
returns ``None``, and :meth:`evaluate_result` returns a :class:`~mrfoundry.core.validity.Result`
without a value and with an ``out_of_range`` warning (rule 11 in AGENTS.md).

This is the reference evaluation for material tables (ADR 0010). Vectorized lookups elsewhere
(for example in a solver) must give the same values on the same points.
"""

import math
from bisect import bisect_right
from collections.abc import Sequence
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = ["PiecewiseLinearTable"]


class PiecewiseLinearTable(BaseModel):
    """Points of a function ``y(x)`` with linear interpolation and no extrapolation.

    Attributes:
        x: abscissae in ``x_unit``, finite and strictly increasing, at least two.
        y: ordinates in ``y_unit``, finite, as many as ``x``.
        x_unit: SI unit of ``x``, e.g. ``"K"``.
        y_unit: SI unit of ``y``, e.g. ``"W/(m*K)"``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: tuple[float, ...] = Field(min_length=2)
    y: tuple[float, ...] = Field(min_length=2)
    x_unit: str
    y_unit: str

    @field_validator("x", "y")
    @classmethod
    def _finite(cls, values: tuple[float, ...]) -> tuple[float, ...]:
        for index, value in enumerate(values):
            if not math.isfinite(value):
                raise ValueError(f"point {index} is not a finite number ({value})")
        return values

    @field_validator("x_unit", "y_unit")
    @classmethod
    def _si_unit(cls, unit: str) -> str:
        if not is_si_unit(unit):
            raise ValueError(f"unit {unit!r} is not an SI unit (rule 1 in AGENTS.md)")
        return unit

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len(self.x) != len(self.y):
            raise ValueError(f"x has {len(self.x)} points but y has {len(self.y)}")
        for index in range(1, len(self.x)):
            if not self.x[index] > self.x[index - 1]:
                raise ValueError(
                    f"x must be strictly increasing: point {index} ({self.x[index]}) does not "
                    f"exceed point {index - 1} ({self.x[index - 1]})"
                )
        return self

    @classmethod
    def from_points(
        cls, x: Sequence[float], y: Sequence[float], *, x_unit: str, y_unit: str
    ) -> Self:
        """Build a table from two sequences of the same length."""
        return cls(x=tuple(x), y=tuple(y), x_unit=x_unit, y_unit=y_unit)

    @property
    def x_min(self) -> float:
        """First abscissa."""
        return self.x[0]

    @property
    def x_max(self) -> float:
        """Last abscissa."""
        return self.x[-1]

    @property
    def domain(self) -> ValidityRange:
        """The closed interval ``[x_min, x_max]`` where the table may be evaluated."""
        return ValidityRange(min=self.x_min, max=self.x_max, unit=self.x_unit)

    def covers(self, low: float, high: float) -> bool:
        """Return whether the whole interval ``[low, high]`` lies inside the table."""
        return self.x_min <= low <= high <= self.x_max

    def evaluate(self, at: float) -> float | None:
        """Return ``y(at)`` by linear interpolation, or ``None`` outside the table or for NaN."""
        if not self.x_min <= at <= self.x_max:
            return None
        index = bisect_right(self.x, at)
        if index >= len(self.x):
            return self.y[-1]
        left = index - 1
        x0, x1 = self.x[left], self.x[index]
        y0, y1 = self.y[left], self.y[index]
        if at == x0:
            return y0
        return y0 + (y1 - y0) * (at - x0) / (x1 - x0)

    def evaluate_result(self, at: float, *, quantity: str) -> Result[float | None]:
        """Return ``y(at)`` as a :class:`Result`; outside the table: no value and a warning.

        Finite points far apart (e.g. ``y`` from ``-1e308`` to ``1e308``) can interpolate to
        an infinity or NaN; such a value comes with a ``non_finite`` warning (the contract of
        :class:`~mrfoundry.core.validity.Result`).

        Args:
            at: abscissa in :attr:`x_unit`.
            quantity: name used in the warning, e.g. ``"thermal_conductivity_w_per_m_k"``.
        """
        value = self.evaluate(at)
        domain = self.domain
        if value is not None and not math.isfinite(value):
            overflow = RuleWarning(
                code=WarningCode.NON_FINITE,
                quantity=quantity,
                value=value,
                message=(
                    f"{quantity} interpolated at {at}{domain.unit_suffix()} is {value}, not a "
                    "finite number: the table values are too far apart to interpolate"
                ),
            )
            return Result[float | None](value=value, unit=self.y_unit, warnings=(overflow,))
        if value is not None:
            return Result[float | None](value=value, unit=self.y_unit)
        message = (
            f"{quantity} is tabulated only for {domain.format_bounds()}; "
            f"{at}{domain.unit_suffix()} is outside the table and it is not extrapolated"
        )
        warning = RuleWarning(
            code=WarningCode.OUT_OF_RANGE if math.isfinite(at) else WarningCode.NON_FINITE,
            quantity=quantity,
            value=at,
            valid_range=domain,
            message=message,
        )
        return Result[float | None](value=None, unit=self.y_unit, warnings=(warning,))
