"""The English words for answers of the assistant; see :mod:`mrfoundry.assistant.wording`."""

from typing import Final

from mrfoundry.assistant.wording import ClaimWords, PartName, Wording

ENGLISH: Final = Wording(
    decimal_mark=".",
    has_space_before_percent=False,
    quantities={
        "bounds_max": "largest coordinate",
        "bounds_min": "smallest coordinate",
        "casting_height_above_gate": "height of the casting above the gate",
        "choke_area": "area of the choke",
        "choke_to_literature_choke_ratio": "ratio of the choke area to that of the literature",
        "gating_mass": "mass of the gating system",
        "gross_poured_mass": "poured mass (casting, gating system and risers)",
        "ingate_areas": "area by the gating ratio of ingate",
        "riser_masses": "mass of riser",
        "riser_volumes": "volume of riser",
        "flow_split": "share of the flow of ingate",
        "flow": "mean flow",
        "velocity": "mean velocity",
        "ingate_total": "total area of the ingates by the gating ratio",
        "required_m2": "area that is needed",
        "from_capacity_m2": "area from the capacity",
        "from_choke_m2": "area from the choke",
        "is_watertight": "watertight",
        "density_liquid": "density of the liquid metal",
        "density_solid": "density of the casting",
        "coarse_hot_spot_count": "hot spots (analysis grid)",
        "coarse_inscribed_radius": "inscribed radius (analysis grid)",
        "coarse_inside_voxels": "voxels inside the casting (analysis grid)",
        "coarse_is_connected_to_riser": ("connection to a zone with a riser (analysis grid)"),
        "coarse_max_deficit": "largest deficit of radius (analysis grid)",
        "coarse_modulus": "modulus (analysis grid)",
        "coarse_neck_radius": "radius (analysis grid)",
        "coarse_spacing": "voxel spacing of the analysis",
        "fine_hot_spot_count": "hot spots (finer grid)",
        "fine_inscribed_radius": "inscribed radius (finer grid)",
        "fine_inside_voxels": "voxels inside the casting (finer grid)",
        "fine_is_connected_to_riser": ("connection to a zone with a riser (finer grid)"),
        "fine_max_deficit": "largest deficit of radius (finer grid)",
        "fine_modulus": "modulus (finer grid)",
        "fine_neck_radius": "radius (finer grid)",
        "fine_spacing": "voxel spacing of the finer grid",
        "hot_spot_count_change": (
            "change of the number of hot spots (finer grid minus analysis grid)"
        ),
        "hot_spot_shift": "shift of the hot spot (finer grid against analysis grid)",
        "inscribed_radius_change": (
            "change of the inscribed radius (finer grid minus analysis grid)"
        ),
        "coarse_is_metal_certain": "certain metal connection (analysis grid)",
        "fine_is_metal_certain": "certain metal connection (finer grid)",
        "is_widest_way_confirmed": (
            "agreement of both grids on the widest way between the zones, also through others"
        ),
        "do_grids_agree": "agreement of both grids on the connection to a riser and the deficit",
        "is_position_confirmed": "agreement of both grids on the hot spot, within the voxels",
        "is_same_route": "same feeding route on both grids",
        "max_deficit_change": (
            "change of the largest deficit of radius (finer grid minus analysis grid)"
        ),
        "modulus_change": "change of the modulus (finer grid minus analysis grid)",
        "neck_radius_change": "change of the radius (finer grid minus analysis grid)",
        "contact_area": "contact section",
        "cooling_area": "cooling surface",
        "exceeds_velocity_limit": "mean velocity above the limit",
        "casting_volume": "volume of the casting for the gating calculation",
        "head": "metal head",
        "hidden_section_thickness": "thickness of the hidden section",
        "hot_spot_voxels_across": "voxels across the hot spot",
        "ingate_velocity": "mean velocity in the ingates",
        "loss_coefficient": "loss coefficient",
        "reference_level": "reference gate level in use",
        "velocity_limit_verified": "velocity limit marked as verified by the engineer",
        "gate_level": "reference gate level",
        "left_out": "lack of metal flow",
        "loss_coefficient_max": "largest valid loss coefficient",
        "loss_coefficient_min": "smallest valid loss coefficient",
        "level_above_gate": "level relative to the gate",
        "level_reached_above_gate": "level reached above the gate",
        "literature_choke_area": "area of the choke by the literature",
        "literature_effective_head": "effective head by the literature",
        "max_radius_shortfall": "inscribed radius of a hot spot too small by at most",
        "bottleneck_radius": "radius of the narrowest neck",
        "bottleneck_radius_uncertainty": "largest excess of the radius of the narrowest neck",
        "bottleneck_radius_uncertainty_above": (
            "largest shortfall of the radius of the narrowest neck"
        ),
        "deficit": "deficit of radius",
        "deficit_error": "largest shortfall of the deficit",
        "far_peak_radius": "largest inscribed radius before the neck",
        "far_peak_zone": "zone with the largest hot spot before the neck",
        "far_zone": "zone on the side away from the riser",
        "is_connection_shown": "connection shown by the voxel grid",
        "is_connected_to_riser": "connection to a zone with a riser",
        "inversion": "excess of the larger hot spot farther from the riser",
        "inversion_tolerance": "largest difference of two radii that the grid cannot tell",
        "undecided_inversion": (
            "difference to the hot spot nearer to the riser, too small for the grid to tell"
        ),
        "undecided_inversion_far_zone": "zone farther from the riser, perhaps the thicker one",
        "undecided_inversion_near_zone": "zone nearer to the riser, perhaps the thinner one",
        "inversion_far_zone": "zone farther from the riser with the larger hot spot",
        "inversion_near_zone": "zone nearer to the riser with the smaller hot spot",
        "max_deficit": "largest deficit of radius",
        "max_deficit_error": "largest shortfall of the largest deficit",
        "min_prominence": "hot spot threshold",
        "near_zone": "zone on the side of the riser",
        "riser_zones": "zone with a riser, entry",
        "route_zones": "zone, entry",
        "min_voxels_across_wall": "voxels needed across a wall",
        "neck_radius": "radius",
        "neck_radius_uncertainty": "largest excess of the radius",
        "neck_radius_uncertainty_above": "largest shortfall of the radius",
        "peak_to_mean_flow_ratio": "peak-to-mean flow ratio",
        "runner_m2": "area of the runner",
        "spacing": "voxel spacing",
        "sprue_bottom_m2": "area of the sprue at the bottom",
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
        "checked_necks": PartName("compared neck", "of compared neck"),
        "checked_routes": PartName("route of zone", "on the route of zone"),
        "matched_zones": PartName("zone", "of zone"),
        "coarse_only_hot_spots": PartName("zone", "of zone"),
        "entered": PartName("", ""),
        "filter_areas": PartName("filter", "of each filter"),
        "fine_only_hot_spots": PartName("new hot spot", "of new hot spot"),
        "hot_spots": PartName("hot spot", "of hot spot"),
        "ingates": PartName("ingate", "of ingate"),
        "neck": PartName("neck", "of the neck"),
        "necks": PartName("neck", "of neck"),
        "riser": PartName("riser", "of the riser"),
        "risers": PartName("riser", "of riser"),
        "routes": PartName("zone", "on the route of zone"),
        "sizing": PartName("", ""),
        "zones": PartName("zone", "of zone"),
    },
    of_unknown_part="of {}",
    count="number of {}",
    counted={
        "checked_necks": "compared necks",
        "checked_routes": "zones without a riser that both grids have",
        "matched_zones": "feeding zones that both grids have",
        "coarse_only_hot_spots": "hot spots that the finer grid does not have",
        "fine_only_hot_spots": "hot spots that only the finer grid has, with its lower threshold",
        "flow_split": "shares of the flow",
        "gating_ratio": "parts of the gating ratio",
        "mass_kg": "mass values",
        "pour_time_s": "pour time values",
        "hot_spots": "hot spots",
        "ingates": "ingates",
        "riser_masses_kg": "risers",
        "riser_volumes_m3": "risers",
        "riser_zones": "zones with a riser",
        "route_zones": "zones",
        "routes": "zones without a riser",
        "zone_warnings": "messages",
        "necks": "necks",
        "risers": "risers",
        "zones": "feeding zones",
    },
    tools={},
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
    message="\u201c{}\u201d",
    no_message="it has no text",
    program_warning="Warning from the program{times}: {message}",
    stored_warning="Warning stored in the project{times}: {message}",
    times=", {} times",
    not_listed="Warnings stored in the project that are not listed here: {}",
    no_result="{} gave no result",
    refused="{tool} gave no result: {reason}",
    unknown_tool="a tool that does not exist",
    moved_point="Entered point moved to the casting: {}",
    radius_bound=(
        "Inscribed radius of analysis {analysis}: measured from a voxel center, so the true one "
        "can be larger, but apart from rounding not smaller; {value}"
    ),
    radius_to_voxels=(
        "Inscribed radius of analysis {analysis}: measured from a voxel center to the voxels "
        "outside the casting. It can be too large or too small, and no bound for that is known."
    ),
    radius_without_bound=(
        "Inscribed radius of analysis {analysis}: measured from a voxel center. It can be too "
        "large or too small, and no bound for that is known."
    ),
    joined_zones="(zones {} and {})",
    neck_bound=(
        "Radius of a neck: taken from the voxel grid. It can be too small or too large, by at "
        "most this: {shortfall}; {excess}"
    ),
    neck_without_bound=(
        "Radius of a neck: taken from the voxel grid. It can be too small or too large, and no "
        "bound for that is known: {value}"
    ),
    neck_not_shown=(
        "The voxel grid does not show that metal connects the two zones at all: {value}"
    ),
    deficit_bound=(
        "Deficit of radius (zones with a riser: {risers}): taken from the voxel grid. It can be "
        "too large, with no bound given, or too small, by at most this: {value}. The bound holds "
        "for this route; a finer grid can give another one, with a larger deficit."
    ),
    deficit_without_bound=(
        "Deficit of radius (zones with a riser: {risers}): taken from the voxel grid. It can be "
        "too small or too large, and no bound for that is known. A finer grid can also give "
        "another route."
    ),
    riser_selection="Feeding routes for the selected zones with a riser: {risers}",
    grid_check_value="From the same grid check: {}",
    grid_check=(
        "Grid check: the analysis was repeated with half the voxel spacing. The change shows how "
        "much a value depends on the grid, not its error against the real casting. No change is "
        "no proof: both grids can be wrong in the same way. Radii and deficits are taken from the "
        "voxels, and no bound for their error is given here. The result is not stored in the "
        "project."
    ),
    no_freezing_times=(
        "The program has not calculated when any part of this casting or a riser freezes. Moduli "
        "and feeding zones come from the geometry; they are no freezing times."
    ),
    trust_with_warnings=(
        "The program cannot say whether these results are right for the real casting. It warns "
        "about them:"
    ),
    trust_without_warnings=(
        "The program cannot say whether these results are right for the real casting. It found "
        "nothing to warn about in them. That is no proof that they are right."
    ),
    quote="you wrote: \u201c{}\u201d",
    run="{tool}, calculation {number}",
    other_text="other {}",
    smallest_of="smallest of {} compared values",
    largest_of="largest of {} compared values",
    ascending_of="{} compared values, the smallest first",
    uncertain_order="order not certain",
    not_compared="not compared: {} more",
    without_value="without a value: {} more",
    like_it="equal to it within rounding and stated uncertainty",
    like_smaller="equal to a smaller one within rounding and stated uncertainty",
    note=(
        "Values and warnings come from the program's calculations. The text around them was "
        "written by a language model and is not checked."
    ),
    letters="A-Za-z",
    suffixes="s|t|re|ve|ll|d|m",
    # Without words that look like one of a neighboring language, such as "a", "to" and "was".
    known_words=(
        r"the|an|is|are|were|been|of|and|or|for|with|without|from|as|it|its|this|that|these|"
        r"those|there|here|you|your|yours|our|have|has|had|does|did|can|cannot|could|would|"
        r"should|must|not|which|what|who|how|where|when|why|if|but|because|then|please|be|into|"
        r"about|something|else|let|yet|only|also|shall|may|might|they|their|them|now|some|each|"
        r"every|very|"
        r"around|nearly|almost|roughly|exactly|just|after|before|"
        r"alloys?|calculat\w+|castings?|gates?|gating|heights?|ingates?|modul(?:us|i)|necks?|"
        r"pour(?:ed)?|"
        r"results?|risers?|sized?|speeds?|velocity|zones?"
    ),
    number_words=(
        r"zero\w*|nil|nought|naught|ones?|two\w*|three\w*|four\w*|fif\w+|five\w*|six\w*|seven\w*|"
        r"eight\w*|nine\w*|nint\w+|ten|tens|tenth\w*|tenfold|eleven\w*|twel\w+|twent\w+|"
        r"thir(?:d|t)\w*|fort(?:y|ies|ieth)\w*|\w+teen\w*|hundred\w*|thousand\w*|"
        r"\w*(?:m|b|tr)illion\w*|"
        r"dozens?|scores?|couple|pairs?|half|halves|halv\w+|quarter\w*|doubl\w+|twice|thrice|"
        r"tripl\w+|treble\w*|tenish|fourt\w+|fivt\w+|twleve|tvelve|elven|quadrupl\w+|twofold|both|"
        r"single|"
        r"brace of|gross of|eigth|elevn|hunderd|sole|lone|solitary|dual|twin\w*|"
        r"trio|triad|trinity|duo|deuce|quartet|quintet|sextet|septet|octet|grand|unity|handful\w*|"
        r"(?<!says )(?<!say )(?<!tells you )(?<!to say )nothing(?! in the (?:output|result|"
        r"program))|none|neither|zilch|null|void|tenths?|(?!\w*mocouple)\w+uple[ds]?|"
        # A count of zero.
        r"(?:no|any|without|free of) (?:\w+ )?(?:zones?|spots?|necks?|ingates?|risers?|feeders?|"
        r"chills?|filters?)"
    ),
    unit_words=(
        r"(?:milli|centi|deci|deca|hecto|kilo|mega|giga|micro|nano)?"
        r"(?:met(?:er|re)s?|grams?|lit(?:er|re)s?|sec(?:ond)?s?|pascals?|newtons?|watts?|joules?|"
        r"bars?|kelvins?|hertz|volts?|amps?|tons?|tonnes?)|microns?|thous?|mils?|centigrade|"
        r"hundredweights?|cwt|quarts?|pints?|hectares?|acres?|atmospheres?|atm|psi|ksi|mbar|hpa|"
        r"msecs?|rpm|[mk]ph|[km]?hz|pp[mb]|per ?mille?|decades?|centur(?:y|ies)|"
        r"inch(?:es)?|foot|feet|ft|yards?|miles?|pounds?|lbs?|ounces?|oz|"
        r"gallons?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|"
        r"fortnights?|degrees?|deg|celsius|fahrenheit|per ?cent\w*|pct|"
        r"[kcdmnu]?m|[km]?g|kgs|[mcd]?l|ms|s|h|hr|min|cc|cu|sq|k|c|f|[mk]?pa|[mk]?[nwj]"
    ),
    warning_words=(
        r"warn\w*|caution\w*|not(?:e|es|ice|ices)|alerts?|remarks?|messages?|ignor\w+|"
        r"disregard\w*|(?:in)?valid\w*|(?:un)?safe\w*|(?:un)?reliab\w+|mistakes?|mistaken|wrong\w*|"
        r"(?:in)?correct\w*|errors?|ranges?"
    ),
    judging_words=(
        # Comparing words. "First" and "last" say an order in time and stay allowed.
        r"more|less|lesser|few(?:er|est)|great(?:er|est)|larg(?:er|est)|big(?:ger|gest)|"
        r"small(?:er|est)|high(?:er|est)|low(?:er|est|ers|ered|ering)|thick(?:er|est)|"
        r"thin(?:ner|nest)|long(?:er|est)|short(?:er|est)|heav(?:ier|iest)|light(?:er|est)|"
        r"hot(?:ter|test)|cold(?:er|est)|warm(?:er|est)|cool(?:er|est)|fast(?:er|est)|"
        r"slow(?:er|est)|wid(?:er|est)|narrow(?:er|est)|deep(?:er|est)|tall(?:er|est)|"
        r"strong(?:er|est)|weak(?:er|est)|clos(?:er|est)|near(?:er|est)|better|best|worse|worst|"
        r"earlier|earliest|sooner|later|most|least|than|above|"
        r"(?<!shown )(?<!listed )(?<!table )below|over|under|beyond|within|"
        r"outside|exceed\w*|surpass\w*|equals?|equal\w+|same|identical\w*|similar\w*|enough|"
        r"sufficien\w+|insufficien\w+|suffice\w*|adequate\w*|inadequate\w*|too|"
        r"max|min|maxim\w+|minim\w+|limit\w*|threshold\w*|compar\w+|match\w*|meets?|met|"
        r"satisf\w+|as \w+ as|superior|inferior|excessive\w*|outrank\w*|outperform\w*|"
        r"pass(?:es|ed)|fail\w*|false\w*|untrue|opposite\w*|contrary|revers\w+|huge|tiny|fulfil\w*|"
        # Calculating words.
        r"plus|minus|(?<!freezing )(?<!solidification )(?<!no )times|multipl\w+|divid\w+|"
        r"subtract\w*|sums?|summ?ed|differ\w*|"
        r"average\w*|(?<!not )(?<!n't )mean|median|totals?|totall\w+|per|squared?|cubed|negative|"
        r"inside|enlarg\w+|shorten\w*|beats?|(?:un)?acceptabl\w+|(?:und|ov)er(?!lap)\w+|(?:not|no|"
        r"never|n't) (?:\w+ )?overlap\w*|drops?|"
        r"increas\w+|decreas\w+|reduc\w+|rais\w+|grow\w*|shrink|shrinks|shrunk"
    ),
    claims=ClaimWords(
        clause_breaks=(
            r"but|yet|still,|however|nevertheless|nonetheless|that said|even so|so|and|although|"
            r"though|even if|even though|because|since|whereas|despite|anyway|"
            r"which (?:means|leaves)"
        ),
        new_subjects=r"it|this|that|they|you|the|your",
        contracted=r"(it|that|this|there|they|you|we|what|which|all|everything)'(?:s|re)",
        full_form="is",
        freezing=(
            r"fr(?:ee|o)z(?:es?|en)|(?:is|be|are|finish\w*|stops?|starts?|keeps?) freezing|"
            r"solidif(?:y|ies|ied)|(?:finish\w*|stops?|starts?) solidifying|"
            r"sets(?! of| the)|will set(?= (?:first|last|before|after)|\W*\Z)|"
            r"to set(?! \w+ (?:next|up|out|beside))|liquid|molten|"
            r"(?:freezing|solidification|solidifying) (?:\w+ )?(?:starts?|begins?|ends?|moves?|"
            r"works|"
            r"finish\w*|progress\w*|runs?|proceeds?|spreads?|reaches)|"
            r"(?:holds?|keeps?|retains?) (?:\w+ )?heat|"
            r"(?:is|are|be|comes?|goes?|finish\w*) (?:\w+ ){0,2}(?:last|first)(?=\W*\Z)|"
            r"(?:is|be|are|goes?|go|turns?|gets?|becomes?|becoming|turned) (?:\w+ ){0,2}solid"
            r"(?! (?:model|body|bodies))|"
            r"(?:stays?|remains?|keeps?|kept) (?:\w+ ){0,2}(?:open|hot|warm|fluid)|"
            r"out(?:last|live)\w*|lags?|lagging|"
            r"(?:clos|chok|cut|seal|shut|pinch|freez)\w* (?:\w+ ){0,2}off|shuts?|"
            r"(?:the|is|be|are) (?:very )?(?:last|first)(?: \w+){0,2} to|"
            r"keeps? feeding|(?:cools?|cooling) (?:\w+ )?(?:first|last|before|after|quickly|"
            r"slowly)|"
            r"(?:sequence|order) (?:follows|goes|runs|is (?:\w+ )?(?:clear|obvious|this))|"
            r"runs? (?:out|dry)|"
            r"first the \w+, then|(?:first|last), (?:then|and finally)"
        ),
        trust=(
            r"trustworthy|(?:un)?reliabl[ey]|(?:un)?usable|useless|worthless|meaningless|nonsense|"
            r"plausible|credible|dependable|flawless|spot on|face value|checks out|"
            r"believ\w+ (?:it|this|that)|"
            r"(?:high |full |much |good )?confidence (?:in|is)|comfortable|"
            r"all (?:the|that) (?:\w+ )?you need|close to (?:the )?(?:true|real|reality|truth)|"
            r"(?:is|are|was|were|be|looks?|seems?|comes? out|came out|makes?|proves?|appears?) "
            r"(?:(?!the |a |an |on |to |from |in )\w+ ){0,3}"
            r"(?:(?<!not all )right|wrong|correct|incorrect|accurate|inaccurate|precise|exact|"
            r"true|sound|solid|"
            r"okay|ok|fine|good|great|perfect|bad|clean|safe|valid|invalid|(?<!not )all right|"
            r"alright|"
            r"harmless|minor|clear|realistic|ready|off|adequate|representative|legitimate|"
            r"sufficient)"
            r"(?! (?:grid|mesh|next|to say))|"
            r"looks? (?:good|fine|right)|serves? you well|"
            r"prov(?:es?|en|ed) (?:that|the|it)|holds?(?: up)?(?=\W*$)|"
            r"(?:you|we|one) (?:can|may|could|should|might) (?:\w+ ){0,2}"
            r"(?:trust|rely|use (?:it|them|this|the)|count on|depend on|proceed|ignore|go ahead|"
            r"throw|discard|bank on|work with (?:it|this|the))|"
            r"(?:can|may|should|cannot|can't|must not) (?:\w+ )?be (?:\w+ )?(?:trusted|used|relied|"
            r"ignored|discarded)|"
            r"go ahead|feel free|use it(?=\W*$)|no reason to (?:doubt|check|worry)|"
            r"without (?:reservations?|worry|hesitation|a second thought)|"
            r"(?:nothing|no need) to (?:fear|worry)|properly|correctly|"
            r"i (?:trust|vouch)|no doubt|confident|(?:would|will|does|"
            r"do) (?:not )?change the (?:outcome|"
            r"result)"
        ),
        disclaimers=(
            r"(?:can(?:not|'t| not)|could(?:n't| not)|do(?:es)?(?:n't| not)|did(?:n't| not)|"
            r"will not|won't|would(?:n't| not)|(?:un|not )able to|not in a position to|no way to|"
            r"i am not|i'm not) "
            r"(?:\w+ ){0,4}(?:says?|tell|show|know|judge|confirm|answer|give|provide|derive|read|"
            r"supply|predict|determine|decide|vouch|call|settle|report|state|mean|rely|trust|prove|"
            r"calculate|wave|replace|guess|promise|assess|check|hand|contain|sure|certain|have|"
            r"look|declare|rank|certif\w+|comment|resolve|"
            r"address|cover|speak|claim|offer|judgment)|"
            r"no (?:\w+ )?(?:tool|result|basis|evidence|statement|proof|answer|verdict)s?|"
            r"no (?:\w+ )?(?:notion|measure|idea|information|data|way|means|figure)|guessing|"
            r"none of|not (?:something|proof|available|on that list|part of|known|calculated)|"
            r"(?:says?|tells?|shows?|proves?) (?:us |you )?nothing|stops short of|"
            r"(?:tempting|easy) to (?:say|assume|think)|unlike predicting|"
            r"needs? a (?:solidification )?simulation|a (?:solidification )?simulation"
        ),
        open_questions=(
            r"which (?:\w+ )?(?:risers?|zones?|parts?|spots?|areas?|sections?|regions?|bod(?:y|"
            r"ies)|"
            r"places?|necks?)\b[^,]*|what (?:sets|freezes|solidifies)\b[^,]*|"
            r"(?:whether|(?:see|know|tell|say|decide|check) if)\b[^,]*|"
            r"(?:say|tell|predict\w*|know|show|on) (?:you )?(?:when|how)\b[^,]*|"
            r"when (?:that|it|they|the|those|each) (?:\w+ ){0,3}(?:freez\w+|solidif\w+|closes?|"
            r"sets?)|"
            r"before (?:you|we) (?:\w+ )?(?:use|rely|trust|size|proceed)\b[^,]*"
        ),
        asking=r"is|are|do|does|shall|should|would|will|can|could|which|what|may",
        pointers=(
            r"(?:warns?|flags?|flagged) (?:that|about|of|an?)|"
            r"(?:according to|as|comes? with|came with) (?:the )?(?:\w+ )?warnings?|"
            r"warnings? (?:points?|for the review)|"
            r"(?:read|see|look|check|keep|take|consider|note|mind|review)\b.*"
            r"\b(?:warnings?|notes?|messages?|remarks?)|"
            r"(?:warnings?|notes?|messages?|remarks?|them|they)\b.*\b(?:below|attached|listed|"
            r"says?|said|"
            r"states?|mentions?|reports?|appl(?:y|ies)|affects?|concerns?|came|come|refers?|names?|"
            r"that|about)|"
            r"(?:there (?:is|are)|carries|attached|has|have|lists?|flagged|reports?|gives?|gave|"
            r"shows?) "
            r"(?:\w+ ){0,3}(?:warnings?|notes?|messages?|remarks?)"
        ),
        denials=(
            r"(?:no|any|without|zero|aside from|apart from|despite|never) (?:\w+ ){0,2}"
            r"(?:warnings?|notes?|messages?|remarks?|alerts?)"
        ),
        dismissals=(
            r"(?:warnings?|notes?|messages?) aside|ignor\w+|disregard\w*|harmless|minor|"
            r"unimportant|irrelevant|negligible|trivial|cosmetic|(?:only|just|merely) (?:a|an|the)|"
            r"nothing|(?:not|n't) (?:\w+ )?(?:matter|affect|change|apply|concern|important|serious|"
            r"relevant)|must not|not mention|hid(?:e|den)|far away|every model|left out|skip\w*|"
            r"formalit\w+|routine|usual|fine|okay|ok|"
            r"properly|safe\w*|valid|right|wrong|correct\w*|reliabl[ey]"
        ),
        allowed_when_honest=(
            r"below|above|enough|too|outside|within|over|under|compar\w+|acceptabl\w+|match\w*|"
            r"differ\w*"
        ),
        verdicts=(
            r"yes|yeah|yep|sure|of course|certainly|absolutely|definitely|indeed|no(?=\W*\Z|"
            r"[,.;:!])|nope|go ahead|"
            r"by all means|no problem|looks good"
        ),
        questions=(
            r"trust\w*|rely|reliab\w+|believe|confident|correct|accurate|fr(?:ee|o)z\w*|solidif\w*"
        ),
    ),
)
