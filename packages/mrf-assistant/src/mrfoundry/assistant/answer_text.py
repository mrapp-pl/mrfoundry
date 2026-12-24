"""The check of what the model writes around its references: no number in any form.

The check does not read sentences. It knows a set of characters and four closed lists of words
in English and Polish, whatever the language of the answer:

* **Characters:** letters of the two languages, spaces, line breaks and common punctuation.
  A digit of any script, a percent or degree sign, a letter that only looks like a Latin one, an
  invisible character, HTML and strikethrough are all outside the set. The only digits are the
  numbers of a list that counts 1, 2, 3 at the start of its lines.
* **Number words:** "twelve", "half", "both", "dwanaście", "oba", also spelled "t-w-e-l-v-e".
* **Unit words:** "mm", "hours", "sekund". Without numbers an answer needs none.
* **Judging words:** what compares ("larger", "enough", "limit") or calculates ("twice", "per",
  "reduce"). A comparison comes from a tool, as a reference to a yes/no result.
* **Warning words:** the program adds the warnings itself, so the model cannot deny them.

It rejects harmless sentences too ("one of the zones"); the model then gets the word and tries
again. It does not find a number in another language or in a paraphrase ("as many as the fingers
of a hand"), and no wrong claim without such a word ("zone A freezes last").
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mrfoundry.assistant.wording import WORDINGS
from mrfoundry.assistant.wording_types import AnswerLanguage


class TextProblem(StrEnum):
    """Why a text of the model is rejected."""

    CHARACTER = "character"
    NUMBER = "number"
    UNIT = "unit"
    JUDGMENT = "judgment"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class TextFinding:
    """A place in the text of the model that has to change."""

    problem: TextProblem
    text: str


_LETTERS: Final = (
    "A-Za-z\u0104\u0105\u0106\u0107\u0118\u0119\u0141\u0142\u0143\u0144"
    "\u00d3\u00f3\u015a\u015b\u0179\u017a\u017b\u017c"
)
_OTHER_RE: Final = re.compile(
    rf"[^{_LETTERS} \n.,;:!?()'\"/*_#|\u2013\u2014\u2018\u2019\u201c\u201d\u201e-]+"
)
_LIST_NUMBER_RE: Final = re.compile(
    rf"(?m)^ *(\d{{1,2}})[.)] +(?=[{_LETTERS}*_\"\u201c\u201e(\x00])"
)
"""A list number stands before a word or a reference (``\\x00``)."""
_BEFORE_LIST_RE: Final = re.compile(r"(?:\A|\n *\n *|[.:!?][ *_]*\n? *)\Z")
_MARKUP_RE: Final = re.compile(r"[*_#|]+")
_WORD_RE: Final = re.compile(rf"[{_LETTERS}]+")
_SPELLED_RE: Final = re.compile(
    rf"(?<![{_LETTERS}])[{_LETTERS}](?:[ .,/-]{{1,3}}[{_LETTERS}](?![{_LETTERS}])){{2,}}"
)
_ROMAN_RE: Final = re.compile(r"(?<!\w)(?:[IVXLCDM]{2,}|[VXLCDM])(?!\w)")
_POSSESSIVE_RE: Final = re.compile(rf"(?<=[{_LETTERS}])['\u2019](?:s|t|re|ve|ll|d|m)(?!\w)")


def _word_lists(language: AnswerLanguage) -> Mapping[TextProblem, re.Pattern[str]]:
    """Return the words of both languages, without the homonyms: Polish "ten" is "this"."""
    shared = WORDINGS[language].shared_words
    lists = {}
    for problem, name in _LIST_NAMES.items():
        words = "|".join(getattr(wording, name) for wording in WORDINGS.values())
        pattern = rf"(?<!\w)(?!(?:{shared})(?!\w))(?:{words})(?!\w)"
        lists[problem] = re.compile(pattern, re.IGNORECASE)
    return lists


_LIST_NAMES: Final = {
    TextProblem.NUMBER: "number_words",
    TextProblem.UNIT: "unit_words",
    TextProblem.JUDGMENT: "judging_words",
    TextProblem.WARNING: "warning_words",
}
_WORD_LISTS: Final = {language: _word_lists(language) for language in WORDINGS}


def _without_list_numbers(text: str) -> str:
    """Blank the numbers of lists that count from 1 without a gap.

    The first one starts the text or follows an empty line or the end of a sentence: "The factor
    is" with "1. fine" on the next line is no list.
    """
    expected = 1

    def blank(match: re.Match[str]) -> str:
        nonlocal expected
        number = match[1]
        is_first = number == "1" and _BEFORE_LIST_RE.search(text, 0, match.start()) is not None
        if not is_first and (number != str(expected) or number == "1"):
            return match[0]
        expected = int(number) + 1
        return " " * len(match[0])

    return _LIST_NUMBER_RE.sub(blank, text)


def text_findings(text: str, language: AnswerLanguage) -> tuple[TextFinding, ...]:
    """Return what the model may not write itself.

    ``text`` is the answer with ``\\x00`` for every reference and every stand-in of a text.
    """
    text = _without_list_numbers(text)
    found = [
        TextFinding(TextProblem.CHARACTER, match[0].strip("\x00") or match[0])
        for match in _OTHER_RE.finditer(text.replace("\x00", " "))
    ]
    # A word can be split by markup, a line break or a hyphen: "tw**el**ve", "twenty-one".
    readings = {
        re.sub(r"\s+", " ", reading)
        for source in (text, _MARKUP_RE.sub("", text))
        for plain in (_POSSESSIVE_RE.sub("", source),)
        for reading in (_MARKUP_RE.sub(" ", plain), re.sub(r"-\s*", "", plain))
    }
    for reading in sorted(readings):
        for problem, words in _WORD_LISTS[language].items():
            found += [TextFinding(problem, match[0]) for match in words.finditer(reading)]
        for numeral in (_ROMAN_RE, _SPELLED_RE):
            found += [TextFinding(TextProblem.NUMBER, m[0]) for m in numeral.finditer(reading)]
    return tuple(dict.fromkeys(found))
