"""How many digits a number needs next to another one.

:func:`level_digits` is for a position in model coordinates next to the height of a casting,
:func:`pair_digits` for a value next to its limit. Shared by the gating page of this package and
the gating rows of ``mrf-app``, so that the page, the terminal and the result panel tell the same
levels, and the same value and limit, apart. These two convert nothing: the values
are given in the unit they are shown in.

:func:`format_with_uncertainty_mm` is for a length next to its uncertainty. Shared by the project
report and :mod:`mrfoundry.app.wall_text`, so that the report, the ``mrf`` command and the desktop
app show an estimated thinnest wall with the same digits. It takes meters and gives millimeters.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Final

from mrfoundry.core.units import format_significant, m_to_mm

__all__ = ["format_with_uncertainty_mm", "level_digits", "pair_digits"]

_EXACT_DIGITS: Final = 17
"""Significant digits that tell any two different floats apart."""

_LEVEL_STEP_RTOL: Final = 1e-6
"""Relative tolerance of a difference of one step of the height, for the float residue of two
levels far from the origin."""

# The rounding convention of format_with_uncertainty_mm: the first three significant digits of
# the uncertainty decide whether it keeps two significant digits or one.
_TWO_DIGITS_BELOW: Final = 355
_ROUND_UP_FROM: Final = 950


def _decimal_exponent(value: float, digits: int) -> int:
    """The power of ten of the first digit of ``value`` rounded to ``digits`` significant digits;
    0 for zero and for a value that is not finite."""
    if not math.isfinite(value):
        return 0
    return int(f"{value:.{digits - 1}e}".partition("e")[2])


def level_digits(
    levels: Sequence[float], height: float, *, height_digits: int = 4, min_digits: int = 4
) -> tuple[int, ...]:
    """Significant digits that show each level at least as finely as a height.

    Levels are positions, so far from the origin a fixed number of significant digits hides
    differences that matter for a casting of that ``height``. Each level gets ``min_digits``
    digits, or more where its last digit would be coarser than that of ``height`` with
    ``height_digits`` digits. Two levels that differ by a step of that last digit of ``height`` or
    more never read the same with ``format_significant``: where rounding would write them so,
    all levels get one more digit.

    Args:
        levels: The levels in the unit they are shown in, after ``display_zero``.
        height: The height in the same unit.
        height_digits: Significant digits of ``height`` that set the step.
        min_digits: The fewest digits of a level.

    Returns:
        The digits for ``format_significant``, one count per level, at most 17.
    """
    height_exponent = _decimal_exponent(height, height_digits)
    digits = [
        min(
            _EXACT_DIGITS,
            max(
                min_digits,
                height_digits + _decimal_exponent(level, _EXACT_DIGITS) - height_exponent,
            ),
        )
        for level in levels
    ]
    step = 10.0 ** (height_exponent - height_digits + 1) * (1.0 - _LEVEL_STEP_RTOL)
    same_text: dict[str, list[float]] = {}
    for level, count in zip(levels, digits, strict=True):
        if math.isfinite(level):
            same_text.setdefault(format_significant(level, count), []).append(level)
    if any(max(same) - min(same) >= step for same in same_text.values()):
        digits = [min(_EXACT_DIGITS, count + 1) for count in digits]
    return tuple(digits)


def pair_digits(value: float, limit: float, *, min_digits: int = 4) -> int:
    """Significant digits with which a value and its limit do not read the same.

    ``min_digits``, or the fewest more with which ``format_significant`` writes two different
    numbers differently. Both must be written with this count, or ``limit`` exactly: then the
    larger number also reads as the larger one.

    Args:
        value: The value in the unit it is shown in, after ``display_zero``.
        limit: The limit in the same unit.
        min_digits: The fewest digits.

    Returns:
        The digits for ``format_significant``, at most 17; ``min_digits`` for equal numbers.
    """
    digits = min_digits
    while (
        value != limit
        and digits < _EXACT_DIGITS
        and format_significant(value, digits) == format_significant(limit, digits)
    ):
        digits += 1
    return digits


def _decimals(uncertainty_mm: float) -> int:
    """Decimal places of the rounded uncertainty (may be negative: tens, hundreds)."""
    exponent = math.floor(math.log10(uncertainty_mm))
    leading = int(uncertainty_mm / 10.0 ** (exponent - 2) + 1e-9)
    if leading >= _ROUND_UP_FROM:
        # 950 to 999 become 1000: two significant digits of the next power of ten.
        return -exponent
    if leading < _TWO_DIGITS_BELOW:
        return 1 - exponent
    return -exponent


def _rounded(value: float, decimals: int) -> str:
    """``value`` rounded half up to ``decimals`` places (negative: to tens, hundreds).

    The precision of the decimal context is raised to every digit of the result, so a large
    value or many decimals (1e30 to a thousandth) are not an ``InvalidOperation``.
    """
    exact = Decimal(repr(value))
    step = Decimal(1).scaleb(-decimals)
    # Digits before the point, after it, and one for a carry (999.5 rounds to 1000).
    digits = max(exact.adjusted(), 0) + 1 + max(decimals, 0) + 1
    with localcontext() as context:
        context.prec = max(context.prec, digits)
        rounded = exact.quantize(step, rounding=ROUND_HALF_UP)
    return f"{rounded:f}" if decimals > 0 else str(int(rounded))


def format_with_uncertainty_mm(value_m: float, uncertainty_m: float) -> tuple[str, str]:
    """Return the value and its uncertainty as millimeter texts, without the unit.

    The rounding of the uncertainty depends on its first three significant digits: 100 to 354
    keep two significant digits, 355 to 949 keep one, and 950 to 999 round up to the next power
    of ten with two digits (0.95 is ``1.0``). The value is rounded to the same decimal place. This
    is a common convention (the rounding rule of the Particle Data Group's Review of Particle
    Physics).

    Every finite value and uncertainty whose millimeters are finite too gives a text, also
    an absurd one: 1e30 m with an uncertainty of 1 mm keeps all its 34 digits before the
    point, and an uncertainty of 1e-300 m shows about 300 decimals.

    Raises:
        ValueError: ``uncertainty_m`` is not positive and finite, ``value_m`` is not finite,
            or either is too large to be converted to millimeters (above about 1.8e305 m).
    """
    if not (math.isfinite(uncertainty_m) and uncertainty_m > 0.0):
        raise ValueError(f"uncertainty must be positive and finite, got {uncertainty_m!r}")
    if not math.isfinite(value_m):
        raise ValueError(f"value must be finite, got {value_m!r}")
    value_mm, uncertainty_mm = m_to_mm(value_m), m_to_mm(uncertainty_m)
    if not (math.isfinite(value_mm) and math.isfinite(uncertainty_mm)):
        raise ValueError(
            f"value {value_m!r} m or uncertainty {uncertainty_m!r} m is too large "
            "to be shown in millimeters"
        )
    decimals = _decimals(uncertainty_mm)
    return _rounded(value_mm, decimals), _rounded(uncertainty_mm, decimals)
