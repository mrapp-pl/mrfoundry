"""Writes a value of the call log for an answer, in one unit and with one rule for rounding.

The model cannot influence either:

* Lengths are in mm, areas in cm2, volumes in cm3, flows in cm3/s, yields and fractions in
  percent, and a quantity whose name ends in "temperature" in degrees C. Every other value keeps
  its SI unit, a temperature difference too.
* A computed value has :data:`DIGITS` significant digits, and all digits before the decimal mark
  unless it is so large that it is written with a power of ten.
  It gets up to :data:`COMPARED_DIGITS` when rounding hides on which side of a :class:`Limit` it is.
  A difference behind these digits is noise of the calculation and is not shown.
* Entered values and limits have up to :data:`EXACT_DIGITS` digits, without zeros at the end.
* Integers of a unit that is not converted, such as counts, are exact.
"""

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from mrfoundry.assistant.call_log import LoggedNumber
from mrfoundry.assistant.wording import Wording
from mrfoundry.core import units
from mrfoundry.core.validity import ValidityRange

DIGITS: Final = 3
COMPARED_DIGITS: Final = 6
"""A smaller difference is noise: the gating rule takes a velocity within about 2e-7 of its limit
as at the limit, because the volume of a mesh is not known better."""
EXACT_DIGITS: Final = 9
_PLAIN_EXPONENTS: Final = range(-4, 7)
"""Powers of ten that are written out; others look like ``1.23e-7``."""

_TEMPERATURE_RE: Final = re.compile(
    r"^(?!.*(?:delta|difference|range|superheat|overheating|undercooling|uncertainty|change|drop|rise)).*(?<![a-z])temperature$"
)
_PERCENT_RE: Final = re.compile(r"(?:^|_)(?:fraction|yield|yield_ratio)$")

type _Unit = tuple[str, Callable[[float], float]]


def _same(value: float) -> float:
    return value


def _length_mm(value_m: float) -> float:
    return units.m_to_mm(units.display_zero(value_m, units.LENGTH_ZERO_BELOW_M))


_DISPLAY_UNITS: Final[Mapping[str, _Unit]] = {
    "m": ("mm", _length_mm),
    "m2": ("cm\u00b2", units.m2_to_cm2),
    "m3": ("cm\u00b3", units.m3_to_cm3),
    "m3/s": ("cm\u00b3/s", units.m3_to_cm3),
    "1": ("", _same),
    "m/s2": ("m/s\u00b2", _same),
    "kg/m3": ("kg/m\u00b3", _same),
}


@dataclass(frozen=True, slots=True)
class Limit:
    """A number that a value is compared with."""

    value: float
    unit: str
    is_exact: bool
    """Whether it is written with all its digits, like the end of a validity range."""


def is_finite(value: float) -> bool:
    """Return whether a value can be shown. The log may hold integers that no float can."""
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def is_same_unit(first: str, second: str) -> bool:
    """Return whether two spellings mean the same unit: ``m^3/s`` is ``m3/s``."""
    return first == second or units.si_unit_exponents(first) == units.si_unit_exponents(second)


def _display_unit(name: str, unit: str) -> _Unit:
    if unit == "1" and _PERCENT_RE.search(name):
        return "%", lambda value: value * 100
    if unit == "K" and _TEMPERATURE_RE.search(name):
        return "\u00b0C", units.k_to_degc
    return next(
        (shown for known, shown in _DISPLAY_UNITS.items() if is_same_unit(known, unit)),
        (unit, _same),
    )


def _step(exact: Decimal, digits: int) -> Decimal:
    """Return the value of the last digit of ``exact`` when it is shown with ``digits`` digits."""
    last = exact.adjusted() - digits + 1
    return Decimal(1).scaleb(min(last, 0) if exact.adjusted() in _PLAIN_EXPONENTS else last)


def _rounded(exact: Decimal, digits: int) -> Decimal:
    if exact == 0:
        return Decimal(0)
    step = _step(exact, digits)
    rounded = exact.quantize(step, rounding=ROUND_HALF_EVEN)
    if rounded.adjusted() > exact.adjusted() and step < 1:  # 9.996 is 10.0, not 10.00
        rounded = rounded.quantize(step.scaleb(1), rounding=ROUND_HALF_EVEN)
    return rounded


def _side(value: Decimal, limit: Decimal) -> int:
    return (value > limit) - (value < limit)


def _is_clear(shown: Decimal, digits: int, limit: Decimal, *, is_exact: bool) -> bool:
    """Return whether ``shown`` with ``digits`` digits is on the right side of ``limit``."""
    shown, limit = _rounded(shown, COMPARED_DIGITS), _rounded(limit, COMPARED_DIGITS)
    side = _side(shown, limit)
    rounded = _rounded(shown, digits)
    return _side(rounded, _rounded(limit, digits)) == side and (
        not is_exact or _side(rounded, limit) == side
    )


def is_beyond_rounding(first: LoggedNumber, second: LoggedNumber, name: str) -> bool:
    """Return whether two values differ by more than one step of the last digit shown.

    The larger step of the two counts. Integers of a unit that is not converted are exact.

    Args:
        first: A finite value.
        second: Another one with the same unit.
        name: The key of the quantity without its unit suffix.
    """
    _, convert = _display_unit(name, first.unit)
    shown = [_shown(number.value, convert) for number in (first, second)]
    if any(x is None for x in shown):  # below absolute zero
        convert = _same
        shown = [_shown(number.value, convert) for number in (first, second)]
    steps = [Decimal(0)]
    for number, exact in zip((first, second), shown, strict=True):
        assert exact is not None
        if exact != 0 and not (isinstance(number.value, int) and convert is _same):
            steps.append(_step(exact, EXACT_DIGITS if number.origin == "entered" else DIGITS))
    low, high = shown
    assert low is not None
    assert high is not None
    return abs(high - low) > max(steps)


def _shown(value: float, convert: Callable[[float], float]) -> Decimal | None:
    """Return a value in its display unit with all digits, ``None`` if it has none there."""
    try:
        exact = Decimal(repr(units.display_zero(convert(float(value)))))
    except ValueError:
        return None
    return exact if exact.is_finite() else None


def write_value(
    value: float,
    unit: str,
    name: str,
    wording: Wording,
    limits: Iterable[Limit] | None = None,
    typed: Iterable[Decimal] = (),
) -> str:
    """Write a finite SI value in its display unit.

    Args:
        value: The value.
        unit: Its SI unit.
        name: The key of the quantity without its unit suffix.
        wording: The words of the language.
        limits: What a reader may compare the value with; other units are left out. ``None``
            for a value that was entered or is a limit itself.
        typed: Numbers the user wrote, which count as limits in the display unit.

    """
    symbol, convert = _display_unit(name, unit)

    def shown(number: float) -> Decimal:
        return Decimal(repr(units.display_zero(convert(float(number)))))

    try:
        exact = shown(value)
        is_shown = exact.is_finite()
    except ValueError:  # below absolute zero: a wrong result, but not a reason to hide it
        is_shown = False
    if not is_shown:
        symbol, convert = unit, _same
        exact = shown(value)
    if isinstance(value, int) and convert is _same:
        written = str(value)
    elif limits is None:
        written = _plain(_rounded(exact, EXACT_DIGITS).normalize())
    else:
        # "At least 0.7?" and "at least 70 %?" are the same question.
        scales = (1, 100) if symbol == "%" else (1,)
        compared = [(number * scale, True) for number in typed for scale in scales]
        if unit == "1":  # 0.9996 of the whole is not the whole
            compared.append((shown(1.0), True))
        for limit in limits:
            if is_same_unit(limit.unit, unit) and is_finite(limit.value):
                try:
                    end = shown(limit.value)
                except ValueError:  # the limit of a difference, not of this temperature
                    continue
                if end.is_finite():
                    compared.append((end, limit.is_exact))
        digits = DIGITS
        while digits < COMPARED_DIGITS and not all(
            _is_clear(exact, digits, limit, is_exact=is_exact) for limit, is_exact in compared
        ):
            digits += 1
        written = _plain(_rounded(exact, digits))
    written = written.replace(".", wording.decimal_mark).replace("-", "\u2212")
    gap = " " if symbol and (symbol != "%" or wording.has_space_before_percent) else ""
    return f"{written}{gap}{symbol}"


def _plain(value: Decimal) -> str:
    if value == 0:
        return "0"
    return f"{value:f}" if value.adjusted() in _PLAIN_EXPONENTS else f"{value:e}"


def write_range(valid_range: ValidityRange, name: str, wording: Wording) -> str | None:
    """Write a validity range without its infinite ends, ``None`` when both are."""
    low, high = (
        write_value(end, valid_range.unit, name, wording) if math.isfinite(end) else None
        for end in (valid_range.min, valid_range.max)
    )
    if low is None:
        return None if high is None else wording.at_most.format(high)
    return wording.at_least.format(low) if high is None else wording.between.format(low, high)
