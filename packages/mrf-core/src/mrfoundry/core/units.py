"""SI unit helpers for import and export boundaries.

Everything inside mrFOUNDRY is SI (rule 1 in AGENTS.md): lengths in meters, masses in
kilograms, times in seconds, temperatures in kelvins. The functions here exist only for the
boundaries where non-SI values enter or leave the program: CAD import (often millimeters),
user input and display in ``mrf-app``, and report export. Do not call them inside rules or
analysis code.

Every argument and return value name carries its unit suffix, for example
``mm_to_m(length_mm) -> length_m``. The conversion factors are exact by definition of the
units (for example 1 mm = 10^-3 m and 0 degC = 273.15 K), so they are not physical constants
and do not belong in ``data/constants/``.

Floating point: the length, area, volume, mass, density, time and percent functions apply their
factors as integers, which a float holds exactly (10^3 is exact as a float, 10^-3 is not). A
conversion to a larger unit divides by the integer, so it rounds once and gives the float
nearest to the exact value: ``cm3_to_m3(1e6) == 1.0`` and ``mm_to_m(9.0) == 0.009``. The inch
conversions multiply and divide by the integers of 1 in = 254/10000 m; they round twice, which
still gives the nearest float for round whole numbers such as ``in_to_m(3.0) == 0.0762``.
:data:`LENGTH_UNIT_SCALES_TO_M` is different: it holds the nearest floats to the exact factors
(``0.001``, ``0.01``, ``0.0254``), and a value multiplied by them can be one rounding step away
from the conversion functions (``9.0 * 0.001`` is ``0.009000000000000001``).
The offset 273.15 K is not exact as a float either: it is stored about 2.3e-14 K low. So
``degc_to_k`` and ``k_to_degc`` carry an absolute error of that size, which is many float
steps for results near 0 K or 0 degC (``degc_to_k(-273.0)`` is ``0.14999999999997726``).
"""

import math
import re
from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from typing import Final, Literal, get_args

__all__ = [
    "CELSIUS_ZERO_K",
    "LENGTH_UNITS",
    "LENGTH_UNIT_SCALES_TO_M",
    "LENGTH_ZERO_BELOW_M",
    "SI_SYMBOL_ID_SUFFIXES",
    "SI_UNIT_SYMBOLS",
    "VECTOR_COMPONENT_ZERO_BELOW",
    "LengthUnit",
    "cm2_to_m2",
    "cm3_to_m3",
    "cm_to_m",
    "deg_to_rad",
    "degc_to_k",
    "display_zero",
    "dm_to_m",
    "format_significant",
    "g_per_cm3_to_kg_per_m3",
    "g_to_kg",
    "h_to_s",
    "in_to_m",
    "is_si_unit",
    "k_to_degc",
    "kg_per_m3_to_g_per_cm3",
    "kg_to_g",
    "kg_to_t",
    "l_to_m3",
    "length_unit_scale_to_m",
    "m2_to_cm2",
    "m2_to_mm2",
    "m3_to_cm3",
    "m3_to_l",
    "m3_to_mm3",
    "m_to_cm",
    "m_to_dm",
    "m_to_in",
    "m_to_mm",
    "min_to_s",
    "mm2_to_m2",
    "mm3_to_m3",
    "mm_to_m",
    "percent_to_ratio",
    "rad_to_deg",
    "ratio_to_percent",
    "s_to_h",
    "s_to_min",
    "si_unit_exponents",
    "si_unit_id_suffix",
    "t_to_kg",
    "temperature_difference_degc_to_k",
    "temperature_difference_k_to_degc",
]

# Exact definitional factors (not physical constants).
_M_PER_MM: Final = 1e-3
_MM_PER_M: Final = 1e3
_M_PER_CM: Final = 1e-2
_CM_PER_M: Final = 1e2
_DM_PER_M: Final = 1e1
# The international inch is defined as exactly 25.4 mm. 0.0254 m is not exact as a float, so
# the conversion functions use 1 in = 254 and 1 m = 10000 tenths of a millimeter.
_M_PER_IN: Final = 0.0254
_TENTHS_OF_MM_PER_IN: Final = 254.0
_TENTHS_OF_MM_PER_M: Final = 1e4
_KG_PER_M3_PER_G_PER_CM3: Final = 1e3
_L_PER_M3: Final = 1e3
_G_PER_KG: Final = 1e3
_KG_PER_T: Final = 1e3
_PERCENT_PER_ONE: Final = 1e2
_S_PER_MIN: Final = 60.0
_S_PER_H: Final = 3600.0

CELSIUS_ZERO_K: Final = 273.15
"""Thermodynamic temperature of 0 degC in kelvins, exact by definition of the Celsius scale."""

# ---------------------------------------------------------------------------
# Length, area, volume
# ---------------------------------------------------------------------------


def mm_to_m(length_mm: float) -> float:
    """Convert a length from millimeters to meters."""
    return length_mm / _MM_PER_M


def m_to_mm(length_m: float) -> float:
    """Convert a length from meters to millimeters."""
    return length_m * _MM_PER_M


def cm_to_m(length_cm: float) -> float:
    """Convert a length from centimeters to meters."""
    return length_cm / _CM_PER_M


def m_to_cm(length_m: float) -> float:
    """Convert a length from meters to centimeters."""
    return length_m * _CM_PER_M


def dm_to_m(length_dm: float) -> float:
    """Convert a length from decimeters to meters."""
    return length_dm / _DM_PER_M


def m_to_dm(length_m: float) -> float:
    """Convert a length from meters to decimeters."""
    return length_m * _DM_PER_M


def in_to_m(length_in: float) -> float:
    """Convert a length from inches to meters.

    The intermediate product with 254 overflows to infinity for ``abs(length_in)`` above about
    7e305, far beyond any real length.
    """
    return length_in * _TENTHS_OF_MM_PER_IN / _TENTHS_OF_MM_PER_M


def m_to_in(length_m: float) -> float:
    """Convert a length from meters to inches.

    The intermediate product with 10000 overflows to infinity for ``abs(length_m)`` above about
    1.8e304, far beyond any real length.
    """
    return length_m * _TENTHS_OF_MM_PER_M / _TENTHS_OF_MM_PER_IN


def mm2_to_m2(area_mm2: float) -> float:
    """Convert an area from square millimeters to square meters."""
    return area_mm2 / _MM_PER_M**2


def m2_to_mm2(area_m2: float) -> float:
    """Convert an area from square meters to square millimeters."""
    return area_m2 * _MM_PER_M**2


def cm2_to_m2(area_cm2: float) -> float:
    """Convert an area from square centimeters to square meters."""
    return area_cm2 / _CM_PER_M**2


def m2_to_cm2(area_m2: float) -> float:
    """Convert an area from square meters to square centimeters."""
    return area_m2 * _CM_PER_M**2


def mm3_to_m3(volume_mm3: float) -> float:
    """Convert a volume from cubic millimeters to cubic meters."""
    return volume_mm3 / _MM_PER_M**3


def m3_to_mm3(volume_m3: float) -> float:
    """Convert a volume from cubic meters to cubic millimeters."""
    return volume_m3 * _MM_PER_M**3


def cm3_to_m3(volume_cm3: float) -> float:
    """Convert a volume from cubic centimeters to cubic meters."""
    return volume_cm3 / _CM_PER_M**3


def m3_to_cm3(volume_m3: float) -> float:
    """Convert a volume from cubic meters to cubic centimeters."""
    return volume_m3 * _CM_PER_M**3


def l_to_m3(volume_l: float) -> float:
    """Convert a volume from liters (equal to dm3) to cubic meters."""
    return volume_l / _L_PER_M3


def m3_to_l(volume_m3: float) -> float:
    """Convert a volume from cubic meters to liters (equal to dm3)."""
    return volume_m3 * _L_PER_M3


# ---------------------------------------------------------------------------
# Mass
# ---------------------------------------------------------------------------


def g_to_kg(mass_g: float) -> float:
    """Convert a mass from grams to kilograms."""
    return mass_g / _G_PER_KG


def kg_to_g(mass_kg: float) -> float:
    """Convert a mass from kilograms to grams."""
    return mass_kg * _G_PER_KG


def t_to_kg(mass_t: float) -> float:
    """Convert a mass from metric tons to kilograms."""
    return mass_t * _KG_PER_T


def kg_to_t(mass_kg: float) -> float:
    """Convert a mass from kilograms to metric tons."""
    return mass_kg / _KG_PER_T


# ---------------------------------------------------------------------------
# Density
# ---------------------------------------------------------------------------


def g_per_cm3_to_kg_per_m3(density_g_per_cm3: float) -> float:
    """Convert a density from g/cm3 (equal to kg/dm3) to kg/m3."""
    return density_g_per_cm3 * _KG_PER_M3_PER_G_PER_CM3


def kg_per_m3_to_g_per_cm3(density_kg_per_m3: float) -> float:
    """Convert a density from kg/m3 to g/cm3 (equal to kg/dm3)."""
    return density_kg_per_m3 / _KG_PER_M3_PER_G_PER_CM3


# ---------------------------------------------------------------------------
# Temperature
# ---------------------------------------------------------------------------


def degc_to_k(temperature_degc: float) -> float:
    """Convert an absolute temperature from degrees Celsius to kelvins.

    Raises:
        ValueError: if ``temperature_degc`` is NaN or infinite, or the result is below
            absolute zero.
    """
    if not math.isfinite(temperature_degc):
        raise ValueError(f"temperature {temperature_degc} degC is not finite")
    temperature_k = temperature_degc + CELSIUS_ZERO_K
    if temperature_k < 0.0:
        raise ValueError(f"temperature {temperature_degc} degC is below absolute zero")
    return temperature_k


def k_to_degc(temperature_k: float) -> float:
    """Convert an absolute temperature from kelvins to degrees Celsius.

    Raises:
        ValueError: if ``temperature_k`` is NaN, infinite or negative.
    """
    if not math.isfinite(temperature_k):
        raise ValueError(f"temperature {temperature_k} K is not finite")
    if temperature_k < 0.0:
        raise ValueError(f"temperature {temperature_k} K is below absolute zero")
    return temperature_k - CELSIUS_ZERO_K


def temperature_difference_degc_to_k(difference_degc: float) -> float:
    """Convert a temperature difference (e.g. superheat) from degC to K. The size is equal."""
    return difference_degc


def temperature_difference_k_to_degc(difference_k: float) -> float:
    """Convert a temperature difference from K to degC. The size is equal."""
    return difference_k


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------


def min_to_s(time_min: float) -> float:
    """Convert a time from minutes to seconds."""
    return time_min * _S_PER_MIN


def s_to_min(time_s: float) -> float:
    """Convert a time from seconds to minutes."""
    return time_s / _S_PER_MIN


def h_to_s(time_h: float) -> float:
    """Convert a time from hours to seconds."""
    return time_h * _S_PER_H


def s_to_h(time_s: float) -> float:
    """Convert a time from seconds to hours."""
    return time_s / _S_PER_H


# ---------------------------------------------------------------------------
# Angle and ratio
# ---------------------------------------------------------------------------


def deg_to_rad(angle_deg: float) -> float:
    """Convert an angle from degrees to radians."""
    return math.radians(angle_deg)


def rad_to_deg(angle_rad: float) -> float:
    """Convert an angle from radians to degrees."""
    return math.degrees(angle_rad)


def percent_to_ratio(share_percent: float) -> float:
    """Convert a share from percent to a ratio: 15 % is 0.15."""
    return share_percent / _PERCENT_PER_ONE


def ratio_to_percent(share: float) -> float:
    """Convert a share from a ratio to percent: 0.15 is 15 %."""
    return share * _PERCENT_PER_ONE


# ---------------------------------------------------------------------------
# Length units of imported files
# ---------------------------------------------------------------------------

LengthUnit = Literal["mm", "cm", "m", "in"]
"""Length units a casting model file can be drawn in (STL files do not declare one)."""

LENGTH_UNITS: Final[tuple[LengthUnit, ...]] = get_args(LengthUnit)
"""All values of :data:`LengthUnit`, in the order mm, cm, m, in."""

LENGTH_UNIT_SCALES_TO_M: Final[Mapping[LengthUnit, float]] = MappingProxyType(
    {"mm": _M_PER_MM, "cm": _M_PER_CM, "m": 1.0, "in": _M_PER_IN}
)
"""Length of one unit in meters, by :data:`LengthUnit`.

The units are exact by definition, but ``0.001``, ``0.01`` and ``0.0254`` are only the nearest
floats to them, so ``value * scale`` can be one rounding step away from :func:`mm_to_m`,
:func:`cm_to_m` and :func:`in_to_m` (``3.0 * 0.0254`` is ``0.07619999999999999``)."""


def length_unit_scale_to_m(unit: str) -> float:
    """Return the length of one ``unit`` in meters, e.g. ``0.001`` for ``"mm"``.

    Raises:
        ValueError: ``unit`` is not one of :data:`LENGTH_UNITS`.
    """
    for known in LENGTH_UNITS:
        if unit == known:
            return LENGTH_UNIT_SCALES_TO_M[known]
    raise ValueError(f"unknown length unit {unit!r}; use one of {', '.join(LENGTH_UNITS)}")


# ---------------------------------------------------------------------------
# SI unit strings
# ---------------------------------------------------------------------------

SI_UNIT_SYMBOLS: Final = frozenset(
    {
        # base units
        "m",
        "kg",
        "s",
        "A",
        "K",
        "mol",
        "cd",
        # coherent derived units with special names
        "rad",
        "sr",
        "Hz",
        "N",
        "Pa",
        "J",
        "W",
        "C",
        "V",
        "F",
        "ohm",
        "S",
        "Wb",
        "T",
        "H",
        "lm",
        "lx",
        "Bq",
        "Gy",
        "Sv",
        "kat",
    }
)
"""Unit symbols accepted in SI unit strings. Prefixed (mm, g) and non-SI (degC, min) are not."""

_TERM_RE: Final = re.compile(
    r"(?P<symbol>[A-Za-z]+)"
    r"(?:\^?(?P<exponent>-?[1-9][0-9]*)|\^(?P<half_exponent>-?(?:0|[1-9][0-9]*)\.5))?"
)
"""One factor of a unit string: a symbol with an optional integer exponent (``m2``, ``m^-1``) or
a half-integer exponent written with a caret (``kg^0.5``, ``s^-1.5``). Half exponents occur in
coefficients of square-root laws, e.g. the pour time coefficient s in ``s/kg^0.5`` (ADR 0016)."""
_PRODUCT_SEPARATORS_RE: Final = re.compile(r"[*·]")


def _is_si_product(text: str) -> bool:
    terms = _PRODUCT_SEPARATORS_RE.split(text)
    for term in terms:
        match = _TERM_RE.fullmatch(term)
        if match is None or match.group("symbol") not in SI_UNIT_SYMBOLS:
            return False
    return True


def is_si_unit(unit: str) -> bool:
    """Return whether ``unit`` is a coherent SI unit string.

    Accepted forms: ``"1"`` (dimensionless), a product of SI symbols with optional integer
    exponents (``"m"``, ``"m2"``, ``"m^-1"``, ``"kg*m2"``, ``"N·m"``) or half-integer
    exponents after a caret (``"kg^0.5"``, ``"m^1.5"``, ``"s*kg^-0.5"``), optionally divided
    by one term or by a parenthesized product (``"kg/m3"``, ``"m/s2"``, ``"W/(m*K)"``,
    ``"1/K"``, ``"s/kg^0.5"``). Other fractional exponents (``"kg^0.25"``, ``"kg0.5"``,
    ``"kg^.5"``) are rejected.
    Prefixed units (``"mm"``, ``"g"``) and non-SI units (``"degC"``, ``"min"``) are rejected.
    Whitespace is not allowed.
    """
    if unit == "1":
        return True
    numerator, slash, denominator = unit.partition("/")
    if not (numerator == "1" and slash) and not _is_si_product(numerator):
        return False
    if not slash:
        return True
    if denominator.startswith("(") and denominator.endswith(")"):
        inner = denominator[1:-1]
        return bool(_PRODUCT_SEPARATORS_RE.search(inner)) and _is_si_product(inner)
    return _TERM_RE.fullmatch(denominator) is not None and _is_si_product(denominator)


def si_unit_exponents(unit: str) -> dict[str, Fraction]:
    """Return the exponent of each symbol in ``unit``, whatever way the unit is written.

    Two spellings of one unit give equal mappings: ``"s/kg^0.5"``, ``"s*kg^-0.5"`` and
    ``"s2/(s*kg^0.5)"`` all give ``{"s": 1, "kg": -1/2}``. A symbol that cancels out is left
    out, so ``"1"`` and ``"m/m"`` give an empty mapping. Symbols are compared as written: a
    named derived unit is not taken apart into base units (``"Pa"`` differs from ``"N/m2"``).

    Raises:
        ValueError: ``unit`` is not an SI unit string (:func:`is_si_unit`).
    """
    if not is_si_unit(unit):
        raise ValueError(f"unit {unit!r} is not an SI unit")
    exponents: dict[str, Fraction] = {}
    numerator, _, denominator = unit.partition("/")
    for product, sign in ((numerator, 1), (denominator.strip("()"), -1)):
        for term in _PRODUCT_SEPARATORS_RE.split(product):
            match = _TERM_RE.fullmatch(term)
            if match is None:  # the "1" of "1" and "1/K", or no denominator
                continue
            symbol, exponent, half = match.group("symbol", "exponent", "half_exponent")
            power = sign * Fraction(exponent or half or 1)
            exponents[symbol] = exponents.get(symbol, Fraction(0)) + power
    return {symbol: power for symbol, power in exponents.items() if power}


_AMBIGUOUS_ID_SYMBOLS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "S": "'S' (siemens) would read as 's' (second)",
        "C": "'C' (coulomb) would read as 'c' (degree Celsius)",
        "F": "'F' (farad) would read as 'f' (degree Fahrenheit)",
        "H": "'H' (henry) would read as 'h' (hour, as in s_to_h)",
    }
)
"""SI symbols without an identifier suffix word, and why: their lowercase already reads as
another unit in names (``time_h``, ``s_to_h``) or as a non-SI temperature."""

SI_SYMBOL_ID_SUFFIXES: Final[Mapping[str, str]] = MappingProxyType(
    {
        symbol: symbol.lower()
        for symbol in sorted(SI_UNIT_SYMBOLS - frozenset(_AMBIGUOUS_ID_SYMBOLS))
    }
)
"""Identifier suffix word of each SI symbol: the symbol in lowercase (``K`` -> ``k``,
``Pa`` -> ``pa``). ``S``, ``C``, ``F`` and ``H`` (siemens, coulomb, farad, henry) have none,
because their lowercase reads as the second, degree Celsius, degree Fahrenheit and hour."""

_HALF_EXPONENT: Final = "0.5"
"""The only fractional exponent with a suffix word: ``kg^0.5`` -> ``sqrt_kg``."""


def _product_id_suffix(unit: str, text: str) -> str:
    words = []
    for term in _PRODUCT_SEPARATORS_RE.split(text):
        match = _TERM_RE.fullmatch(term)
        assert match is not None, unit  # is_si_unit has accepted the unit
        symbol, exponent, half = match.group("symbol", "exponent", "half_exponent")
        word = SI_SYMBOL_ID_SUFFIXES.get(symbol)
        if word is None:
            raise ValueError(
                f"unit {unit!r} has no identifier suffix: {_AMBIGUOUS_ID_SYMBOLS[symbol]}"
            )
        if (exponent or half or "").startswith("-"):
            raise ValueError(
                f"unit {unit!r} has no identifier suffix: negative exponent in {term!r}; "
                "write the term after '/' instead"
            )
        if half is not None:
            if half != _HALF_EXPONENT:
                raise ValueError(
                    f"unit {unit!r} has no identifier suffix: fractional exponent in {term!r} "
                    f"(only ^{_HALF_EXPONENT} has one, as sqrt_)"
                )
            word = f"sqrt_{word}"
        elif exponent is not None and exponent != "1":
            word = f"{word}{exponent}"
        words.append(word)
    return "_".join(words)


def si_unit_id_suffix(unit: str) -> str:
    """Return the suffix an identifier in ``unit`` ends with, without its leading underscore.

    Rule 1 in AGENTS.md: a name carries its unit, e.g. ``density_kg_per_m3`` in ``"kg/m3"``.
    The suffix is built from the unit string, term by term and in its order:

    - each symbol becomes its word in :data:`SI_SYMBOL_ID_SUFFIXES` (its lowercase),
    - an integer exponent other than 1 follows the word (``m2`` and ``m^2`` -> ``m2``),
    - the exponent ``^0.5`` becomes ``sqrt_`` before the word (``kg^0.5`` -> ``sqrt_kg``),
    - the terms of a product are joined with ``_`` (``Pa*s`` -> ``pa_s``),
    - ``/`` becomes ``per`` (``W/(m*K)`` -> ``w_per_m_k``, ``1/K`` -> ``per_k``).

    Dimensionless ``"1"`` gives the empty string: such an identifier needs no suffix.

    Raises:
        ValueError: ``unit`` is not an SI unit string (:func:`is_si_unit`), or it has no
            suffix: it uses ``S``, ``C``, ``F`` or ``H`` (siemens, coulomb, farad, henry,
            whose lowercase reads as another unit), a negative exponent (write ``1/m``, not
            ``m^-1``) or a fractional exponent other than ``^0.5``. The message names the
            unit and the reason.
    """
    if not is_si_unit(unit):
        raise ValueError(f"unit {unit!r} has no identifier suffix: it is not an SI unit")
    if unit == "1":
        return ""
    numerator, slash, denominator = unit.partition("/")
    parts = [] if numerator == "1" else [_product_id_suffix(unit, numerator)]
    if slash:
        if denominator.startswith("(") and denominator.endswith(")"):
            denominator = denominator[1:-1]
        parts += ["per", _product_id_suffix(unit, denominator)]
    return "_".join(parts)


PLAIN_DECIMAL_MIN: Final = 1e-15
"""Smallest nonzero magnitude :func:`format_significant` still writes in plain decimals."""

PLAIN_DECIMAL_MAX: Final = 1e15
"""Magnitude from which :func:`format_significant` stops writing plain decimals."""


def format_significant(value: float, digits: int = 6) -> str:
    """Format ``value`` with up to ``digits`` significant digits, plain where sensible.

    Same text as ``format(value, f".{digits}g")`` (trailing zeros dropped), except that
    where that switches to exponent notation (``1.2e+04``, ``4e-05``) the plain decimal is
    written instead (``12000``, ``0.00004``). Large values are therefore rounded to
    ``digits`` significant digits too (``12345.6`` with 4 digits is ``12350``); compare
    ``mrfoundry.app.wall_text.format_length_mm``, which keeps every integer digit.

    Display robustness: a nonzero magnitude below ``PLAIN_DECIMAL_MIN`` (1e-15) or from
    ``PLAIN_DECIMAL_MAX`` (1e15) up would need a string of dozens or hundreds of zeros
    (``1e300`` is 301 characters), so there the exponent notation of ``"g"`` is kept
    (``1e+300``). Zero, infinities and NaN are formatted as ``"g"`` does. For display only:
    the value is not changed beyond the rounding to ``digits``.
    """
    text = f"{value:.{digits}g}"
    if "e" not in text:
        return text
    if not (PLAIN_DECIMAL_MIN <= abs(value) < PLAIN_DECIMAL_MAX):
        return text
    return format(Decimal(text), "f")


VECTOR_COMPONENT_ZERO_BELOW: Final = 1e-12
"""Magnitude below which a direction component is shown as 0 (a rounding residue such as the
``6.1e-17`` of ``cos(90 degrees)``); see :func:`display_zero`."""


LENGTH_ZERO_BELOW_M: Final = 1e-12
"""Length in metres (one picometre) below which a length is shown as 0, e.g. a parting-plane
offset that is a float residue such as ``1e-19``; see :func:`display_zero`. Same size as
:data:`VECTOR_COMPONENT_ZERO_BELOW`, far below any real offset."""


def display_zero(value: float, below: float = 0.0) -> float:
    """Return ``value`` for display: ``0.0`` for ``-0.0`` and for ``abs(value) < below``.

    For display only: the stored value is not changed. With the default ``below`` of 0 only
    negative zero is replaced, so that it is not printed as ``-0``.
    """
    return 0.0 if abs(value) < below or value == 0 else value
