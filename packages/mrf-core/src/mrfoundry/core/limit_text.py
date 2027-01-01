"""Texts of a value outside its limit, for the messages of warnings and errors.

A message that rounds the value onto its limit contradicts itself: "only 4.00 voxels; at
least 4 are needed" (issues #965 and #1765). The functions here write a value with the usual
number of digits and add digits only where the usual ones would write it as the limit or on
its other side. A voxel count far below its limit has the same problem at zero: "only 0.00
voxels" for 0.0002 (issue #1997). They only make texts: the caller decides whether the limit
is exceeded.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_CEILING, Context, Decimal
from typing import Final, Literal

from mrfoundry.core.units import format_significant

__all__ = [
    "at_least_text",
    "distinct_texts",
    "outside_limit_texts",
    "percent_above_limit_text",
    "value_text",
]

_SPEC: Final = re.compile(r"\.(\d+)([fg])")
"""The format specs the functions can extend: a precision and the type ``f`` or ``g``."""

_USUAL_DIGITS: Final = 6
"""Significant digits of a number in a message, as :func:`format_significant` has them."""

_ALL_DIGITS: Final = 17
"""Significant digits that tell any two different floats apart."""

_SMALL_VALUE_DIGITS: Final = 3
"""Significant digits of a value that its usual decimals would write as zero."""


def _with_digits(number: float, spec: str, extra: int) -> str:
    """``number`` in ``spec`` with ``extra`` more decimals (``f``) or digits (``g``)."""
    match = _SPEC.fullmatch(spec)
    if match is None:
        raise ValueError(f"the format spec must be like '.2f' or '.6g', got {spec!r}")
    return f"{number:.{int(match[1]) + extra}{match[2]}}"


def distinct_texts(*values: float) -> tuple[str, ...]:
    """Numbers of one message that are compared with each other, as written there.

    All have six significant digits (:func:`~mrfoundry.core.units.format_significant`), or the
    fewest more with which numbers that differ also read as different. All are rounded in the same
    way, so the larger one also reads as the larger one. For more numbers than a value and its
    limit, or where :func:`outside_limit_texts` would write an exponent.

    Args:
        values: The numbers, in one unit; finite.

    Returns:
        Their texts, in the same order.
    """
    for digits in range(_USUAL_DIGITS, _ALL_DIGITS):
        texts = tuple(format_significant(value, digits) for value in values)
        # As numbers: one number can be written with an exponent and without one.
        if len({Decimal(text) for text in texts}) >= len(set(values)):
            return texts
    return tuple(format_significant(value, _ALL_DIGITS) for value in values)


def at_least_text(minimum: float) -> str:
    """A calculated minimum with six significant digits, rounded up, so that the text is enough."""
    rounded = Context(prec=_USUAL_DIGITS, rounding=ROUND_CEILING).create_decimal(repr(minimum))
    return format_significant(float(rounded))


def value_text(value: float, *limits: float) -> str:
    """A number of a message, without the needless digits of a calculated one.

    A number with at most six significant digits is written as Python does (``1.0``). A longer one
    is rounded as by :func:`distinct_texts`, so it never reads as one of the ``limits`` or as on
    their other side, also when they are written with all their digits. A number on a limit is
    written in full.
    """
    text = distinct_texts(value, *limits)[0]
    return str(value) if float(text) == value or value in limits else text


def outside_limit_texts(
    value: float,
    limit: float,
    *,
    side: Literal["above", "below"],
    value_spec: str = ".6g",
    limit_spec: str = ".6g",
    limit_in_full: bool = False,
) -> tuple[str, str]:
    """A ``value`` outside ``limit`` and that limit, as written in a message.

    Both are written in their usual format as long as the value then reads outside the
    limit. Otherwise the value gets more digits: 3.996 below 4 with two decimals reads
    ``3.996``, not ``4.00``. The limit gets more digits only where its usual ones put it at
    the value or beyond it, so that no number of digits of the value could help.

    A value that is not zero is never written as zero either: where its usual decimals would
    do so and zero is outside the limit too, it has three significant digits (0.0002 below 4
    reads ``0.0002``, not ``0.00``), or more where three would not read outside the limit.

    Args:
        value: The value, e.g. a voxel count.
        limit: The limit, in the unit of the value.
        side: The side of the limit that is outside.
        value_spec: Usual format of the value: a precision and ``f`` or ``g``.
        limit_spec: Usual format of the limit, likewise.
        limit_in_full: Write a limit that needs more digits with all its digits (for a
            limit that is a setting) instead of as few as are enough (for a measured one).

    Returns:
        The texts of the value and of the limit. They are the usual ones for a value that is
        not outside the limit (e.g. equal to it), and when one of the two is not finite.

    Raises:
        ValueError: For a format spec that is not a precision and ``f`` or ``g``.
    """
    value, limit = float(value), float(limit)  # Decimal and repr need no NumPy scalars
    value_text = _with_digits(value, value_spec, 0)
    limit_text = _with_digits(limit, limit_spec, 0)
    sign = 1 if side == "above" else -1
    if not (math.isfinite(value) and math.isfinite(limit) and sign * value > sign * limit):
        return value_text, limit_text

    def reads_outside() -> bool:
        # Compared as decimals, not floats: every float has a finite decimal expansion, so
        # the loop over the digits of the value ends.
        return sign * Decimal(value_text) > sign * Decimal(limit_text)

    # Zero is outside this limit too, so the loop below would keep a value written as zero.
    small = value != 0.0 and Decimal(value_text) == 0 and sign * limit < 0.0

    def value_with(extra: int) -> str:
        if small:
            return format_significant(value, _SMALL_VALUE_DIGITS + extra)
        return _with_digits(value, value_spec, extra)

    value_text = value_with(0)
    extra = 0
    while not reads_outside() and sign * value <= sign * float(limit_text):
        extra += 1
        limit_text = repr(limit) if limit_in_full else _with_digits(limit, limit_spec, extra)
    extra = 0
    while not reads_outside():
        extra += 1
        value_text = value_with(extra)
    return value_text, limit_text


def percent_above_limit_text(fraction: float, limit: float, *, sign: Literal["", "+"] = "") -> str:
    """A ``fraction`` whose magnitude is above ``limit``, in percent for a message.

    One decimal, or more where one would round the magnitude down to the limit: a deviation
    of 8.04 % above a limit of 8 % reads ``+8.04%``, not ``+8.0%``.

    Args:
        fraction: The fraction (0.0804 for 8.04 %), of either sign.
        limit: The largest magnitude allowed, as a fraction.
        sign: ``"+"`` to write the sign of a positive fraction too.

    Returns:
        The percentage with its ``%``. One decimal is kept for a fraction that is not above
        the limit or not finite.
    """
    fraction = float(fraction)  # Decimal rejects a NumPy float32, e.g. of a float32 volume
    limit = float(limit)
    text = f"{fraction:{sign}.1%}"
    if not (math.isfinite(fraction) and abs(fraction) > limit):
        return text
    decimals = 1
    # In decimals, not floats: scaling by 100 in floats can round the fraction to the limit.
    limit_percent = 100 * Decimal(repr(limit))
    while abs(Decimal(text.rstrip("%"))) <= limit_percent:
        decimals += 1
        text = f"{100 * Decimal(fraction):{sign}.{decimals}f}%"
    return text
