"""Reads the numbers in the text of an answer, in English and in Polish.

:func:`read_numbers` returns every number with its place, its value and its unit. Nothing is left
out: a digit that no rule here can read gives a number of the kind :attr:`NumberKind.UNREADABLE`,
and the number check rejects it. So a form of writing that was forgotten here can lead to a wrong
rejection but not to a number that nobody has looked at.

Formats
-------

* ``1234.5``, ``1,234.5``, ``1 234,5`` and ``1.234,5`` are one number, 1234.5.
* A single comma or point follows the language of the answer. ``1,234`` is 1234 in English and
  1.234 in Polish. ``1.234`` is 1.234 in English and unreadable in Polish, where it can mean both.
  A comma that cannot separate thousands (``12,5``) is a decimal comma in English too.
* ``1.2e-3``, ``1.2·10^-3``, ``10^6``, ``3/4`` and ``1 1/2``.
* ``1.2 thousand`` and the number words of the language of the answer; the words of the other
  language are read too, except the few that mean something else (``ten`` is "this" in Polish).
* A number without a unit takes the unit of the next one in a range or a list: ``4 to 8 mm``,
  ``100 x 50 x 20 mm``.
* ``2 min 30 s`` is one time.
"""

import re
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from fractions import Fraction
from typing import Final, Literal

from mrfoundry.assistant.lexicon import LEXICONS, OBJECT_WORDS, QUANTITY_WORDS, any_of
from mrfoundry.assistant.lexicon_types import NumberWord
from mrfoundry.assistant.shown_text import UNREADABLE
from mrfoundry.assistant.text_tables import TextTables
from mrfoundry.assistant.text_units import TextUnit, read_unit

__all__ = [
    "AnswerLanguage",
    "NumberKind",
    "TextNumber",
    "named_units",
    "names_with_digits",
    "read_numbers",
]

AnswerLanguage = Literal["en", "pl"]


class NumberKind(StrEnum):
    """What a number in a text is."""

    VALUE = "value"
    """A quantity, a ratio or a count."""
    LABEL = "label"
    """The number of a part: ``zone 2``."""
    NAME = "name"
    """A part of a name: ``EN-GJS-500-7``."""
    LIST_MARKER = "list_marker"
    """The number of a list item. The items must be numbered 1, 2, 3 and so on."""
    TEXT_LABEL = "text_label"
    """A number that only structures the text: ``step 2``, ``two options``."""
    DATE = "date"
    RELATIVE = "relative"
    """A comparison the author of the text made: ``twice``, ``15 % more``."""
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class TextNumber:
    """One number in a text (the plain form of :mod:`mrfoundry.assistant.shown_text`)."""

    start: int
    end: int
    """Place of the number with its unit."""
    kind: NumberKind
    value: Fraction | None = None
    """The number as written, in :attr:`unit`; of a label the number of the part."""
    half_step: Fraction = Fraction(0)
    """Half of the last digit shown; 0 for a number that is written exactly (``3/4``)."""
    significant_digits: int = 0
    """Digits shown from the first nonzero one, zeros at the end included."""
    unit: TextUnit | None = None
    """The unit in the text, ``None`` when there is none."""
    object_name: str | None = None
    """The part a label belongs to, a key of
    :data:`~mrfoundry.assistant.lexicon_types.OBJECT_LOG_NAMES`."""
    problem: str = ""
    """Why the number cannot be read."""


_EN_DASH: Final = "\u2013"
_LETTER: Final = r"[^\W\d_]"
_MAX_DIGITS: Final = 40
"""More digits than any number in the log has. It bounds the work for a hostile text."""
_NAME_RE: Final = re.compile(rf"(?<![\w.,]){_LETTER}\w*(?:[-_./:+]\w+)*")
_SPACED_NAME_RE: Final = re.compile(
    r"(?<!\w)[A-Z]{2,}(?:[ -][A-Z]{1,4})* \d[\w-]*(?::\d{4})?(?!\w)"
)
_DIMENSION_WORD_RE: Final = re.compile(r"(?<![\w.,])[23]-?D(?!\w)")
_FORMULAS: Final = frozenset({"co2", "sio2", "h2o", "al2o3"})
"""Formulas with a digit that are the same in every text."""

_YEARS: Final = range(1900, 2100)
_ISO_DATE_RE: Final = re.compile(
    r"(?<![\w.,-])(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?(?![\w-])(?![.,]\d)"
)
_SHORT_DATE_RE: Final = re.compile(
    r"(?<![\w.,/-])(?P<day>\d{1,2})(?P<sep>[./])(?P<month>\d{1,2})(?P=sep)(?P<year>\d{4})"
    r"(?![\w/-])(?![.,]\d)"
)
_MONTHS: Final = {name: number for lex in LEXICONS.values() for name, number in lex.months.items()}
_MONTH: Final = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WORD_DATE_RES: Final = (
    re.compile(
        rf"(?<![\w.,-])(?P<day>\d{{1,2}})(?:st|nd|rd|th|\.)? (?P<name>{_MONTH})\.?,? "
        r"(?P<year>\d{4})(?!\w)(?![.,]\d)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?<!\w)(?P<name>{_MONTH})\.? (?P<day>\d{{1,2}})(?:st|nd|rd|th)?,? "
        r"(?P<year>\d{4})(?!\w)(?![.,]\d)",
        re.IGNORECASE,
    ),
)

_LIST_MARKER_RE: Final = re.compile(r"(?m)^[ ]*(?:[-+•>] )?(?P<number>\d{1,2})[.)](?= +\S)")
_SIGNS: Final = "|".join(lexicon.label_signs for lexicon in LEXICONS.values())
_AND_WORDS: Final = "|".join(lexicon.and_words for lexicon in LEXICONS.values())
_TO_WORDS: Final = "|".join(lexicon.to_words for lexicon in LEXICONS.values())
_AND: Final = rf"(?:, | ?[-\u2013] ?|,? (?:{_AND_WORDS}|{_TO_WORDS}) )"
_LABEL_NUMBER: Final = r"\d{1,3}(?![\w%])(?![.,]\d)"
_ROMAN: Final = {
    text: number
    for number, text in enumerate(["II", "III", "IV", "V", "VI", "VII", "VIII", "IX"], 2)
}

_GROUPED_RE: Final = re.compile(
    r"\d{1,3}(?P<group>[ ,.])\d{3}(?:(?P=group)\d{3})*(?!\d)"
    r"(?:(?!(?P=group))[.,](?P<decimals>\d+))?"
)
_PLAIN_RE: Final = re.compile(r"(?P<whole>\d*)(?:(?P<mark>[.,])(?P<decimals>\d+))?")
_E_RE: Final = re.compile(r"[eE](?P<power>[+-]?\d{1,3})(?!\w)(?![.,]\d)")
_TEN_POWER_RE: Final = re.compile(
    r" ?[x·⋅*] ?10\^\(?(?P<power>[+-]?\d{1,3})\)?(?!\w)(?![.,]\d)", re.IGNORECASE
)
_BARE_TEN_POWER_RE: Final = re.compile(r"10\^\(?(?P<power>[+-]?\d{1,3})\)?(?!\w)(?![.,]\d)")
_FRACTION_RE: Final = re.compile(
    r"(?:(?P<whole>\d+) )?(?P<numerator>\d+) ?/ ?(?P<denominator>\d+)(?![\w/])(?![.,]\d)"
)
_SCALES: Final = {
    word: factor for lexicon in LEXICONS.values() for word, factor in lexicon.scales.items()
}
_SCALE_RE: Final = re.compile(
    rf" ?(?P<word>{'|'.join(re.escape(w) for w in sorted(_SCALES, key=len, reverse=True))})(?!\w)",
    re.IGNORECASE,
)
_MINUS_WORD_RE: Final = re.compile(
    rf"(?<!\w)(?:{'|'.join(lexicon.minus for lexicon in LEXICONS.values())}) $", re.IGNORECASE
)
_MULTIPLIER_RE: Final = re.compile(r" ?x(?![\w ]| ?\d)|x (?!\d)", re.IGNORECASE)
_DIMENSION_SIGN_RE: Final = re.compile(r"x(?=\d)", re.IGNORECASE)
_RELATIVE_RE: Final = any_of("relative")
_RELATIVE_AFTER_RE: Final = re.compile(
    rf"[ -]?(?:{'|'.join(lexicon.relative_after for lexicon in LEXICONS.values())})(?!\w)",
    re.IGNORECASE,
)
_ORDINAL_FRACTION_RE: Final = re.compile(
    rf"[ -](?:{'|'.join(lexicon.ordinal_fractions for lexicon in LEXICONS.values())})(?!\w)",
    re.IGNORECASE,
)
_A_FRACTION_RE: Final = re.compile(
    rf"(?<!\w)an? (?:{LEXICONS['en'].ordinal_fractions})(?= of\b| the\b| as\b|[.,;)]|\n|$)",
    re.IGNORECASE,
)
_VAGUE_RE: Final = any_of("vague")
_COUNT_NOUN_RE: Final = re.compile(
    rf" (?:{'|'.join(lexicon.count_nouns for lexicon in LEXICONS.values())})(?!\w)", re.IGNORECASE
)
_CONNECTOR_RE: Final = re.compile(
    rf" ?(?:[,\u2013\u2014\-/x+]|(?:, ?)?(?<!\w)"
    rf"(?:{'|'.join(lexicon.connectors for lexicon in LEXICONS.values())})(?!\w)) ?",
    re.IGNORECASE,
)
_TIME_GAP_RE: Final = re.compile(rf" ?(?:,|{_AND_WORDS})? ?")
_WORD_RE: Final = re.compile(rf"{_LETTER}+\.?")
_TOKEN_RE: Final = re.compile(rf"\S*(?:\d|{UNREADABLE})\S*")
_CHUNK_END: Final = ".,;:!?)]}\"'»”"


@dataclass(slots=True)
class _Reader:
    text: str
    language: AnswerLanguage
    known_names: Collection[str]
    numbers: list[TextNumber] = field(default_factory=list)
    explained: set[int] = field(default_factory=set)
    """Places of characters that a rule has read."""

    def add(self, number: TextNumber) -> None:
        self.numbers.append(number)
        self.explain(number.start, number.end)

    def explain(self, start: int, end: int) -> None:
        self.explained.update(range(start, end))

    def is_free(self, start: int, end: int) -> bool:
        return self.explained.isdisjoint(range(start, end))


def _decimal_mark_problem(whole: str, mark: str, decimals: str, language: AnswerLanguage) -> bool:
    """Whether a single point in Polish can be a decimal point and a thousands mark."""
    can_be_group = len(decimals) == 3 and 1 <= len(whole) <= 3 and whole[0] != "0"
    return language == "pl" and mark == "." and can_be_group


@dataclass(frozen=True, slots=True)
class _Numeral:
    value: Fraction
    half_step: Fraction
    significant_digits: int
    end: int
    problem: str = ""


def _numeral(digits: str, decimals: str, end: int) -> _Numeral:
    if len(digits) + len(decimals) > _MAX_DIGITS:
        return _Numeral(Fraction(0), Fraction(0), 0, end, "the number has too many digits")
    value = Fraction(int(digits + decimals), 10 ** len(decimals))
    shown = (digits + decimals).lstrip("0")
    return _Numeral(value, Fraction(1, 2 * 10 ** len(decimals)), len(shown), end)


def _read_digits(text: str, start: int, language: AnswerLanguage) -> _Numeral:
    """Read the digits at ``start`` without sign, exponent or unit."""
    grouped = _GROUPED_RE.match(text, start)
    if grouped is not None and grouped[0][0] != "0":
        mark, decimals = grouped["group"], grouped["decimals"] or ""
        whole_text = grouped[0][: len(grouped[0]) - len(decimals) - (1 if decimals else 0)]
        whole = whole_text.replace(mark, "")
        single_mark = whole_text.count(mark) == 1 and not decimals
        # One comma or point alone is a thousands mark only for a comma in English.
        if mark == " " or not single_mark or (mark == "," and language == "en"):
            return _numeral(whole, decimals, grouped.end())
    plain = _PLAIN_RE.match(text, start)
    assert plain is not None  # it also matches the empty text
    whole, decimals = plain["whole"], plain["decimals"] or ""
    numeral = _numeral(whole, decimals, plain.end())
    if decimals and whole and _decimal_mark_problem(whole, plain["mark"], decimals, language):
        return replace(numeral, problem="a point in Polish can mark decimals or thousands")
    return numeral


def _read_numeral(text: str, start: int, language: AnswerLanguage) -> _Numeral:
    """Read a number without sign and unit: digits, exponent, fraction and scale word."""
    if power := _BARE_TEN_POWER_RE.match(text, start):
        return _Numeral(Fraction(10) ** int(power["power"]), Fraction(0), 1, power.end())
    fraction = _FRACTION_RE.match(text, start)
    if fraction is not None and len(fraction[0]) > _MAX_DIGITS:
        return _numeral(fraction[0], "", fraction.end())
    if fraction is not None and int(fraction["denominator"]):
        part = Fraction(int(fraction["numerator"]), int(fraction["denominator"]))
        return _Numeral(int(fraction["whole"] or 0) + part, Fraction(0), 1, fraction.end())
    numeral = _read_digits(text, start, language)
    for pattern in (_E_RE, _TEN_POWER_RE):
        if match := pattern.match(text, numeral.end):
            numeral = _scaled(numeral, Fraction(10) ** int(match["power"]), match.end())
            break
    match = _SCALE_RE.match(text, numeral.end)
    # Without regard to case, a dotted capital I matches "i" but has another lower-case form.
    if match is not None and (factor := _SCALES.get(match["word"].lower())):
        numeral = _scaled(numeral, Fraction(factor), match.end())
    return numeral


def _scaled(numeral: _Numeral, factor: Fraction, end: int) -> _Numeral:
    return replace(
        numeral, value=numeral.value * factor, half_step=numeral.half_step * factor, end=end
    )


def _is_unit(text: str, start: int, end: int) -> bool:
    """Whether ``text[start:end]`` is a unit such as ``cm2`` and no name."""
    unit = read_unit(text, start)
    return unit is not None and unit[1] >= end


def _has_digit(text: str) -> bool:
    return any(char.isdigit() for char in text)


def names_with_digits(text: str) -> frozenset[str]:
    """Return the names with a digit in ``text``, in lower case, e.g. ``en-gjs-500-7``.

    They are read from the question and from texts in the call log. An answer may repeat such
    a name; its digits are no result.
    """
    names = {
        match[0].casefold()
        for match in _NAME_RE.finditer(text)
        if _has_digit(match[0]) and not _is_unit(text, match.start(), match.end())
    }
    names.update(
        match[0].casefold()
        for match in _SPACED_NAME_RE.finditer(text)
        # "POUR TIME 30" is no name.
        if not any(word.pattern.search(match[0]) for word in QUANTITY_WORDS)
        and not any(word.pattern.search(match[0]) for word in OBJECT_WORDS)
    )
    return frozenset(names)


def _read_dates(reader: _Reader) -> None:
    for pattern in (_ISO_DATE_RE, _SHORT_DATE_RE, *_WORD_DATE_RES):
        for match in pattern.finditer(reader.text):
            groups = match.groupdict()
            name = groups.get("name")
            month = int(groups["month"]) if name is None else _MONTHS.get(name.lower(), 0)
            year = int(groups["year"])
            try:
                date(year, month, int(groups["day"]))
            except ValueError:
                continue
            free = reader.is_free(match.start(), match.end())
            if year in _YEARS and free and _unit_after(reader.text, match.end()) is None:
                reader.add(TextNumber(match.start(), match.end(), NumberKind.DATE))


def _read_names(reader: _Reader) -> None:
    text = reader.text
    for match in _SPACED_NAME_RE.finditer(text):
        is_quantity = _unit_after(text, match.end()) is not None  # "MASS 80 t"
        if (
            not is_quantity
            and match[0].casefold() in reader.known_names
            and reader.is_free(*match.span())
        ):
            reader.add(TextNumber(*match.span(), NumberKind.NAME))
    for match in _DIMENSION_WORD_RE.finditer(text):
        if reader.is_free(*match.span()):
            reader.add(TextNumber(*match.span(), NumberKind.NAME))
    for match in _NAME_RE.finditer(text):
        start, end = match.span()
        if not _has_digit(match[0]) or not reader.is_free(start, end):
            continue
        if _is_unit(text, start, end):
            reader.explain(start, end)
        elif match[0].casefold() in reader.known_names or match[0].casefold() in _FORMULAS:
            reader.add(TextNumber(start, end, NumberKind.NAME))


def _read_list_markers(reader: _Reader) -> None:
    expected = 1
    for match in _LIST_MARKER_RE.finditer(reader.text):
        number = int(match["number"])
        line_before = reader.text[max(0, match.start() - _SIGN_REACH) : match.start()].rstrip()
        if _IS_RE.search(f"{line_before} "):
            continue  # "the margin is", then "1) fine"
        if number in (1, expected):
            reader.add(TextNumber(*match.span("number"), NumberKind.LIST_MARKER, Fraction(number)))
            expected = number + 1


def _unit_after(text: str, end: int) -> tuple[TextUnit, int] | None:
    for gap in ("", " ", "-"):
        if text[end : end + len(gap)] == gap and (unit := read_unit(text, end + len(gap))):
            return unit
    return None


def _object_after(text: str, end: int) -> str | None:
    for word in OBJECT_WORDS:
        if text[end : end + 1] in (" ", "-") and word.pattern.match(text, end + 1):
            return word.name
    return None


def _label_numbers(text: str, start: int) -> Iterator[re.Match[str]]:
    """Yield the numbers of a list of labels at ``start``: ``1, 2 and 3``."""
    number = re.compile(_LABEL_NUMBER).match(text, start)
    joined = re.compile(rf"{_AND}(?P<number>{_LABEL_NUMBER})")
    while number is not None:
        after = number.end()
        if _unit_after(text, after) is not None or _object_after(text, after) is not None:
            return
        yield number
        following = joined.match(text, after)
        if following is None:
            return
        number = re.compile(r"\d+").match(text, following.start("number"))


_COUNT_BEFORE_RE: Final = re.compile(
    rf"(?:{'|'.join(lexicon.number_of for lexicon in LEXICONS.values())}) (?:\w+ )?$", re.IGNORECASE
)
_PLURAL_RE: Final = re.compile(r"(?<!analysi)s$")
_NOT_LABELS_RE: Final = re.compile(
    rf" ?(?:{'|'.join(lexicon.not_labels for lexicon in LEXICONS.values())})(?!\w)", re.IGNORECASE
)


def _read_labels(reader: _Reader) -> None:
    text = reader.text
    gap = re.compile(rf"[ -](?:(?:{_SIGNS}) ?)?|#", re.IGNORECASE)
    roman = re.compile(rf"(?:{'|'.join(sorted(_ROMAN, key=len, reverse=True))})(?!\w)")
    label_nouns = any_of("label_nouns")
    nouns = [(word.pattern, word.name) for word in OBJECT_WORDS] + [(label_nouns, None)]
    for pattern, name in nouns:
        kind = NumberKind.TEXT_LABEL if name is None else NumberKind.LABEL
        for noun in pattern.finditer(text):
            sign = gap.match(text, noun.end())
            if sign is None or _COUNT_BEFORE_RE.search(
                text, max(0, noun.start() - _SIGN_REACH), noun.start()
            ):
                continue
            numbers = [n for n in _label_numbers(text, sign.end())]
            if len(numbers) == 1 and (
                _PLURAL_RE.search(noun[0]) or _NOT_LABELS_RE.match(text, numbers[0].end())
            ):
                continue  # "I found zones 2": a count, not a name
            for number in numbers:
                if reader.is_free(*number.span()):
                    value = Fraction(int(number[0]))
                    reader.add(TextNumber(*number.span(), kind, value, object_name=name))
            if numeral := roman.match(text, sign.end()):
                value = Fraction(_ROMAN[numeral[0]])
                reader.add(TextNumber(*numeral.span(), kind, value, object_name=name))
    _read_ordinals(reader)


_NUMERIC_ORDINAL_RE: Final = re.compile(r"(?<![\w.,^-])(?P<number>\d{1,2})(?:st|nd|rd|th|\.)(?= )")


def _read_ordinals(reader: _Reader) -> None:
    """Read ``the second zone`` and ``2. strefa`` as labels."""
    text = reader.text

    def add(start: int, end: int, number: int) -> None:
        name = _object_after(text, end)
        if name is not None and reader.is_free(start, end):
            reader.add(TextNumber(start, end, NumberKind.LABEL, Fraction(number), object_name=name))

    for match in _NUMERIC_ORDINAL_RE.finditer(text):
        add(match.start(), match.end(), int(match["number"]))
    for lexicon in LEXICONS.values():
        for word, number in lexicon.ordinals.items():
            for match in re.finditer(rf"(?<!\w)(?:{word})(?!\w)", text, re.IGNORECASE):
                add(match.start(), match.end(), number)


def _read_phrases(reader: _Reader) -> None:
    """Find comparisons (``twice``) and vague counts (``dozens``)."""
    for pattern in (_RELATIVE_RE, _A_FRACTION_RE):
        for match in pattern.finditer(reader.text):
            if reader.is_free(*match.span()):
                reader.add(TextNumber(*match.span(), NumberKind.RELATIVE))
    for match in _VAGUE_RE.finditer(reader.text):
        if reader.is_free(*match.span()):
            problem = "a vague number has no source"
            reader.add(TextNumber(*match.span(), NumberKind.UNREADABLE, problem=problem))


# ---------------------------------------------------------------------------
# Number words
# ---------------------------------------------------------------------------

_POLISH_THIS: Final = frozenset({"ten"})
"""English number words that are other words in Polish."""


def _number_words(language: AnswerLanguage) -> dict[str, NumberWord]:
    words = dict(LEXICONS["pl"].number_words) | dict(LEXICONS["en"].number_words)
    if language == "pl":
        for word in _POLISH_THIS:
            del words[word]
    return words


_WORDS: Final = {"en": _number_words("en"), "pl": _number_words("pl")}
_ONES: Final = re.compile("|".join(lexicon.one for lexicon in LEXICONS.values()), re.IGNORECASE)
_BOTH: Final = re.compile("|".join(lexicon.both for lexicon in LEXICONS.values()), re.IGNORECASE)
_ROLE_RANK: Final = {"hundred": 3, "ten": 2, "teen": 1, "unit": 1}
_HALF_RE: Final = re.compile(
    rf" (?:{'|'.join(lexicon.and_a_half for lexicon in LEXICONS.values())})(?!\w)", re.IGNORECASE
)
_POINT_RE: Final = re.compile(
    rf" (?:{'|'.join(lexicon.decimal_words for lexicon in LEXICONS.values())}) ", re.IGNORECASE
)


@dataclass(slots=True)
class _WordSum:
    total: int = 0
    group: int = 0
    rank: int = 4
    """Rank of the last word: only a smaller one can follow it."""

    def add(self, word: NumberWord) -> bool:
        """Add a word; ``False`` when it starts a new number."""
        if word.role == "scale":
            if word.value == 100:
                if not 0 < self.group < 10:
                    return False
                self.group *= 100
                self.rank = 3
                return True
            if self.total and self.total % (word.value * 1000):
                return False
            self.total += max(self.group, 1) * word.value
            self.group = 0
            self.rank = 4
            return True
        rank = _ROLE_RANK[word.role]
        if rank >= self.rank or (word.role == "teen" and self.rank == 2):
            return False
        self.group += word.value
        self.rank = rank if word.role != "teen" else 1
        return True

    @property
    def value(self) -> int:
        return self.total + self.group


def _read_word_sum(
    text: str, first: re.Match[str], words: dict[str, NumberWord]
) -> tuple[int, int]:
    """Return the value of the number words that start at ``first`` and their end."""
    number = _WordSum()
    end = first.start()
    match: re.Match[str] | None = first
    word_re = re.compile(rf"{_LETTER}+")
    while match is not None:
        word = words.get(match[0].lower())
        if word is None:
            break
        if word.value == 100 and word.role == "scale" and not number.value:
            number.group, number.rank = 100, 3  # "a hundred"
        elif not number.add(word):
            break
        end = match.end()
        gap = re.compile(r"[ -]| and ").match(text, end)
        match = None if gap is None else word_re.match(text, gap.end())
        if match is not None and match[0].lower() == "and":
            match = word_re.match(text, match.end() + 1) if number.rank == 3 else None
    return number.value, end


_IS_RE: Final = re.compile(
    rf"(?<!\w)(?:{'|'.join(lexicon.gives_words for lexicon in LEXICONS.values())}) $", re.IGNORECASE
)
_INEXACT_RE: Final = re.compile(r"-(?:odd|ish|something|plus|to|some)(?!\w)", re.IGNORECASE)


def _read_number_words(reader: _Reader) -> None:
    text = reader.text
    words = _WORDS[reader.language]
    position = 0
    word_re = re.compile(rf"(?<!\w){_LETTER}+(?!\w)")
    while match := word_re.search(text, position):
        position = match.end()
        if match[0].lower() not in words or not reader.is_free(*match.span()):
            continue
        whole, end = _read_word_sum(text, match, words)
        value, half_step, digits = Fraction(whole), Fraction(1, 2), len(str(whole))
        if half := _HALF_RE.match(text, end):
            value, half_step, end = value + Fraction(1, 2), Fraction(0), half.end()
        elif point := _POINT_RE.match(text, end):
            decimals, decimals_end = _read_decimal_words(text, point.end(), words)
            if decimals:
                value += Fraction(int(decimals), 10 ** len(decimals))
                half_step = Fraction(1, 2 * 10 ** len(decimals))
                digits = len(f"{whole}{decimals}".lstrip("0"))
                end = decimals_end
        position = max(position, end)
        if _ORDINAL_FRACTION_RE.match(text, end):
            fraction_end = _ORDINAL_FRACTION_RE.match(text, end)
            assert fraction_end is not None
            reader.add(TextNumber(match.start(), fraction_end.end(), NumberKind.RELATIVE))
            continue
        is_one = (
            _ONES.fullmatch(text, match.start(), end) is not None
            or _BOTH.fullmatch(text, match.start(), end) is not None
        )
        after = _unit_after(text, end)
        if (
            is_one
            and after is None
            and _object_after(text, end) is None
            and not _IS_RE.search(text, max(0, match.start() - _SIGN_REACH), match.start())
        ):
            continue  # a pronoun: "one of the zones"
        if (
            text[end : end + 1] == "-"
            and after is None
            and _RELATIVE_AFTER_RE.match(text, end) is None
            and _object_after(text, end) is None
        ):
            if _INEXACT_RE.match(text, end) is None:
                continue  # "a two-part mold"
            numeral = _Numeral(value, half_step, digits, end, "an inexact number has no source")
            _add_value(reader, match.start(), numeral, sign=1)
            continue
        numeral = _Numeral(value, half_step, digits, end)
        _add_value(reader, match.start(), numeral, sign=_word_sign(text, match.start()))


def _read_decimal_words(text: str, start: int, words: dict[str, NumberWord]) -> tuple[str, int]:
    digits, end = "", start
    word_re = re.compile(rf"{_LETTER}+")
    position = start
    while (match := word_re.match(text, position)) and (word := words.get(match[0].lower())):
        if word.role not in ("unit", "ten", "teen") or (digits and word.role != "unit"):
            break
        if word.role == "ten":
            whole, end = _read_word_sum(text, match, words)
            return str(whole), end
        digits += str(word.value)
        end = match.end()
        position = end + 1
        if word.role == "teen" or text[end : end + 1] != " ":
            break
    return digits, end


# ---------------------------------------------------------------------------
# Values in digits
# ---------------------------------------------------------------------------


_SIGN_REACH: Final = 40
"""How many characters before a number can hold its sign and what decides about a dash."""


def _word_sign(text: str, start: int) -> int:
    return -1 if _MINUS_WORD_RE.search(text, max(0, start - _SIGN_REACH), start) else 1


def _sign(text: str, start: int) -> tuple[int, int, str]:
    """Return the sign of the number at ``start``, where it begins and a problem."""
    if _word_sign(text, start) < 0:
        return -1, start, ""
    before = text[max(0, start - _SIGN_REACH) : start]
    if before.endswith("+"):
        return 1, start, ""
    if before.endswith(("-", _EN_DASH)):
        outer = before[:-1]
        if not outer or outer[-1] in " \n([{=:≈~<>≤≥±|/\"'„“":
            if re.search(r"\d ?$|\d ?[^\W\d]{1,3} $", outer) and before[-1] == _EN_DASH:
                return 1, start, ""  # "4 \u20138 mm" is a range
            if re.search(r"\d $", outer):
                return 1, start, "a minus sign and a range look the same here"
            return -1, start - 1, ""
        return 1, start, ""  # "4-8", or a hyphen inside a word
    if re.search(r"(?<=\S) - $", before) and not re.search(r"[\d%] - $|[^\W\d]{1,3} - $", before):
        return 1, start, "a dash before a number can be a minus sign"
    return 1, start, ""


def _add_value(reader: _Reader, start: int, numeral: _Numeral, *, sign: int) -> None:
    """Add a value with the unit after it, or what else the words after it make of it."""
    text, end = reader.text, numeral.end
    unit = _unit_after(text, end)
    number = TextNumber(
        start,
        end if unit is None else unit[1],
        NumberKind.VALUE,
        sign * numeral.value,
        numeral.half_step,
        numeral.significant_digits,
        None if unit is None else unit[0],
        problem=numeral.problem,
    )
    if _RELATIVE_AFTER_RE.match(text, number.end) or (
        unit is None and _MULTIPLIER_RE.match(text, end)
    ):
        number = replace(number, kind=NumberKind.RELATIVE)
    elif unit is None and numeral.value.denominator == 1 and _COUNT_NOUN_RE.match(text, end):
        number = replace(number, kind=NumberKind.TEXT_LABEL)
    if numeral.problem:
        number = replace(number, kind=NumberKind.UNREADABLE)
    reader.add(number)


def _read_values(reader: _Reader) -> None:
    text = reader.text
    for match in re.finditer(r"(?<!\d)(?:(?<![\w.,])[.,])?\d", text):
        start = match.start()
        if not reader.is_free(start, match.end()):
            continue
        before = text[start - 1 : start]
        glued = bool(before) and (before.isalpha() or before in "_^'\\")
        if glued and not (before in "xX" and text[start - 2 : start - 1].isdigit()):
            continue  # a part of a name, left for _read_rest
        if text[max(start - 2, 0) : start - 1].isdigit() and before in ".,":
            continue  # the rest of 1.2.3
        numeral = _read_numeral(text, start, reader.language)
        following = text[numeral.end : numeral.end + 2]
        if following[:1] in ("^", "_", UNREADABLE, "'") or re.match(r"[.,:]?\d", following):
            continue
        unit = _unit_after(text, numeral.end)
        if (
            following[:1].isalpha()
            and unit is None
            and _DIMENSION_SIGN_RE.match(following) is None
            and _MULTIPLIER_RE.match(text, numeral.end) is None
        ):
            continue
        sign, number_start, problem = _sign(text, start)
        if problem:
            numeral = replace(numeral, problem=problem)
        if reader.is_free(start, numeral.end):
            _add_value(reader, number_start, numeral, sign=sign)


def _read_rest(reader: _Reader) -> None:
    """Report every digit that no rule has read."""
    text = reader.text
    for match in _TOKEN_RE.finditer(text):
        left = [
            place
            for place in range(*match.span())
            if place not in reader.explained
            and (text[place].isdigit() or text[place] == UNREADABLE)
        ]
        if left:
            end = match.end()
            while end > left[-1] + 1 and text[end - 1] in _CHUNK_END:
                end -= 1
            problem = "the digits are a part of a name or in a form that is not known"
            number = TextNumber(match.start(), end, NumberKind.UNREADABLE, problem=problem)
            reader.numbers.append(number)


# ---------------------------------------------------------------------------
# Lists, ranges and times
# ---------------------------------------------------------------------------


def is_joined(text: str, first: TextNumber, second: TextNumber) -> bool:
    """Whether two numbers are neighbors in a range or a list."""
    return _CONNECTOR_RE.fullmatch(text, first.end, second.start) is not None


def _share_units(text: str, numbers: list[TextNumber]) -> list[TextNumber]:
    """Give a number without a unit the unit of the next one in a range or a list."""
    shared = list(numbers)
    for index in range(len(shared) - 2, -1, -1):
        number, following = shared[index], shared[index + 1]
        if (
            number.kind is NumberKind.VALUE
            and number.unit is None
            and following.value is not None
            and following.unit is not None
            and is_joined(text, number, following)
            and not (
                following.unit.is_percent and number.value is not None and abs(number.value) <= 1
            )
        ):
            shared[index] = replace(number, unit=following.unit)
    return shared


def _join_times(text: str, numbers: list[TextNumber]) -> list[TextNumber]:
    """Read ``2 min 30 s`` as one time in the smallest unit."""
    joined: list[TextNumber] = []
    for number in numbers:
        previous = joined[-1] if joined else None
        if (
            previous is not None
            and previous.value is not None
            and number.value is not None
            and previous.kind is NumberKind.VALUE
            and number.kind is NumberKind.VALUE
            and previous.unit is not None
            and number.unit is not None
            and previous.unit.exponents == number.unit.exponents == (("s", Fraction(1)),)
            and previous.unit.per_si < number.unit.per_si
            and previous.value.denominator == 1
            and previous.half_step
            and 0 <= number.value * previous.unit.per_si < number.unit.per_si
            and _TIME_GAP_RE.fullmatch(text, previous.end, number.start)
        ):
            ratio = number.unit.per_si / previous.unit.per_si
            digits = previous.significant_digits + 2
            joined[-1] = replace(
                number,
                start=previous.start,
                value=previous.value * ratio + number.value,
                significant_digits=digits,
            )
        else:
            joined.append(number)
    return joined


_UNIT_NAME_RE: Final = re.compile(r"[\[(](?:in |w )?(?P<unit>[^\W\d][^\s\])|]{0,12})[\])]")
"""A unit without a number: ``Volume (dm3)``."""


def _named_unit(text: str, start: int, end: int) -> TextUnit | None:
    for match in _UNIT_NAME_RE.finditer(text, start, end):
        unit = read_unit(text, match.start("unit"))
        if unit is not None and unit[1] == match.end("unit"):
            return unit[0]
    return None


def named_units(text: str) -> tuple[tuple[int, int], ...]:
    """Return the places of units without a number: ``Volume (dm3)``."""
    return tuple(
        match.span("unit")
        for match in _UNIT_NAME_RE.finditer(text)
        if (unit := read_unit(text, match.start("unit"))) and unit[1] == match.end("unit")
    )


def _explain_named_units(reader: _Reader) -> None:
    for start, end in named_units(reader.text):
        reader.explain(start, end)


_UNIT_HEADER_RE: Final = re.compile(
    "|".join(lexicon.unit_header for lexicon in LEXICONS.values()), re.IGNORECASE
)
_A_UNIT_RE: Final = re.compile(
    rf"(?<!\w)(?:{'|'.join(lexicon.single_units for lexicon in LEXICONS.values())})(?!\w)",
    re.IGNORECASE,
)


_UNIT_TOKEN_RE: Final = re.compile(rf"(?<=[^\W\d_] )(?<!\w)(?:{_LETTER}{{2,}}[23]?|°C)(?!\w)")
_BEFORE_UNIT_RE: Final = re.compile(
    rf"(?<!\w)(?:{'|'.join(lexicon.before_unit for lexicon in LEXICONS.values())}) $",
    re.IGNORECASE,
)


def _read_bare_units(reader: _Reader) -> None:
    """Report a unit that stands for one of them, or that follows a word instead of a number.

    ``solidifies in an hour``, ``fourty kilograms``, ``lO kg``. "In mm" is no number.
    """
    text = reader.text
    for match in _UNIT_TOKEN_RE.finditer(text):
        unit = read_unit(text, match.start())
        if (
            unit is not None
            and unit[1] >= match.end()
            and reader.is_free(*match.span())
            and not _BEFORE_UNIT_RE.search(text, max(0, match.start() - _SIGN_REACH), match.start())
        ):
            problem = "a unit after a word that is no number"
            reader.add(TextNumber(*match.span(), NumberKind.UNREADABLE, problem=problem))
    for match in _A_UNIT_RE.finditer(reader.text):
        if reader.is_free(*match.span()):
            problem = "a unit without a number"
            reader.add(TextNumber(*match.span(), NumberKind.UNREADABLE, problem=problem))


def _column_unit(text: str, tables: TextTables, place: int) -> TextUnit | None:
    """Return the unit in the row of ``place`` in a column with the header "Unit"."""
    for (start, end), header in tables.row(place):
        cell = text[start:end].strip()
        if _UNIT_HEADER_RE.fullmatch(text[slice(*header)].strip()) and cell:
            unit = read_unit(text, text.index(cell, start))
            return None if unit is None or text[unit[1] : end].strip() else unit[0]
    return None


def _read_tables(text: str, numbers: Sequence[TextNumber]) -> list[TextNumber]:
    """Take the unit of a cell, or the part it numbers, from the header of its column."""
    if "|" not in text:
        return list(numbers)
    tables = TextTables(text)
    found = []
    for number in numbers:
        cells = tables.cells(number.start)
        if cells is not None and number.unit is None and number.kind is NumberKind.VALUE:
            (start, end), header, first = cells
            is_whole_cell = text[start:end].strip(" #") == text[number.start : number.end]
            named = None if header is None else _named_unit(text, *header)
            if unit := named or _column_unit(text, tables, number.start):
                number = replace(number, unit=unit)
            elif header is not None and first is None and is_whole_cell:
                for word in OBJECT_WORDS:
                    name = text[slice(*header)].strip(" #.")
                    if word.pattern.fullmatch(re.sub(r"(?i) (?:no|nr|number|numer)$", "", name)):
                        number = replace(number, kind=NumberKind.LABEL, object_name=word.name)
                        break
        found.append(number)
    return found


def read_numbers(
    text: str, *, language: AnswerLanguage, known_names: Collection[str] = ()
) -> tuple[TextNumber, ...]:
    """Return every number in ``text``, in the order of the text.

    Args:
        text: The plain form of :func:`mrfoundry.assistant.shown_text.shown_text`.
        language: The language of the text (module docstring, "Formats").
        known_names: Names with digits that are no results, from :func:`names_with_digits`.
    """
    reader = _Reader(text, language, frozenset(known_names))
    _read_dates(reader)
    _read_names(reader)
    _read_list_markers(reader)
    _explain_named_units(reader)
    _read_labels(reader)
    _read_values(reader)
    _read_number_words(reader)
    _read_phrases(reader)
    _read_bare_units(reader)
    _read_rest(reader)
    numbers = sorted(reader.numbers, key=lambda number: (number.start, number.end))
    numbers = _join_times(text, _share_units(text, numbers))
    return tuple(_read_tables(text, numbers))
