"""Solidification-modulus figures as the ``mrf`` command and the desktop app show them.

This module does not import Qt, so the command-line interface can use it; the desktop app
uses the same functions, so both show the same digits. The words around the numbers are
translated in the app (:mod:`mrfoundry.app.field_panel`, :mod:`mrfoundry.app.project_panel`).

The modulus ``M = V/A`` (ADR 0005, option 1) is shown in millimeters, the volume ``V`` in
cubic centimeters and the cooling area ``A`` in square centimeters, the units a foundry
engineer reads them in; the project stores them in SI units and they are converted here,
for display only (rule 1).

Next to the modulus, the relative deviation of the voxel volume from the volume of the model
is shown in percent: the modulus ``V/A`` of the whole casting carries this error, because
``A`` is the area of the surface mesh (:mod:`mrfoundry.analysis.modulus`, "Accuracy").

The shape-factor values ``r / k`` (ADR 0005, option 2: ``k`` = 1 plate, 2 cylinder,
3 sphere, ``r`` the maximum of the distance field) are a comparison column only, never the
reported modulus.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, get_args

from mrfoundry.analysis.modulus import (
    MODULUS_METHOD_VERSION,
    MODULUS_VOLUME_DEVIATION_RTOL,
    SHAPE_FACTORS,
    Shape,
    shape_factor_modulus_m,
)
from mrfoundry.core.units import format_significant, m2_to_cm2, m3_to_cm3, m_to_mm
from mrfoundry.project import ModulusRecord

__all__ = [
    "COMPARISON_SHAPES",
    "DEVIATION_LIMIT_PERCENT",
    "ModulusTexts",
    "comparison_mm",
    "current_modulus_version",
    "deviation_percent",
    "modulus_texts",
    "outdated_modulus_version",
]

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of the modulus, the volume and the area."""

_DEVIATION_DECIMALS: Final = 1
"""Decimals of the voxel volume deviation in percent."""

_DEVIATION_MAX_DECIMALS: Final = 15
"""Most decimals of the deviation in percent when it lies next to the tolerance
(:func:`deviation_percent`): about the precision of a double near the tolerance."""

DEVIATION_LIMIT_PERCENT: Final = format_significant(100.0 * MODULUS_VOLUME_DEVIATION_RTOL)
"""The modulus tolerance on the voxel volume deviation, in percent, as shown next to it."""

COMPARISON_SHAPES: Final[tuple[Shape, ...]] = get_args(Shape)
"""The ideal solids of the shape-factor comparison, in the order they are shown."""


@dataclass(frozen=True)
class ModulusTexts:
    """The numbers of a stored modulus as display texts, without units.

    Attributes:
        modulus_mm: The modulus in millimeters, or ``None`` when it is undefined.
        volume_cm3: The voxel volume of the casting in cubic centimeters.
        area_cm2: The cooling area in square centimeters.
        volume_deviation_percent: ``(V_voxels - V_model) / V_model`` in percent with its
            sign, e.g. ``"+20.5"``; ``None`` when the record has no reference volume.
    """

    modulus_mm: str | None
    volume_cm3: str
    area_cm2: str
    volume_deviation_percent: str | None = None


def _number(value: float) -> str:
    return format_significant(value, _SIGNIFICANT_DIGITS)


def _percent(fraction: float, decimals: int) -> str:
    # Adding 0.0 turns a rounded -0.0 into 0.0, so no "-0.0" is shown.
    return f"{round(100.0 * fraction, decimals) + 0.0:+.{decimals}f}"


def deviation_percent(fraction: float, limit: float | None = MODULUS_VOLUME_DEVIATION_RTOL) -> str:
    """Return a relative volume deviation in percent with its sign, e.g. ``"+20.5"``.

    One decimal, or more next to the tolerance ``limit`` (a fraction, like ``fraction``): a
    deviation is never shown on the wrong side of the tolerance. A deviation beyond it would
    otherwise round onto the tolerance itself (0.0804 against 0.08 is "+8.0", while the
    warning says at most 8 % is allowed), so decimals are added until the shown number is
    beyond it ("+8.04"); a deviation inside it that rounds onto it (0.07996 is "+8.0") gets
    decimals until the shown number is inside ("+7.996"). A deviation exactly at the tolerance
    is allowed (the warning fires only beyond it) and keeps one decimal.

    The shown number is compared with the tolerance as it is printed next to it
    (:func:`~mrfoundry.core.units.format_significant` of ``100 * limit``). Within about one
    unit of the last place of a double of the tolerance the percent value itself may not
    differ from it; then up to :data:`_DEVIATION_MAX_DECIMALS` decimals are shown.
    """
    text = _percent(fraction, _DEVIATION_DECIMALS)
    if limit is None or abs(fraction) == abs(limit):
        return text
    beyond = abs(fraction) > abs(limit)
    limit_percent = float(format_significant(100.0 * abs(limit)))
    for decimals in range(_DEVIATION_DECIMALS + 1, _DEVIATION_MAX_DECIMALS + 1):
        shown = abs(float(text))
        if (shown > limit_percent) if beyond else (shown < limit_percent):
            break
        text = _percent(fraction, decimals)
    return text


def modulus_texts(record: ModulusRecord) -> ModulusTexts:
    """Return the modulus, volume, cooling area and voxel volume deviation as texts.

    The deviation is shown on the right side of the modulus tolerance
    :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL`
    (:func:`deviation_percent`).
    """
    reference = record.reference_volume_m3
    deviation = (
        None if reference is None else deviation_percent((record.volume_m3 - reference) / reference)
    )
    return ModulusTexts(
        modulus_mm=None if record.modulus_m is None else _number(m_to_mm(record.modulus_m)),
        volume_cm3=_number(m3_to_cm3(record.volume_m3)),
        area_cm2=_number(m2_to_cm2(record.cooling_area_m2)),
        volume_deviation_percent=deviation,
    )


def current_modulus_version() -> str:
    """The version of the modulus method this program computes."""
    return MODULUS_METHOD_VERSION


def outdated_modulus_version(record: ModulusRecord | None) -> str | None:
    """The stored method version when it is older than the current one, else ``None``.

    A stored modulus computed with an older method (for example version 1, which counted the
    contact faces of touching bodies as cooling area) is still shown, with a notice to run the
    analysis again. ``None`` for a current record and for an analysis without a modulus.
    """
    if record is None or not record.is_older_than(MODULUS_METHOD_VERSION):
        return None
    return record.version


def comparison_mm(max_distance_m: float) -> list[tuple[Shape, int, str]]:
    """``r / k`` for each ideal solid: ``(shape, k, value in mm)``, ``r`` the maximum
    distance."""
    rows: list[tuple[Shape, int, str]] = []
    for shape in COMPARISON_SHAPES:
        value_m = shape_factor_modulus_m(max_distance_m, shape)
        rows.append((shape, SHAPE_FACTORS[shape], _number(m_to_mm(value_m))))
    return rows
