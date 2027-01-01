"""The position of a voxel center as a display text, fine enough for the voxel spacing.

A size (a radius, a modulus) reads well with four significant digits. A coordinate does not:
far from the origin, as in a part exported in assembly coordinates, four digits can be coarser
than a voxel, and two different voxels would show the same position. :func:`format_position_mm`
is the one rule for the layer position of the distance-field panel and for the hot spot
positions of the feeding-zone table and of ``mrf hot-spots``.

Values come in meters and are converted here, for display only (rule 1). This module does not
import Qt, so the command-line interface can use it.
"""

from __future__ import annotations

import math

from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.wall_text import format_length_mm
from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, m_to_mm

__all__ = ["format_position_mm"]

# A position is rounded to at most half the voxel spacing, so that two neighboring voxel
# centers (one spacing apart) never show the same text, even with a float error at a tie.
_POSITION_STEPS_PER_SPACING = 2
# Upper bound of the decimals of a position (a spacing of 2 nm), against a loop over
# a degenerate spacing. A finer spacing is far below any voxel grid the app builds, so the
# cap only bounds the text; neighboring layers of such a grid could read the same.
_POSITION_MAX_DECIMALS = 6
# Relative tolerance of the spacing comparison, so that a spacing of 0.2 mm (0.0002 m, not
# exactly representable) still counts as two steps of 0.1 mm.
_POSITION_SPACING_RTOL = 1e-9


def _position_decimals(spacing_m: float) -> int | None:
    """Decimals of millimeters that round a position to at most half of ``spacing_m``.

    ``None`` for a spacing that is not a positive finite number.
    """
    if not (spacing_m > 0 and math.isfinite(spacing_m)):
        return None
    step_mm = m_to_mm(spacing_m) / _POSITION_STEPS_PER_SPACING * (1 + _POSITION_SPACING_RTOL)
    for decimals in range(_POSITION_MAX_DECIMALS + 1):
        if 10.0**-decimals <= step_mm:
            return decimals
    return _POSITION_MAX_DECIMALS


def format_position_mm(
    position_m: float, spacing_m: float, *, decimal_point: str = C_DECIMAL_POINT
) -> str:
    """Format one coordinate of a voxel center in millimeters (without the unit).

    The text of :func:`~mrfoundry.app.wall_text.format_length_mm` (four significant digits below
    10000 mm, every integer digit from there on) where it is fine enough for the voxel spacing
    ``spacing_m`` of that axis; otherwise (a model far from the origin, issue #1511) as many
    decimals as tell two centers one spacing apart, so that neighboring centers never read the
    same: 1000.26 mm with a 0.5 mm spacing is ``1000.3``, not ``1000``. No exponent, trailing
    zeros dropped, and a float residue (below :data:`~mrfoundry.core.units.LENGTH_ZERO_BELOW_M`)
    shown as ``0``.
    """
    shown_m = display_zero(position_m, LENGTH_ZERO_BELOW_M)
    text = format_length_mm(shown_m)
    decimals = _position_decimals(spacing_m)
    value_mm = m_to_mm(shown_m)
    if decimals is None or not math.isfinite(value_mm):
        return localize_number(text, decimal_point)
    # Keep the text of ``format_length_mm`` where it is no further from the position than the
    # rounding to ``decimals`` would be (always so near the origin with a usual spacing).
    if abs(float(text) - value_mm) <= 0.5 * 10.0**-decimals:
        return localize_number(text, decimal_point)
    text = f"{value_mm:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return localize_number(text, decimal_point)
