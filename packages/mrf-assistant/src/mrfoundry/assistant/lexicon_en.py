"""English words of the number check (:mod:`mrfoundry.assistant.lexicon`)."""

from typing import Final

from mrfoundry.assistant.lexicon_types import (
    Lexicon,
    NumberWord,
    ObjectWord,
    QuantityWord,
    UnitPhrase,
    words,
)


def _words_of(*lines: str) -> list[str]:
    return " ".join(lines).split()


_LENGTHS: Final = {
    "mm": r"millimet(?:er|re)s?",
    "cm": r"centimet(?:er|re)s?",
    "dm": r"decimet(?:er|re)s?",
    "m": r"met(?:er|re)s?",
    "inch": r"inch(?:es)?",
}
_LENGTH_SYMBOLS: Final = {"mm": "mm", "cm": "cm", "dm": "dm", "m": "m", "inch": "in"}

_UNITS: Final = (
    *(
        UnitPhrase(words(rf"{power}[ -](?:{name}|{_LENGTH_SYMBOLS[unit]})"), unit, exponent)
        for power, exponent in (("square", 2), ("cubic", 3))
        for unit, name in _LENGTHS.items()
    ),
    *(UnitPhrase(words(name), unit) for unit, name in _LENGTHS.items()),
    UnitPhrase(words(r"kilograms?|kilogrammes?|kilos?"), "kg"),
    UnitPhrase(words(r"grams?|grammes?"), "g"),
    UnitPhrase(words(r"tonn?es?|metric tons?"), "t"),
    UnitPhrase(words(r"seconds?|secs?"), "s"),
    UnitPhrase(words(r"minutes?|mins"), "min"),
    UnitPhrase(words(r"hours?|hrs?"), "h"),
    UnitPhrase(words(r"lit(?:er|re)s?"), "l"),
    UnitPhrase(words(r"kelvins?"), "K"),
    UnitPhrase(words(r"(?:deg(?:rees?)?\.? ?)(?:C|Celsius|centigrade)"), "degC"),
    UnitPhrase(words(r"degrees?|deg"), "deg"),
    UnitPhrase(words(r"radians?"), "rad"),
    UnitPhrase(words(r"(?:per ?cent|percent)(?!age)"), "percent"),
)


def _number_words() -> dict[str, NumberWord]:
    units = ["zero", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
    teens = _words_of(
        "ten eleven twelve thirteen fourteen fifteen sixteen",
        "seventeen eighteen nineteen",
    )
    tens = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
    values = {"one": NumberWord(1, "unit")}
    values |= {
        word: NumberWord(value, "unit")
        for word, value in zip(units, (0, *range(2, 10)), strict=True)
    }
    values |= {word: NumberWord(value, "teen") for value, word in enumerate(teens, 10)}
    values |= {word: NumberWord(10 * value, "ten") for value, word in enumerate(tens, 2)}
    values["hundred"] = NumberWord(100, "scale")
    values["thousand"] = NumberWord(1000, "scale")
    values["million"] = NumberWord(10**6, "scale")
    return values


_QUANTITIES: Final = {
    "extension_factor": r"modulus extension factors?|MEF",
    "modulus": r"modul(?:us|i)",
    "diameter": r"diameters?|dia\.?",
    "radius": r"radius|radii",
    "height": r"heights?|high|tall",
    "head": r"heads?",
    "thickness": r"thickness(?:es)?|thick|walls?",
    "width": r"widths?|wide",
    "length": r"lengths?|long",
    "depth": r"depths?|deep",
    "edge": r"edges?|sides?",
    "spacing": r"spacing|voxel size",
    "prominence": r"prominences?",
    "distance": r"distances?|offsets?|shift|reach",
    "level": r"levels?",
    "deficit": r"deficits?|inversion",
    "volume": r"volumes?",
    "area": r"areas?|surfaces?|cross[- ]sections?",
    "mass": r"mass(?:es)?|weigh(?:s|t|ts|ing|ed)?",
    "density": r"densit(?:y|ies)",
    "superheat": r"superheat|undercooling|temperature difference",
    "temperature": r"temperatures?|liquidus|solidus",
    "pour_rate": r"pour(?:ing)? rates?|mass flow(?: rate)?",
    "flow": r"(?:volume )?flows?(?: rates?)?",
    "velocity": r"velocit(?:y|ies)|speeds?",
    "pour_time": r"(?:pour|fill)(?:ing)?[- ]times?",
    "solidification_time": (
        r"solidification[- ]times?|solidif(?:y|ies|ied)|freez(?:es|ing)(?: time)?"
    ),
    "latent_heat": r"latent heat",
    "heat_capacity": r"(?:specific )?heat(?: capacity)?",
    "conductivity": r"(?:thermal )?conductivity",
    "loss_coefficient": r"loss coefficients?",
    "pour_coefficient": r"(?:pour(?:ing)? time )?coefficients?",
    "angle": r"angles?|draft",
    "margin": r"margins?|safety factors?",
    "efficiency": r"efficienc(?:y|ies)",
    "yield": r"yields?",
    "shrinkage": r"shrinkage",
    "ratio": r"ratios?",
    "fraction": r"fractions?|shares?",
    "time": r"times?|durations?|lasts|takes",
    "size": (
        r"sizes?|dimensions?|cubes?|plates?|blocks?|bars?|cylinders?|spheres?|balls?|box(?:es)?"
    ),
}

_OBJECTS: Final = {
    "riser": r"risers?|feeders?",
    "neck": r"necks?",
    "choke": r"chokes?",
    "sprue": r"sprues?",
    "runner": r"runners?",
    "ingate": r"ingates?|gates?",
    "hot_spot": r"hot[- ]?spots?",
    "zone": r"(?:feeding )?zones?",
    "casting": r"castings?",
    "mold": r"mou?lds?",
    "filter": r"filters?",
    "chill": r"chills?",
    "core": r"cores?",
    "analysis": r"analys[ei]s",
}

_MONTHS: Final = _words_of(
    "january february march april may june",
    "july august september october november december",
)

_ORDINALS: Final = _words_of("first second third fourth fifth", "sixth seventh eighth ninth tenth")

LEXICON: Final = Lexicon(
    units=_UNITS,
    number_words=_number_words(),
    one="one",
    number_joiner="and",
    decimal_words="point",
    and_a_half="and a half",
    scales={"hundred": 100, "thousand": 1000, "million": 10**6},
    minus="minus|negative",
    relative=(
        r"half|halves|halved|halving|quarters?|twice|thrice|triple[ds]?|quadruple[ds]?|tenfold|"
        r"(?<!-)doubl(?:e(?!-)(?! check)[ds]?|ing)|(?:an )?order of magnitude|orders of magnitude"
    ),
    relative_after=(
        r"-?fold|(?:percentage )?points?|more|less|higher|lower|greater|smaller|larger|"
        r"bigger|longer|shorter|faster|slower|thicker|thinner|heavier|lighter"
    ),
    ordinal_fractions=r"thirds?|fourths?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?",
    vague=r"dozens?|tens|hundreds|thousands|millions",
    connectors=r"to|and|or|by|through|versus|vs\.?",
    months={
        **{month: number for number, month in enumerate(_MONTHS, 1)},
        **{month[:3]: number for number, month in enumerate(_MONTHS, 1)},
    },
    label_nouns=r"steps?|options?|tables?|figures?|questions?|variants?|scenarios?",
    count_nouns=r"steps?|options?|ways?|reasons?|questions?|variants?|alternatives?|things",
    label_signs=r"no\.?|nr\.?|number|#",
    ordinals={word: number for number, word in enumerate(_ORDINALS, 1)},
    below=r"less than|below|under|at most|up to|smaller than|lower than|no more than|not more than",
    above=(
        r"more than|above|over|at least|greater than|higher than|larger than|exceeds|no less than"
    ),
    copula=(
        r"is|are|was|equals?|of|about|approximately|approx\.?|around|roughly|exactly|only|just|"
        r"reaches|comes to|amounts to|has|have|a|an|the|at|nearly|almost|value"
    ),
    of_words=r"of|for|in|at|the|a|an|this|that|each|by|from",
    link_words=r"in|for|at|of|on|by|the|is the|modulus|value",
    quantities=tuple(QuantityWord(words(text), kind) for kind, text in _QUANTITIES.items()),
    objects=tuple(ObjectWord(words(text), name) for name, text in _OBJECTS.items()),
    qualifiers={
        "required": r"required|requires|needed|needs|necessary",
        "available": r"available",
        "top": r"top",
        "bottom": r"bottom",
        "total": r"total|overall",
        "minimum": r"minimum|smallest|least",
        "maximum": r"maximum|largest|greatest|highest|peak",
        "limit": r"limits?|thresholds?|validity range",
    },
    warning=(
        r"warnings?|warns?|caution|outside|out of range|beyond|exceed(?:s|ed|ing)?|too (?:high|"
        r"low|large|small|fast)|unverified|not verified|low confidence|without (?:a )?"
        r"(?:verified )?source|no (?:verified )?source|not valid"
    ),
    calculated=r"calculat\w+|comput(?:e|es|ed|ation)|results? (?:is|are|in|of)",
    no_warning=(
        r"(?:no|without(?: any)?|zero|not any|free of|does not (?:carry|have|give)(?: any| a)?|"
        r"never) (?:\w+ )?warnings?|no reason (?:for|to) \w+|not (?:outside|beyond|exceed\w*)|"
        r"ignore (?:\w+ )?warnings?"
    ),
)
