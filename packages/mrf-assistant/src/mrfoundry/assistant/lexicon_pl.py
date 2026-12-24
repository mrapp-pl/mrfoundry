"""Polish words of the number check (:mod:`mrfoundry.assistant.lexicon`).

This file holds Polish text on purpose: the assistant answers in Polish too, and a check that
does not know the Polish number words would let a number pass that is written as a word. The
foundry terms follow ``docs/GLOSSARY.md``.
"""

from typing import Final

from mrfoundry.assistant.lexicon_types import (
    Lexicon,
    NumberWord,
    ObjectWord,
    QuantityWord,
    UnitPhrase,
    words,
)

_METER: Final = r"metr(?:y|ów|a|ach|em|owi|om|ami|owy|owa|owe|owej|owego|ową)?"
_LENGTHS: Final = {
    "mm": rf"mili{_METER}",
    "cm": rf"centy{_METER}",
    "dm": rf"decy{_METER}",
    "m": _METER,
    "inch": r"cal(?:e|i|a|ach|em|ami)?",
}
_LENGTH_SYMBOLS: Final = {"mm": "mm", "cm": "cm", "dm": "dm", "m": "m", "inch": "cal"}
_SQUARE: Final = r"kwadratow\w+|kw\.?"
_CUBIC: Final = r"sześcienn\w+|sześc\.?"

_UNITS: Final = (
    *(
        UnitPhrase(words(rf"(?:{name}|{_LENGTH_SYMBOLS[unit]}) (?:{power})"), unit, exponent)
        for power, exponent in ((_SQUARE, 2), (_CUBIC, 3))
        for unit, name in _LENGTHS.items()
    ),
    *(UnitPhrase(words(name), unit) for unit, name in _LENGTHS.items()),
    UnitPhrase(words(r"kilogram(?:y|ów|a|ach|em|ami|om|owi)?|kilo"), "kg"),
    UnitPhrase(words(r"gram(?:y|ów|a|ach|em|ami|om|owi)?"), "g"),
    UnitPhrase(words(r"ton(?:a|y|ę|ą|ie|ach|ami|om)?"), "t"),
    UnitPhrase(words(r"sekund(?:a|y|ę|ą|zie|ach|ami|om)?|sek\.?"), "s"),
    UnitPhrase(words(r"minut(?:a|y|ę|ą|cie|ach|ami|om)?"), "min"),
    UnitPhrase(words(r"godzin(?:a|y|ę|ą|ie|ach|ami|om)?|godz\.?"), "h"),
    UnitPhrase(words(r"litr(?:y|ów|a|ach|em|ami|om|owi)?"), "l"),
    UnitPhrase(words(r"kelwin(?:y|ów|a|ach|em|ami|om)?"), "K"),
    UnitPhrase(words(r"(?:stop(?:ień|ni|nie|nia|niach|niami)|st\.) ?(?:C|Celsjusza)"), "degC"),
    UnitPhrase(words(r"stop(?:ień|ni|nie|nia|niach|niami)"), "deg"),
    UnitPhrase(words(r"radian(?:y|ów|a|ach|em|ami)?"), "rad"),
    UnitPhrase(words(r"procent(?:y|ów|a|ach|em|ami)?|proc\.?"), "percent"),
)


def _number_words() -> dict[str, NumberWord]:
    forms: dict[int, str] = {
        0: "zero zera",
        1: "jeden jedna jedno jednego jednej jednym jedną jednemu",
        2: "dwa dwie dwóch dwu dwom dwóm dwoma dwiema dwoje oba obie obu para pary parę",
        3: "trzy trzech trzem trzema troje",
        4: "cztery czterech czterem czterema czworo",
        5: "pięć pięciu pięcioma",
        6: "sześć sześciu sześcioma",
        7: "siedem siedmiu siedmioma",
        8: "osiem ośmiu ośmioma",
        9: "dziewięć dziewięciu dziewięcioma",
        10: "dziesięć dziesięciu dziesięcioma",
        11: "jedenaście jedenastu jedenastoma",
        12: "dwanaście dwunastu dwunastoma",
        13: "trzynaście trzynastu trzynastoma",
        14: "czternaście czternastu czternastoma",
        15: "piętnaście piętnastu piętnastoma",
        16: "szesnaście szesnastu szesnastoma",
        17: "siedemnaście siedemnastu siedemnastoma",
        18: "osiemnaście osiemnastu osiemnastoma",
        19: "dziewiętnaście dziewiętnastu dziewiętnastoma",
        20: "dwadzieścia dwudziestu dwudziestoma",
        30: "trzydzieści trzydziestu trzydziestoma",
        40: "czterdzieści czterdziestu czterdziestoma",
        50: "pięćdziesiąt pięćdziesięciu pięćdziesięcioma",
        60: "sześćdziesiąt sześćdziesięciu sześćdziesięcioma",
        70: "siedemdziesiąt siedemdziesięciu siedemdziesięcioma",
        80: "osiemdziesiąt osiemdziesięciu osiemdziesięcioma",
        90: "dziewięćdziesiąt dziewięćdziesięciu dziewięćdziesięcioma",
        100: "sto stu stoma",
        200: "dwieście dwustu",
        300: "trzysta trzystu",
        400: "czterysta czterystu",
        500: "pięćset pięciuset",
        600: "sześćset sześciuset",
        700: "siedemset siedmiuset",
        800: "osiemset ośmiuset",
        900: "dziewięćset dziewięciuset",
        1000: "tysiąc tysiąca tysiące tysięcy tysiącom tysiącami tysiącach",
        10**6: "milion miliona miliony milionów",
    }

    def number_word(value: int) -> NumberWord:
        if value >= 1000:
            return NumberWord(value, "scale")
        if value >= 100:
            return NumberWord(value, "hundred")
        if value >= 20:
            return NumberWord(value, "ten")
        return NumberWord(value, "teen" if value >= 10 else "unit")

    return {word: number_word(value) for value, text in forms.items() for word in text.split()}


_QUANTITIES: Final = {
    "extension_factor": r"współczynnik\w* wydłużenia modułu",
    "modulus": r"moduł\w*|modułu|module",
    "diameter": r"średnic\w*",
    "radius": r"promie(?:ń|nia|niu|niem|nie|ni)",
    "head": r"wysokoś\w+ (?:ciśnienia )?metalostatyczn\w+|wysokoś\w+ ciśnienia",
    "height": r"(?<!na )wysokoś\w+|wysok\w{1,3}",
    "thickness": r"gruboś\w+|grub\w{1,3}|ściank\w*|ścian\w*",
    "width": r"szerokoś\w+|szerok\w{1,3}",
    "length": r"długoś\w+|dług\w{1,3}",
    "depth": r"głębokoś\w+",
    "edge": r"krawędzi\w*|krawędź|bok(?:u|i|iem|ach|ów)?",
    "spacing": r"rozmiar\w* woksel\w*|woksel\w*",
    "prominence": r"wysokoś\w+ maksimum",
    "distance": r"odległoś\w+|odsunięci\w+|przesunięci\w+",
    "level": r"poziom\w*|na wysokości",
    "deficit": r"niedob\w+|niedobór",
    "volume": r"(?<!udział wypełnionej )objętoś\w+",
    "area": r"pol(?:e|a|u|em)|powierzchni\w*|przekr(?:ój|oju|oje|ojów|ojem)",
    "mass": r"mas(?:a|y|ę|ą|ie)|waż(?:y|ą|ący|ące|ącego)|wag(?:a|i|ę)",
    "density": r"gęstoś\w+",
    "superheat": r"przegrzani\w+|różnic\w* temperatur\w*",
    "temperature": r"temperatur\w*|likwidus|solidus",
    "slenderness": r"stosun\w+ wysokości do średnicy|smukłoś\w+|h/d",
    "pour_rate": r"wydajnoś\w+ zalewania",
    "any_flow": r"(?:natężeni\w+ )?przepływ\w*|wydat\w+",
    "flow": r"przepływ\w* objętościow\w+",
    "mass_flow": r"przepływ\w* masow\w+",
    "factor": r"współczynnik\w*",
    "velocity": r"prędkoś\w+",
    "pour_time": r"czas\w* (?:zalewania|wypełniania)|form\w+ wypełnia się w",
    "solidification_time": r"czas\w* krzepnięcia|krzepn\w+",
    "latent_heat": r"ciepł\w+ krzepnięcia",
    "heat_capacity": r"ciepł\w+ właściw\w+",
    "conductivity": r"przewodnoś\w+(?: cieplna)?",
    "loss_coefficient": r"współczynnik\w* (?:wydatku|strat)",
    "pour_coefficient": r"współczynnik\w*",
    "angle": r"kąt\w*|pochyleni\w+",
    "margin": r"zapas\w*(?: modułu| bezpieczeństwa)?",
    "efficiency": r"sprawnoś\w+",
    "yield": r"uzysk\w*",
    "shrinkage": r"skurcz\w*",
    "ratio": r"stosun\w+|przełożeni\w+",
    "fraction": r"udział\w*",
    "time": r"czas\w*|trwa",
    "size": (
        r"rozmiar\w*|wymiar\w*|sześcian\w*|płyt\w*|blok\w*|walc(?:a|u|em|e|ów)?|walec|"
        r"skrzyn\w*|pręt\w*"
    ),
}

_OBJECTS: Final = {
    "riser": r"nadlew\w*",
    "neck": r"szyj(?:k\w*|ce)|szyjek|przewęże(?:ni\w*|ń)",
    "choke": r"zwężk\w*|zwężek",
    "sprue": r"wlew\w* główn\w+",
    "runner": r"bel(?:ka|ki|ce|kę|ką|ek) wlewow\w+",
    "ingate": r"wlew\w* doprowadzając\w+",
    "hot_spot": (
        r"(?:gorąc\w+ |ciepln\w+ )?"
        r"(?:węz(?:eł|ła|łu|łem|ły|łów|łach|łom|łami)|węźle)(?: ciepln\w+)?"
    ),
    "zone": r"stref\w*",
    "casting": r"odlew(?:u|em|ie|y|ów|om|ach|ami)?",
    "mold": r"(?<!do )form(?:a|y|ę|ą|ie)",
    "filter": r"filtr\w*",
    "chill": r"ochładzalnik\w*",
    "core": r"rdze(?:ń|nia|niu|niem|nie|ni)",
    "analysis": r"analiz\w*",
}

_MONTHS: Final = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)

_ORDINALS: Final = {
    r"pierwsz\w+": 1,
    r"drug(?:i|a|ą|ie|iej|iego|im|iemu)": 2,
    r"trzeci\w*": 3,
    r"czwart\w+": 4,
    r"piąt\w+": 5,
    r"szóst\w+": 6,
    r"siódm\w+": 7,
    r"ósm\w+": 8,
    r"dziewiąt\w+": 9,
    r"dziesiąt\w+": 10,
}

LEXICON: Final = Lexicon(
    units=_UNITS,
    number_words=_number_words(),
    both=r"ob(?:a|ie|u)",
    and_words=r"i|oraz|lub",
    to_words=r"do",
    per_words=r"na",
    one="jeden|jedna|jedno|jednego|jednej|jednym|jedną|jednemu",
    decimal_words="przecinek|kropka",
    and_a_half="i pół",
    scales={
        "tys.": 1000,
        "tys": 1000,
        "tysiąc": 1000,
        "tysiąca": 1000,
        "tysiące": 1000,
        "tysięcy": 1000,
        "mln": 10**6,
        "miliona": 10**6,
        "miliony": 10**6,
        "milionów": 10**6,
    },
    minus="minus",
    relative=(
        r"pół|poł(?:owa|owę|owy|owie|ową)|ćwierć|ćwierci|półtor(?:a|ej)|dwukrot\w+|trzykrot\w+|"
        r"czterokrot\w+|pięciokrot\w+|dziesięciokrot\w+|wielokrot\w+|podw(?:oj|ój)\w+|"
        r"potr(?:oj|ój)\w+|rząd wielkości|"
        # One word for a number and its unit: "czterdziestomilimetrowy".
        r"(?!parametr|geometr|symetr|asymetr|beton)\w*(?:metrow|calow|kilow|gramow|tonow|sekundow|"
        r"minutow|godzinn|procentow|litrow)\w*|"
        r"(?:jedno|dwu|trzy|trój|cztero|pięcio|sześcio|wielo)(?:stopniow|dniow|tygodniow|strefow|"
        r"nadlewow|wlewow|częściow)\w*|\w{3,}krotn\w+|zerow\w+"
    ),
    relative_after=(
        r"-?krotn\w+|punkt\w* procentow\w+|p\.?p\.?|więcej|mniej|wyższ\w+|niższ\w+|"
        r"większ\w+|mniejsz\w+|dłuższ\w+|krótsz\w+|grubsz\w+|cieńsz\w+|cięższ\w+|lżejsz\w+|"
        r"szybsz\w+|wolniejsz\w+"
    ),
    ordinal_fractions=(
        r"trzeci(?:a|e|ch|ą|ej)|czwart(?:a|e|ych|ą|ej)|piąt(?:a|e|ych|ą|ej)|szóst(?:a|e|ych)|"
        r"ósm(?:a|e|ych)|dziesiąt(?:a|e|ych|ą|ej)|drug(?:a|ie|iej|ą)"
    ),
    before_unit=(
        r"w|we|na|do|z|ze|i|oraz|lub|albo|jako|od|za|o|to|jednost\w+|jest|co|ten|ta|tej|tym"
    ),
    unit_header=r"jedn(?:\.|ostk\w+)",
    single_units=(
        r"(?:(?:mili|centy|decy)?metr|cal|(?:kilo)?gram|ton(?:a|ę)|sekund(?:a|ę)|minut(?:a|ę)|"
        r"godzin(?:a|ę)|dob(?:a|ę)|litr|stopień)"
    ),
    vague=(
        r"kilkanaście|kilkunastu|kilkadziesiąt|kilkudziesięciu|kilkaset|kilkuset|dziesiątki|"
        r"dziesiątek|dziesiątka|setk(?:a|i|ę|ą)|setek|tysiące|tuzin\w*|kopa|"
        r"(?:dwój|trój|czwór|piąt|szóst)(?:ka|ki|kę|ką|ce)|kwadrans\w*|tydzień|tygodni\w*|"
        r"miesiąc\w*|"
        r"(?:kilka|kilku|parę|paru) (?:(?:mili|centy|decy)?metr\w*|cal\w*|(?:kilo)?gram\w*|ton\w*|"
        r"sekund\w*|minut\w*|godzin\w*|litr\w*|stopni\w*|procent\w*|mm|cm|kg|nadlew\w*|stref\w*)"
    ),
    connectors=r"do|i|oraz|lub|albo|na|a",
    months={month: number for number, month in enumerate(_MONTHS, 1)},
    label_nouns=r"krok\w*|opcj\w+|tabel\w+|rysun\w+|pytani\w+|wariant\w*|scenariusz\w*",
    count_nouns=r"krok\w*|opcj\w+|sposob\w+|powod\w+|pytani\w+|pytań|wariant\w*|rzeczy",
    label_signs=r"nr\.?|numer|#",
    ordinals=_ORDINALS,
    below=(
        r"mniej niż|poniżej|co najwyżej|najwyżej|maksymalnie|mniejsz\w+ (?:niż|od)|"
        r"niższ\w+ (?:niż|od)|krótsz\w+ (?:niż|od)|nie (?:może |powinna )?przekr(?:acza|oczyć)|"
        r"nie więcej niż"
    ),
    above=(
        r"więcej niż|powyżej|ponad|co najmniej|większ\w+ (?:niż|od)|wyższ\w+ (?:niż|od)|"
        r"dłuższ\w+ (?:niż|od)|(?<!nie )przekracza|nie mniej niż"
    ),
    abbreviations=r"ok|np|nr|tys|sek|godz|proc|st|kw|sześc|maks|tj|tzn",
    be_words=r"jest|są",
    gives_words=r"wynosi|to|jest równ\w+",
    quantity_link=r"w|na",
    number_of=r"liczb\w+",
    count_of=r"szt\.?",
    copula=(
        r"jest|są|to|wynosi|wynoszą|równ\w+(?: się)?|około|ok\.?|w przybliżeniu|mniej więcej|"
        r"dokładnie|tylko|zaledwie|ma|mają|o|na|prawie|niemal|osiąga|wartość"
    ),
    of_words=r"dla|w|we|na|przy|tego|tej|każd\w+",
    quantities=tuple(QuantityWord(words(text), kind) for kind, text in _QUANTITIES.items()),
    objects=tuple(ObjectWord(words(text), name) for name, text in _OBJECTS.items()),
    marks={
        "gravity": r"przyspieszeni\w+ (?:ziemski\w*|grawitac\w+)|grawitac\w+",
        "hidden": r"ukryt\w+",
        "shape": r"kształtu",
        "required": (
            r"(?:musi|muszą) mieć|wymagan\w+|wymaga(?! (?:własn\w+ |osobn\w+ )?nadlew)|"
            r"potrzebn\w+|potrzebuj(?:e|ą)(?! (?:własn\w+ |osobn\w+ )?nadlew)|konieczn\w+|"
            r"niezbędn\w+"
        ),
        "available": r"dostępn\w+",
        "top": r"górn\w+",
        "bottom": r"doln\w+",
        "total": r"całkowit\w+|łączn\w+|sum(?:a|y|ą|ę|ie)|razem|wszystk\w+",
        "minimum": (
            r"minimaln\w+|min\.?|minimum|najmniejsz\w+|najniższ\w+|najcieńsz\w+|"
            r"najkrótsz\w+|(?<!co )najmniej"
        ),
        "maximum": (
            r"maksymaln\w+|maks\.?|max\.?|maksimum|największ\w+|najwyższ\w+|najgrubsz\w+|"
            r"najdłuższ\w+|najwięcej"
        ),
        "peak": r"szczytow\w+",
        "average": r"średni(?:a|ą|ej|o|e|ego|ch|m)?|przeciętn\w+|typow\w+",
        "difference": r"różni\w+|zmian\w+|odchył\w+|tolerancj\w+",
        "share": (
            r"każd\w+|na jeden|na jedną|"
            r"na (?:wlew|nadlew|strefę|odlew|węzeł|szyjkę|formę|sztukę|część)"
        ),
        "limit": (
            r"granic\w*|limicie|granicz\w+|limit\w*|pr(?:óg|ogu|ogiem)|zakres\w*(?: ważności)?|"
            r"ważnoś\w+|dopuszczaln\w+|dozwolon\w+|krytyczn\w+"
        ),
        "pour": r"zalewa\w*|wlewan\w+|wlać|zalan\w+|zalać|masa metalu|masy metalu",
        "liquidus": r"likwidus\w*|liquidus",
        "solidus": r"solidus\w*",
        "liquid": r"ciekł\w+|płynn\w+",
        "solid": r"stał\w+",
        "inscribed": r"wpisan\w+",
        "cooling": r"chłodz\w+|stygnięci\w+|oddawani\w+ ciepła",
        "contact": r"styk\w*|kontakt\w*",
        "unattributed": r"nieprzypisan\w+",
        "voxel": r"woksel\w*|wokselow\w+",
        "reference": r"odniesieni\w+|dokładn\w+|zamknięt\w+",
        "surface": r"powierzchni\w*",
        "literature": r"literatur\w+",
        "safety": r"bezpieczeństw\w+",
        "loss": r"strat\w*",
        "effective": r"efektywn\w+|skuteczn\w+",
        "manual": r"ręczn\w+",
        "triangle": r"trójkąt\w*",
        "regional": r"regionaln\w+|lokaln\w+",
        "snap": r"przesun\w+|dosun\w+",
        "uncertainty": r"niepewnoś\w+",
        "gating": r"układ\w* wlewow\w+",
        "parting": r"podział\w*",
        "plane": r"płaszczyzn\w*",
        "metal": r"metal\w*",
        "gate": r"wlew\w*",
        "above": r"nad|powyżej",
        "filled": r"wypełnion\w+(?: objętości)?",
        "exceeds": r"przekracz\w+",
    },
    splitters=(
        r"i|oraz|a|lub|albo|ale|natomiast|zaś|z|ze|przy|powyżej|poniżej|ponad|niż|od|do|czyli|"
        r"tj\.?|z czego|co|który|która|które"
    ),
    clause_starts=(
        r"bo|ponieważ|gdyż|więc|dlatego|zatem|co|który|która|które|ale|a|i|oraz|lub|albo|jeśli|"
        r"jeżeli|gdy|kiedy|natomiast|zaś|choć|chociaż|według|zgodnie|niż"
    ),
    conclusions=r"więc|dlatego|zatem|bo|ponieważ|gdyż",
    count_adjectives=r"osobn\w+|różn\w+|oddzieln\w+|ciepln\w+|lokaln\w+",
    plain=(
        r"że|przyjmij|to|ten|ta|te|tego|tej|tym|tą|tę|ona|on|ono|one|oni|jego|jej|ich|ob(?:a|ie|u)|się|tu|"
        r"tutaj|też|"
        r"także|również|natomiast|czyli|tj|tzn|np|więc|proszę|sam|sama|samo|własn\w+|swój|"
        r"odpowiednio|uwaga|"
        r"jest|są|był\w*|być|będzie|będą|wynosi|wynoszą|ma|mają|mieć|daje|dając|co daje|"
        r"podaje|podają|zwraca|zwrócił\w*|pokazuje|znalazł\w*|znaleziono|"
        r"wykryto|wskazuje|stanowi|odpowiada|zawiera|powinien|powinna|powinno|musi|należy|"
        r"połącz|umieść|wypełnia się|należy do|trzeba|potrzeba|płynie|przez|"
        r"która|który|które|której|którego|dlatego|"
        r"mieści się|mieszczą się|mieszczą|mieści|stoi|stoją|sprawdź|traktuj(?: \w+)? ostrożnie|"
        r"nie (?:potrzebuj(?:e|ą)|wymaga(?:ją)?)|inn\w+|"
        r"proponuję|zalecan\w+|proponowan\w+|użyj|zastosuj|wybran\w+|liczy|"
        r"wystarcza|wystarczy|wystarczając\w+|zasila|zasilan\w+|"
        r"nieco|znacznie|wyraźnie|trochę|wpływa\w* do formy|"
        r"do formy|z prędkością|z czego|porówna\w+|dobr\w+|leży|leżą|"
        r"w|we|z|ze|o|dla|przy|do|od|na|bo|ponieważ|gdyż|zatem|wymaga|potrzebuj(?:e|ą)|i|"
        r"oraz|a|lub|albo|między|pomiędzy|ale|niż|jako|u|"
        r"około|ok|mniej więcej|w przybliżeniu|dokładnie|tylko|zaledwie|prawie|niemal|"
        r"zaokrągl\w+|wartoś\w+|liczb\w+|wynik\w*|jednost\w+|wielkoś\w+|"
        r"częś\w+|detal\w*|model\w*|projekt\w*|brył\w*|kształt\w*|geometri\w+|"
        r"geometryczn\w+|układ\w*|narzędzi\w+|oblicze\w+|reguł\w+|walcow\w+|cał(?:y|a|e|ego|ej|ą)|"
        r"zasilani\w+|ostrzeż\w+|odpowied\w+|podsumowani\w+|zapisan\w+|otwart\w+|pierwsz\w+|"
        r"ostatni\w+|kul(?:i|a|ę|ą)|promie\w+|"
        r"przegląd|zaleceni\w+|propozycj\w+|dane|danych|właściwoś\w+|nazw\w+|pozycj\w+|rodzaj"
    ),
    but=r"ale|jednak|natomiast|lecz",
    by_user=(
        r"(?:twój|twoj\w+|pańsk\w+)(?: (?:detal|odlew|model))?|"
        r"podan\w+|podałeś|podałaś|podał|podała|zadan\w+|napisał\w*"
    ),
    calculated=r"oblicz\w+|wylicz\w+|policz\w+|wynik\w*",
    attribute=r"(?:o|przy|dla|z)(?: \w+| [\w/]+ =)? $",
    before_value=r"osiąga|równ(?:a|y|e)|równa się|równ\w+ jest|w porównaniu (?:z|do)",
    amount=r"o|po",
    not_labels=r"razy|szt\.?|sztuk\w*",
    within=r"między|pomiędzy|w zakresie(?: od)?|w granicach(?: od)?",
    warning=r"ostrzeże\w+|ostrzega\w*|uwaga|niezweryfikowan\w+|niepotwierdzon\w+",
    conditions=r"gdy|kiedy|jeśli|jeżeli|dopóki|o ile",
    flaws=(
        r"za|zbyt|mało|dużo|grub\w+|cienk\w+|nisk\w+|wysok\w+|mał\w+|duż\w+|cieńsz\w+|"
        r"oszacowan\w+|siatk\w+|dopuszcza|przekroczon\w+|niepewn\w+|niedokładn\w+"
    ),
    outside=(
        r"wykracza\w* poza (?:\w+ )?(?:zakres\w*(?: ważności)?(?: reguły)?|granic\w*)|"
        r"poza (?:\w+ )?(?:zakres\w*(?: ważności)?(?: reguły)?|granic\w*)|"
        r"(?:nie mieści się|nie leży) w (?:\w+ )?zakres\w*|przekracza\w* (?:\w+ )?"
        r"(?:zakres\w*|granic\w*|limit\w*)|(?:powyżej|ponad) (?:\w+ )?(?:granic\w*|limit\w*)|"
        r"bez (?:zweryfikowanego |potwierdzonego )?źródła|"
        r"brak (?:zweryfikowanego |potwierdzonego )?źródła"
    ),
    inside=(
        r"(?<!nie )(?:mieści|mieszczą|leży|leżą) się w (?:\w+ )?"
        r"(?:zakres\w*(?: ważności)?(?: reguły)?|granic\w*)|"
        r"(?<!nie )(?<!nie mieści się )(?<!nie leży )w (?:\w+ )?(?:zakresie|granicach)"
    ),
    negation=(
        r"nie|brak\w*|bez|żad\w+|zero|nic|ani|nigdy|zignor\w+|nieistotn\w+|pomi\w+|woln\w+|"
        r"usunięt\w+"
    ),
)
