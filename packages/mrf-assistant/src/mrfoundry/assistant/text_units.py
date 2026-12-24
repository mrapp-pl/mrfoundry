"""Units as written in the text of an answer, and their SI values.

:func:`read_unit` reads the unit that stands after a number: a symbol (``mm``, ``cm2``,
``kg/s``, ``W/(m·K)``) or words (``square millimeters``, ``kg na sekundę``). The factors come
from the conversion functions of :mod:`mrfoundry.core.units`; this module defines none.

A unit that cannot be read completely (``mm/foo``) is no unit at all: the number then counts as
one with an unknown unit and is not accepted.

The abbreviation ``in`` is not read as inches, because it is also the English word "in".
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from typing import Final

from mrfoundry.assistant.lexicon import LEXICONS, UNIT_WORDS, UnitPhrase
from mrfoundry.core import units

__all__ = ["DIMENSIONLESS", "Exponents", "TextUnit", "read_unit", "unit_exponents"]

Exponents = tuple[tuple[str, Fraction], ...]
"""SI symbols and their exponents, sorted; empty for a dimensionless unit."""


@cache
def unit_exponents(unit: str) -> Exponents:
    """Return :func:`~mrfoundry.core.units.si_unit_exponents` in a form that can be compared."""
    return tuple(sorted(units.si_unit_exponents(unit).items()))


@dataclass(frozen=True, slots=True)
class TextUnit:
    """A unit in a text."""

    exponents: Exponents
    per_si: Fraction
    """How many of this unit one SI unit is: 1000 for ``mm``."""
    is_celsius: bool = False
    """Degrees Celsius: an absolute temperature has the offset, a difference has not."""
    is_percent: bool = False


DIMENSIONLESS: Final = TextUnit((), Fraction(1))
"""The unit of a number without a unit: a count or a ratio."""


def _exact(value: float) -> Fraction:
    return Fraction(value).limit_denominator(10**9)


def _length(from_si: Callable[[float], float]) -> TextUnit:
    return TextUnit((("m", Fraction(1)),), _exact(from_si(1.0)))


def _simple(symbol: str, per_si: Fraction = Fraction(1)) -> TextUnit:
    return TextUnit(((symbol, Fraction(1)),), per_si)


_ATOMS: Final[Mapping[str, TextUnit]] = {
    "mm": _length(units.m_to_mm),
    "cm": _length(units.m_to_cm),
    "dm": _length(units.m_to_dm),
    "m": _simple("m"),
    # 10000 in = 254 m exactly; one meter is no round number of inches.
    "inch": _simple("m", 10**4 / _exact(units.in_to_m(1e4))),
    "g": _simple("kg", _exact(units.kg_to_g(1.0))),
    "kg": _simple("kg"),
    "t": _simple("kg", 1 / _exact(units.t_to_kg(1.0))),
    "s": _simple("s"),
    "min": _simple("s", 1 / _exact(units.min_to_s(1.0))),
    "h": _simple("s", 1 / _exact(units.h_to_s(1.0))),
    "l": TextUnit((("m", Fraction(3)),), _exact(units.m3_to_l(1.0))),
    "K": _simple("K"),
    "degC": TextUnit((("K", Fraction(1)),), Fraction(1), is_celsius=True),
    "rad": _simple("rad"),
    "deg": _simple("rad", Fraction(units.rad_to_deg(1.0))),
    "Pa": _simple("Pa"),
    "N": _simple("N"),
    "J": _simple("J"),
    "W": _simple("W"),
    "percent": TextUnit((), _exact(units.ratio_to_percent(1.0)), is_percent=True),
}
"""Units a text can name, by the name used in this package."""

_SYMBOLS: Final[Mapping[str, str]] = {
    "mm": "mm",
    "cm": "cm",
    "dm": "dm",
    "m": "m",
    '"': "inch",
    "\u2033": "inch",
    "\u2032\u2032": "inch",
    "g": "g",
    "kg": "kg",
    "t": "t",
    "s": "s",
    "min": "min",
    "h": "h",
    "l": "l",
    "L": "l",
    "K": "K",
    "°C": "degC",
    "° C": "degC",
    "°": "deg",
    "rad": "rad",
    "Pa": "Pa",
    "N": "N",
    "J": "J",
    "W": "W",
    "%": "percent",
}
"""Symbols, the same in both languages. Upper and lower case differ."""

_LETTER: Final = r"[^\W\d_]"
_SYMBOL_RE: Final = re.compile(
    "|".join(re.escape(symbol) for symbol in sorted(_SYMBOLS, key=len, reverse=True))
)
_EXPONENT_RE: Final = re.compile(
    r"\^(?:\((?P<inner>[+-]?\d(?:\.5)?)\)|(?P<caret>[+-]?\d(?:\.5)?))|(?P<plain>[23])"
)
_PRODUCT_RE: Final = re.compile(r" ?[·⋅*] ?")
_NEGATIVE_FACTOR_RE: Final = re.compile(r" (?=[A-Za-z]+\^\(?-)")
_WORD_CHAR_RE: Final = re.compile(r"[\w^]")


def _power(unit: TextUnit, exponent: Fraction) -> TextUnit | None:
    if exponent == 1:
        return unit
    if unit.is_percent or unit.is_celsius:
        return None
    if exponent.denominator != 1:
        if unit.per_si != 1:
            return None  # the square root of a factor is not exact
        factor = Fraction(1)
    else:
        factor = unit.per_si**exponent.numerator
    return TextUnit(
        tuple((symbol, power * exponent) for symbol, power in unit.exponents),
        factor,
    )


def _product(first: TextUnit, second: TextUnit) -> TextUnit:
    """Return the product. In a product a degree Celsius is a difference, equal to a kelvin."""
    exponents = dict(first.exponents)
    for symbol, power in second.exponents:
        exponents[symbol] = exponents.get(symbol, Fraction(0)) + power
    return TextUnit(
        tuple(sorted((symbol, power) for symbol, power in exponents.items() if power)),
        first.per_si * second.per_si,
    )


@dataclass(frozen=True, slots=True)
class _Read:
    unit: TextUnit
    end: int


def _match_phrase(text: str, start: int) -> tuple[UnitPhrase, int] | None:
    for phrase in UNIT_WORDS:
        if match := phrase.pattern.match(text, start):
            return phrase, match.end()
    return None


def _read_atom(text: str, start: int) -> _Read | None:
    """Read one unit with its exponent, e.g. ``cm2`` or ``square meters``."""
    if phrase := _match_phrase(text, start):
        words, end = phrase
        unit = _power(_ATOMS[words.unit], Fraction(words.exponent))
        return None if unit is None else _Read(unit, end)
    match = _SYMBOL_RE.match(text, start)
    if match is None:
        return None
    unit, end = _ATOMS[_SYMBOLS[match[0]]], match.end()
    if exponent := _EXPONENT_RE.match(text, end):
        end = exponent.end()
        powered = _power(
            unit, Fraction(exponent["inner"] or exponent["caret"] or exponent["plain"])
        )
        if powered is None:
            return None
        unit = powered
    if end < len(text) and _WORD_CHAR_RE.match(text, end) and match[0] != "%":
        return None  # a longer word that only starts like a unit
    return _Read(unit, end)


def _read_product(text: str, start: int, *, in_parentheses: bool = False) -> _Read | None:
    read = _read_atom(text, start)
    while read is not None:
        separator = _PRODUCT_RE.match(text, read.end) or _NEGATIVE_FACTOR_RE.match(text, read.end)
        if separator is None:
            break
        factor = _read_atom(text, separator.end())
        if factor is None:
            # "40 mm * 3": the sign belongs to the text. "mm*foo" is no unit.
            follows = text[separator.end() : separator.end() + 1]
            return None if in_parentheses or follows.isalpha() else read
        read = _Read(_product(read.unit, factor.unit), factor.end)
    return read


def _inverse(unit: TextUnit) -> TextUnit | None:
    if unit.is_celsius:  # a difference here, equal to a kelvin
        return TextUnit((("K", Fraction(-1)),), Fraction(1))
    return _power(unit, Fraction(-1))


_PER: Final = "|".join(lexicon.per_words for lexicon in LEXICONS.values())
_PER_RE: Final = re.compile(rf" ?/ ?| (?:{_PER}) ")
_ROOT_RE: Final = re.compile(r"√ ?(?:\((?P<inner>[A-Za-z]+)\)|(?P<bare>[A-Za-z]+))")


def _read_denominator(text: str, start: int) -> _Read | None:
    if text[start : start + 1] == "(":
        inner = _read_product(text, start + 1, in_parentheses=True)
        if inner is None or text[inner.end : inner.end + 1] != ")":
            return None
        return _Read(inner.unit, inner.end + 1)
    if root := _ROOT_RE.match(text, start):
        symbol = _SYMBOLS.get(root["inner"] or root["bare"])
        unit = None if symbol is None else _power(_ATOMS[symbol], Fraction(1, 2))
        return None if unit is None else _Read(unit, root.end())
    return _read_atom(text, start)


def read_unit(text: str, start: int) -> tuple[TextUnit, int] | None:
    """Read the unit at ``text[start:]`` and return it with the place where it ends.

    ``None`` when no unit stands there or only a part of it can be read. ``text`` is the
    plain form of :func:`mrfoundry.assistant.shown_text.shown_text`.
    """
    read = _read_product(text, start)
    if read is None:
        return None
    unit, end = read.unit, read.end
    if per := _PER_RE.match(text, end):
        denominator = _read_denominator(text, per.end())
        if denominator is not None:
            inverse = _inverse(denominator.unit)
            if inverse is None or unit.is_percent:
                return None
            unit, end = _product(unit, inverse), denominator.end
            if _PER_RE.match(text, end) and "/" in text[end : end + 2]:
                return None  # W/m/K: not one meaning
        elif "/" in per[0]:
            return None
    if re.match(rf"-(?:{_LETTER}{{1,2}})\b", text[end : end + 4]):
        return None  # "N-m": a unit joined with a hyphen
    return unit, end
