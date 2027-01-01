"""Piecewise-linear tables over one variable, in pure Python (no NumPy).

A :class:`PiecewiseLinearTable` holds points ``(x_i, y_i)`` with ``x`` finite and strictly
increasing and ``y`` finite. Points are ints or floats only: a bool, a string or any other type
is rejected, not coerced. Consecutive ``x`` points must have a finite difference
``x_{i+1} - x_i``, so the interpolation never divides by an overflowed width.

Between two points the table interpolates linearly; at a point it returns that point's value
exactly. It never extrapolates: outside ``[x_0, x_n]`` :meth:`evaluate`
returns ``None``, and :meth:`evaluate_result` returns a :class:`~mrfoundry.core.validity.Result`
without a value and with an ``out_of_range`` warning (rule 11 in AGENTS.md).

This is the reference evaluation for material tables (ADR 0010). Vectorized lookups elsewhere
(for example in a solver) must give the same values on the same points, including the scaled
step that :meth:`PiecewiseLinearTable.evaluate` uses when its product underflows to zero.
"""

import math
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mrfoundry.core.limit_text import value_text
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode

__all__ = ["PiecewiseLinearTable"]


def _strict_points(values: object) -> object:
    """Raise ``ValueError`` if an item of ``values`` is not an int or a float.

    A bool is an int, so it is excluded by name; a string such as ``"2"`` is not coerced.
    Any other iterable pydantic would accept as a tuple (a list, a generator) is turned into
    a tuple first, so pydantic validates the very items checked here and a generator is read
    only once. A str or a mapping is not split into items; pydantic rejects it. A byte
    buffer (bytes, bytearray, memoryview) is rejected here: its items are its bytes, and
    pydantic would turn a memoryview into a tuple of them.
    """
    if isinstance(values, bytes | bytearray | memoryview):
        raise ValueError(f"points must be a sequence of numbers, not a {type(values).__name__}")
    if isinstance(values, str | Mapping) or not isinstance(values, Iterable):
        return values
    try:
        points = tuple(values)
    except TypeError:  # e.g. a 0-d NumPy array: pydantic's error
        return values
    # int | float, not numbers.Real as in ValidityRange and Result: the same check as
    # Constant, the material tables and the foundry profile, which build these tables.
    for index, value in enumerate(points):
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"point {index} must be a number, not {value!r}")
    return points


class PiecewiseLinearTable(BaseModel):
    """Points of a function ``y(x)`` with linear interpolation and no extrapolation.

    Attributes:
        x: abscissae in ``x_unit``, ints or floats, finite and strictly increasing, at least
            two; consecutive points have a finite difference.
        y: ordinates in ``y_unit``, ints or floats, finite, as many as ``x``.
        x_unit: SI unit of ``x``, e.g. ``"K"``.
        y_unit: SI unit of ``y``, e.g. ``"W/(m*K)"``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: tuple[float, ...] = Field(min_length=2)
    y: tuple[float, ...] = Field(min_length=2)
    x_unit: str
    y_unit: str

    @field_validator("x", "y", mode="before")
    @classmethod
    def _numbers(cls, values: object) -> object:
        return _strict_points(values)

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
            if not math.isfinite(self.x[index] - self.x[index - 1]):
                # The interpolation divides by this width; an overflow to inf would make
                # every value in the interval y0 without a warning (rule 11).
                raise ValueError(
                    f"x points {index - 1} and {index} are too far apart: "
                    f"{self.x[index]} - ({self.x[index - 1]}) is not a finite number"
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
        """Return ``y(at)`` by linear interpolation, or ``None`` outside the table or for NaN.

        The value is ``y0 + (y1 - y0) * (at - x0) / (x1 - x0)``. When the product
        ``(y1 - y0) * (at - x0)`` underflows to zero from nonzero factors (e.g. ``x`` and ``y``
        both from ``0`` to ``1e-300``, at ``5e-301``), the step is computed as
        ``(y1 - y0) * ((at - x0) / (x1 - x0))`` instead, so it is not lost. That scaled
        value is within one unit in the last place of the exact value, but it is not always
        correctly rounded (for a ``y0`` below about ``1e-292`` it can differ from the plain
        formula's correctly rounded ``y0`` by one unit in the last place). A product that
        underflows only partly, to a nonzero subnormal, is not scaled: the plain formula then
        keeps only the subnormal's few significant bits and loses precision with no warning,
        the more the closer the product is to the smallest subnormal. With ``x`` from ``0`` to
        ``1e-300`` and ``y`` from ``0`` to ``1e-20`` the relative error is about ``1e-5`` at
        ``5e-301``, about ``1e-2`` at ``1e-302`` and up to almost the whole value at
        ``2.6e-304``, just above where the product rounds to zero and is scaled. This is
        accepted because such inputs do not occur in foundry data.
        """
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
        rise = y1 - y0
        step = rise * (at - x0)
        if step == 0.0 and rise != 0.0:
            # The product underflowed although both factors are nonzero (at > x0 here), and
            # the plain formula would return a silent y0 (#941). Scaling first keeps the step.
            # If the scaled step underflows too, the exact step is smaller than the smallest
            # subnormal, so y0 is within one unit in the last place of the exact value. Only
            # this branch differs from the plain formula, so every other value is unchanged.
            return y0 + rise * ((at - x0) / (x1 - x0))
        return y0 + step / (x1 - x0)

    def evaluate_result(self, at: float, *, quantity: str) -> Result[float | None]:
        """Return ``y(at)`` as a :class:`Result`; outside the table: no value and a warning.

        The exact interpolated value always lies between two finite ``y`` points, so it is
        finite. An intermediate step of the formula can still overflow: ``y1 - y0`` (e.g.
        ``y`` from ``-1e308`` to ``1e308``, where the exact value at the midpoint is ``0``) or
        the product ``(y1 - y0) * (at - x0)`` (e.g. ``x`` and ``y`` both from ``1`` to
        ``1e300``, at ``1e299``). The result is then an infinity and comes with a
        ``non_finite`` warning (the contract of :class:`~mrfoundry.core.validity.Result`).
        The table keeps the plain formula so that every finite value stays bit-identical, and
        reports the overflow instead of rescaling it. Far-apart ``x`` points cannot cause
        this: a table whose consecutive ``x`` points have no finite difference is rejected
        when it is built, and ``at - x0`` never exceeds ``x1 - x0``. The formula is rescaled
        only when the product underflows to zero (see :meth:`evaluate`), where it would
        otherwise lose the whole step.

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
            f"{value_text(at, domain.min, domain.max)}{domain.unit_suffix()} is outside the table "
            "and it is not extrapolated"
        )
        warning = RuleWarning(
            code=WarningCode.OUT_OF_RANGE if math.isfinite(at) else WarningCode.NON_FINITE,
            quantity=quantity,
            value=at,
            valid_range=domain,
            message=message,
        )
        return Result[float | None](value=None, unit=self.y_unit, warnings=(warning,))
