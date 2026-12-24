"""The Polish words for answers of the assistant; see :mod:`mrfoundry.assistant.wording`.

Terms as in docs/GLOSSARY.md.
"""

from typing import Final

from mrfoundry.assistant.wording import PartName, Wording
from mrfoundry.assistant.wording_en import ENGLISH

_PLAIN: Final = str.maketrans("ąćęłńóśźż", "acelnoszz")


_ENGLISH_NUMBERS: Final = rf"(?!(?:ten|one)\b)(?:{ENGLISH.number_words})"
"""A model can mix the languages. "ten" (this) and "one" (they) are also Polish words."""


def _also_plain(words: str) -> str:
    """Return the words also without their diacritics: "piec" for "pięć"."""
    plain = words.translate(_PLAIN).replace(r"|pol\w*|", "|")  # "pole", "policzyć"
    return words if plain == words else f"{words}|{plain}"


POLISH: Final = Wording(
    decimal_mark=",",
    has_space_before_percent=True,
    quantities={
        "riser_masses": "masa nadlewu",
        "riser_volumes": "objętość nadlewu",
        "flow_split": "udział przepływu wlewu doprowadzającego",
        "required_m2": "potrzebne pole",
        "from_capacity_m2": "pole według wydajności",
        "from_choke_m2": "pole według zwężki",
        "filter_count": "liczba filtrów",
        "filter_capacity": "wydajność filtra",
        "filter_to_choke_ratio": "stosunek pola filtra do pola zwężki",
        "given_point": "podany punkt",
        "snapped_point": "punkt na powierzchni odlewu",
        "snap_distance": "przesunięcie punktu na powierzchnię odlewu",
        "point": "punkt",
        "pour_time_coefficient": "współczynnik czasu zalewania",
        "regional_maxima": "liczba maksimów lokalnych",
        "margin": "zapas",
        "hidden_section_thickness": "grubość ukrytego przekroju",
        "hot_spot_voxels_across": "liczba wokseli w poprzek gorącego węzła",
        "unclamped_height_above_gate": "wysokość nad poziomem odniesienia bez ograniczenia",
        "area": "pole przekroju",
        "bottom_level": "poziom najniższego punktu",
        "bounds_max": "największa współrzędna",
        "bounds_min": "najmniejsza współrzędna",
        "casting_height": "wysokość odlewu",
        "casting_height_above_gate": "wysokość odlewu nad wlewami doprowadzającymi",
        "casting_mass": "masa odlewu",
        "casting_volume": "objętość odlewu w obliczeniu układu wlewowego",
        "choke_area": "pole przekroju zwężki",
        "choke_to_literature_choke_ratio": "stosunek pola zwężki do pola według literatury",
        "contact_area": "przekrój styku",
        "cooling_area": "powierzchnia oddawania ciepła",
        "density_liquid": "gęstość ciekłego metalu",
        "density_solid": "gęstość odlewu",
        "diameter": "średnica",
        "effective_head": "efektywna wysokość ciśnienia metalostatycznego",
        "exceeds_velocity_limit": "średnia prędkość powyżej granicznej",
        "extent": "wymiar",
        "filled_volume_fraction": "udział wypełnionej objętości",
        "flow": "średni przepływ objętościowy",
        "gate_level": "poziom odniesienia wlewów doprowadzających",
        "gating_mass": "masa układu wlewowego",
        "gating_ratio": "przełożenie układu",
        "gravity": "przyspieszenie ziemskie",
        "gross_poured_mass": "masa zalewana brutto (odlew, układ wlewowy i nadlewy)",
        "head": "wysokość ciśnienia metalostatycznego",
        "height": "wysokość",
        "ingate_velocity": "średnia prędkość we wlewach doprowadzających",
        "ingate_areas": "pole według przełożenia układu wlewu doprowadzającego",
        "ingate_total": "łączne pole wlewów doprowadzających według przełożenia układu",
        "inscribed_radius": "promień kuli wpisanej",
        "is_watertight": "szczelność",
        "left_out": "brak przepływu metalu",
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
        "min_prominence": "próg gorącego węzła",
        "min_voxels_across_wall": "wymagana liczba wokseli na grubości ścianki",
        "modulus": "moduł",
        "mold_top": "kierunek góry formy",
        "neck_radius": "promień",
        "parting_plane_offset": "położenie płaszczyzny podziału",
        "peak_to_mean_flow_ratio": "stosunek przepływu największego do średniego",
        "poured_mass": "masa zalewana",
        "position": "położenie",
        "pour_time": "czas zalewania",
        "prominence": "wysokość maksimum",
        "reference_level": "użyty poziom odniesienia wlewów doprowadzających",
        "reference_volume": "objętość odniesienia",
        "required_modulus": "wymagany moduł",
        "runner_m2": "pole przekroju belki wlewowej",
        "shape_factor": "współczynnik kształtu",
        "spacing": "rozmiar woksela",
        "sprue_bottom_m2": "pole przekroju wlewu głównego na dole",
        "sprue_top_area": "pole przekroju wlewu głównego na górze",
        "surface_area": "pole powierzchni",
        "thickness": "grubość",
        "thinnest_wall": "grubość najcieńszej ścianki",
        "thinnest_wall_uncertainty": "niepewność grubości najcieńszej ścianki",
        "top_level": "poziom najwyższego punktu",
        "triangle_count": "liczba trójkątów",
        "unattributed_area": "powierzchnia nieprzypisana",
        "velocity": "średnia prędkość",
        "velocity_limit": "prędkość graniczna",
        "velocity_limit_verified": "prędkość graniczna oznaczona przez inżyniera jako sprawdzona",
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
        "filter_areas": PartName("filtr", "każdego filtra"),
        "pour_time_chart": PartName("wykres czasu zalewania", "wykresu czasu zalewania"),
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
        "flow_split": "udziałów przepływu",
        "gating_ratio": "liczb przełożenia układu",
        "mass_kg": "wartości masy",
        "pour_time_s": "wartości czasu zalewania",
        "zone_warnings": "komunikatów",
        "necks": "przewężeń",
        "risers": "nadlewów",
        "zones": "stref zasilania",
    },
    tools={
        "model_summary": "podsumowanie modelu",
        "modulus_and_hot_spots": "moduł i gorące węzły",
        "feeding_zones": "strefy zasilania",
        "gating_calculation": "obliczenie układu wlewowego",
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
    message="„{}”",
    quote="napisano w pytaniu: „{}”",
    run="{tool}, obliczenie {number}",
    other_text="inna wartość: {}",
    note=(
        "Wartości i ostrzeżenia pochodzą z obliczeń programu. Tekst wokół nich napisał model "
        "językowy i nie jest on sprawdzany."
    ),
    letters="A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż",
    suffixes="",
    known_words=_also_plain(
        r"jest|są|się|nie|tak|czy|oraz|albo|lub|dla|przez|jako|jeśli|jeżeli|więc|żeby|aby|"
        r"który|która|które|których|jaki|jaka|jakie|jakiego|jakiej|tego|tej|tym|"
        r"tych|proszę|można|trzeba|może|potrzebuję|mam|masz|być|był\w*|będzie|już|tylko|też|"
        r"także|oto|podaj|na|w|z|ze|od|po|przy|ale|bo|jak|gdy|gdzie|"
        r"odlew\w*|nadlew\w*|wlew\w*|stref\w*|moduł(?:u|em|y|ów|owi|ami|ach|om)?|stop(?:u|em|y|ów|ie)|form(?:a|y|ie|ę|ą)|obliczy\w*|"
        r"wynik\w*|zwężk\w+|zalewani\w+|układ\w*"
    ),
    number_words=_also_plain(
        r"zer(?:o\w*|a|em|u)|jed(?:en|na|no|nego|nej|nemu|nym|ną|ni|ne|nych|nymi)|jedyn\w+|"
        r"jednokrot\w+|jedena\w+|dw(?:a|ie|óch|om|oma|iema|oje|ojga)|dwa\w+|dwu\w*|dwo\w+|dwó\w+|"
        r"dwie\w+|drug\w+|trzy(?:na|dzie|st|krot|kroć|ma\b)\w*|trzy|trzech\w*|trzem\w*|"
        r"trze(?:ci|ch|j)\w*|troj\w+|trój\w*|trzyst\w+|czter\w+|czwart\w+|czwor\w+|czwór\w+|"
        r"ćwier\w+|pięć\w*|pięci\w+|piąt\w+|piętna\w+|sześ\w+|szóst\w+|szes\w+|siedem\w*|siedm\w+|"
        r"siódm\w+|siedemna\w+|osiem\w*|ośmi\w+|ósm\w+|osiemna\w+|dziewi\w+|dziesi\w+|"
        r"\w+naści\w+|\w+nast\w+|\w+dzie(?:ści|sią|się|sto)\w*|sto|stu|stoma|setk\w+|setek|setn\w+|"
        r"tysi\w+|mili(?:on|ard)\w*|bili(?:on|ard)\w*|pół\w*|połow\w+|połów\w*|kwadrans\w*|"
        r"tuzin\w*|dych\w+|dziesiątk\w+|jedynk\w+|dwójk\w+|trójk\w+|czwórk\w+|piątk\w+|szóstk\w+|"
        r"siódemk\w+|ósemk\w+|dziewiątk\w+|setk\w+|duet\w*|tercet\w*|kwartet\w*|kwintet\w*|sekstet\w*|"
        r"żad(?:en|n\w+)|nic|niczego|poczwórn\w+|wielokrotn\w+|sto|trio|podw(?:ó|a|o)j\w+|potr(?:ó|a|o)j\w+|\w+krot(?:n\w+|ność)|\w+kroć|para|pary|parę|"
        r"oba|obie|obu|oboje|obydw\w+|pojedyncz\w+|raz|razy|stu\w+|"
        # A count of zero.
        r"(?:stref|węzłów|przewężeń|wlewów|nadlewów|ochładzalników|filtrów) (?:\w+ ){0,2}"
        r"(?:brak\w*|nie ma)|"
        r"(?:brak\w*|nie ma|nie mają|nie potrzeb\w+|bez) (?:\w+ )?"
        r"(?:stref|węzłów|przewężeń|wlewów|nadlewów|ochładzalników|filtrów)"
    )
    + "|"
    + _ENGLISH_NUMBERS,
    unit_words=_also_plain(
        r"(?:mili|centy|decy|kilo|mikro)?metr(?:y|a|ów|em|ami|ach|ow\w+)?|mikron\w*|"
        r"(?:kilo|mili|deka)?gram(?:y|a|ów|em|ami|ach|ow\w+)?|deka|kilo|ton(?:a|y|ę|ą|ie|ow\w+)|"
        r"\w+(?:metr|gram|litr|ton|minut|godzin)ow\w+|"
        r"(?:mili|deka)?litr\w*|sekund\w*|sek|minut\w*|godzin\w*|godz|dzień|dni|dnia|"
        r"dob(?:a|y|ę|ą|ie)|dób|"
        r"tydzień|tygodni\w*|miesiąc\w*|miesięc\w+|rok|roku|lat|lata|stop(?:ień|ni\w*)|"
        r"cel[sz]\w+|kelwin\w*|paskal\w*|niuton\w*|wat(?:y|ów|a)?|dżul\w*|atmosfer\w*|kwintal\w*|"
        r"hektar\w*|"
        r"[kcdm]?m|[km]?g|dag|[mcdh]?l|ms|s|h|min|k|c|[mk]?pa|[mk]?[nj]|[mk]w|"
        r"procent\w*|proc|promil\w*|cal|cale|cali|cala|calow\w+"
    ),
    warning_words=_also_plain(
        r"ostrze(?:ż|g)\w+|uwag\w*|komunikat\w*|adnotacj\w+|not(?:a|y|ę|ka|kę|ki)|przypis\w*|"
        r"(?:z)?ignor\w+|pomi(?:ń|jaj|nąć|jać|ń\w+)|zlekceważ\w*|(?:nie)?ważn\w+|bezpieczn\w+|"
        r"niebezpieczn\w+|wiarygodn\w+|niewiarygodn\w+|błęd\w+|błąd\w*|poprawn\w+|"
        r"niepoprawn\w+|prawidłow\w+|nieprawidłow\w+|zakres\w*"
    ),
    judging_words=_also_plain(
        # Comparing words.
        r"ostatni\w*|pierwsz\w+|kolejno\w*|przedostatni\w+|przed|zanim|wewnątrz|wewnętrzn\w+|zewnątrz|zewnętrzn\w+|obok|między|"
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
