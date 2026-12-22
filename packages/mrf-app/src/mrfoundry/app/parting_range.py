"""The range of the parting height as the panel and ``mrf set-mold`` both show it (no Qt)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import m_to_mm

__all__ = ["PARTING_HEIGHT_DECIMALS", "model_range_along_m", "parting_height_in_range"]

PARTING_HEIGHT_DECIMALS = 2
"""Decimals (mm) of the parting-height spin box; it rounds its range to them."""


def parting_height_in_range(offset_m: float, low_m: float, high_m: float) -> bool:
    """Return whether the panel would accept ``offset_m`` in the range ``low_m`` to ``high_m``.

    The panel's spin box rounds both ends of the range to :data:`PARTING_HEIGHT_DECIMALS`
    millimeters, so the exact edge of a model with float32 vertices (e.g. 119.99999731 mm
    for a 120 mm block) is accepted; the same comparison is used here, without an epsilon.
    """
    low_mm = round(m_to_mm(low_m), PARTING_HEIGHT_DECIMALS)
    high_mm = round(m_to_mm(high_m), PARTING_HEIGHT_DECIMALS)
    return low_mm <= round(m_to_mm(offset_m), PARTING_HEIGHT_DECIMALS) <= high_mm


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
