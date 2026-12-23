"""The parting height and its range as the panels and the CLI both show them (no Qt)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Context, Decimal

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    PLAIN_DECIMAL_MAX,
    display_zero,
    format_significant,
    m_to_mm,
)

__all__ = [
    "PARTING_HEIGHT_DECIMALS",
    "model_range_along_m",
    "parting_height_in_range",
    "parting_height_text",
]

PARTING_HEIGHT_DECIMALS = 2
"""Decimals (mm) of the parting-height spin box; it rounds its range to them."""

_DECIMAL_STEP = Decimal(1).scaleb(-PARTING_HEIGHT_DECIMALS)
_EXACT = Context(prec=400)
"""Enough digits for every finite float (at most 309 before the decimal point)."""


def _rounded_mm(length_m: float) -> Decimal:
    """Return a finite length in millimeters, rounded as Qt rounds it for the spin box.

    Qt rounds the exact binary value and takes a tie away from zero (2512.125 to 2512.13);
    Python's ``round`` and ``format`` take it to even (2512.12).
    """
    exact = Decimal(m_to_mm(length_m))
    return exact.quantize(_DECIMAL_STEP, rounding=ROUND_HALF_UP, context=_EXACT)


def parting_height_text(offset_m: float) -> str:
    """Return a height along the mold top in millimeters (no unit), as the panels show it.

    Rounded to :data:`PARTING_HEIGHT_DECIMALS`, without trailing zeros and without a minus
    sign on zero. From ``PLAIN_DECIMAL_MAX`` millimeters up (no real part) the text is that
    of :func:`~mrfoundry.core.units.format_significant`, not a string of up to 300 digits.
    """
    height_mm = m_to_mm(display_zero(offset_m, LENGTH_ZERO_BELOW_M))
    if not abs(height_mm) < PLAIN_DECIMAL_MAX:
        return format_significant(height_mm)
    text = format(_rounded_mm(offset_m), "f").rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def parting_height_in_range(offset_m: float, low_m: float, high_m: float) -> bool:
    """Return whether the panel would accept ``offset_m`` in the range ``low_m`` to ``high_m``.

    The panel's spin box rounds both ends of the range to :data:`PARTING_HEIGHT_DECIMALS`
    millimeters, so the exact edge of a model with float32 vertices (e.g. 119.99999731 mm
    for a 120 mm block) is accepted; the same comparison is used here, without an epsilon.
    The rounding is that of :func:`parting_height_text`, so a refused height never reads the
    same as the end of the range it lies beyond (below ``PLAIN_DECIMAL_MAX``). A value that
    is not finite is refused.
    """
    if not all(math.isfinite(m_to_mm(value)) for value in (offset_m, low_m, high_m)):
        return False
    return _rounded_mm(low_m) <= _rounded_mm(offset_m) <= _rounded_mm(high_m)


def model_range_along_m(
    vertices_m: NDArray[np.float64], up: Sequence[float]
) -> tuple[float, float]:
    """Return the lowest and highest offset of ``vertices_m`` along the mold top, in meters.

    ``vertices_m`` has shape ``(n, 3)`` and ``up`` is the mold-top direction (a unit vector).
    The two offsets are those of the parting planes that touch the model from below and from
    above.
    """
    heights = vertices_m @ np.asarray(up, dtype=np.float64)
    return float(heights.min()), float(heights.max())
