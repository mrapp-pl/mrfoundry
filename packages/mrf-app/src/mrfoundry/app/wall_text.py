"""Thinnest-wall figures as the ``mrf`` command and the desktop app show them.

This module does not import Qt, so the command-line interface can use it; the desktop app
uses the same functions, so both show the same digits. The words around the numbers are
translated in the app (:mod:`mrfoundry.app.field_panel`, :mod:`mrfoundry.app.project_panel`).

* An **estimated** thinnest wall is shown with its stated uncertainty, ``38.3 ± 2.4`` mm.
  The rounding of the uncertainty depends on its first three significant digits: 100 to 354
  keep two significant digits, 355 to 949 keep one, and 950 to 999 round up to the next power
  of ten with two digits (0.95 is ``1.0``). The value is rounded to the same decimal place. This is
  a common convention (the rounding rule of the Particle Data Group's Review of Particle
  Physics), so an uncertainty of millimeters never comes with two decimals. An estimate of
  fewer than four voxels has no stated uncertainty (it may come from a step of the voxelized
  surface) and shows the value alone, next to the warning that the grid is too coarse and
  the estimate unreliable; so do analyses stored before the uncertainty was recorded. Nor has an
  estimate one when a warning names a narrow place of the metal thinner than it allows.
* A **given** thinnest wall is shown as given, without an uncertainty.
* The **voxels across** the thinnest wall that the analysis flags as too few (the warning
  ``VOXELS_ACROSS_WALL_QUANTITY``) are never shown as the minimum: :func:`voxel_count_below`
  adds decimals until the shown count is smaller than the minimum (3.996 against 4 is
  ``3.996``, not ``4``), so the line says why the grid is too coarse. Nor is a count above zero
  shown as zero: below 0.01 it has three significant digits (``0.0002``, not ``0.00``), as in the
  thinnest-wall line of ``mrf analyze`` and ``mrf info``. A count that passed the
  check is rounded as usual: the grid generator asks for exactly the minimum across a given
  wall, the layout rounding may leave a hair less (3.9999999), and the voxel-count check
  accepts that as rounding (:func:`mrfoundry.mesh.resolution.voxels_across_wall`), so such a
  count reads ``4``.
* A thinnest wall is **not determined** when the grid does not resolve the whole solid (the
  fill-check warnings of :mod:`mrfoundry.mesh.fill_check`): the estimate cannot see a wall
  that vanished from the grid, so no figure is shown. This also covers analyses stored
  before the generator left such an estimate out.

Values come in meters and are converted to millimeters here, for display only (rule 1).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Final

from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.mesh.fill_check import (
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import AnalysisWarning

__all__ = [
    "PLUS_MINUS",
    "UNRESOLVED_SOLID_QUANTITIES",
    "format_length_mm",
    "format_with_uncertainty_mm",
    "voxel_count_below",
    "voxel_count_flagged",
    "voxels_across_significant_text",
    "voxels_across_wall_text",
    "wall_not_determined",
]

PLUS_MINUS: Final = "±"
"""The plus-minus sign between a value and its uncertainty."""

UNRESOLVED_SOLID_QUANTITIES: Final = frozenset(
    {VOLUME_DEVIATION_QUANTITY, UNRESOLVED_SURFACE_QUANTITY, UNRESOLVED_GAP_QUANTITY}
)
"""Warning quantities saying that part of the solid is not resolved by the voxel grid.

The gap quantity belongs here although it is not a missing wall: a closed gap joins the metal on
both sides on the voxel grid, so the thinnest wall is not determined either."""

_SIGNIFICANT_DIGITS: Final = 4
"""Significant digits of a length shown without an uncertainty."""

_PLAIN_MM_RANGE: Final = (1e-9, 1e12)
"""Lengths in mm written in plain digits; outside this range the exponent form is kept."""

_VOXEL_COUNT_DECIMALS: Final = 2
"""Decimals of a voxel count, unless they would show it as the minimum or as zero."""

_VOXEL_COUNT_DIGITS: Final = 3
"""Significant digits of a voxel count in the ``mrf`` command, and of one too small for decimals."""

# The rounding convention of the module docstring: the first three significant digits of
# the uncertainty decide whether it keeps two significant digits or one.
_TWO_DIGITS_BELOW: Final = 355
_ROUND_UP_FROM: Final = 950


def format_length_mm(length_m: float) -> str:
    """Format a length given in meters as millimeters (without the unit), 4 digits.

    Never in exponent notation for a plausible length: ``format(..., "g")`` switches to it at
    10000 mm and above, so such a length is written as a whole number instead (``12345``,
    ``1000000``), and a very small one in plain decimals (``0.00001234``). Only an absurd length
    (below 1e-9 mm or from 1e12 mm; 1e308 mm would be 300 digits) keeps the exponent (``1e+308``).

    This deliberately differs from :func:`mrfoundry.core.units.format_significant` (used by
    the report) above 10000 mm: here every digit before the decimal point is kept
    (12.3456 m is ``12346``, not the ``12350`` that ``format_significant(..., 4)`` gives),
    so the figure of the command line and the app is the measured length to the millimeter.
    Below 10000 mm both give the same text.
    """
    value_mm = m_to_mm(length_m)
    text = f"{value_mm:.{_SIGNIFICANT_DIGITS}g}"
    if "e" not in text:
        return text
    if not _PLAIN_MM_RANGE[0] <= abs(value_mm) < _PLAIN_MM_RANGE[1]:
        # An absurd length (1e308 mm would be 300 digits): keep the exponent.
        return text
    exponent = math.floor(math.log10(abs(value_mm)))
    decimals = max(0, _SIGNIFICANT_DIGITS - 1 - exponent)
    plain = f"{value_mm:.{decimals}f}"
    return plain.rstrip("0").rstrip(".") if "." in plain else plain


def _decimals(uncertainty_mm: float) -> int:
    """Decimal places of the rounded uncertainty (may be negative: tens, hundreds)."""
    exponent = math.floor(math.log10(uncertainty_mm))
    leading = int(uncertainty_mm / 10.0 ** (exponent - 2) + 1e-9)
    if leading >= _ROUND_UP_FROM:
        # 950 to 999 become 1000: two significant digits of the next power of ten.
        return -exponent
    if leading < _TWO_DIGITS_BELOW:
        return 1 - exponent
    return -exponent


def _rounded(value: float, decimals: int) -> str:
    """``value`` rounded half up to ``decimals`` places (negative: to tens, hundreds).

    The precision of the decimal context is raised to every digit of the result, so a large
    value or many decimals (1e30 to a thousandth) are not an ``InvalidOperation``.
    """
    exact = Decimal(repr(value))
    step = Decimal(1).scaleb(-decimals)
    # Digits before the point, after it, and one for a carry (999.5 rounds to 1000).
    digits = max(exact.adjusted(), 0) + 1 + max(decimals, 0) + 1
    with localcontext() as context:
        context.prec = max(context.prec, digits)
        rounded = exact.quantize(step, rounding=ROUND_HALF_UP)
    return f"{rounded:f}" if decimals > 0 else str(int(rounded))


def format_with_uncertainty_mm(value_m: float, uncertainty_m: float) -> tuple[str, str]:
    """Return the value and its uncertainty as millimeter texts (module docstring).

    Every finite value and uncertainty whose millimeters are finite too gives a text, also
    an absurd one: 1e30 m with an uncertainty of 1 mm keeps all its 34 digits before the
    point, and an uncertainty of 1e-300 m shows about 300 decimals.

    Raises:
        ValueError: ``uncertainty_m`` is not positive and finite, ``value_m`` is not finite,
            or either is too large to be converted to millimeters (above about 1.8e305 m).
    """
    if not (math.isfinite(uncertainty_m) and uncertainty_m > 0.0):
        raise ValueError(f"uncertainty must be positive and finite, got {uncertainty_m!r}")
    if not math.isfinite(value_m):
        raise ValueError(f"value must be finite, got {value_m!r}")
    value_mm, uncertainty_mm = m_to_mm(value_m), m_to_mm(uncertainty_m)
    if not (math.isfinite(value_mm) and math.isfinite(uncertainty_mm)):
        raise ValueError(
            f"value {value_m!r} m or uncertainty {uncertainty_m!r} m is too large "
            "to be shown in millimeters"
        )
    decimals = _decimals(uncertainty_mm)
    return _rounded(value_mm, decimals), _rounded(uncertainty_mm, decimals)


def wall_not_determined(
    thinnest_wall_m: float | None,
    thinnest_wall_source: str | None,
    warnings: Iterable[AnalysisWarning],
) -> bool:
    """Whether the thinnest wall is not determined: part of the solid is not resolved.

    Applies to estimated walls only (also to an estimate stored with a value before the
    generator left such estimates out); a given wall is shown as given.
    """
    if thinnest_wall_source != "estimated":
        return False
    quantities = {w.quantity for w in warnings}
    # A closed gap between two bodies is told by the warning about these bodies. It also comes
    # without a closed gap, and then there is a value.
    if thinnest_wall_m is None and NEAR_BODIES_QUANTITY in quantities:
        return True
    return bool(quantities & UNRESOLVED_SOLID_QUANTITIES)


def voxel_count_below(value: float, minimum: float | None) -> str:
    """Return a voxel count with two decimals, or more where two would mislead.

    A count above zero but below 0.01 would round to "0.00" or to a single digit, so it has
    three significant digits instead (``0.0002``, ``0.00346``), as in the
    thinnest-wall line of ``mrf analyze`` (:func:`mrfoundry.core.units.format_significant`).

    A count just below the ``minimum`` of a warning would round to the minimum itself
    (3.996 against 4 is "4.00"), so the warning would not say why it fires; decimals are
    added until the shown number is smaller than ``minimum`` (and not zero, which a minimum far
    below 0.01 would allow). This always ends: with enough
    decimals the text is the exact value of the float, which is below ``minimum`` (a count
    one ulp below 4 reads ``3.9999999999999996``).
    """
    decimals = _VOXEL_COUNT_DECIMALS
    if 0.0 < value < 10.0**-decimals:
        text = format_significant(value, _VOXEL_COUNT_DIGITS)
    else:
        text = f"{value:.{decimals}f}"
    if minimum is None or not value < minimum:
        return text
    while not float(text) < minimum or (value > 0.0 and float(text) == 0.0):
        decimals += 1
        text = f"{value:.{decimals}f}"
    return text


def voxel_count_flagged(warnings: Iterable[AnalysisWarning]) -> bool:
    """Whether the analysis warns that too few voxels lie across the thinnest wall."""
    return any(w.quantity == VOXELS_ACROSS_WALL_QUANTITY for w in warnings)


def voxels_across_wall_text(
    value: float, minimum: float | None, warnings: Iterable[AnalysisWarning]
) -> str:
    """Return the voxel count of the info line: one decimal, or more when flagged as too few.

    A count that the analysis flags (:func:`voxel_count_flagged`) is never shown as the
    minimum itself (3.996 against 4 would read "4.0 (at least 4)"), so it is formatted as in
    the warning. A count that passed the check is rounded to one decimal, also when rounding
    left it a hair below the minimum (3.9999999 reads "4.0", module docstring).
    """
    if minimum is not None and value < minimum and voxel_count_flagged(warnings):
        return voxel_count_below(value, minimum)
    return f"{value:.1f}"


def voxels_across_significant_text(
    value: float, minimum: float, warnings: Iterable[AnalysisWarning]
) -> str:
    """Return the voxel count of the ``mrf`` command: 3 significant digits, more when too few.

    The info line of the app has one decimal instead (:func:`voxels_across_wall_text`): 10
    voxels read "10" here and "10.0" there.

    A count flagged as below the minimum (:func:`voxel_count_flagged`) would round to the
    minimum itself when just below it (3.996 against 4 is "4"), so the line would read
    "4 voxels across; at least 4 needed"; such a count gets the decimals of the app
    (:func:`voxel_count_below`). A flagged count whose three significant digits already read
    below the minimum keeps them (3.5, 0.0034). A count that passed the check keeps three
    significant digits, also when the layout rounding left it a hair below the minimum
    (3.9999999 reads "4").
    """
    text = format_significant(value, _VOXEL_COUNT_DIGITS)
    if value < minimum and not float(text) < minimum and voxel_count_flagged(warnings):
        return voxel_count_below(value, minimum)
    return text
