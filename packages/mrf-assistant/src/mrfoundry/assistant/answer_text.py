"""The check of what the model writes around its references: no number in any form.

The check does not read sentences. It knows the letters of the language of the answer and lists
of its words, all from a :class:`~mrfoundry.assistant.wording.Wording`:

* **Characters:** letters of the language, spaces, line breaks and common punctuation. A digit
  of any script, a percent or degree sign, a letter that only looks like one of the language, an
  invisible character, HTML and strikethrough are all outside the set. The only digits are the
  numbers of a list that counts 1, 2, 3 at the start of its lines.
* **Language:** a sentence of :data:`FOREIGN_WORDS` words or more, one less when no sentence of
  the answer is known to be in the language, has at least one of its most frequent words.
  Otherwise it is in another language, whose number words are not known.
* **Number words:** "twelve", "half", "both", also spelled "t-w-e-l-v-e".
* **Unit words:** "mm", "hours". Without numbers an answer needs none.
* **Judging words:** what compares ("larger", "enough", "limit") or calculates ("twice", "per",
  "reduce"). A comparison comes from a tool, as a reference to a yes/no result.
* **Warning words:** the program adds the warnings itself, so the model cannot deny them.

It rejects harmless sentences too ("one of the zones"); the model then gets the word and tries
again. It does not find a number in a paraphrase ("as many as the fingers of a hand") or in a
sentence of a few foreign words, and no wrong claim without such a word ("zone A
freezes last").
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Final

from mrfoundry.assistant.wording import Wording

FOREIGN_WORDS: Final = 4
"""So many words without any known word of the language make a sentence foreign."""


class TextProblem(StrEnum):
    """Why a text of the model is rejected."""

    CHARACTER = "character"
    LANGUAGE = "language"
    NUMBER = "number"
    UNIT = "unit"
    JUDGMENT = "judgment"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class TextFinding:
    """A place in the text of the model that has to change."""

    problem: TextProblem
    text: str


_BEFORE_LIST_RE: Final = re.compile(r"(?:\A|\n *\n *|[.:!?][ *_]*\n? *)\Z")
"""A list starts the text or follows an empty line or the end of a sentence: "The factor is" with
"1. fine" on the next line is no list."""
_MARKUP_RE: Final = re.compile(r"[*_#|]+")
_SENTENCE_END_RE: Final = re.compile(r"[.!?:;\n|\x00]+")
_ROMAN_RE: Final = re.compile(r"(?<!\w)(?:[IVXLCDM]{2,}|[VXLCDM])(?!\w)")


class _Patterns:
    """The regular expressions of one language."""

    def __init__(self, wording: Wording) -> None:
        letter = f"[{wording.letters}]"
        self.not_allowed = re.compile(
            rf"[^{wording.letters} \n.,;:!?()'\"/*_#|\u2013\u2014\u2018\u2019\u201c\u201d\u201e-]+"
        )
        # A list number stands before a word or a reference (\x00).
        self.list_number = re.compile(
            rf"(?m)^ *(\d{{1,2}})[.)] +(?=[{wording.letters}*_\"\u201c\u201e(\x00])"
        )
        self.word = re.compile(rf"{letter}+")
        self.spelled = re.compile(
            rf"(?<!{letter}){letter}(?:[ .,/-]{{1,3}}{letter}(?!{letter})){{2,}}"
        )
        self.suffix = re.compile(rf"(?<={letter})['\u2019](?:{wording.suffixes})(?!\w)")
        self.known_word = _whole(wording.known_words)
        self.lists = {
            TextProblem.NUMBER: _whole(wording.number_words),
            TextProblem.UNIT: _whole(wording.unit_words),
            TextProblem.JUDGMENT: _whole(wording.judging_words),
            TextProblem.WARNING: _whole(wording.warning_words),
        }


def _whole(words: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)


_patterns = lru_cache(_Patterns)


def _without_list_numbers(text: str, list_number: re.Pattern[str]) -> str:
    """Blank the numbers of lists that count from 1 without a gap."""
    expected = 1

    def blank(match: re.Match[str]) -> str:
        nonlocal expected
        number = match[1]
        is_first = number == "1" and _BEFORE_LIST_RE.search(text, 0, match.start()) is not None
        if not is_first and (number != str(expected) or number == "1"):
            return match[0]
        expected = int(number) + 1
        return " " * len(match[0])

    return list_number.sub(blank, text)


def _foreign(text: str, patterns: _Patterns) -> list[TextFinding]:
    """Return the sentences without any known word."""
    is_known = patterns.known_word.search(text) is not None
    longest = FOREIGN_WORDS - 1 if is_known else FOREIGN_WORDS - 2
    return [
        TextFinding(TextProblem.LANGUAGE, sentence.strip())
        for sentence in _SENTENCE_END_RE.split(text)
        if len(patterns.word.findall(sentence)) > longest
        and patterns.known_word.search(sentence) is None
    ]


def text_findings(text: str, wording: Wording) -> tuple[TextFinding, ...]:
    """Return what the model may not write itself.

    ``text`` is the answer with ``\\x00`` for every reference and every stand-in of a text.
    """
    patterns = _patterns(wording)
    text = _without_list_numbers(text, patterns.list_number)
    found = [
        TextFinding(TextProblem.CHARACTER, match[0])
        for match in patterns.not_allowed.finditer(text.replace("\x00", " "))
    ]
    # A word can be split by markup, a line break or a hyphen: "tw**el**ve", "twenty-one".
    readings = {
        re.sub(r"\s+", " ", reading)
        for source in (text, _MARKUP_RE.sub("", text))
        for plain in (patterns.suffix.sub("", source),)
        for reading in (_MARKUP_RE.sub(" ", plain), re.sub(r"-\s*", "", plain))
    }
    for reading in sorted(readings):
        for problem, words in patterns.lists.items():
            found += [TextFinding(problem, match[0]) for match in words.finditer(reading)]
        for numeral in (_ROMAN_RE, patterns.spelled):
            found += [TextFinding(TextProblem.NUMBER, m[0]) for m in numeral.finditer(reading)]
    found += _foreign(_MARKUP_RE.sub(" ", text.replace("|", "\n")), patterns)
    return tuple(dict.fromkeys(found))
