"""The warning about a feeding zone whose modulus is larger than the radius of its largest sphere
(issue #3186).

A feeding zone gives off heat only through its cooling surface. The faces where it joins another
zone or a touching body are left out (:mod:`mrfoundry.analysis.modulus`), so a zone with little
other surface gets a large modulus ``V/A``. A riser sized from it gets large as well, although the
zones around it can have a larger sphere and a much smaller modulus. This module compares the
modulus with the inscribed radius of the hot spot. It changes no zone and no modulus; it only warns
(:data:`ZONE_ABOVE_RADIUS_QUANTITY`).

What the comparison says
------------------------

A convex body cooled on all sides has ``V/A <= r``: a wide plate reaches ``r``, a long cylinder
``r/2``, a sphere ``r/3``. It does not hold for every body cooled on all sides: a large block with
parallel holes of 1 mm diameter every 10 mm has ``V/A = 31.6 mm`` at ``r = 6.6 mm`` (by hand,
without its ends; zones inside such a block touch each other and can warn). So a modulus above the
radius is not an error, and only a zone in contact with other zones or bodies warns. Which modulus
sizes the riser of such a zone is open: TODO(source).

Accuracy
--------

The inscribed radius is the distance field at a voxel center, at most half a voxel diagonal below
the radius of the largest sphere around the hot spot. The warning comes only above the radius plus
that bound, so the error of the radius alone does not cause it. On a field measured to the nearest
outside voxel center the radius can also be too large
(:func:`~mrfoundry.analysis.hot_spots.max_radius_shortfall_m`); a zone just above the limit can
then get no warning.

All quantities are SI.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final

from mrfoundry.analysis.hot_spots import zone_list_text
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

__all__ = [
    "ZONES_ABOVE_RADIUS_QUANTITY",
    "ZONE_ABOVE_RADIUS_QUANTITY",
    "largest_radius_m",
    "moduli_above_radius_warning",
    "modulus_above_radius_warning",
]

ZONE_ABOVE_RADIUS_QUANTITY: Final = "zone_modulus_above_radius"
"""Quantity name of the warning that a zone in contact with others has a modulus larger than the
radius of its largest sphere; its value is the modulus of the zone, in meters, and its range ends
at :func:`largest_radius_m`."""

ZONES_ABOVE_RADIUS_QUANTITY: Final = "zone_moduli_above_radius"
"""Quantity of the one warning for many such zones
(:data:`~mrfoundry.analysis.hot_spots.MAX_SEPARATE_ZONE_WARNINGS`); its value is the largest of
their moduli, in meters, and its range ends at :func:`largest_radius_m` of that zone."""

_ADVICE: Final = (
    "where a zone joins other zones or bodies it has no cooling surface, which raises its modulus; "
    "this need not be an error, but compare the modulus, or the one for its thick part or its "
    "riser if another warning gives one, with those of the zones around it before you size a riser"
)
"""End of both warnings."""


def largest_radius_m(inscribed_radius_m: float, spacing_m: tuple[float, float, float]) -> float:
    """The largest radius the sphere can have when the grid gives ``inscribed_radius_m``: half a
    voxel diagonal more (module docstring, "Accuracy")."""
    return inscribed_radius_m + math.hypot(*spacing_m) / 2.0


def modulus_above_radius_warning(
    zone: int, modulus_m: float | None, contact_area_m2: float, radius_limit_m: float
) -> RuleWarning | None:
    """The warning that the modulus of ``zone`` is larger than ``radius_limit_m``
    (:func:`largest_radius_m`), or ``None``. A zone without contact never warns."""
    if modulus_m is None or contact_area_m2 <= 0.0 or modulus_m <= radius_limit_m:
        return None
    modulus_text, limit_text = _texts_mm(modulus_m, radius_limit_m)
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=ZONE_ABOVE_RADIUS_QUANTITY,
        value=modulus_m,
        valid_range=ValidityRange(min=0.0, max=radius_limit_m, unit="m"),
        message=(
            f"the modulus of zone {zone}, {modulus_text} mm, is larger than the radius of its "
            f"largest sphere, at most {limit_text} mm: {_ADVICE}"
        ),
    )


def moduli_above_radius_warning(zones_m: Mapping[int, tuple[float, float]]) -> RuleWarning:
    """The one warning for all zones of ``zones_m``: for the label of every zone that has the
    warning of :func:`modulus_above_radius_warning`, its modulus and its radius limit."""
    largest = max(zones_m, key=lambda zone: zones_m[zone][0])
    modulus_m, limit_m = zones_m[largest]
    modulus_text, limit_text = _texts_mm(modulus_m, limit_m)
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=ZONES_ABOVE_RADIUS_QUANTITY,
        value=modulus_m,
        valid_range=ValidityRange(min=0.0, max=limit_m, unit="m"),
        message=(
            f"the moduli of {len(zones_m)} zones ({zone_list_text(list(zones_m))}) are larger "
            f"than the radius of their largest sphere; the largest modulus is {modulus_text} mm in "
            f"zone {largest}, with a radius of at most {limit_text} mm: {_ADVICE}"
        ),
    )


def _texts_mm(modulus_m: float, limit_m: float) -> tuple[str, str]:
    return outside_limit_texts(
        modulus_m * 1e3, limit_m * 1e3, side="above", value_spec=".2f", limit_spec=".2f"
    )
