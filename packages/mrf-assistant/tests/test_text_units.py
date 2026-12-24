"""Tests for mrfoundry.assistant.text_units."""

from fractions import Fraction

import pytest

from mrfoundry.assistant.text_units import read_unit
from mrfoundry.core.units import si_unit_exponents


@pytest.mark.parametrize(
    ("text", "si_unit", "per_si"),
    [
        ("mm", "m", 1000),
        ("mm.", "m", 1000),
        ("cm2", "m2", 10**4),
        ("cm^2 and", "m2", 10**4),
        ("dm3", "m3", 1000),
        ("l", "m3", 1000),
        ("liters", "m3", 1000),
        ("litrów", "m3", 1000),
        ("inches", "m", Fraction(10000, 254)),
        ("cali", "m", Fraction(10000, 254)),
        ("g", "kg", 1000),
        ("t", "kg", Fraction(1, 1000)),
        ("ton", "kg", Fraction(1, 1000)),
        ("min", "s", Fraction(1, 60)),
        ("minut", "s", Fraction(1, 60)),
        ("h", "s", Fraction(1, 3600)),
        ("%", "1", 100),
        ("percent", "1", 100),
        ("procent", "1", 100),
        ("K", "K", 1),
        ("kg/s", "kg/s", 1),
        ("kg per second", "kg/s", 1),
        ("kg na sekundę", "kg/s", 1),
        ("kg/min", "kg/s", 60),
        ("g/cm3", "kg/m3", Fraction(1, 1000)),
        ("kg m^-3", "kg/m3", 1),
        ("kg·m^-3", "kg/m3", 1),
        ("W/(m·K)", "W/(m*K)", 1),
        ("s/kg^0.5", "s/kg^0.5", 1),
        ("s/√kg", "s/kg^0.5", 1),
        ("square millimeters", "m2", 10**6),
        ("milimetrów kwadratowych", "m2", 10**6),
        ("centymetry sześcienne", "m3", 10**6),
        ("cm3/s", "m3/s", 10**6),
        ("kg per riser", "kg", 1),
        ("mm na riser", "m", 1000),
    ],
)
def test_units(text: str, si_unit: str, per_si: int | Fraction) -> None:
    read = read_unit(text, 0)
    assert read is not None
    unit, _ = read
    assert dict(unit.exponents) == si_unit_exponents(si_unit)
    assert unit.per_si == per_si


@pytest.mark.parametrize(
    "text",
    [
        "",
        "foo",
        "mmm",
        "mm/foo",
        "MM",
        "in zone 2",
        "C",
        "W/m/K",
        "mm2x",
        "N-m",
        "percentage points",
    ],
)
def test_what_is_no_unit(text: str) -> None:
    assert read_unit(text, 0) is None


@pytest.mark.parametrize("text", ["°C", "degrees Celsius", "degrees C", "stopni Celsjusza"])
def test_celsius(text: str) -> None:
    read = read_unit(text, 0)
    assert read is not None
    assert read[0].is_celsius
    assert read[1] == len(text)


@pytest.mark.parametrize(
    ("text", "end"), [("mm in zone 1", 2), ("mm-wide", 2), ("kg/s.", 4), ("cm2, and", 3)]
)
def test_where_the_unit_ends(text: str, end: int) -> None:
    read = read_unit(text, 0)
    assert read is not None
    assert read[1] == end
