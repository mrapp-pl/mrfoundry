"""Solidification-modulus figures as the ``mrf`` command and the desktop app show them.

This module does not import Qt, so the command-line interface can use it; the desktop app
uses the same functions, so both show the same digits. The words around the numbers are
translated in the app (:mod:`mrfoundry.app.field_panel`, :mod:`mrfoundry.app.project_panel`).

The modulus ``M = V/A`` (ADR 0005, option 1) is shown in millimeters, the volume ``V`` in
cubic centimeters and the cooling area ``A`` in square centimeters, the units a foundry
engineer reads them in; the project stores them in SI units and they are converted here,
for display only (rule 1).

Next to the modulus is shown how its volume was taken (:func:`volume_count_reason`), because
that says where an error of the modulus can come from (:mod:`mrfoundry.analysis.modulus`,
"Accuracy"):

* From the volume fractions of the voxels ``V`` is exact. What can be missing is a part of ``A``:
  casting surface that no voxel lies near. The modulus then lies in an interval
  (:attr:`ModulusTexts.interval`). For a model of overlapping bodies a warning can say that
  ``V`` is estimated in part, and how much it can be off (:func:`volume_is_sampled`).
* Counted in whole voxels, the relative deviation of ``V`` from the volume of the model is shown
  in percent: the modulus of the whole casting carries this error, because ``A`` is the area of
  the surface mesh.

The shape-factor values ``r / k`` (ADR 0005, option 2: ``k`` = 1 plate, 2 cylinder,
3 sphere, ``r`` the radius of the largest inscribed sphere) are a comparison column only, never the
reported modulus.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, get_args

from mrfoundry.analysis.modulus import (
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_RTOL,
    MODULUS_VOLUME_SAMPLED_QUANTITY,
    SHAPE_FACTORS,
    Shape,
    VolumeFallback,
    shape_factor_modulus_m,
)
from mrfoundry.core.units import format_significant, m2_to_cm2, m3_to_cm3, m_to_mm
from mrfoundry.project import AnalysisWarning, ModulusRecord

__all__ = [
    "COMPARISON_SHAPES",
    "DEVIATION_LIMIT_PERCENT",
    "FIRST_EXACT_VOLUME_VERSION",
    "ModulusInterval",
    "ModulusTexts",
    "comparison_mm",
    "current_modulus_version",
    "deviation_percent",
    "has_unresolved_walls",
    "has_volume",
    "modulus_texts",
    "newer_modulus_version",
    "outdated_modulus_version",
    "volume_count_reason",
    "volume_is_counted",
    "volume_is_sampled",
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

FIRST_EXACT_VOLUME_VERSION: Final = "8"
"""The first version of the modulus method that takes the volume from the volume fractions; the
older ones counted whole voxels (:data:`~mrfoundry.analysis.modulus.MODULUS_METHOD_VERSION`)."""

_REASON_BY_QUANTITY: Final = {
    quantity: reason for reason, quantity in MODULUS_VOLUME_COUNTED_QUANTITIES.items()
}

COMPARISON_SHAPES: Final[tuple[Shape, ...]] = get_args(Shape)
"""The ideal solids of the shape-factor comparison, in the order they are shown."""


@dataclass(frozen=True)
class ModulusInterval:
    """The interval of a modulus with casting surface missing from its cooling area ``A``.

    Attributes:
        low_mm: ``V/(A + U)`` in millimeters, ``U`` being the missing surface.
        high_mm: ``V/A`` in millimeters, the reported modulus.
        missing_percent: ``U/(A + U)`` in percent.
    """

    low_mm: str
    high_mm: str
    missing_percent: str


@dataclass(frozen=True)
class ModulusTexts:
    """The numbers of a stored modulus as display texts, without units.

    Attributes:
        modulus_mm: The modulus in millimeters, or ``None`` when it is undefined.
        volume_cm3: The volume ``V`` of the casting in cubic centimeters.
        area_cm2: The cooling area in square centimeters.
        volume_deviation_percent: ``(V_voxels - V_model) / V_model`` in percent with its
            sign, e.g. ``"+20.5"``; ``None`` when the record has no reference volume.
        interval: The interval the modulus lies in when casting surface is missing from the
            cooling area and the volume is exact; ``None`` when its ends read the same, the
            modulus is undefined or the volume was counted.
        not_for_riser: A part of the cooling surface is on walls that the voxel grid does not
            resolve, so a riser sized from the modulus can be too small; a warning says so.
    """

    modulus_mm: str | None
    volume_cm3: str
    area_cm2: str
    volume_deviation_percent: str | None = None
    interval: ModulusInterval | None = None
    not_for_riser: bool = False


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


def volume_count_reason(warnings: Iterable[AnalysisWarning]) -> VolumeFallback | None:
    """Why the volume of a modulus was counted in whole voxels, from the ``warnings`` stored with
    it; ``None`` when none of them says so."""
    for warning in warnings:
        reason = _REASON_BY_QUANTITY.get(warning.quantity or "")
        if reason is not None:
            return reason
    return None


def has_volume(record: ModulusRecord) -> bool:
    """Whether any voxel lies in the casting; without one there is no volume to describe."""
    return record.volume_m3 > 0.0


def volume_is_counted(record: ModulusRecord, warnings: Iterable[AnalysisWarning]) -> bool:
    """Whether the volume of a stored modulus was counted in whole voxels.

    So it was in every analysis stored before :data:`FIRST_EXACT_VOLUME_VERSION`, and in those
    since that carry the warning about it.
    """
    older = record.is_older_than(FIRST_EXACT_VOLUME_VERSION)
    return older or volume_count_reason(warnings) is not None


def has_unresolved_walls(warnings: Iterable[AnalysisWarning]) -> bool:
    """Whether the modulus counts walls that the voxel grid does not resolve
    (:data:`~mrfoundry.analysis.modulus.MODULUS_UNRESOLVED_WALLS_QUANTITY`)."""
    return any(w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY for w in warnings)


def volume_is_sampled(warnings: Iterable[AnalysisWarning]) -> bool:
    """Whether the ``warnings`` stored with a modulus say that its volume is estimated from sample
    lines where bodies of the model overlap."""
    return any(warning.quantity == MODULUS_VOLUME_SAMPLED_QUANTITY for warning in warnings)


def _interval(record: ModulusRecord, warnings: Iterable[AnalysisWarning]) -> ModulusInterval | None:
    shares = {w.quantity: w.value for w in warnings}
    # Surface with no metal on either side is not missing from A. The warning about lost surface
    # leaves it out of its share, the stored area does not.
    missing = shares.get(MODULUS_UNATTRIBUTED_SURFACE_QUANTITY)
    if missing is None:
        if MODULUS_UNATTRIBUTED_WITHOUT_METAL_QUANTITY in shares:
            return None
        possible_m2 = record.cooling_area_m2 + record.unattributed_area_m2
        if possible_m2 <= 0.0:
            return None
        missing = record.unattributed_area_m2 / possible_m2
    if record.modulus_m is None:
        return None
    low = _number(m_to_mm(record.modulus_m * (1.0 - missing)))
    high = _number(m_to_mm(record.modulus_m))
    if low == high:
        return None
    return ModulusInterval(low, high, format_significant(100.0 * missing, 2))


def modulus_texts(
    record: ModulusRecord, *, counted: bool = True, warnings: Iterable[AnalysisWarning] = ()
) -> ModulusTexts:
    """Return the modulus, volume, cooling area and voxel volume deviation as texts.

    With ``counted`` false (:func:`volume_is_counted`) there is no deviation, but the interval of
    the modulus where casting surface is missing from the cooling area. The ``warnings`` of the
    analysis say how much is missing: surface that has no metal on either side is not.

    The deviation is shown on the right side of the modulus tolerance
    :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL`
    (:func:`deviation_percent`).
    """
    warnings = tuple(warnings)
    reference = record.reference_volume_m3
    deviation = (
        None
        if reference is None or not counted
        else deviation_percent((record.volume_m3 - reference) / reference)
    )
    return ModulusTexts(
        modulus_mm=None if record.modulus_m is None else _number(m_to_mm(record.modulus_m)),
        volume_cm3=_number(m3_to_cm3(record.volume_m3)),
        area_cm2=_number(m2_to_cm2(record.cooling_area_m2)),
        volume_deviation_percent=deviation,
        interval=None if counted else _interval(record, warnings),
        not_for_riser=has_unresolved_walls(warnings),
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


def newer_modulus_version(record: ModulusRecord | None) -> str | None:
    """The stored method version when it is newer than the current one, else ``None``.

    A later version of the program stored such a modulus. It is shown with a notice to update the
    program: running the analysis again here would only add a result of an older method.
    """
    if record is None or not record.is_newer_than(MODULUS_METHOD_VERSION):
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
