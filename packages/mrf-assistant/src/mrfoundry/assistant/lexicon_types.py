"""Types of the word lists of the number check, and the kinds of quantities they name."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

__all__ = [
    "GENERIC_KINDS",
    "IMPLIED_MARKS",
    "KINDS",
    "MARK_TOKENS",
    "OBJECT_LOG_NAMES",
    "OPTIONAL_MARKS",
    "WEAK_MARKS",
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
    "extent": _kind("m", "extents?"),
    "spacing": _kind("m", "spacing"),
    "prominence": _kind("m", "prominence"),
    "distance": _kind("m", "distances?|offset|shift|reach"),
    "level": _kind("m", "levels?"),
    "deficit": _kind("m", "deficit|inversion"),
    "volume": _kind("m3", "volumes?"),
    "area": _kind("m2", "areas?|sections?"),
    "mass": _kind("kg", "mass|masses|weight"),
    "density": _kind("kg/m3", "density"),
    "temperature": _kind("K", "temperatures?"),
    "superheat": _kind("K", "superheat|undercooling|[a-z_]*difference"),
    "velocity": _kind("m/s", "velocity|velocities|speed"),
    "flow": _kind("m3/s", "flows?"),
    "mass_flow": _kind("kg/s", "rates?|flows?"),
    "factor": _kind("1", "factors?|coefficients?"),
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
    "slenderness": _kind("1", "height_to_diameter(?:_ratio)?"),
    "ratio": _kind("1", "ratio"),
    "fraction": _kind("1", "fractions?|share"),
}
"""The quantities the number check can tell apart, with their names in the call log."""

GENERIC_KINDS: Final[Mapping[str, frozenset[str]]] = {
    "any_flow": frozenset({"flow", "mass_flow"}),
    "time": frozenset({"pour_time", "solidification_time"}),
    "size": frozenset(
        {"diameter", "radius", "height", "thickness", "width", "length", "depth", "edge", "extent"}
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

FLOW_KINDS: Final = frozenset({"velocity", "flow", "mass_flow", "pour_rate"})
"""Quantities of moving metal. A riser has none, so "The velocity is ..." after a sentence on the
riser starts a new subject."""

MARK_TOKENS: Final[Mapping[str, str]] = {
    "min": "minimum",
    "thinnest": "minimum",
    "max": "maximum",
    "limits": "limit",
    "threshold": "limit",
    "gross": "total",
    "poured": "pour",
    "pouring": "pour",
    "maxima": "maximum",
    "triangles": "triangle",
    "voxels": "voxel",
}
"""Words in the names of logged numbers that mean another key of :attr:`Lexicon.marks`. Every
other word in a name is its own mark: ``cooling_area_m2`` has the mark "cooling"."""

WEAK_MARKS: Final = frozenset(
    {"above", "exceeds", "gate", "liquid", "metal", "plane", "reference", "solid", "surface"}
)
"""Marks whose words are common in other meanings. They can name a value but exclude none."""

IMPLIED_MARKS: Final[Mapping[str, frozenset[str]]] = {
    "pour": frozenset({"total"}),
    "total": frozenset({"pour"}),
}
"""Marks an answer may use for a value with another one: the poured mass is a total."""

QUALIFIERS: Final = frozenset(
    {
        "available",
        "average",
        "difference",
        "limit",
        "maximum",
        "minimum",
        "peak",
        "required",
        "share",
        "total",
        "uncertainty",
    }
)
"""Marks that change every value under them. They also count in the words that only surround a
number: a heading ("Required values"), a note in brackets, another cell of the table row."""

OPTIONAL_MARKS: Final = frozenset(
    {
        "voxel",
        "reference",
        "mean",
        "manual",
        "surface",
        "estimated",
        "given",
        "snapped",
        "metal",
        "loss",
    }
)
"""Marks an answer may leave out as long as no other value of the same result fits as well."""


@dataclass(frozen=True, slots=True)
class Lexicon:
    """The words of one language. A ``str`` field is a regular expression of alternatives."""

    units: tuple[UnitPhrase, ...]
    number_words: Mapping[str, NumberWord]
    both: str
    """Words for two of two, which stand for the parts themselves without a noun."""
    and_words: str
    """Words between the last two items of a list."""
    to_words: str
    """The word between the two ends of a range: ``zones 1 to 3``."""
    per_words: str
    """The word before the lower unit of a ratio: ``meters per second``."""
    one: str
    """Words for 1 that are also pronouns; they count only before a unit or a part."""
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
    before_unit: str
    """Words before a unit that is only named: ``in mm``."""
    unit_header: str
    """Headers of a table column with units."""
    single_units: str
    """Words for one of a unit without a number: ``an hour``."""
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
    abbreviations: str
    """Words with a point that ends no sentence. "min." is handled by the reader."""
    be_words: str
    gives_words: str
    """Words right before a value: ``the ratio is one``."""
    quantity_link: str
    """Words between a number and its quantity: ``12 mm in diameter``."""
    number_of: str
    """Words before a counted part: ``number of zones``."""
    count_of: str
    """Words after a counted part: ``zone count``."""
    copula: str
    """Words that tie a quantity directly to the number after them."""
    of_words: str
    """Words between a quantity and the part it belongs to: ``modulus of the riser``."""
    quantities: tuple[QuantityWord, ...]
    objects: tuple[ObjectWord, ...]
    marks: Mapping[str, str]
    """Words that tell two quantities of one kind apart, e.g. the required and the available.
    A key is a word in the names of logged numbers (:data:`MARK_TOKENS`). A key that is in no
    name, such as "average", marks a value that no tool returned."""
    splitters: str
    """Words that separate what belongs to the number before them and to the one after."""
    clause_starts: str
    """Words after a number that start a clause of their own: ``because``."""
    conclusions: str
    """Words that start a clause with a reason or a result: ``so it needs no riser``."""
    count_adjectives: str
    """Words between a count and its noun: ``2 separate zones``."""
    plain: str
    """Words that do not change what a number next to them means. This list is closed on
    purpose: a word that is in no list leads to a rejection."""
    attribute: str
    """Words before a number that only describes a part: ``a riser with a height of 5 cm``."""
    before_value: str
    """Verbs that are plain only right before a value: "equals" in ``the yield equals 72 %``."""
    amount: str
    """Words right before a number that make it a change or a share: Polish "o" and "po"."""
    not_labels: str
    """Words after a number that make it no label: ``ingate 3 times wider``."""
    within: str
    """Words before the two ends of a range."""
    warning: str
    """Words that announce a warning."""
    flaws: str
    """Words for what is wrong. They are known only in a sentence that warns."""
    conditions: str
    """Words that say when a tool would warn, not that it did."""
    outside: str
    """Phrases that say that a value is outside a range or has no source. They warn as well."""
    inside: str
    """Phrases that say that a value is inside its range."""
    by_user: str
    """Words for what the user gave: ``your``, ``you said``."""
    but: str
    """Words that start a contrast: ``but``."""
    calculated: str
    """Words that call a number the result of a calculation."""
    negation: str
    """Words that turn a warning into its opposite."""
