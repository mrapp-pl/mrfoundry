"""The Polish words for answers of the assistant; see :mod:`mrfoundry.assistant.wording_types`.

Terms as in docs/GLOSSARY.md.
"""

from typing import Final

from mrfoundry.assistant.wording_types import PartName, Wording

POLISH: Final = Wording(
    decimal_mark=",",
    quantities={
        "area": "pole przekroju",
        "bottom_level": "poziom najniższego punktu",
        "bounds_max": "największa współrzędna",
        "bounds_min": "najmniejsza współrzędna",
        "casting_height": "wysokość odlewu",
        "casting_height_above_gate": "wysokość odlewu nad wlewami doprowadzającymi",
        "casting_mass": "masa odlewu",
        "casting_volume": "objętość odlewu",
        "choke_area": "pole przekroju zwężki",
        "choke_to_literature_choke_ratio": "stosunek pola zwężki do pola według literatury",
        "contact_area": "powierzchnia styku",
        "cooling_area": "powierzchnia oddawania ciepła",
        "density_liquid": "gęstość ciekłego metalu",
        "density_solid": "gęstość odlewu",
        "diameter": "średnica",
        "effective_head": "efektywna wysokość ciśnienia metalostatycznego",
        "exceeds_velocity_limit": "prędkość powyżej granicznej",
        "extent": "wymiar",
        "filled_volume_fraction": "udział wypełnionej objętości",
        "flow": "przepływ objętościowy",
        "gate_level": "poziom odniesienia wlewów doprowadzających",
        "gating_mass": "masa układu wlewowego",
        "gating_ratio": "stosunek przekrojów",
        "gravity": "przyspieszenie ziemskie",
        "gross_poured_mass": "masa zalewanego metalu (odlew, układ wlewowy i nadlewy)",
        "head": "wysokość ciśnienia metalostatycznego",
        "height": "wysokość",
        "ingate_velocity": "prędkość we wlewie doprowadzającym",
        "ingate_areas": "pole przekroju wlewu doprowadzającego",
        "ingate_total": "łączne pole przekroju wlewów doprowadzających",
        "inscribed_radius": "promień wpisany",
        "is_watertight": "szczelność",
        "left_out": "bez przepływu metalu",
        "length": "długość",
        "level_above_gate": "poziom względem wlewów doprowadzających",
        "level_reached_above_gate": "osiągnięty poziom nad wlewami doprowadzającymi",
        "literature_choke_area": "pole przekroju zwężki według literatury",
        "literature_effective_head": "efektywna wysokość ciśnienia według literatury",
        "loss_coefficient_max": "największy ważny współczynnik wydatku (strat)",
        "loss_coefficient_min": "najmniejszy ważny współczynnik wydatku (strat)",
        "manual_pour_time": "czas zalewania wpisany ręcznie",
        "loss_coefficient": "współczynnik wydatku (strat)",
        "mass": "masa",
        "metal_level": "poziom metalu",
        "min_prominence": "najmniejsza wysokość maksimum gorącego węzła",
        "min_voxels_across_wall": "wymagana liczba wokseli na grubości ścianki",
        "modulus": "moduł",
        "mold_top": "kierunek góry formy",
        "neck_radius": "promień",
        "parting_plane_offset": "położenie płaszczyzny podziału",
        "peak_to_mean_flow_ratio": "stosunek przepływu największego do średniego",
        "poured_mass": "masa zalewanego metalu",
        "position": "położenie",
        "pour_time": "czas zalewania",
        "prominence": "wysokość maksimum",
        "reference_level": "poziom odniesienia",
        "reference_volume": "objętość odniesienia",
        "required_modulus": "wymagany moduł",
        "runner": "pole przekroju belki wlewowej",
        "shape_factor": "współczynnik kształtu",
        "spacing": "rozmiar woksela",
        "sprue_bottom": "pole przekroju wlewu głównego na dole",
        "sprue_top_area": "pole przekroju wlewu głównego na górze",
        "surface_area": "pole powierzchni",
        "thickness": "grubość",
        "thinnest_wall": "grubość najcieńszej ścianki",
        "thinnest_wall_uncertainty": "niepewność grubości najcieńszej ścianki",
        "top_level": "poziom najwyższego punktu",
        "triangle_count": "liczba trójkątów",
        "unattributed_area": "powierzchnia nieprzypisana",
        "velocity": "prędkość",
        "velocity_limit": "graniczna prędkość",
        "velocity_limit_verified": "graniczna prędkość jest potwierdzona",
        "volume": "objętość",
        "voxel_volume": "objętość wokseli",
        "voxels_across_thinnest_wall": "liczba wokseli na grubości najcieńszej ścianki",
        "width": "szerokość",
        "yield_fraction": "uzysk",
        "yield_ratio": "uzysk",
    },
    parts={
        "analysis": PartName("analiza", "analizy"),
        "casting": PartName("odlew", "odlewu"),
        "entered": PartName("", ""),
        "hot_spots": PartName("gorący węzeł", "gorącego węzła"),
        "ingates": PartName("wlew doprowadzający", "wlewu doprowadzającego"),
        "neck": PartName("szyjka nadlewu", "szyjki nadlewu"),
        "necks": PartName("przewężenie", "przewężenia"),
        "riser": PartName("nadlew", "nadlewu"),
        "risers": PartName("nadlew", "nadlewu"),
        "sizing": PartName("", ""),
        "zone": PartName("strefa", "strefy"),
        "zones": PartName("strefa", "strefy"),
    },
    of_unknown_part="({})",
    count="liczba {}",
    counted={
        "hot_spots": "gorących węzłów",
        "ingates": "wlewów doprowadzających",
        "riser_masses_kg": "nadlewów",
        "riser_volumes_m3": "nadlewów",
        "zone_warnings": "komunikatów",
        "necks": "przewężeń",
        "risers": "nadlewów",
        "zones": "stref zasilania",
    },
    of_tool={"model_summary": "modelu"},
    yes="tak",
    no="nie",
    entered="wartość podana",
    lower_limit="dolna granica ważności",
    upper_limit="górna granica ważności",
    see_warning="patrz ostrzeżenie",
    outside_range="poza zakresem ważności",
    warning="Ostrzeżenie",
    is_outside="{name}: {value}, zakres ważności: {range}",
    at_least="co najmniej {}",
    at_most="co najwyżej {}",
    between="od {} do {}",
    from_question="z Twojego pytania",
    run="{tool}, obliczenie {number}",
    number_words=(
        r"zer(?:o\w*|a|em|u)|jed(?:en|na|no|nego|nej|nemu|nym|ną|ni|ne|nych|nymi)|jedyn\w+|"
        r"jednokrot\w+|jedena\w+|dw(?:a|ie|óch|om|oma|iema|oje|ojga)|dwa\w+|dwu\w*|dwo\w+|dwó\w+|"
        r"dwie\w+|drug\w+|trzy(?:na|dzie|st|krot|kroć|ma\b)\w*|trzy|trzech\w*|trzem\w*|"
        r"trze(?:ci|ch|j)\w*|troj\w+|trój\w*|trzyst\w+|czter\w+|czwart\w+|czwor\w+|czwór\w+|"
        r"ćwier\w+|pięć\w*|pięci\w+|piąt\w+|piętna\w+|sześ\w+|szóst\w+|szes\w+|siedem\w*|siedm\w+|"
        r"siódm\w+|siedemna\w+|osiem\w*|ośmi\w+|ósm\w+|osiemna\w+|dziewi\w+|dziesi\w+|"
        r"\w+naści\w+|\w+nast\w+|\w+dzie(?:ści|sią|się|sto)\w*|sto|stu|stoma|setk\w+|setek|setn\w+|"
        r"tysi\w+|mili(?:on|ard)\w*|bili(?:on|ard)\w*|pół\w*|połow\w+|połów\w*|kwadrans\w*|"
        r"tuzin\w*|podw(?:ó|a|o)j\w+|potr(?:ó|a|o)j\w+|\w+krot(?:n\w+|ność)|\w+kroć|para|pary|parę|"
        r"oba|obie|obu|oboje|obydw\w+|pojedyncz\w+|raz|razy|stu\w+|"
        # A count of zero.
        r"(?:brak\w*|nie ma|bez) (?:\w+ )?"
        r"(?:stref|węzłów|przewężeń|wlewów|nadlewów|ochładzalników|filtrów)"
    ),
    unit_words=(
        r"(?:mili|centy|decy|kilo|mikro)?metr(?:y|a|ów|em|ami|ach|ow\w+)?|mikron\w*|"
        r"(?:kilo|mili|deka)?gram(?:y|a|ów|em|ami|ach|ow\w+)?|deka|kilo|ton(?:a|y|ę|ą|ie|ow\w+)|"
        r"\w+(?:metr|gram|litr|ton|minut|godzin)ow\w+|"
        r"(?:mili|deka)?litr\w*|sekund\w*|sek|minut\w*|godzin\w*|godz|dzień|dni|dnia|"
        r"dob(?:a|y|ę|ą|ie)|dób|"
        r"tydzień|tygodni\w*|miesiąc\w*|miesięc\w+|rok|roku|lat|lata|stop(?:ień|ni\w*)|"
        r"procent\w*|proc|promil\w*|cal|cale|cali|cala|calow\w+"
    ),
    warning_words=r"ostrze(?:ż|g)\w+",
    shared_words=r"ten|one|same|sole",
    judging_words=(
        # Comparing words.
        r"naj(?!pierw\b)\w+|więk(?:sz\w+)|mniej\w*|więcej|bardziej|wyższ\w+|wyżej|niższ\w+|niżej|"
        r"niż|grubsz\w+|cieńsz\w+|dłuż(?:sz\w+|ej)|krótsz\w+|krócej|cięższ\w+|lżejsz\w+|"
        r"szybsz\w+|szybciej|wolniej\w*|cieplejsz\w+|gorętsz\w+|zimniejsz\w+|chłodniejsz\w+|"
        r"głębsz\w+|szersz\w+|szerzej|węższ\w+|wcześniej\w*|później\w*|bliż\w+|dalsz\w+|"
        r"leps\w+|lepiej|gorsz\w+|gorzej|powyżej|poniżej|ponad|nad|poza|przekracz\w+|przekrocz\w+|"
        r"równ(?:a|e|y|ą|ej|ego|ych|ym|ymi|ość|ości|o|osi|ość|ow\w+|orzędn\w+)|identyczn\w+|"
        r"tak\w+ sam\w+|podobn\w+|wystarcz\w+|niewystarcz\w+|dostateczn\w+|niedostateczn\w+|"
        r"zbyt|za (?:mał|duż|nisk|wysok|cienk|grub|szybk|woln|krót|dług|lekk|ciężk|słab|dużo)\w*|"
        r"dopuszczaln\w+|maks\w*|minim\w+|limit\w*|granic\w+|próg|progu|progiem|porówn\w+|"
        r"spełnia\w*|mieści|mieszcz\w+|"
        # Calculating words.
        r"plus|minus|mnoż\w*|pomnoż\w*|dziel\w*|podziel\w*|sum\w+|łączn\w+|razem|całkowit\w+|"
        r"różni\w+|stosun\w+|średni(?!c)\w*|kwadratow\w+|ujemn\w+|"
        r"zwiększ\w*|zmniejsz\w*|podwyższ\w*|podnieś\w*|obniż\w*|skró[ćc]\w*|wydłuż\w*|"
        r"wzrost\w*|wzrasta\w*|rośnie|spad(?:a|ek|ku|nie)\w*"
    ),
)
