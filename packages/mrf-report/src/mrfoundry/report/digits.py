"""How many digits a number needs next to another one that it must not be mistaken for.

:func:`level_digits` is for a position in model coordinates next to the height of a casting,
:func:`pair_digits` for a value next to its limit. Shared by the gating page of this package and
the gating rows of ``mrf-app``, so that the page, the terminal and the result panel tell the same
levels, and the same value and limit, apart. No conversion happens here: the values
are given in the unit they are shown in.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from mrfoundry.core.units import format_significant

__all__ = ["level_digits", "pair_digits"]

_EXACT_DIGITS: Final = 17
"""Significant digits that tell any two different floats apart."""

_LEVEL_STEP_RTOL: Final = 1e-6
"""Relative tolerance of a difference of one step of the height, for the float residue of two
levels far from the origin."""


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
