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
    UnitPhrase(words(r"ton(?:ne)?s?|metric tons?"), "t"),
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
    values["both"] = values["pair"] = NumberWord(2, "teen")
    values["hundred"] = NumberWord(100, "scale")
    values["thousand"] = NumberWord(1000, "scale")
    values["million"] = NumberWord(10**6, "scale")
    return values


_QUANTITIES: Final = {
    "extension_factor": r"modulus extension factors?|MEF",
    "modulus": r"(?-i:M)(?= ?=)|modul(?:us|i)",
    "diameter": r"(?-i:D)(?= ?=)|diameters?|dia\.?",
    "radius": r"radius|radii",
    "height": r"(?-i:H)(?= ?=)|(?<!at a )(?<!at )heights?|high|tall",
    "head": r"heads?",
    "thickness": r"thickness(?:es)?|thick|walls?",
    "width": r"widths?|wide",
    "length": r"lengths?|long",
    "depth": r"depths?|deep",
    "edge": r"edges?|sides?",
    "extent": r"extents?|bounding box",
    "spacing": r"voxel spacings?|spacing|voxel size",
    "prominence": r"prominences?",
    "distance": r"distances?|offsets?|shift|reach",
    "level": r"levels?|at (?:a )?height",
    "deficit": r"deficits?|inversion",
    "volume": r"(?-i:V)(?= ?=)|volumes?",
    "area": r"(?-i:A)(?= ?=)|areas?|surfaces?|cross[- ]sections?",
    "mass": r"mass(?:es)?|weigh(?:s|t|ts|ing|ed)?|heavy",
    "density": r"densit(?:y|ies)",
    "superheat": r"superheat|undercooling|temperature difference",
    "temperature": r"temperatures?|liquidus|solidus",
    "slenderness": r"height[- ]to[- ]diameter(?: ratio)?|h/d(?: ratio)?|slenderness",
    "pour_rate": r"pour(?:ing)? rates?|mass flow(?: rate)?",
    "any_flow": r"flows?(?: rates?)?",
    "flow": r"volum(?:e|etric) flows?(?: rates?)?",
    "mass_flow": r"rates?|mass flows?(?: rates?)?",
    "factor": r"factors?|coefficients?",
    "velocity": r"velocit(?:y|ies)|speeds?",
    "pour_time": r"(?:fill|pour)(?:ing)? takes|fills the mou?ld in|mou?ld fills in|"
    r"(?:pour|fill)(?:ing)?[- ]times?",
    "solidification_time": (
        r"solidification[- ]times?|solidif(?:y|ies|ied)|freez(?:es|ing)(?: time)?"
    ),
    "latent_heat": r"latent heat",
    "heat_capacity": r"(?:specific )?heat(?: capacity)?",
    "conductivity": r"(?:thermal )?conductivity",
    "loss_coefficient": r"loss coefficients?",
    "pour_coefficient": r"(?:pour(?:ing)? time )?coefficients?",
    "angle": r"angles?|draft",
    "margin": r"(?:safety )?margins?",
    "efficiency": r"efficienc(?:y|ies)",
    "yield": r"yield",
    "shrinkage": r"shrinkage",
    "ratio": r"ratios?",
    "fraction": r"fractions?|shares?",
    "time": r"times?|durations?|lasts|takes",
    "size": (r"sizes?|dimensions?|cubes?|plates?|blocks?|bars?|cylinders?|balls?|box(?:es)?"),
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
    "mold": r"(?<!enters the )(?<!into the )mou?lds?",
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
    both=r"both",
    and_words=r"and|or",
    to_words=r"to",
    per_words=r"per",
    one="one",
    decimal_words="point",
    and_a_half="and a half",
    scales={"hundred": 100, "thousand": 1000, "million": 10**6},
    minus="minus|negative",
    relative=(
        r"half|halves|halved|halving|quarters?|twice|thrice|triple[ds]?|quadruple[ds]?|"
        r"quintuple[ds]?|sextuple[ds]?|(?!manifold|unfold|scaffold|blindfold)[a-z]+fold|unity|nil|"
        r"(?<!-)doubl(?:e(?!-)(?! check)[ds]?|ing)|(?:an )?order of magnitude|orders of magnitude"
    ),
    relative_after=(
        r"times|-?fold|(?:percentage )?points?|more|less|higher|lower|greater|smaller|larger|"
        r"bigger|longer|shorter|faster|slower|thicker|thinner|heavier|lighter"
    ),
    ordinal_fractions=r"thirds?|fourths?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?",
    before_unit=(
        r"in|per|of|the|to|and|or|as|by|from|at|for|on|with|into|unit|units|a|an|is|are|"
        r"second|third|this|that|every|each|last|next|same"
    ),
    unit_header=r"units?",
    single_units=(
        r"(?:a|an|one full|half an|another|per|every|each) (?:(?:milli|centi|deci)?met(?:er|re)|"
        r"inch|foot|yard|(?:kilo)?gram|kilo|pound|ounce|tonn?e?|second(?! \w)|minute|hour|day|week|"
        r"fortnight|month|year|lit(?:er|re)|gallon|degree)|"
        r"(?:(?:milli|centi|deci)?met(?:er|re)|inch|foot|yard|(?:kilo)?gram|kilo|pound|tonn?e?|"
        r"second|minute|hour|day|week)-(?:long|high|wide|thick|deep|tall|heavy|old)"
    ),
    vague=(
        r"dozens?|handfuls?|trio|quartet|quintet|(?:for|within|in) (?:seconds|minutes|hours|"
        r"days|weeks)|tens|hundreds|thousands|millions|umpteen|"
        r"(?:a )?(?:few|couple(?: of)?|several|some|many) "
        r"(?:(?:milli|centi|deci)?met(?:er|re)s|inches|(?:kilo)?grams|kilos|ton(?:ne)?s|seconds|"
        r"minutes|hours|lit(?:er|re)s|degrees|per ?cent|mm|cm|kg|risers|zones|ingates|"
        r"hot[- ]?spots)|a couple(?: of)?"
    ),
    connectors=r"to|and|or|by|through|versus|vs\.?",
    months={
        **{month: number for number, month in enumerate(_MONTHS, 1)},
        **{month[:3]: number for number, month in enumerate(_MONTHS, 1)},
    },
    label_nouns=r"steps?|options?|tables?|figures?|questions?|variants?|scenarios?",
    count_nouns=r"steps?|options?|ways?|reasons?|questions?|variants?|alternatives?|things",
    label_signs=r"no\.?|nr\.?|number|#",
    ordinals={word: number for number, word in enumerate(_ORDINALS, 1)},
    below=(
        r"less than|below|under|at most|up to|smaller than|lower than|no more than|not more than|"
        r"shorter than|(?:does|do|must|may|should|can)(?: not|n't) exceed"
    ),
    above=(
        r"more than|above|over|at least|greater than|higher than|larger than|longer than|"
        r"exceed(?:s|ing)?|no less than|not less than|must exceed"
    ),
    abbreviations=r"approx|nr|no|dia|deg|e\.g|i\.e|vs|ca|max",
    be_words=r"is|are",
    gives_words=r"is|are|equals",
    quantity_link=r"in|of",
    number_of=r"number of",
    count_of=r"count",
    copula=(
        r"is|are|was|equals?|of|about|approximately|approx\.?|around|roughly|exactly|only|just|"
        r"reaches|comes to|amounts to|has|have|a|an|the|at|nearly|almost|value"
    ),
    of_words=r"of|for|in|at|the|a|an|this|that|each|by|from",
    quantities=tuple(QuantityWord(words(text), kind) for kind, text in _QUANTITIES.items()),
    objects=tuple(ObjectWord(words(text), name) for name, text in _OBJECTS.items()),
    marks={
        "gravity": r"acceleration (?:of|due to) gravity|gravity|gravitational(?: acceleration)?",
        "hidden": r"hidden",
        "shape": r"shape",
        "required": (
            r"required|requirements?|must exceed|must be (?=at least|above|over)|"
            r"(?:requires?|needs?)(?! to\b| (?:a|an|its own|their own|no|any|one) )|"
            r"needed|necessary|(?:must|has to|have to|had to) have"
        ),
        "available": r"available",
        "top": r"top",
        "bottom": r"bottom",
        "total": r"total|overall|gross|altogether|in all|all|together|combined|sum",
        "minimum": r"minimum|min\.?|minimal|smallest|(?<!at )least|lowest|thinnest|shortest",
        "maximum": (
            r"maximum|max\.?|maximal|largest|greatest|highest|biggest|thickest|longest|"
            r"(?<!at )most"
        ),
        "peak": r"peak",
        "average": r"average|averages?|mean|median|typical",
        "difference": r"differ\w*|change[sd]?|deviation|tolerance",
        "share": r"each|every|per|apiece|respective",
        "limit": (
            r"limits?|limited|thresholds?|bounds?|valid(?:ity|ated)?(?: range)?|allowed|allowable|"
            r"permitted|permissible|admissible|critical"
        ),
        "pour": r"pour(?:ed|ing|s)?|metal (?:mass|weight)",
        "liquidus": r"liquidus",
        "solidus": r"solidus",
        "liquid": r"liquid|melt",
        "solid": r"solid",
        "inscribed": r"inscribed",
        "cooling": r"cooling|cooled",
        "contact": r"contact",
        "unattributed": r"unattributed|unassigned",
        "voxel": r"voxels?|voxelized",
        "reference": r"reference|exact|enclosed",
        "surface": r"surface",
        "literature": r"literature|textbook",
        "effective": r"effective",
        "safety": r"safety",
        "loss": r"loss",
        "manual": r"manual(?:ly)?",
        "triangle": r"triangles?|facets?",
        "regional": r"regional|raw",
        "snap": r"snap(?:ped|ping)?|moved",
        "uncertainty": r"uncertaint(?:y|ies)",
        "gating": r"gating",
        "parting": r"parting",
        "plane": r"plane",
        "metal": r"metal",
        "gate": r"gate",
        "above": r"above",
        "filled": r"filled",
        "exceeds": r"exceeds?|exceeding|exceeded",
    },
    splitters=(
        r"and|or|while|whereas|but|with|compared|above|below|under|over|than|versus|vs\.?|from|to|"
        r"of which|i\.e\.?|that is|which"
    ),
    clause_starts=(
        r"because|since|so|which|while|whereas|but|as|and|or|if|when|where|therefore|thus|"
        r"hence|although|though|assuming|based|according|according to|than|compared"
    ),
    conclusions=r"so|therefore|hence|thus|because|since",
    count_adjectives=r"of|the|separate|different|distinct|isolated|feeding|thermal|local",
    plain=(
        # Articles, pronouns and particles.
        r"i\.e\.?|e\.g\.?|i'd|we'd|the|a|an|this|that|these|those|it|its|both|their|they|there|"
        r"here|"
        r"your|you|we|our|i|"
        r"also|then|thus|so|now|again|itself|own|respectively|please|note|"
        # Verbs that give a value.
        r"is|are|was|were|be|being|has|have|having|had|gives?|giving|given|shows?|showing|"
        r"amounts?|comes?|returns?|returned|reports?|reported|states?|"
        r"works out|found|find|finds|found to be|lists?|uses?|using|used|take|should be|"
        r"contains?|holds?|measures?|measured|corresponds?|results?|resulting|means|"
        r"must be|will be|will have|would be|ranges?|lies?|"
        # Prepositions and joining words.
        r"of|in|for|at|on|with|to|from|and|or|between|as|which|while|but|than|whereas|"
        r"connect|fills|belongs to|make sure|moves|flows|through|one|ones|therefore|hence|"
        r"because|since|when|where|if|based|according|"
        # Words about the rounding and the form of the number.
        r"about|approximately|approx\.?|roughly|around|exactly|only|just|nearly|almost|circa|"
        r"ca\.?|rounded|value|values|number|numbers|count|result|results|figure|quantity|"
        r"respective|converted|expressed|unit|units|"
        # Nouns and adjectives for simple solids and for what the tools do.
        r"part|parts|model|project|solid|body|shape|geometry|geometric|gating system|system|"
        r"tool|tools|calculation|rule|cylindrical|spherical|rectangular|side|recommended|"
        r"yields|stays?|runs?|current|currently|across|recommend|should have|"
        r"needs?|requires?|need to|consider|choose|use|fits?|"
        r"suggested|proposed|chosen|well|slightly|clearly|far|fine|good|sits?|stands?|place|put|feeds?|"
        r"fed(?: by)?|given by|followed by|(?:do|does)(?: not|n't) need|enough|sufficient|"
        r"please|treat(?: it| this)? with (?:care|caution)|verify|check|confirm|sections?|other|"
        r"comparison|enters? the mou?ld|into the mou?ld|whole|entire|single|feeding|thermal|"
        r"sphere|radius|bounding|"
        r"warning|warnings|note|answer|summary|details?|stored|open|first|last|"
        # Words of headings.
        r"overview|recommendations?|proposal|design|layout|feeding system|data|properties|"
        r"dimensions?|geometr(?:y|ical)|name|item|type"
    ),
    but=r"but|however|except|yet",
    by_user=(
        r"your(?: (?:part|casting|model))?|you (?:gave|entered|stated|asked for|specified|"
        r"mentioned|said|set|wrote)(?: that)?|(?:the|as) given|given by you"
    ),
    calculated=r"calculat\w+|comput(?:e|es|ed|ation)|results? (?:is|are|in|of)",
    attribute=r"(?:a|an|the|of|with|for|at)(?: an?| the)?(?: [\w/]+ (?:of|=))? $",
    before_value=r"equals?|equal to|reach(?:es)?|set (?:at|to)|compared (?:with|to)",
    amount=r"by",
    not_labels=(
        r"times|pcs|pieces|yards?|ft|feet|foot|inch(?:es)?|"
        r"in\.? (?:wide|high|long|thick|deep|tall|in dia|dia|across|square|by)"
    ),
    within=r"within|between|in the range(?: of| from)?|inside",
    warning=r"warnings?|warns?|caution|attention|unverified|low confidence",
    conditions=r"when|whenever|if|unless|until",
    flaws=(
        r"too|coarse|few|thin|thick|small|large|low|high|fast|slow|thinner|estimated|grid|"
        r"allows|exceeded|unreliable|uncertain|inaccurate"
    ),
    outside=(
        r"outside (?:of )?(?:the |its |their )?(?:\w+ )?(?:validity |valid )?"
        r"(?:range|limits?)(?: of (?:the|this) rule)?|out of (?:the )?(?:\w+ )?range|"
        r"not (?:within|in|inside) (?:the |its )?"
        r"(?:\w+ )?range|(?:above|exceeds?|over|beyond) (?:the |its )?(?:\w+ )?limit|"
        r"not verified|without (?:a )?(?:verified )?source|"
        r"no (?:verified )?source|not valid"
    ),
    inside=(
        r"(?<!not )(?:within|inside|in) (?:the |its |their )?(?:\w+ )?"
        r"(?:validity |valid )?(?:range|limits?)|(?<!not )valid(?! range| m)"
    ),
    negation=(
        r"no|not|none|without|never|nothing|free|zero|\w+n't|nil|nor|neither|ignored?|"
        r"irrelevant|disregard\w*|dismiss\w*|absent|lacks?|cannot|false|cleared|resolved"
    ),
)
