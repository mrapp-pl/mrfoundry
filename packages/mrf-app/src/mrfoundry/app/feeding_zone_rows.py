"""Rows of the feeding-zone table as display texts (ADR 0011, proposed).

:func:`zone_rows` turns the :class:`~mrfoundry.workflow.FeedingZone` entries of a
:class:`~mrfoundry.workflow.FeedingZoneAnalysis` into rows of text, and :func:`neck_rows`
does the same for its necks (:class:`~mrfoundry.analysis.hot_spots.ZoneConnection`). The
module has no Qt, no ``tr()`` and no state: the column headers and every sentence around
the numbers are translated by the panel that shows the table.

Units (rule 1): the result is in SI; the lengths (position, inscribed radius, prominence,
modulus, neck radius) are shown in millimeters, the volume in cubic centimeters and the
areas in square centimeters, the units of :mod:`mrfoundry.app.modulus_text`. The conversions
happen here and nowhere else. The numbers have four significant digits, as the modulus has
there, and never an exponent (:func:`mrfoundry.core.units.format_significant`); the decimal
separator is a parameter (:func:`mrfoundry.app.number_text.localize_number`).

A value that does not exist is shown as :data:`MISSING` (an em dash), never as ``nan`` or
``None``: the prominence of the highest hot spot of a connected body, and the modulus and
the shape factor ``k`` of a zone without a modulus (a warning of the zone says why).

The modulus ``M`` is a column of its own because ordering the zones by inscribed radius is
not ordering them by modulus (ADR 0011). ``k = r / M`` is a number for comparison only, not
a classification of the zone (:mod:`mrfoundry.workflow.hot_spots`, "Shape-factor
descriptor").
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

from mrfoundry.analysis.hot_spots import ZoneConnection
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.core.units import (
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.workflow import FeedingZone

__all__ = [
    "MISSING",
    "POSITION_SEPARATOR",
    "NeckRow",
    "ZoneRow",
    "neck_rows",
    "zone_row",
    "zone_rows",
]

MISSING: Final = "—"
"""Shown for a value that does not exist (an em dash)."""

POSITION_SEPARATOR: Final = "; "
"""Joins the three coordinates of a position in one cell; a comma would clash with the
decimal comma of some UI languages."""

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of every number, as in :mod:`mrfoundry.app.modulus_text`."""


@dataclass(frozen=True)
class ZoneRow:
    """One feeding zone as display texts, without units (the column headers carry them).

    Attributes:
        zone: Label of the zone, ``"1"``, ``"2"``, ...
        position_mm: ``x``, ``y`` and ``z`` of the hot spot in millimeters.
        inscribed_radius_mm: Radius ``r`` of the largest inscribed sphere in millimeters.
        prominence_mm: Prominence of the hot spot in millimeters, :data:`MISSING` for the
            highest hot spot of a connected body.
        volume_cm3: Voxel volume ``V`` of the zone in cubic centimeters.
        modulus_mm: Modulus ``M = V/A`` in millimeters, :data:`MISSING` when undefined.
        cooling_area_cm2: Casting surface ``A`` attributed to the zone in square
            centimeters.
        contact_area_cm2: Area of the sections shared with neighboring zones in square
            centimeters (not cooling surface).
        shape_factor: ``k = r / M`` without a unit, :data:`MISSING` without a modulus. A
            number for comparison, not a classification.
        warning_count: Number of warnings of the zone.
    """

    zone: str
    position_mm: tuple[str, str, str]
    inscribed_radius_mm: str
    prominence_mm: str
    volume_cm3: str
    modulus_mm: str
    cooling_area_cm2: str
    contact_area_cm2: str
    shape_factor: str
    warning_count: str

    def cells(self) -> tuple[str, ...]:
        """The cells in column order: zone, position (one cell), r, prominence, V, M,
        cooling area, contact area, k, warnings."""
        return (
            self.zone,
            POSITION_SEPARATOR.join(self.position_mm),
            self.inscribed_radius_mm,
            self.prominence_mm,
            self.volume_cm3,
            self.modulus_mm,
            self.cooling_area_cm2,
            self.contact_area_cm2,
            self.shape_factor,
            self.warning_count,
        )


@dataclass(frozen=True)
class NeckRow:
    """One neck between two touching zones as display texts.

    Attributes:
        zone_a: Label of the zone with the smaller label.
        zone_b: Label of the zone with the larger label.
        neck_radius_mm: Highest pass between the zones in millimeters
            (:attr:`~mrfoundry.analysis.hot_spots.ZoneConnection.neck_radius_m`).
    """

    zone_a: str
    zone_b: str
    neck_radius_mm: str

    def cells(self) -> tuple[str, ...]:
        """The cells in column order: zone A, zone B, neck radius."""
        return (self.zone_a, self.zone_b, self.neck_radius_mm)


def _number(value: float | None, convert: Callable[[float], float], decimal_point: str) -> str:
    """``value`` converted for display, or :data:`MISSING` for ``None`` and non-finite."""
    if value is None or not math.isfinite(value):
        return MISSING
    shown = display_zero(convert(value))
    return localize_number(format_significant(shown, _SIGNIFICANT_DIGITS), decimal_point)


def _plain(value: float) -> float:
    return value


def zone_row(zone: FeedingZone, decimal_point: str = C_DECIMAL_POINT) -> ZoneRow:
    """The display texts of one feeding zone."""
    x_m, y_m, z_m = zone.position_m
    return ZoneRow(
        zone=str(zone.zone),
        position_mm=(
            _number(x_m, m_to_mm, decimal_point),
            _number(y_m, m_to_mm, decimal_point),
            _number(z_m, m_to_mm, decimal_point),
        ),
        inscribed_radius_mm=_number(zone.inscribed_radius_m, m_to_mm, decimal_point),
        prominence_mm=_number(zone.prominence_m, m_to_mm, decimal_point),
        volume_cm3=_number(zone.volume_m3, m3_to_cm3, decimal_point),
        modulus_mm=_number(zone.modulus_m, m_to_mm, decimal_point),
        cooling_area_cm2=_number(zone.cooling_area_m2, m2_to_cm2, decimal_point),
        contact_area_cm2=_number(zone.contact_area_m2, m2_to_cm2, decimal_point),
        shape_factor=_number(zone.shape_factor, _plain, decimal_point),
        warning_count=str(len(zone.warnings)),
    )


def zone_rows(
    zones: Iterable[FeedingZone], decimal_point: str = C_DECIMAL_POINT
) -> tuple[ZoneRow, ...]:
    """One row per zone, in the order given (the order of the zone labels)."""
    return tuple(zone_row(zone, decimal_point) for zone in zones)


def neck_rows(
    necks: Iterable[ZoneConnection], decimal_point: str = C_DECIMAL_POINT
) -> tuple[NeckRow, ...]:
    """One row per neck, in the order given (sorted by the zone labels)."""
    return tuple(
        NeckRow(
            zone_a=str(neck.zone_a),
            zone_b=str(neck.zone_b),
            neck_radius_mm=_number(neck.neck_radius_m, m_to_mm, decimal_point),
        )
        for neck in necks
    )
