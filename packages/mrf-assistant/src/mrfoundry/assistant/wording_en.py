"""The English words for answers of the assistant; see :mod:`mrfoundry.assistant.wording_types`."""

from typing import Final

from mrfoundry.assistant.wording_types import PartName, Wording

ENGLISH: Final = Wording(
    decimal_mark=".",
    quantities={
        "bounds_max": "largest coordinate",
        "bounds_min": "smallest coordinate",
        "casting_height_above_gate": "height of the casting above the gate",
        "choke_area": "area of the choke",
        "choke_to_literature_choke_ratio": "ratio of the choke area to that of the literature",
        "gating_mass": "mass of the gating system",
        "gross_poured_mass": "poured mass (casting, gating system and risers)",
        "ingate_areas": "ingate area",
        "ingate_total": "total area of the ingates",
        "is_watertight": "watertight",
        "density_liquid": "density of the liquid metal",
        "density_solid": "density of the casting",
        "exceeds_velocity_limit": "velocity above its limit",
        "left_out": "no metal flows through it",
        "loss_coefficient_max": "largest valid loss coefficient",
        "loss_coefficient_min": "smallest valid loss coefficient",
        "level_above_gate": "level relative to the gate",
        "level_reached_above_gate": "level reached above the gate",
        "literature_choke_area": "area of the choke by the literature",
        "literature_effective_head": "effective head by the literature",
        "min_prominence": "smallest prominence of a hot spot",
        "min_voxels_across_wall": "voxels needed across a wall",
        "neck_radius": "radius",
        "peak_to_mean_flow_ratio": "peak-to-mean flow ratio",
        "runner": "area of the runner",
        "sprue_bottom": "area of the sprue at the bottom",
        "sprue_top_area": "area of the sprue at the top",
        "thinnest_wall": "thickness of the thinnest wall",
        "thinnest_wall_uncertainty": "uncertainty of the thinnest wall",
        "unclamped_height_above_gate": "height above the gate without a clamp",
        "voxels_across_thinnest_wall": "voxels across the thinnest wall",
        "yield_fraction": "yield",
        "yield_ratio": "yield",
    },
    parts={
        "analysis": PartName("analysis", "of analysis"),
        "casting": PartName("casting", "of the casting"),
        "entered": PartName("", ""),
        "hot_spots": PartName("hot spot", "of hot spot"),
        "ingates": PartName("ingate", "of ingate"),
        "neck": PartName("neck", "of the neck"),
        "necks": PartName("neck", "of neck"),
        "riser": PartName("riser", "of the riser"),
        "risers": PartName("riser", "of riser"),
        "sizing": PartName("", ""),
        "zone": PartName("zone", "of zone"),
        "zones": PartName("zone", "of zone"),
    },
    of_unknown_part="of {}",
    count="number of {}",
    counted={
        "hot_spots": "hot spots",
        "ingates": "ingates",
        "riser_masses_kg": "risers",
        "riser_volumes_m3": "risers",
        "zone_warnings": "messages",
        "necks": "necks",
        "risers": "risers",
        "zones": "feeding zones",
    },
    of_tool={"model_summary": "of the model"},
    yes="yes",
    no="no",
    entered="entered",
    lower_limit="lower validity limit",
    upper_limit="upper validity limit",
    see_warning="see the warning",
    outside_range="outside its validity range",
    warning="Warning",
    is_outside="{name}: {value}, validity range: {range}",
    at_least="at least {}",
    at_most="at most {}",
    between="{} to {}",
    from_question="from your question",
    run="{tool}, calculation {number}",
    number_words=(
        r"zero\w*|nil|nought|naught|ones?|two\w*|three\w*|four\w*|fif\w+|five\w*|six\w*|seven\w*|"
        r"eight\w*|nine\w*|nint\w+|ten|tens|tenth\w*|tenfold|eleven\w*|twel\w+|twent\w+|"
        r"thir(?:d|t)\w*|for(?:ty|tieth)\w*|\w+teen\w*|hundred\w*|thousand\w*|"
        r"\w*(?:m|b|tr)illion\w*|"
        r"dozens?|scores?|couple|pairs?|half|halves|halv\w+|quarter\w*|doubl\w+|twice|thrice|"
        r"tripl\w+|treble\w*|quadrupl\w+|twofold|both|single|sole|trio|duo|unity|handful\w*|\w+uple[ds]?|"
        # A count of zero.
        r"no (?:\w+ )?(?:zones?|spots?|necks?|ingates?|risers?|chills?|filters?)"
    ),
    unit_words=(
        r"(?:milli|centi|deci|kilo|micro|nano)?(?:met(?:er|re)s?|grams?|lit(?:er|re)s?)|microns?|"
        r"inch(?:es)?|foot|feet|ft|yards?|miles?|tons?|tonnes?|pounds?|lbs?|ounces?|oz|"
        r"gallons?|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|"
        r"fortnights?|degrees?|deg|celsius|kelvins?|fahrenheit|per ?cent\w*|pct|bars?|"
        r"pascals?|newtons?|watts?|joules?|"
        # Not "w", the Polish "in", and not the "m" of the Polish "m.in.".
        r"[kcdm]m|m(?!\.in\b)|[km]?g|kgs|[mcd]?l|ms|s|h|hr|min|cc|cu|sq|k|c|f|[mk]?pa|[mk][nwj]"
    ),
    warning_words=r"warn\w*|caution\w*",
    shared_words=r"(?!)",
    judging_words=(
        # Comparing words. "First" and "last" say an order in time and stay allowed.
        r"more|less|lesser|few(?:er|est)|great(?:er|est)|larg(?:er|est)|big(?:ger|gest)|"
        r"small(?:er|est)|high(?:er|est)|low(?:er|est|ers|ered|ering)|thick(?:er|est)|"
        r"thin(?:ner|nest)|long(?:er|est)|short(?:er|est)|heav(?:ier|iest)|light(?:er|est)|"
        r"hot(?:ter|test)|cold(?:er|est)|warm(?:er|est)|cool(?:er|est)|fast(?:er|est)|"
        r"slow(?:er|est)|wid(?:er|est)|narrow(?:er|est)|deep(?:er|est)|tall(?:er|est)|"
        r"strong(?:er|est)|weak(?:er|est)|clos(?:er|est)|near(?:er|est)|better|best|worse|worst|"
        r"earlier|earliest|sooner|later|most|least|than|above|below|over|under|beyond|within|"
        r"outside|exceed\w*|surpass\w*|equals?|equal\w+|same|identical\w*|similar\w*|enough|"
        r"sufficien\w+|insufficien\w+|suffice\w*|adequate\w*|inadequate\w*|too|"
        r"max|min|maxim\w+|minim\w+|limit\w*|threshold\w*|compar\w+|match\w*|meets?|met|"
        r"satisf\w+|fulfil\w*|"
        # Calculating words.
        r"plus|minus|times|multipl\w+|divid\w+|subtract\w*|sums?|summ?ed|differ\w*|ratios?|"
        r"average\w*|mean|median|totals?|totall\w+|per|squared?|cubed|negative|"
        r"increas\w+|decreas\w+|reduc\w+|rais\w+|grow\w*|shrink|shrinks|shrunk"
    ),
)
