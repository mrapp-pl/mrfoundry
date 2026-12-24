"""Types of the word lists of the number check, and the kinds of quantities they name."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

__all__ = [
    "GENERIC_KINDS",
    "KINDS",
    "OBJECT_LOG_NAMES",
    "QUALIFIER_LOG_NAMES",
    "Kind",
    "Lexicon",
    "NumberWord",
    "ObjectWord",
    "QuantityWord",
    "UnitPhrase",
    "words",
]


def words(pattern: str) -> re.Pattern[str]:
    """Return ``pattern`` compiled for whole words, upper and lower case alike."""
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class UnitPhrase:
    """Words for a unit, e.g. ``square millimeters``."""

    pattern: re.Pattern[str]
    unit: str
    """Name of the unit in :mod:`mrfoundry.assistant.text_units`."""
    exponent: int = 1


@dataclass(frozen=True, slots=True)
class NumberWord:
    """A number word: ``twenty`` is 20 with the role ``ten``."""

    value: int
    role: Literal["unit", "teen", "ten", "hundred", "scale"]


@dataclass(frozen=True, slots=True)
class QuantityWord:
    """Words that name a quantity."""

    pattern: re.Pattern[str]
    kind: str
    """Key of :data:`KINDS` or of :data:`GENERIC_KINDS`."""


@dataclass(frozen=True, slots=True)
class ObjectWord:
    """Words that name a part of the casting system."""

    pattern: re.Pattern[str]
    name: str
    """Key of :data:`OBJECT_LOG_NAMES`."""


@dataclass(frozen=True, slots=True)
class Kind:
    """A kind of quantity: its SI unit and how names in the call log spell it."""

    unit: str
    log_name: re.Pattern[str]


def _kind(unit: str, log_name: str) -> Kind:
    return Kind(unit, re.compile(rf"(?<![a-z])(?:{log_name})(?![a-z])"))


KINDS: Final[Mapping[str, Kind]] = {
    "modulus": _kind("m", "modulus|moduli"),
    "diameter": _kind("m", "diameters?"),
    "radius": _kind("m", "radius|radii"),
    "height": _kind("m", "heights?"),
    "head": _kind("m", "heads?"),
    "thickness": _kind("m", "thickness|walls?"),
    "width": _kind("m", "widths?"),
    "length": _kind("m", "lengths?"),
    "depth": _kind("m", "depths?"),
    "edge": _kind("m", "edges?|sides?"),
    "spacing": _kind("m", "spacing"),
    "prominence": _kind("m", "prominence"),
    "distance": _kind("m", "distances?|offset|shift|reach"),
    "level": _kind("m", "levels?"),
    "deficit": _kind("m", "deficit|inversion"),
    "volume": _kind("m3", "volumes?"),
    "area": _kind("m2", "areas?|sections?"),
    "mass": _kind("kg", "mass|masses|weight"),
    "density": _kind("kg/m3", "density"),
    "temperature": _kind("K", "temperatures?|liquidus|solidus"),
    "superheat": _kind("K", "superheat|undercooling|[a-z_]*difference"),
    "velocity": _kind("m/s", "velocity|velocities|speed"),
    "flow": _kind("m3/s", "flows?"),
    "pour_rate": _kind("kg/s", "pour_rate|mass_flow"),
    "pour_time": _kind("s", "pour(?:ing)?_time|fill(?:ing)?_time"),
    "solidification_time": _kind("s", "solidification_times?"),
    "latent_heat": _kind("J/kg", "latent_heat"),
    "heat_capacity": _kind("J/(kg*K)", "(?:specific_)?heat(?:_capacity)?"),
    "conductivity": _kind("W/(m*K)", "(?:thermal_)?conductivity"),
    "pour_coefficient": _kind("s/kg^0.5", "coefficient"),
    "angle": _kind("rad", "angle|draft"),
    "margin": _kind("1", "margin"),
    "efficiency": _kind("1", "efficiency"),
    "yield": _kind("1", "yield"),
    "shrinkage": _kind("1", "shrinkage"),
    "loss_coefficient": _kind("1", "loss_coefficient"),
    "extension_factor": _kind("1", "(?:modulus_)?extension_factor|mef"),
    "ratio": _kind("1", "ratio|height_to_diameter"),
    "fraction": _kind("1", "fractions?|share"),
}
"""The quantities the number check can tell apart, with their names in the call log."""

GENERIC_KINDS: Final[Mapping[str, frozenset[str]]] = {
    "time": frozenset({"pour_time", "solidification_time"}),
    "size": frozenset(
        {"diameter", "radius", "height", "thickness", "width", "length", "depth", "edge"}
    ),
}
"""Words that name one of several kinds: the kinds they can mean."""

OBJECT_LOG_NAMES: Final[Mapping[str, re.Pattern[str]]] = {
    name: re.compile(rf"(?<![a-z])(?:{pattern})(?![a-z])")
    for name, pattern in {
        "riser": "risers?",
        "neck": "necks?",
        "choke": "choke",
        "sprue": "sprue",
        "runner": "runners?",
        "ingate": "ingates?",
        "hot_spot": "hot_spots?",
        "zone": "zones?|fed",
        "casting": "castings?",
        "mold": "molds?",
        "filter": "filters?",
        "chill": "chills?",
        "core": "cores?",
        "analysis": "analysis|analyses",
    }.items()
}
"""The parts the number check can tell apart, with their names in the call log."""

QUALIFIER_LOG_NAMES: Final[Mapping[str, re.Pattern[str]]] = {
    name: re.compile(rf"(?<![a-z])(?:{pattern})(?![a-z])")
    for name, pattern in {
        "required": "required",
        "available": "available",
        "top": "top",
        "bottom": "bottom",
        "total": "total",
        "minimum": "minimum|min",
        "maximum": "maximum|max|peak",
        "limit": "[a-z_]*limits?|threshold|max(?:imum)?|min(?:imum)?",
    }.items()
}
"""Words that tell two quantities of one kind apart, e.g. the required and the available."""


@dataclass(frozen=True, slots=True)
class Lexicon:
    """The words of one language. A ``str`` field is a regular expression of alternatives."""

    units: tuple[UnitPhrase, ...]
    number_words: Mapping[str, NumberWord]
    one: str
    """Words for 1 that are also pronouns; they count only before a unit or a part."""
    number_joiner: str
    """Joins the parts of one number word: ``one hundred and five``."""
    decimal_words: str
    """The word for the decimal sign: ``four point five``."""
    and_a_half: str
    scales: Mapping[str, int]
    """Words that multiply the digits before them: ``1.2 thousand``."""
    minus: str
    relative: str
    """Words that state a ratio of two values: ``half``, ``twice``."""
    relative_after: str
    """Words that make the number before them a comparison: ``15 % more``, ``3-fold``."""
    ordinal_fractions: str
    """Ordinals that make a fraction with the number word before them: ``two thirds``."""
    vague: str
    """Words for an unknown count of tens or hundreds."""
    connectors: str
    """Words between the numbers of a range or a list."""
    months: Mapping[str, int]
    label_nouns: str
    """Nouns whose number is a label of the text itself: ``step 2``, ``table 1``."""
    count_nouns: str
    """Nouns that count parts of the text itself: ``two options``."""
    label_signs: str
    """Words between a noun and its number: ``zone no. 2``."""
    ordinals: Mapping[str, int]
    below: str
    """Words that put the value below the number after them."""
    above: str
    copula: str
    """Words that tie a quantity directly to the number after them."""
    of_words: str
    """Words between a quantity and the part it belongs to: ``modulus of the riser``."""
    link_words: str
    """Words that link a number to a part named after it: ``12 mm in zone 1``."""
    quantities: tuple[QuantityWord, ...]
    objects: tuple[ObjectWord, ...]
    qualifiers: Mapping[str, str]
    """Words per key of :data:`QUALIFIER_LOG_NAMES`."""
    warning: str
    """Words that tell the reader about a warning."""
    calculated: str
    """Words that call a number the result of a calculation."""
    no_warning: str
    """Phrases that say that there is no warning."""
