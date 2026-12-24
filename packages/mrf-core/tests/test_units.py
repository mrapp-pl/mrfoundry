"""Tests for mrfoundry.core.units: boundary conversions and SI unit strings."""

import math
import re
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.core import units

finite = st.floats(min_value=-1e12, max_value=1e12, allow_nan=False, allow_infinity=False)
non_negative = st.floats(min_value=0.0, max_value=1e6, allow_nan=False, allow_infinity=False)

ROUND_TRIPS: list[tuple[Callable[[float], float], Callable[[float], float]]] = [
    (units.mm_to_m, units.m_to_mm),
    (units.cm_to_m, units.m_to_cm),
    (units.mm2_to_m2, units.m2_to_mm2),
    (units.cm2_to_m2, units.m2_to_cm2),
    (units.mm3_to_m3, units.m3_to_mm3),
    (units.cm3_to_m3, units.m3_to_cm3),
    (units.g_per_cm3_to_kg_per_m3, units.kg_per_m3_to_g_per_cm3),
    (units.dm_to_m, units.m_to_dm),
    (units.l_to_m3, units.m3_to_l),
    (units.g_to_kg, units.kg_to_g),
    (units.t_to_kg, units.kg_to_t),
    (units.deg_to_rad, units.rad_to_deg),
    (units.percent_to_ratio, units.ratio_to_percent),
    (units.min_to_s, units.s_to_min),
    (units.h_to_s, units.s_to_h),
    (units.temperature_difference_degc_to_k, units.temperature_difference_k_to_degc),
]


@pytest.mark.parametrize(("to_si", "from_si"), ROUND_TRIPS)
@given(value=finite)
def test_round_trip(
    to_si: Callable[[float], float], from_si: Callable[[float], float], value: float
) -> None:
    assert math.isclose(from_si(to_si(value)), value, rel_tol=1e-12, abs_tol=1e-300)
    assert math.isclose(to_si(from_si(value)), value, rel_tol=1e-12, abs_tol=1e-300)


@given(temperature_k=non_negative)
def test_temperature_round_trip(temperature_k: float) -> None:
    assert math.isclose(
        units.degc_to_k(units.k_to_degc(temperature_k)), temperature_k, abs_tol=1e-9
    )


@pytest.mark.parametrize(
    ("function", "value", "expected"),
    [
        (units.mm_to_m, 1000.0, 1.0),
        (units.m_to_mm, 0.025, 25.0),
        (units.cm_to_m, 250.0, 2.5),
        (units.m_to_cm, 0.5, 50.0),
        (units.mm2_to_m2, 1e6, 1.0),
        (units.m2_to_mm2, 1.0, 1e6),
        (units.cm2_to_m2, 1e4, 1.0),
        (units.m2_to_cm2, 1.0, 1e4),
        (units.mm3_to_m3, 1e9, 1.0),
        (units.m3_to_mm3, 1e-9, 1.0),
        (units.cm3_to_m3, 1e6, 1.0),
        (units.m3_to_cm3, 1e-3, 1000.0),
        (units.g_per_cm3_to_kg_per_m3, 1.0, 1000.0),
        (units.kg_per_m3_to_g_per_cm3, 2500.0, 2.5),
        (units.degc_to_k, 0.0, 273.15),
        (units.degc_to_k, -273.15, 0.0),
        (units.k_to_degc, 373.15, 100.0),
        (units.temperature_difference_degc_to_k, 50.0, 50.0),
        (units.min_to_s, 2.0, 120.0),
        (units.s_to_min, 90.0, 1.5),
        (units.h_to_s, 1.0, 3600.0),
        (units.s_to_h, 7200.0, 2.0),
        (units.dm_to_m, 25.0, 2.5),
        (units.m_to_dm, 0.5, 5.0),
        (units.l_to_m3, 500.0, 0.5),
        (units.m3_to_l, 0.002, 2.0),
        (units.g_to_kg, 250.0, 0.25),
        (units.kg_to_g, 1.5, 1500.0),
        (units.t_to_kg, 2.0, 2000.0),
        (units.kg_to_t, 1500.0, 1.5),
        (units.deg_to_rad, 180.0, math.pi),
        (units.rad_to_deg, math.pi / 2.0, 90.0),
        (units.percent_to_ratio, 15.0, 0.15),
        (units.ratio_to_percent, 0.62, 62.0),
    ],
)
def test_known_values(function: Callable[[float], float], value: float, expected: float) -> None:
    assert math.isclose(function(value), expected, rel_tol=1e-12, abs_tol=1e-12)


def test_below_absolute_zero_is_rejected() -> None:
    with pytest.raises(ValueError, match="absolute zero"):
        units.degc_to_k(-300.0)
    with pytest.raises(ValueError, match="absolute zero"):
        units.k_to_degc(-1.0)


@pytest.mark.parametrize(
    ("function", "unit"),
    [(units.degc_to_k, "degC"), (units.k_to_degc, "K")],
)
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_temperature_is_rejected(
    function: Callable[[float], float], unit: str, value: float
) -> None:
    # NaN compares false with everything, so the absolute-zero guard alone lets it through.
    with pytest.raises(ValueError, match=rf"^temperature {value} {unit} is not finite$"):
        function(value)


# Each linear conversion with its exact factor (by definition of the units) as a fraction.
# Each function multiplies or divides by an integer (10^k, 60, 3600), which a float holds
# exactly, so it rounds once.
EXACT_INTEGER_FACTORS: list[tuple[Callable[[float], float], Fraction]] = [
    (units.mm_to_m, Fraction(1, 10**3)),
    (units.m_to_mm, Fraction(10**3)),
    (units.cm_to_m, Fraction(1, 10**2)),
    (units.m_to_cm, Fraction(10**2)),
    (units.mm2_to_m2, Fraction(1, 10**6)),
    (units.m2_to_mm2, Fraction(10**6)),
    (units.cm2_to_m2, Fraction(1, 10**4)),
    (units.m2_to_cm2, Fraction(10**4)),
    (units.dm_to_m, Fraction(1, 10)),
    (units.m_to_dm, Fraction(10)),
    (units.l_to_m3, Fraction(1, 10**3)),
    (units.m3_to_l, Fraction(10**3)),
    (units.g_to_kg, Fraction(1, 10**3)),
    (units.kg_to_g, Fraction(10**3)),
    (units.t_to_kg, Fraction(10**3)),
    (units.kg_to_t, Fraction(1, 10**3)),
    (units.percent_to_ratio, Fraction(1, 10**2)),
    (units.ratio_to_percent, Fraction(10**2)),
    (units.mm3_to_m3, Fraction(1, 10**9)),
    (units.m3_to_mm3, Fraction(10**9)),
    (units.cm3_to_m3, Fraction(1, 10**6)),
    (units.m3_to_cm3, Fraction(10**6)),
    (units.g_per_cm3_to_kg_per_m3, Fraction(10**3)),
    (units.kg_per_m3_to_g_per_cm3, Fraction(1, 10**3)),
    (units.min_to_s, Fraction(60)),
    (units.s_to_min, Fraction(1, 60)),
    (units.h_to_s, Fraction(3600)),
    (units.s_to_h, Fraction(1, 3600)),
]
# 1 in = 0.0254 m = 254/10000 m exactly; 0.0254 itself is not exact as a float.
INCH_FACTORS: list[tuple[Callable[[float], float], Fraction]] = [
    (units.in_to_m, Fraction(254, 10**4)),
    (units.m_to_in, Fraction(10**4, 254)),
]

# Round values such as 7, 350 or 1e9 (exact as floats) and 0.3 or 0.025 (not exact).
ROUND_WHOLE_VALUES = [float(f"{digits}e{power}") for digits in range(1, 100) for power in range(10)]
ROUND_DECIMAL_VALUES = [
    float(f"{digits}e-{power}") for digits in range(1, 100) for power in range(1, 7)
]


def _nearest_float(value: float, factor: Fraction) -> float:
    """The float nearest to the exact product of ``value`` and ``factor``."""
    return float(Fraction(value) * factor)


@pytest.mark.parametrize(("function", "factor"), EXACT_INTEGER_FACTORS + INCH_FACTORS)
def test_round_whole_values_convert_to_the_nearest_float(
    function: Callable[[float], float], factor: Fraction
) -> None:
    wrong = [
        (value, function(value))
        for value in ROUND_WHOLE_VALUES
        if function(value) != _nearest_float(value, factor)
    ]
    assert wrong == []


@pytest.mark.parametrize(("function", "factor"), EXACT_INTEGER_FACTORS)
def test_exact_factors_give_the_nearest_float_for_any_input(
    function: Callable[[float], float], factor: Fraction
) -> None:
    # One multiplication or division by an exact factor rounds once, so the result is the
    # nearest float even when the input (0.3, 0.025) is itself not exact.
    wrong = [
        (value, function(value))
        for value in ROUND_DECIMAL_VALUES
        if function(value) != _nearest_float(value, factor)
    ]
    assert wrong == []


@pytest.mark.parametrize(
    ("function", "value", "expected"),
    [
        # Finding 9 of #247 and #565: the result must be exact, not 1 ULP off.
        (units.cm3_to_m3, 1e6, 1.0),
        (units.cm3_to_m3, 1.0, 1e-6),
        (units.mm3_to_m3, 1e9, 1.0),
        (units.mm3_to_m3, 3.0, 3e-9),
        (units.cm2_to_m2, 1e4, 1.0),
        (units.cm2_to_m2, 3.0, 3e-4),
        (units.mm2_to_m2, 1e6, 1.0),
        (units.mm2_to_m2, 5.0, 5e-6),
        (units.mm_to_m, 9.0, 0.009),
        (units.cm_to_m, 35.0, 0.35),
        (units.in_to_m, 3.0, 0.0762),
        (units.m_to_in, 0.3048, 12.0),
        (units.m_to_in, 0.0762, 3.0),
    ],
)
def test_round_values_convert_exactly(
    function: Callable[[float], float], value: float, expected: float
) -> None:
    assert function(value) == expected


@pytest.mark.parametrize(
    "unit",
    [
        "1",
        "m",
        "kg",
        "K",
        "s",
        "m2",
        "m^2",
        "m^-1",
        "m-1",
        "kg/m3",
        "m/s2",
        "W/(m*K)",
        "J/(kg*K)",
        "N·m",
        "kg*m2",
        "1/K",
        "1/s",
        "Pa",
        "ohm",
        "kg^0.5",
        "s/kg^0.5",
        "s*kg^-0.5",
        "m^1.5",
        "m^-1.5",
        "1/kg^0.5",
        "s/(kg^0.5*m)",
    ],
)
def test_si_units_accepted(unit: str) -> None:
    assert units.is_si_unit(unit)


@pytest.mark.parametrize(
    "unit",
    [
        "",
        "mm",
        "cm",
        "g",
        "g/cm3",
        "degC",
        "°C",
        "min",
        "h",
        "kg/m^3 ",
        "kg / m3",
        "W/m/K",
        "W/(m)",
        "W/(m*K",
        "m0",
        "m^",
        "2",
        "1*m",
        "/m",
        "m/",
        "kg0.5",
        "kg^.5",
        "kg^0.25",
        "kg^0.50",
        "kg^00.5",
        "kg^1.0",
        "kg^0.5.5",
        "g^0.5",
        "s/kg^ 0.5",
    ],
)
def test_non_si_units_rejected(unit: str) -> None:
    assert not units.is_si_unit(unit)


@pytest.mark.parametrize(
    ("unit", "exponents"),
    [
        ("1", {}),
        ("m", {"m": 1}),
        ("m-1", {"m": -1}),
        ("1/m", {"m": -1}),
        ("kg*m2", {"kg": 1, "m": 2}),
        ("N·m", {"N": 1, "m": 1}),
        ("W/(m*K)", {"W": 1, "m": -1, "K": -1}),
        ("1/s^-1.5", {"s": Fraction(3, 2)}),
        ("m*m", {"m": 2}),
        ("m/m", {}),
        ("s/kg^0.5", {"s": 1, "kg": Fraction(-1, 2)}),
        ("s*kg^-0.5", {"s": 1, "kg": Fraction(-1, 2)}),
        ("s2/(s*kg^0.5)", {"s": 1, "kg": Fraction(-1, 2)}),
        # A named derived symbol stays as written: Pa is not taken apart into kg, m and s.
        ("Pa*s", {"Pa": 1, "s": 1}),
    ],
)
def test_si_unit_exponents(unit: str, exponents: dict[str, Fraction | int]) -> None:
    assert units.si_unit_exponents(unit) == exponents


@pytest.mark.parametrize("unit", ["", "mm", "kg^0.25", "W/m/K"])
def test_si_unit_exponents_refuses_a_non_si_unit(unit: str) -> None:
    with pytest.raises(ValueError, match=re.escape(f"unit {unit!r} is not an SI unit")):
        units.si_unit_exponents(unit)


# ---------------------------------------------------------------------------
# Identifier suffixes of SI unit strings (finding 4 of #247, issue #638)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "suffix"),
    [
        ("1", ""),
        ("m", "m"),
        ("m1", "m"),
        ("m^1", "m"),
        ("m2", "m2"),
        ("m^2", "m2"),
        ("m3", "m3"),
        ("s", "s"),
        ("kg", "kg"),
        ("K", "k"),
        ("Pa", "pa"),
        ("rad", "rad"),
        ("T", "t"),
        ("kg/m3", "kg_per_m3"),
        ("kg/m2", "kg_per_m2"),
        ("kg/s", "kg_per_s"),
        ("m/s", "m_per_s"),
        ("m/s2", "m_per_s2"),
        ("m3/s", "m3_per_s"),
        ("K/s", "k_per_s"),
        ("J/kg", "j_per_kg"),
        ("J/(kg*K)", "j_per_kg_k"),
        ("W/(m*K)", "w_per_m_k"),
        ("W/(m2*K)", "w_per_m2_k"),
        ("W/(m2·K)", "w_per_m2_k"),
        ("Pa*s", "pa_s"),
        ("N·m", "n_m"),
        ("1/K", "per_k"),
        ("1/s", "per_s"),
        ("kg^0.5", "sqrt_kg"),
        ("s/kg^0.5", "s_per_sqrt_kg"),
        ("1/kg^0.5", "per_sqrt_kg"),
    ],
)
def test_si_unit_id_suffix(unit: str, suffix: str) -> None:
    """The suffixes match the names the code already uses, e.g. ``density_kg_per_m3``."""
    assert units.si_unit_id_suffix(unit) == suffix


@pytest.mark.parametrize(
    ("unit", "reason"),
    [
        ("m^-1", "negative exponent"),
        ("m-1", "negative exponent"),
        ("s*kg^-0.5", "negative exponent"),
        ("m^1.5", "only ^0.5"),
        ("m^-1.5", "negative exponent"),
        ("S", "'S' (siemens) would read as 's' (second)"),
        ("S/m", "'S' (siemens) would read as 's' (second)"),
        # Finding 4 of #247: a Celsius or Fahrenheit temperature written as "C" or "F" is an
        # SI unit string (coulomb, farad), so these symbols get no suffix word at all.
        ("C", "'C' (coulomb) would read as 'c' (degree Celsius)"),
        ("F", "'F' (farad) would read as 'f' (degree Fahrenheit)"),
        ("H", "'H' (henry) would read as 'h' (hour, as in s_to_h)"),
        ("C/s", "'C' (coulomb)"),
        ("mm", "not an SI unit"),
        ("degC", "not an SI unit"),
        ("", "not an SI unit"),
    ],
)
def test_si_unit_id_suffix_rejects_what_it_cannot_map(unit: str, reason: str) -> None:
    with pytest.raises(ValueError, match="no identifier suffix") as info:
        units.si_unit_id_suffix(unit)
    assert repr(unit) in str(info.value)
    assert reason in str(info.value)


def test_every_unambiguous_si_symbol_has_a_distinct_id_suffix() -> None:
    """Siemens, coulomb, farad and henry are left out: their lowercase ``s``, ``c``, ``f``
    and ``h`` already read as the second, degree Celsius, degree Fahrenheit and hour."""
    assert set(units.SI_SYMBOL_ID_SUFFIXES) == units.SI_UNIT_SYMBOLS - {"S", "C", "F", "H"}
    suffixes = list(units.SI_SYMBOL_ID_SUFFIXES.values())
    assert len(set(suffixes)) == len(suffixes)
    for symbol, suffix in units.SI_SYMBOL_ID_SUFFIXES.items():
        assert suffix == symbol.lower()
        assert units.si_unit_id_suffix(symbol) == suffix


def test_constants_readme_lists_every_symbol_suffix() -> None:
    """``data/constants/README.md`` documents the mapping the checker uses."""
    readme = Path(__file__).resolve().parents[3] / "data" / "constants" / "README.md"
    text = readme.read_text(encoding="utf-8")
    for symbol, suffix in units.SI_SYMBOL_ID_SUFFIXES.items():
        assert f"| `{symbol}` | `_{suffix}` |" in text, symbol
    rows = re.findall(r"^\| `([^`]+)` \| (?:`_([a-z0-9_]+)`|none) \|", text, flags=re.MULTILINE)
    assert ("1", "") in rows
    assert ("s/kg^0.5", "s_per_sqrt_kg") in rows
    for symbol in units.SI_UNIT_SYMBOLS - set(units.SI_SYMBOL_ID_SUFFIXES):
        assert f"- `{symbol}` (" in text, symbol
    for unit, suffix in rows:
        assert units.si_unit_id_suffix(unit) == suffix, unit


# ---------------------------------------------------------------------------
# Length units of imported files
# ---------------------------------------------------------------------------


def test_inch_is_exactly_25_4_mm() -> None:
    assert units.in_to_m(1.0) == pytest.approx(units.mm_to_m(25.4), rel=1e-15)
    assert units.m_to_in(units.in_to_m(3.0)) == pytest.approx(3.0, rel=1e-15)


@pytest.mark.parametrize(
    ("unit", "scale_to_m"),
    [("mm", 1e-3), ("cm", 1e-2), ("m", 1.0), ("in", 0.0254)],
)
def test_length_unit_scale_to_m(unit: str, scale_to_m: float) -> None:
    assert units.length_unit_scale_to_m(unit) == pytest.approx(scale_to_m, rel=1e-15)


def test_length_units_cover_the_scale_table() -> None:
    assert set(units.LENGTH_UNITS) == set(units.LENGTH_UNIT_SCALES_TO_M)


@pytest.mark.parametrize("unit", ["MM", "ft", "", "meter"])
def test_unknown_length_unit_is_rejected(unit: str) -> None:
    with pytest.raises(ValueError, match="unknown length unit"):
        units.length_unit_scale_to_m(unit)


def test_absolute_zero_boundary_is_accepted_in_both_directions() -> None:
    # 0 K is absolute zero, so it is valid; only values strictly below it are rejected.
    assert units.k_to_degc(0.0) == -units.CELSIUS_ZERO_K
    assert units.degc_to_k(-units.CELSIUS_ZERO_K) == 0.0
    with pytest.raises(ValueError, match="absolute zero"):
        units.degc_to_k(-units.CELSIUS_ZERO_K - 1e-9)


def test_temperature_difference_has_no_offset() -> None:
    # An interval of 1 K equals an interval of 1 degC (same scale step), so zero stays zero.
    assert units.temperature_difference_degc_to_k(0.0) == 0.0
    assert units.temperature_difference_k_to_degc(-12.5) == -12.5


@pytest.mark.parametrize("unit", ["MM", "Mm", " mm", "mm ", "", "inch", "ft"])
def test_length_unit_names_are_exact_and_case_sensitive(unit: str) -> None:
    with pytest.raises(ValueError, match="unknown length unit"):
        units.length_unit_scale_to_m(unit)


@pytest.mark.parametrize(
    ("unit", "exact_scale_to_m"),
    [
        ("mm", Fraction(1, 10**3)),
        ("cm", Fraction(1, 10**2)),
        ("m", Fraction(1)),
        ("in", Fraction(254, 10**4)),
    ],
)
def test_length_unit_scales_are_the_nearest_floats(
    unit: units.LengthUnit, exact_scale_to_m: Fraction
) -> None:
    assert units.LENGTH_UNIT_SCALES_TO_M[unit] == float(exact_scale_to_m)


def test_multiplying_by_a_length_scale_can_be_one_step_off_the_conversion_functions() -> None:
    # Documented in the module docstring and on LENGTH_UNIT_SCALES_TO_M: the scales are not
    # exact as floats, so their callers do not always round like mm_to_m and in_to_m.
    assert 9.0 * units.length_unit_scale_to_m("mm") == 0.009000000000000001
    assert units.mm_to_m(9.0) == 0.009
    assert 3.0 * units.length_unit_scale_to_m("in") == 0.07619999999999999
    assert units.in_to_m(3.0) == 0.0762


def test_celsius_offset_error_is_absolute_not_one_rounding_step() -> None:
    # Documented in the module docstring: the float 273.15 is about 2.3e-14 K below the exact
    # offset, and that absolute error is many float steps for results near 0 K or 0 degC.
    offset_error_k = Fraction(units.CELSIUS_ZERO_K) - Fraction(27315, 100)
    assert -2.3e-14 < offset_error_k < -2.2e-14
    assert units.degc_to_k(-273.0) == 0.14999999999997726
    assert units.k_to_degc(274.0) == 0.8500000000000227
    assert units.degc_to_k(-18.0) == 255.14999999999998


def test_length_unit_scale_agrees_with_the_conversion_functions() -> None:
    # Cross-check two independent code paths: the scale table and the named functions.
    assert units.length_unit_scale_to_m("mm") == units.mm_to_m(1.0)
    assert units.length_unit_scale_to_m("cm") == units.cm_to_m(1.0)
    assert units.length_unit_scale_to_m("in") == units.in_to_m(1.0)
    assert units.length_unit_scale_to_m("m") == 1.0


@pytest.mark.parametrize(
    ("function", "value", "expected"),
    [
        # 1 in = 0.0254 m exactly (international yard and pound agreement, 1959).
        (units.in_to_m, 1.0, 0.0254),
        (units.m_to_in, 0.0254, 1.0),
        # 1 min = 60 s and 1 h = 60 min by definition.
        (units.min_to_s, 60.0, 3600.0),
        (units.s_to_h, 3600.0, 1.0),
        # Zero maps to zero for every linear conversion.
        (units.mm_to_m, 0.0, 0.0),
        (units.m3_to_cm3, 0.0, 0.0),
        (units.s_to_min, 0.0, 0.0),
    ],
)
def test_definition_based_values(
    function: Callable[[float], float], value: float, expected: float
) -> None:
    assert math.isclose(function(value), expected, rel_tol=1e-12, abs_tol=1e-15)


def test_conversions_keep_the_sign_of_negative_values() -> None:
    assert units.mm_to_m(-1000.0) == -1.0
    assert units.m2_to_cm2(-1.0) == -1e4


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [
        # Where "g" stays plain, the text is the same as "g" gives.
        (1234.5678, 4, "1235"),
        (0.5, 6, "0.5"),
        (40.0, 3, "40"),
        (0.0, 6, "0"),
        (-2.5, 6, "-2.5"),
        # Where "g" would use an exponent: large values become whole numbers ...
        (12000.0, 4, "12000"),
        (1.2345678e6, 6, "1234570"),
        (1e12, 6, "1000000000000"),
        # ... a value that rounds up into a new power of ten does too ...
        (9999.6, 4, "10000"),
        # ... and small values are written in plain decimals.
        (4e-05, 6, "0.00004"),
        (1.234567e-5, 4, "0.00001235"),
        (-2.5e-7, 6, "-0.00000025"),
        (1e-5, 12, "0.00001"),
    ],
)
def test_format_significant_never_uses_an_exponent(
    value: float, digits: int, expected: str
) -> None:
    text = units.format_significant(value, digits)

    assert text == expected
    assert "e" not in text.lower()


def test_format_significant_default_is_six_digits() -> None:
    assert units.format_significant(1234.56789) == "1234.57"
    assert units.format_significant(2.0e-5) == "0.00002"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1e300, "1e+300"),
        (-1.5e20, "-1.5e+20"),
        (1e15, "1e+15"),
        (1e-300, "1e-300"),
        (1e-16, "1e-16"),
        # Just inside the guard the text stays plain (this one rounds up to 1e15 at 6 digits).
        (999999999999999.0, "1000000000000000"),
        (1e-15, "0.000000000000001"),
        (0.0, "0"),
        (float("inf"), "inf"),
        (float("nan"), "nan"),
    ],
)
def test_format_significant_keeps_the_text_short_at_absurd_magnitudes(
    value: float, expected: str
) -> None:
    text = units.format_significant(value)

    assert text == expected
    assert len(text) < 40


def test_format_significant_rounds_large_values_to_its_digits() -> None:
    # format_length_mm in mrf-app keeps all integer digits instead; each is pinned.
    assert units.format_significant(12345.6, 4) == "12350"


def test_display_zero_drops_negative_zero_and_residues() -> None:
    from mrfoundry.core.units import VECTOR_COMPONENT_ZERO_BELOW, display_zero

    assert str(display_zero(-0.0)) == "0.0"
    assert display_zero(5e-17) == 5e-17  # no tolerance given: only negative zero is replaced
    assert str(display_zero(-6.1e-17, VECTOR_COMPONENT_ZERO_BELOW)) == "0.0"
    assert display_zero(1e-6, VECTOR_COMPONENT_ZERO_BELOW) == 1e-6
