"""The range of the parting height as the panel and ``mrf set-mold`` both show it (no Qt)."""

from __future__ import annotations

from mrfoundry.core.units import m_to_mm

__all__ = ["PARTING_HEIGHT_DECIMALS", "parting_height_in_range"]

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
