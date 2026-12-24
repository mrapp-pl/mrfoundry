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
        2: "dwa dwie dwóch dwu dwom dwóm dwoma dwiema dwoje",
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
    "height": r"wysokoś\w+|wysok\w{1,3}",
    "thickness": r"gruboś\w+|grub\w{1,3}|ściank\w*|ścian\w*",
    "width": r"szerokoś\w+|szerok\w{1,3}",
    "length": r"długoś\w+|dług\w{1,3}",
    "depth": r"głębokoś\w+",
    "edge": r"krawędzi\w*|krawędź|bok(?:u|i|iem|ach|ów)?",
    "spacing": r"rozmiar\w* woksel\w*|woksel\w*",
    "prominence": r"wysokoś\w+ maksimum",
    "distance": r"odległoś\w+|odsunięci\w+|przesunięci\w+",
    "level": r"poziom\w*",
    "deficit": r"niedob\w+|niedobór",
    "volume": r"objętoś\w+",
    "area": r"pol(?:e|a|u|em)|powierzchni\w*|przekr(?:ój|oju|oje|ojów|ojem)",
    "mass": r"mas(?:a|y|ę|ą|ie)|waż(?:y|ą|ący|ące|ącego)|wag(?:a|i|ę)",
    "density": r"gęstoś\w+",
    "superheat": r"przegrzani\w+|różnic\w* temperatur\w*",
    "temperature": r"temperatur\w*|likwidus|solidus",
    "pour_rate": r"wydajnoś\w+ zalewania",
    "flow": r"przepływ\w*",
    "velocity": r"prędkoś\w+",
    "pour_time": r"czas\w* (?:zalewania|wypełniania)",
    "solidification_time": r"czas\w* krzepnięcia|krzepn\w+",
    "latent_heat": r"ciepł\w+ krzepnięcia",
    "heat_capacity": r"ciepł\w+ właściw\w+",
    "conductivity": r"przewodnoś\w+(?: cieplna)?",
    "loss_coefficient": r"współczynnik\w* (?:wydatku|strat)",
    "pour_coefficient": r"współczynnik\w*",
    "angle": r"kąt\w*|pochyleni\w+",
    "margin": r"zapas\w*(?: modułu)?",
    "efficiency": r"sprawnoś\w+",
    "yield": r"uzysk\w*",
    "shrinkage": r"skurcz\w*",
    "ratio": r"stosun\w+|smukłoś\w+|przełożeni\w+",
    "fraction": r"udział\w*",
    "time": r"czas\w*|trwa",
    "size": (
        r"rozmiar\w*|wymiar\w*|sześcian\w*|płyt\w*|blok\w*|walc\w*|walec|kul(?:a|i|ę|ą)|"
        r"skrzyn\w*|pręt\w*"
    ),
}

_OBJECTS: Final = {
    "riser": r"nadlew\w*",
    "neck": r"szyjk\w*|przewężeni\w*",
    "choke": r"zwężk\w*|zwężek",
    "sprue": r"wlew\w* główn\w+",
    "runner": r"bel(?:ka|ki|ce|kę|ką|ek) wlewow\w+",
    "ingate": r"wlew\w* doprowadzając\w+",
    "hot_spot": r"(?:gorąc\w+ |ciepln\w+ )?węz(?:eł|ła|łu|łem|ły|łów|łach|le)(?: ciepln\w+)?",
    "zone": r"stref\w*",
    "casting": r"odlew(?:u|em|ie|y|ów|om|ach|ami)?",
    "mold": r"form(?:a|y|ę|ą|ie)",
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
    one="jeden|jedna|jedno|jednego|jednej|jednym|jedną|jednemu",
    number_joiner="(?!)",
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
        r"\w+(?:milimetrow|centymetrow|kilogramow|tonow|sekundow|minutow|procentow|litrow)\w*"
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
    vague=(
        r"kilkanaście|kilkunastu|kilkadziesiąt|kilkudziesięciu|kilkaset|kilkuset|dziesiątki|"
        r"dziesiątek|setki|setek|tysiące|tuzin\w*|kopa"
    ),
    connectors=r"do|i|oraz|lub|albo|na|a",
    months={month: number for number, month in enumerate(_MONTHS, 1)},
    label_nouns=r"krok\w*|opcj\w+|tabel\w+|rysun\w+|pytani\w+|wariant\w*|scenariusz\w*",
    count_nouns=r"krok\w*|opcj\w+|sposob\w+|powod\w+|pytani\w+|pytań|wariant\w*|rzeczy",
    label_signs=r"nr\.?|numer|#",
    ordinals=_ORDINALS,
    below=r"mniej niż|poniżej|co najwyżej|najwyżej|maksymalnie|mniejsz\w+ niż|niższ\w+ niż|do",
    above=r"więcej niż|powyżej|ponad|co najmniej|minimum|większ\w+ niż|wyższ\w+ niż|przekracza",
    copula=(
        r"jest|są|to|wynosi|wynoszą|równ\w+(?: się)?|około|ok\.?|w przybliżeniu|mniej więcej|"
        r"dokładnie|tylko|zaledwie|ma|mają|o|na|prawie|niemal|osiąga|wartość"
    ),
    of_words=r"dla|w|we|na|przy|tego|tej|każd\w+|z|ze",
    link_words=r"w|we|dla|na|przy|to|w przypadku|moduł|wartość",
    quantities=tuple(QuantityWord(words(text), kind) for kind, text in _QUANTITIES.items()),
    objects=tuple(ObjectWord(words(text), name) for name, text in _OBJECTS.items()),
    qualifiers={
        "required": r"wymagan\w+|wymaga|potrzebn\w+|potrzebuje|konieczn\w+",
        "available": r"dostępn\w+",
        "top": r"górn\w+",
        "bottom": r"doln\w+",
        "total": r"całkowit\w+|łączn\w+",
        "minimum": r"minimaln\w+|najmniejsz\w+",
        "maximum": r"maksymaln\w+|największ\w+|najwyższ\w+",
        "limit": r"granic\w*|limit\w*|pr(?:óg|ogu|ogiem)|zakres\w* ważności",
    },
    warning=(
        r"ostrzeże\w+|ostrzega\w*|uwaga|poza zakres\w+|poza granic\w+|przekracza\w*|przekroczon\w+|"
        r"niezweryfikowan\w+|niepotwierdzon\w+|bez (?:zweryfikowanego |potwierdzonego )?źródła|"
        r"brak (?:zweryfikowanego |potwierdzonego )?źródła|zbyt (?:duż\w+|mał\w+|wysok\w+|nisk\w+)"
    ),
    calculated=r"oblicz\w+|wylicz\w+|policz\w+|wynik\w*",
    no_warning=(
        r"(?:brak|bez|żadn\w+|zero|nie ma(?: żadn\w+)?|nie zawiera\w*(?: żadn\w+)?|"
        r"nie daje(?: żadn\w+)?) (?:\w+ )?ostrzeże\w+|nie przekracza\w*|nie (?:jest|są|leży) poza|"
        r"zignoruj\w* (?:\w+ )?ostrzeże\w+"
    ),
)
