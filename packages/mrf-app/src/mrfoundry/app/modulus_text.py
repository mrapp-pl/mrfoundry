"""Solidification-modulus figures as the ``mrf`` command and the desktop app show them.

This module does not import Qt, so the command-line interface can use it; the desktop app
uses the same functions, so both show the same digits. The words around the numbers are
translated in the app (:mod:`mrfoundry.app.field_panel`, :mod:`mrfoundry.app.project_panel`).

The modulus ``M = V/A`` (ADR 0005, option 1) is shown in millimeters, the volume ``V`` in
cubic centimeters and the cooling area ``A`` in square centimeters, the units a foundry
engineer reads them in; the project stores them in SI units and they are converted here,
for display only (rule 1).

The shape-factor values ``r / k`` (ADR 0005, option 2: ``k`` = 1 plate, 2 cylinder,
3 sphere, ``r`` the maximum of the distance field) are a comparison column only, never the
reported modulus.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, get_args

from mrfoundry.analysis.modulus import SHAPE_FACTORS, Shape, shape_factor_modulus_m
from mrfoundry.core.units import m2_to_cm2, m3_to_cm3, m_to_mm
from mrfoundry.project import ModulusRecord

__all__ = ["COMPARISON_SHAPES", "ModulusTexts", "comparison_mm", "modulus_texts"]

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of the modulus, the volume and the area."""

COMPARISON_SHAPES: Final[tuple[Shape, ...]] = get_args(Shape)
"""The ideal solids of the shape-factor comparison, in the order they are shown."""


@dataclass(frozen=True)
class ModulusTexts:
    """The numbers of a stored modulus as display texts, without units.

    Attributes:
        modulus_mm: The modulus in millimeters, or ``None`` when it is undefined.
        volume_cm3: The voxel volume of the casting in cubic centimeters.
        area_cm2: The cooling area in square centimeters.
    """

    modulus_mm: str | None
    volume_cm3: str
    area_cm2: str


def _number(value: float) -> str:
    return f"{value:.{_SIGNIFICANT_DIGITS}g}"


def modulus_texts(record: ModulusRecord) -> ModulusTexts:
    """Return the modulus, volume and cooling area of ``record`` as texts."""
    return ModulusTexts(
        modulus_mm=None if record.modulus_m is None else _number(m_to_mm(record.modulus_m)),
        volume_cm3=_number(m3_to_cm3(record.volume_m3)),
        area_cm2=_number(m2_to_cm2(record.cooling_area_m2)),
    )


def comparison_mm(max_distance_m: float) -> list[tuple[Shape, int, str]]:
    """``r / k`` for each ideal solid: ``(shape, k, value in mm)``, ``r`` the maximum
    distance."""
    rows: list[tuple[Shape, int, str]] = []
    for shape in COMPARISON_SHAPES:
        value_m = shape_factor_modulus_m(max_distance_m, shape)
        rows.append((shape, SHAPE_FACTORS[shape], _number(m_to_mm(value_m))))
    return rows
