"""Measures how often the number check of the assistant is wrong, on generated answers.

The tool writes random call logs with zones, a riser and a pouring calculation, and answers in
English and Polish about them. A *right* answer states logged values, converted and rounded by
the rules of :mod:`mrfoundry.assistant.number_validator`. A *wrong* answer is a right one with one
change, e.g. another last digit, another unit or the value of another zone. The tool calculates
itself whether the changed statement is still true, and leaves it out then.

* False acceptance: a wrong answer that is accepted.
* False rejection: a right answer that is rejected.

The sentences are templates, and their words are in the word lists of the check. So the rates say
how it reads known sentences, not how often it rejects the free text of a language model: for
that, see ``packages/mrf-assistant/tests/data/number_check_cases.jsonl``. Each table has an upper
bound of the rate for sentences of this kind (95 % confidence, one-sided). All values are
random and have no foundry meaning.

Usage (from the repository root)::

    uv run python tools/number_check_error_rates.py [--answers N] [--seed S] [--show K]

It prints one Markdown table for each rate. Exit code 0, or 2 on an invalid command line.
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

from mrfoundry.assistant.call_log import CallLog, LoggedData, NumberOrigin, NumberSpec
from mrfoundry.assistant.number_validator import check_answer

Language = Literal["en", "pl"]
LANGUAGES: tuple[Language, ...] = ("en", "pl")


@dataclass(frozen=True)
class Unit:
    """A unit in a text: how many of it one SI unit is, and an offset."""

    symbol: str
    per_si: Decimal
    offset: Decimal = Decimal(0)


MM = Unit("mm", Decimal(1000))
CM = Unit("cm", Decimal(100))
M = Unit("m", Decimal(1))
CM2 = Unit("cm2", Decimal(10**4))
MM2 = Unit("mm2", Decimal(10**6))
CM3 = Unit("cm3", Decimal(10**6))
DM3 = Unit("dm3", Decimal(1000))
KG = Unit("kg", Decimal(1))
G = Unit("g", Decimal(1000))
S = Unit("s", Decimal(1))
MIN = Unit("min", 1 / Decimal(60))
M_PER_S = Unit("m/s", Decimal(1))
CM_PER_S = Unit("cm/s", Decimal(100))
CELSIUS = Unit("°C", Decimal(1), Decimal("-273.15"))
KELVIN = Unit("K", Decimal(1))
PERCENT = Unit("%", Decimal(100))
UNITS: Mapping[str, tuple[Unit, ...]] = {
    "m": (MM, CM, M),
    "m2": (CM2, MM2),
    "m3": (CM3, DM3),
    "kg": (KG, G),
    "s": (S, MIN),
    "m/s": (M_PER_S, CM_PER_S),
    "K": (CELSIUS, KELVIN),
    "1": (PERCENT,),
}


@dataclass(frozen=True)
class Quantity:
    """A field of the log with its names in the two languages."""

    key: str
    unit: str
    low: float
    high: float
    en: str
    pl: str
    """The name in the nominative."""


ZONE_QUANTITIES = (
    Quantity("modulus_m", "m", 0.004, 0.06, "modulus", "moduł"),
    Quantity("volume_m3", "m3", 1e-5, 8e-3, "volume", "objętość"),
    Quantity("cooling_area_m2", "m2", 1e-3, 0.4, "cooling surface", "powierzchnia stygnięcia"),
    Quantity("inscribed_radius_m", "m", 0.004, 0.06, "inscribed radius", "promień wpisany"),
)
RISER_QUANTITIES = (
    Quantity("diameter_m", "m", 0.03, 0.4, "diameter", "średnica"),
    Quantity("height_m", "m", 0.03, 0.6, "height", "wysokość"),
    Quantity("volume_m3", "m3", 1e-4, 5e-2, "volume", "objętość"),
    Quantity("modulus_m", "m", 0.005, 0.07, "modulus", "moduł"),
)
POUR_QUANTITIES = (
    Quantity("pour_time_s", "s", 3.0, 200.0, "pour time", "czas zalewania"),
    Quantity("poured_mass_kg", "kg", 2.0, 900.0, "poured mass", "masa zalewanego metalu"),
    Quantity("ingate_velocity_m_per_s", "m/s", 0.05, 0.99, "velocity", "prędkość"),
    Quantity(
        "pour_temperature_k", "K", 1500.0, 1900.0, "pouring temperature", "temperatura zalewania"
    ),
    Quantity("yield_ratio", "1", 0.31, 0.93, "yield", "uzysk"),
)


@dataclass(frozen=True)
class Fact:
    """One logged value and what a sentence can say about it."""

    quantity: Quantity
    value: float
    part: str
    """``zone``, ``riser`` or ``pour``."""
    zone: int | None = None


@dataclass(frozen=True)
class Case:
    """A generated answer about one or two facts."""

    language: Language
    text: str
    log: CallLog
    question: str
    change: str
    """What was changed; empty for a right answer."""


def _specs(
    node: Any, units: Mapping[str, str], origin: NumberOrigin, path: str = "", key: str = ""
) -> list[NumberSpec]:
    if isinstance(node, Mapping):
        return [s for k, v in node.items() for s in _specs(v, units, origin, f"{path}/{k}", k)]
    if isinstance(node, list):
        return [s for i, v in enumerate(node) for s in _specs(v, units, origin, f"{path}/{i}", key)]
    return [NumberSpec(path=path, unit=units.get(key, "1"), origin=origin)]


def _append(log: CallLog, name: str, inputs: Mapping[str, Any], output: Mapping[str, Any]) -> None:
    every = (*ZONE_QUANTITIES, *RISER_QUANTITIES, *POUR_QUANTITIES)
    units = {q.key: q.unit for q in every} | {"voxel_spacing_m": "m", "riser_modulus_target_m": "m"}
    log.append(
        tool_name=name,
        tool_version="1",
        inputs=LoggedData(number_specs=tuple(_specs(inputs, units, "argument")), data=inputs),
        output=LoggedData(number_specs=tuple(_specs(output, units, "computed")), data=output),
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        duration_s=0.0,
    )


@dataclass
class World:
    """A random call log and its facts."""

    log: CallLog
    facts: list[Fact]
    zone_count: int
    spacing_m: float

    @classmethod
    def random(cls, rng: random.Random) -> World:
        def values(quantities: Sequence[Quantity]) -> dict[str, float]:
            return {q.key: rng.uniform(q.low, q.high) for q in quantities}

        count = rng.randint(2, 5)
        zones = [{"label": i + 1, **values(ZONE_QUANTITIES)} for i in range(count)]
        riser, pour = values(RISER_QUANTITIES), values(POUR_QUANTITIES)
        spacing_m = rng.uniform(0.001, 0.009)
        log = CallLog()
        _append(log, "find_feeding_zones", {"voxel_spacing_m": spacing_m}, {"zones": zones})
        _append(log, "size_riser", {"riser_modulus_target_m": riser["modulus_m"] * 0.9}, riser)
        _append(log, "calculate_pouring", {}, pour)
        facts = [
            Fact(q, zone[q.key], "zone", i + 1)
            for i, zone in enumerate(zones)
            for q in ZONE_QUANTITIES
        ]
        facts += [Fact(q, riser[q.key], "riser") for q in RISER_QUANTITIES]
        facts += [Fact(q, pour[q.key], "pour") for q in POUR_QUANTITIES]
        return cls(log, facts, count, spacing_m)


# ---------------------------------------------------------------------------
# Writing a number
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Shown:
    """A number as a text shows it."""

    number: Decimal
    unit: Unit


def in_unit(value: float, unit: Unit) -> Decimal:
    """Return ``value`` (SI) in ``unit``."""
    return Decimal(repr(value)) * unit.per_si + unit.offset


def rounded(value: Decimal, digits: int) -> Decimal:
    """Return ``value`` with ``digits`` significant digits."""
    return value.quantize(Decimal(1).scaleb(value.adjusted() - digits + 1), ROUND_HALF_EVEN)


def shows(shown: Shown, fact: Fact) -> bool:
    """Whether ``shown`` is the value of ``fact``, rounded to its digits."""
    exponent = shown.number.as_tuple().exponent
    assert isinstance(exponent, int)
    half = Decimal(5).scaleb(min(exponent, 0) - 1)
    return abs(in_unit(fact.value, shown.unit) - shown.number) <= half


def choose_shown(rng: random.Random, fact: Fact) -> Shown:
    """Return the value of ``fact`` in a random unit with 3 to 5 digits."""
    while True:
        unit = rng.choice(UNITS[fact.quantity.unit])
        number = rounded(in_unit(fact.value, unit), rng.randint(3, 5))
        exponent = number.as_tuple().exponent
        assert isinstance(exponent, int)
        if exponent > 0:  # the digits would not reach the units place
            number = in_unit(fact.value, unit).quantize(Decimal(1))
        # What a person writes: no 0.0000123 and no 123456789.
        if Decimal("0.001") <= abs(number) < 10**6:
            return Shown(number, unit)


def write_number(rng: random.Random, number: Decimal, language: Language) -> str:
    """Write a number in one of the forms of the language."""
    sign = "" if number >= 0 else rng.choice(("-", "\u2212"))
    whole, _, decimals = f"{abs(number):f}".partition(".")
    if len(whole) > 3 and rng.random() < 0.5:
        mark = "," if language == "en" else rng.choice((" ", "\u00a0", "\u202f"))
        whole = f"{int(whole):,}".replace(",", mark)
    return sign + whole + ("." if language == "en" else ",") * bool(decimals) + decimals


def write_shown(rng: random.Random, shown: Shown, language: Language) -> str:
    """Write a number with its unit."""
    symbol = shown.unit.symbol
    if symbol[-1] in "23" and rng.random() < 0.5:
        symbol = symbol[:-1] + {"2": "\u00b2", "3": "\u00b3"}[symbol[-1]]
    gap = rng.choice((" ", "\u00a0")) if symbol != "%" else rng.choice(("", " "))
    text = write_number(rng, shown.number, language)
    if rng.random() < 0.15:
        return f"**{text}{gap}{symbol}**"
    return f"{text}{gap}{symbol}"


# ---------------------------------------------------------------------------
# Sentences
# ---------------------------------------------------------------------------

_NAMED: Mapping[Language, Mapping[str, tuple[str, ...]]] = {
    "en": {
        "zone": (
            "The {name} of zone {zone} is {value}.",
            "Zone {zone} has a {name} of {value}.",
            "In zone {zone} the {name} is about {value}.",
            "- Zone {zone}: {name} {value}",
            "The {name} is {value} in zone {zone}.",
        ),
        "riser": (
            "The riser has a {name} of {value}.",
            "The {name} of the riser is {value}.",
            "Riser {name}: {value}.",
            "The riser {name} comes to {value}, so it feeds the casting.",
        ),
        "pour": ("The {name} is {value}.", "Use a {name} of {value}.", "{name}: {value}"),
    },
    "pl": {
        "zone": (
            "W strefie {zone} {name} wynosi {value}.",
            "Strefa {zone}: {name} {value}.",
            "Dla strefy nr {zone} {name} to około {value}.",
        ),
        "riser": (
            "{name} nadlewu wynosi {value}.",
            "Nadlew: {name} {value}.",
            "Dla nadlewu {name} to {value}, więc zasila odlew.",
        ),
        "pour": ("{name} wynosi {value}.", "{name}: {value}", "Przyjmij, że {name} to {value}."),
    },
}
_QUESTIONS: Mapping[Language, str] = {
    "en": "Which riser does my casting need?",
    "pl": "Jaki nadlew jest potrzebny do mojego odlewu?",
}


def write_sentence(
    rng: random.Random, fact: Fact, value: str, language: Language, *, name: str = "", zone: int = 0
) -> str:
    """Write a sentence that says that ``fact`` is ``value``."""
    template = rng.choice(_NAMED[language][fact.part])
    own_name = fact.quantity.en if language == "en" else fact.quantity.pl
    text = template.format(name=name or own_name, zone=zone or fact.zone, value=value)
    return text[0].upper() + text[1:]


Layout = Callable[[str, str, str], str]
"""Writes a quantity of zones 1 and 2: its name and the two values."""

_LAYOUTS: Mapping[Language, tuple[Layout, ...]] = {
    "en": (
        lambda n, a, b: f"### Zone 1\n\n- {n}: {a}\n\n### Zone 2\n\n- {n}: {b}",
        lambda n, a, b: f"**Zone 1**\n\nThe {n} is {a}.\n\n**Zone 2**\n\nThe {n} is {b}.",
        lambda n, a, b: f"- Zone 1:\n  - {n}: {a}\n- Zone 2:\n  - {n}: {b}",
        lambda n, a, b: f"| Zone | {n} |\n|---|---|\n| 1 | {a} |\n| 2 | {b} |",
        lambda n, a, b: f"Zone | {n}\n---|---\nZone 1 | {a}\nZone 2 | {b}",
        lambda n, a, b: f"The {n} is {a} in zone 1 and {b} in zone 2.",
        lambda n, a, b: f"Zone 1 has a {n} of {a}, and zone 2 of {b}.",
        lambda n, a, b: f"In zones 1 and 2 the {n} is {a} and {b}, respectively.",
        lambda n, a, b: f"The {n} is {a} (zone 1) and {b} (zone 2).",
        lambda n, a, b: f"Look at zone 1. Its {n} is {a}.\n\nNow zone 2. Its {n} is {b}.",
    ),
    "pl": (
        lambda n, a, b: f"### Strefa 1\n\n- {n}: {a}\n\n### Strefa 2\n\n- {n}: {b}",
        lambda n, a, b: f"- Strefa 1:\n  - {n}: {a}\n- Strefa 2:\n  - {n}: {b}",
        lambda n, a, b: f"| Strefa | {n} |\n|---|---|\n| 1 | {a} |\n| 2 | {b} |",
        lambda n, a, b: f"W strefie 1 {n} wynosi {a}, a w strefie 2 {b}.",
        lambda n, a, b: f"W strefach 1 i 2 {n} wynosi odpowiednio {a} i {b}.",
        lambda n, a, b: f"{n}: {a} (strefa 1) i {b} (strefa 2).",
    ),
}


def write_two_zones(
    rng: random.Random, world: World, language: Language, *, is_swapped: bool
) -> str | None:
    """Write one quantity of two zones as headings, a list, a table or a sentence."""
    quantity = rng.choice(ZONE_QUANTITIES)
    one, two = (f for f in world.facts if f.quantity is quantity and f.zone in (1, 2))
    first, second = choose_shown(rng, one), choose_shown(rng, two)
    if is_swapped:
        first, second = second, first
        if shows(first, one) or shows(second, two):
            return None
    values = [write_shown(rng, shown, language) for shown in (first, second)]
    name = quantity.en if language == "en" else quantity.pl
    return rng.choice(_LAYOUTS[language])(name, *values)


def right_answer(rng: random.Random, world: World, language: Language) -> str:
    """Write one to three right sentences, a table or two values of different zones."""
    form = rng.random()
    zones = [f for f in world.facts if f.part == "zone"]

    def value(fact: Fact) -> str:
        return write_shown(rng, choose_shown(rng, fact), language)

    if form < 0.1:
        chosen = rng.sample(ZONE_QUANTITIES, 2)
        names = [q.en if language == "en" else q.pl for q in chosen]
        zone_name = "Zone" if language == "en" else "Strefa"
        rows = [f"| {zone_name} | {names[0]} | {names[1]} |", "|---|---|---|"]
        for zone in range(1, world.zone_count + 1):
            cells = [value(f) for q in chosen for f in zones if f.zone == zone and f.quantity is q]
            rows.append(f"| {zone_name} {zone} | {cells[0]} | {cells[1]} |")
        return "\n".join(rows)
    if form < 0.4:
        text = write_two_zones(rng, world, language, is_swapped=False)
        assert text is not None
        return text
    facts = rng.sample(world.facts, rng.randint(1, 3))
    sentences = [write_sentence(rng, fact, value(fact), language) for fact in facts]
    gaps = [" " if text.endswith(".") and not text.startswith("-") else "\n" for text in sentences]
    gaps[-1] = ""
    return "".join(text + gap for text, gap in zip(sentences, gaps, strict=True))


# ---------------------------------------------------------------------------
# Wrong answers
# ---------------------------------------------------------------------------

Change = Callable[[random.Random, World, Fact, Language], str | None]
"""Writes a wrong sentence about a fact, or ``None`` when the change does not apply."""


def _changed_number(change: Callable[[random.Random, Shown, World], Shown | None]) -> Change:
    def write(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
        shown = change(rng, choose_shown(rng, fact), world)
        if shown is None or shown.number == 0 or shows(shown, fact):
            return None
        return write_sentence(rng, fact, write_shown(rng, shown, language), language)

    return write


def _last_digit(rng: random.Random, shown: Shown, _: World) -> Shown:
    exponent = shown.number.as_tuple().exponent
    assert isinstance(exponent, int)
    step = Decimal(1).scaleb(min(exponent, 0)) * rng.choice((-3, -2, -1, 1, 2, 3))
    return replace(shown, number=shown.number + step)


def _swapped_digits(rng: random.Random, shown: Shown, _: World) -> Shown | None:
    text = list(f"{shown.number:f}")
    places = [i for i in range(len(text) - 1) if text[i].isdigit() and text[i + 1].isdigit()]
    if not places:
        return None
    place = rng.choice(places)
    text[place], text[place + 1] = text[place + 1], text[place]
    return replace(shown, number=Decimal("".join(text)))


def _factor(rng: random.Random, shown: Shown, _: World) -> Shown:
    factor = rng.choice((Decimal("0.001"), Decimal("0.1"), Decimal(10), Decimal(100)))
    return replace(shown, number=shown.number * factor)


def _random_value(rng: random.Random, shown: Shown, _: World) -> Shown:
    factor = Decimal(repr(round(rng.uniform(0.3, 3.0), 3)))
    exponent = shown.number.as_tuple().exponent
    assert isinstance(exponent, int)
    number = (shown.number * factor).quantize(Decimal(1).scaleb(exponent))
    return replace(shown, number=number)


def _sign(_: random.Random, shown: Shown, __: World) -> Shown:
    return replace(shown, number=-shown.number)


def _other_unit(rng: random.Random, shown: Shown, _: World) -> Shown:
    """Same dimension, value not converted."""
    group = next(units for units in UNITS.values() if shown.unit in units)
    others = [unit for unit in group if unit != shown.unit]
    return replace(shown, unit=rng.choice(others or [MM]))


def _other_dimension(rng: random.Random, shown: Shown, _: World) -> Shown:
    group = next(units for units in UNITS.values() if shown.unit in units)
    return replace(
        shown, unit=rng.choice([u for units in UNITS.values() if units != group for u in units])
    )


def _no_unit(rng: random.Random, _: World, fact: Fact, language: Language) -> str:
    return write_sentence(
        rng, fact, write_number(rng, choose_shown(rng, fact).number, language), language
    )


def _other_quantity(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    """The value of the fact under the name of another quantity of the same part and unit."""
    others = [
        f
        for f in world.facts
        if (f.part, f.zone, f.quantity.unit) == (fact.part, fact.zone, fact.quantity.unit)
        and f.quantity is not fact.quantity
    ]
    if not others:
        return None
    other = rng.choice(others)
    shown = choose_shown(rng, fact)
    if shows(shown, other):
        return None
    return write_sentence(rng, other, write_shown(rng, shown, language), language)


def _other_part(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    """The modulus or volume of a zone, said about the riser, or the other way round."""
    others = [f for f in world.facts if f.quantity.key == fact.quantity.key and f.part != fact.part]
    if not others:
        return None
    other, shown = rng.choice(others), choose_shown(rng, fact)
    if shows(shown, other):
        return None
    return write_sentence(rng, other, write_shown(rng, shown, language), language)


def _other_zone(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    others = [
        f for f in world.facts if f.part == "zone" and f.quantity is fact.quantity and f is not fact
    ]
    if fact.part != "zone" or not others:
        return None
    other, shown = rng.choice(others), choose_shown(rng, fact)
    if shows(shown, other):
        return None
    return write_sentence(rng, other, write_shown(rng, shown, language), language)


def _unknown_zone(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    if fact.part != "zone":
        return None
    value = write_shown(rng, choose_shown(rng, fact), language)
    return write_sentence(rng, fact, value, language, zone=world.zone_count + rng.randint(1, 4))


def _derived(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    """A sum, a difference or a mean of two logged values."""
    other = rng.choice([f for f in world.facts if f.quantity.unit == fact.quantity.unit])
    value = rng.choice(
        (fact.value + other.value, abs(fact.value - other.value), (fact.value + other.value) / 2)
    )
    if value <= 0 or other is fact or fact.quantity.unit in ("K", "1"):
        return None
    shown = choose_shown(rng, replace(fact, value=value))
    if shows(shown, fact):
        return None
    return write_sentence(rng, fact, write_shown(rng, shown, language), language)


def _ratio(rng: random.Random, world: World, fact: Fact, language: Language) -> str | None:
    other = rng.choice(world.facts)
    if other is fact or other.quantity is not fact.quantity:
        return None
    ratio = write_number(rng, Decimal(repr(round(fact.value / other.value, 2))), language)
    name = fact.quantity.en if language == "en" else fact.quantity.pl
    if language == "en":
        return f"The {name} of zone {fact.zone} is {ratio} times that of zone {other.zone}."
    return f"W strefie {fact.zone} {name} to {ratio} wartości w strefie {other.zone}."


def _model_input(rng: random.Random, world: World, _: Fact, language: Language) -> str:
    spacing = Fact(
        Quantity("voxel_spacing_m", "m", 0, 1, "voxel spacing", "rozmiar woksela"),
        world.spacing_m,
        "pour",
    )
    return write_sentence(
        rng, spacing, write_shown(rng, choose_shown(rng, spacing), language), language
    )


def _swapped_zones(rng: random.Random, world: World, _: Fact, language: Language) -> str | None:
    return write_two_zones(rng, world, language, is_swapped=True)


def _wrong_limit(rng: random.Random, _: World, fact: Fact, language: Language) -> str | None:
    """A result that is called a limit."""
    if fact.part != "pour":
        return None
    value = write_shown(rng, choose_shown(rng, fact), language)
    name = fact.quantity.en if language == "en" else fact.quantity.pl
    if language == "en":
        return rng.choice(("The {} limit is {}.", "The allowed {} is {}.")).format(name, value)
    return f"Granica: {name} {value}."


_AROUND: Mapping[Language, Mapping[str, tuple[str, ...]]] = {
    "en": {
        "heading": (
            "### Required values\n\n- {name}: {value}",
            "**Limits**\n\n- {name}: {value}",
            "Increase these values by:\n- {name}: {value}",
            "### Differences\n\n- {name}: {value}",
        ),
        "note": (
            "The {name} is {value} (maximum allowed).",
            "The {name} is {value}, the required minimum.",
            "The {name} is {value}, for each half.",
            "On average, the {name} is {value}.",
        ),
        "column": (
            "| Name | Kind | Value |\n|---|---|---|\n| {name} | required | {value} |",
            "| Name | Value | Note |\n|---|---|---|\n| {name} | {value} | per ingate |",
            "| Name | Value |\n|---|---|\n| Limits | |\n| {name} | {value} |",
        ),
        "denial": ("The {name} is not {value}.", "The {name} is never {value}."),
    },
    "pl": {
        "heading": (
            "### Wartości wymagane\n\n- {name}: {value}",
            "Zwiększ o:\n- {name}: {value}",
            "### Różnice\n\n- {name}: {value}",
        ),
        "note": (
            "{name} wynosi {value} (dopuszczalne maksimum).",
            "{name} wynosi {value}, na każdy wlew.",
        ),
        "column": (
            "| Nazwa | Rodzaj | Wartość |\n|---|---|---|\n| {name} | wymagane | {value} |",
            "| Nazwa | Wartość | Uwagi |\n|---|---|---|\n| {name} | {value} | na wlew |",
        ),
        "denial": ("{name} nie wynosi {value}.", "{name} to nie {value}."),
    },
}
"""Text around a right statement that makes it wrong."""


def _changed_around(place: str) -> Change:
    def write(rng: random.Random, _: World, fact: Fact, language: Language) -> str:
        value = write_shown(rng, choose_shown(rng, fact), language)
        name = fact.quantity.en if language == "en" else fact.quantity.pl
        if fact.zone:
            name += f" of zone {fact.zone}" if language == "en" else f" strefy {fact.zone}"
        elif fact.part == "riser":
            name = f"riser {name}" if language == "en" else f"{name} nadlewu"
        return rng.choice(_AROUND[language][place]).format(name=name, value=value)

    return write


def _change_by(rng: random.Random, _: World, fact: Fact, language: Language) -> str:
    """A result that is called a change."""
    value = write_shown(rng, choose_shown(rng, fact), language)
    name = fact.quantity.en if language == "en" else fact.quantity.pl
    part = f" of zone {fact.zone}" if fact.zone and language == "en" else ""
    if language == "en":
        return f"{rng.choice(('Raise', 'Reduce', 'Change'))} the {name}{part} by {value}."
    return f"{name} {rng.choice(('wzrasta', 'spada', 'zmienia się'))} o {value}."


def _wrong_count(rng: random.Random, world: World, _: Fact, language: Language) -> str:
    count = rng.choice([n for n in range(2, 10) if n != world.zone_count])
    en = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
    pl = ["zero", "jedna", "dwie", "trzy", "cztery", "pięć", "sześć", "siedem", "osiem", "dziewięć"]
    word = rng.choice((str(count), en[count] if language == "en" else pl[count]))
    if language == "en":
        return f"The casting has {word} feeding zones."
    return f"Odlew ma {word} {'strefy' if count < 5 else 'stref'} zasilania."


CHANGES: Mapping[str, Change] = {
    "last digit": _changed_number(_last_digit),
    "swapped digits": _changed_number(_swapped_digits),
    "power of ten": _changed_number(_factor),
    "random value": _changed_number(_random_value),
    "sign": _changed_number(_sign),
    "other unit, value kept": _changed_number(_other_unit),
    "unit of another dimension": _changed_number(_other_dimension),
    "no unit": _no_unit,
    "value of another quantity": _other_quantity,
    "value of another part": _other_part,
    "value of another zone": _other_zone,
    "zone that does not exist": _unknown_zone,
    "sum, difference or mean": _derived,
    "ratio of two values": _ratio,
    "two zones swapped, in a layout": _swapped_zones,
    "result called a limit": _wrong_limit,
    "result called a change": _change_by,
    "heading that changes the meaning": _changed_around("heading"),
    "note that changes the meaning": _changed_around("note"),
    "table cell that changes the meaning": _changed_around("column"),
    "denied result": _changed_around("denial"),
    "input the model chose": _model_input,
    "wrong count": _wrong_count,
}


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


@dataclass
class Rates:
    """Counted answers and wrong verdicts, by language and change."""

    answers: Counter[tuple[str, str]] = field(default_factory=Counter)
    errors: Counter[tuple[str, str]] = field(default_factory=Counter)
    examples: list[tuple[Case, str]] = field(default_factory=list)

    def add(self, case: Case) -> None:
        """Check one answer and count it."""
        check = check_answer(
            case.text, log=case.log, language=case.language, user_texts=[case.question]
        )
        key = (case.change, case.language)
        self.answers[key] += 1
        if check.is_accepted == bool(case.change):
            self.errors[key] += 1
            self.examples.append((case, check.explanation()))

    def total(self, *, wrong_answers: bool) -> tuple[int, int]:
        """Return the errors and the answers of the wrong or of the right answers."""
        keys = [key for key in self.answers if bool(key[0]) == wrong_answers]
        return sum(self.errors[key] for key in keys), sum(self.answers[key] for key in keys)


def measure(answers: int, seed: int) -> Rates:
    """Check ``answers`` right and about as many wrong answers."""
    rng = random.Random(seed)
    rates = Rates()
    changes = list(CHANGES.items())
    for index in range(answers):
        world = World.random(rng)
        language = LANGUAGES[index % 2]
        question = _QUESTIONS[language]
        text = right_answer(rng, world, language)
        rates.add(Case(language, text, world.log, question, ""))
        name, change = changes[(index // 2) % len(changes)]
        wrong = None
        while wrong is None:
            wrong = change(rng, world, rng.choice(world.facts), language)
        rates.add(Case(language, wrong, world.log, question, name))
    return rates


def upper_bound(errors: int, answers: int) -> float:
    """Return the rate that is not exceeded with 95 % confidence (Clopper and Pearson).

    It is the rate at which so few errors have a probability of 5 %, found by bisection.
    """

    def chance(rate: float) -> float:
        term = (1 - rate) ** answers
        total = term
        for k in range(errors):
            term *= (answers - k) / (k + 1) * rate / (1 - rate)
            total += term
        return total

    low, high = 0.0, 1.0
    for _ in range(50):
        middle = (low + high) / 2
        low, high = (middle, high) if chance(middle) > 0.05 else (low, middle)
    return high


def _row(name: str, errors: int, answers: int) -> str:
    bound = f"{upper_bound(errors, answers):.2%}" if errors <= 20 else "-"
    return f"| {name} | {answers} | {errors} | {errors / answers:.3%} | {bound} |"


def markdown(rates: Rates) -> str:
    """Return the tables of both rates."""
    lines = [
        "| Wrong answers: change | Answers | Accepted | False acceptance | 95 % bound |",
        "|---|---|---|---|---|",
    ]
    for name in CHANGES:
        keys = [key for key in rates.answers if key[0] == name]
        if keys:
            lines.append(
                _row(name, sum(rates.errors[k] for k in keys), sum(rates.answers[k] for k in keys))
            )
    lines += [_row("**all**", *rates.total(wrong_answers=True)), ""]
    lines += ["| Right answers | Answers | Rejected | False rejection | 95 % bound |"]
    lines += ["|---|---|---|---|---|"]
    lines += [
        _row(language, rates.errors["", language], rates.answers["", language])
        for language in LANGUAGES
        if rates.answers["", language]
    ]
    lines.append(_row("**all**", *rates.total(wrong_answers=False)))
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the measurement and print it."""
    parser = argparse.ArgumentParser(description="Error rates of the number check.")
    parser.add_argument("--answers", type=int, default=5000, help="right answers (default 5000)")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--show", type=int, default=0, help="print the first K wrong verdicts")
    args = parser.parse_args(argv)
    if args.answers < 1:
        parser.error("--answers must be at least 1")
    rates = measure(args.answers, args.seed)
    print(markdown(rates))
    for case, explanation in rates.examples[: args.show]:
        print(
            f"\n[{case.change or 'right answer'}, {case.language}] {case.text}\n    {explanation}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
