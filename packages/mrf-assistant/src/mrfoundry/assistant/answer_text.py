"""The check of what the model writes around its references: no number in any form.

The check does not read sentences. It knows the letters of the language of the answer and lists
of its words, all from a :class:`~mrfoundry.assistant.wording.Wording`:

* **Characters:** letters of the language, spaces, line breaks and common punctuation. A digit
  of any script, a percent or degree sign, a letter that only looks like one of the language, an
  invisible character, HTML and strikethrough are all outside the set. The only digits are the
  numbers of a list that counts 1, 2, 3 at the start of its lines and has two items or more.
  A sign or a letter three times in a row is a tally.
* **Language:** a sentence of :data:`FOREIGN_WORDS` words or more, one less when no sentence of
  the answer is known to be in the language, has at least one of its most frequent words.
  Otherwise it is in another language, whose number words are not known.
* **Number words:** "twelve", "half", "both", also spelled "t-w-e-l-v-e", split "twel ve" or with
  its unit "tenmm".
* **Unit words:** "mm", "hours". Without numbers an answer needs none.
* **Judging words:** what compares ("larger", "enough", "limit") or calculates ("twice", "per",
  "reduce"). A comparison comes from a tool, as a reference to a yes/no result or
  to a result of :mod:`.comparison`.
* **Warning words:** the program adds the warnings itself, so the model cannot deny them or
  call a value valid. It may point to them ("see the warning").
* **Claims:** when something freezes, and whether a result can be trusted
  (:mod:`.answer_claims`).

It rejects harmless sentences too ("one of the zones"); the model then gets the word and tries
again. It does not find a number in a paraphrase ("as many as the fingers of a hand") or in a
sentence of a few foreign words, and no other wrong claim without such a word ("the riser is in
the right place").
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Final

from mrfoundry.assistant.answer_claims import Clause, clauses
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
    FREEZING = "freezing"
    TRUST = "trust"
    IMITATION = "imitation"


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
_ROMAN_RE: Final = re.compile(
    r"(?<!\w)(?:[IVXLCDM]{2,}|[VXLCDM]|[IVXivx]{2,}|[vx]|(?=\w{2})(?!(?:mm|cm|cd|di|mix)(?!\w))"
    r"m*(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))(?!\w)"
)
"""Roman numerals. In lower case only correct ones that are no unit and no common word."""
_LOOK_ALIKE_RE: Final = re.compile(r"(?<!\w)[IlOSZB]{2,}(?!\w)|\w*[a-z][A-Z]\w*")
"""Letters in the place of digits ("lO"), or a capital letter inside a word."""
_RULE_RE: Final = re.compile(r"(?m)(?:(?<=\|\n)[ |:-]+$|^ *-{3,} *$)")
"""The line under the head of a table, or a horizontal line."""
_TALLY_RE: Final = re.compile(
    r"([^\W\d_])\1{2,}|([-*_#:;,!?/'\"\u2013\u2014])(?:\s*\2){2,}|\.(?:\s*\.){3,}|"
    r"(?m:^ *\|(?: *\|){2,} *$)|\|{3,}"
)
_NOT_LETTERS_RE: Final = re.compile(r"[^\w\x00]{1,3}")
_GLUED_LETTERS: Final = 4
"""A number word of so many letters is found behind another word: "isfive", but not "often"."""
_SPLIT_PIECES: Final = 4
"""A number word is found in so many pieces or fewer."""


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
        self.number_in_pieces = re.compile(rf"(?:{wording.number_words})", re.IGNORECASE)
        self.number_with_unit = _whole(rf"(?:{wording.number_words})(?:{wording.unit_words})")
        self.known_word = _whole(wording.known_words)
        self.glued_number = _whole(rf"(?:{wording.known_words})(?P<number>{wording.number_words})")
        self.lists = {
            TextProblem.NUMBER: _whole(wording.number_words),
            TextProblem.UNIT: _whole(wording.unit_words),
            TextProblem.JUDGMENT: _whole(wording.judging_words),
        }
        self.warning = _whole(wording.warning_words)
        self.allowed_when_honest = _whole(wording.claims.allowed_when_honest)
        # "Watertight: no" and "you wrote: ..." would look like phrases of the program.
        answers = "|".join(map(re.escape, (wording.yes, wording.no)))
        quoting = r"\W+".join(map(re.escape, self.word.findall(wording.quote)))
        self.imitation = re.compile(
            rf"[:=|] *(?:{answers}) *(?=[.,;|)(\n]|\Z)|"
            rf"(?<!\w){quoting}[ :]*[\"'\u2018\u201c\u201e]",
            re.IGNORECASE,
        )


def _whole(words: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)


_patterns = lru_cache(_Patterns)


def _without_list_numbers(text: str, list_number: re.Pattern[str]) -> str:
    """Blank the numbers of lists that count from 1 without a gap or other text between."""
    runs: list[list[re.Match[str]]] = []
    for match in list_number.finditer(text):
        is_next = (
            bool(runs)
            and match[1] == str(len(runs[-1]) + 1)
            # After the line of the item before: empty and indented lines only.
            and re.fullmatch(r"[^\n]*(?:\n(?: [^\n]*)?)*", text[runs[-1][-1].end() : match.start()])
        )
        if is_next:
            runs[-1].append(match)
        elif match[1] == "1" and _BEFORE_LIST_RE.search(text, 0, match.start()):
            runs.append([match])
    for match in (match for run in runs if len(run) > 1 for match in run):
        text = text[: match.start()] + " " * len(match[0]) + text[match.end() :]
    return text


def _in_pieces(text: str, patterns: _Patterns) -> list[TextFinding]:
    """Return number words that are cut into pieces: "twel ve", "(tw)elve"."""
    words = list(patterns.word.finditer(text))
    found = []
    for first in range(len(words)):
        joined = words[first][0]
        for last in range(first + 1, min(first + _SPLIT_PIECES, len(words))):
            between = text[words[last - 1].end() : words[last].start()]
            if not _NOT_LETTERS_RE.fullmatch(between):
                break
            joined += words[last][0]
            if len(joined) > 2 and patterns.number_in_pieces.fullmatch(joined):
                shown = text[words[first].start() : words[last].end()]
                found.append(TextFinding(TextProblem.NUMBER, shown))
    return found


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


def _claims(read: list[Clause], patterns: _Patterns) -> list[TextFinding]:
    """Return the claims about freezing and trust, and words on warnings outside honest clauses."""
    found = []
    for clause in read:
        if clause.freezing:
            found.append(TextFinding(TextProblem.FREEZING, clause.text))
        if clause.trust:
            found.append(TextFinding(TextProblem.TRUST, clause.text))
        if not clause.is_honest:
            found += [
                TextFinding(TextProblem.WARNING, match[0])
                for match in patterns.warning.finditer(clause.text)
            ]
    return found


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
    found += [
        TextFinding(TextProblem.CHARACTER, match[0].strip())
        for match in _TALLY_RE.finditer(_RULE_RE.sub("", text))
    ]
    # The apostrophe stays: "you can't trust it" is no "you can trust it".
    for reading in dict.fromkeys(
        re.sub(r"[^\S\n]+", " ", plain)
        for source in (text, _MARKUP_RE.sub("", text), _MARKUP_RE.sub(" ", text))
        for plain in (source, re.sub(r"-\s*", "", source), source.replace("\n", " "))
    ):
        found += _claims(list(clauses(reading, wording)), patterns)
    for clause in clauses(text, wording):
        if clause.is_honest:
            allowed = patterns.allowed_when_honest.sub(" ", clause.text)
            text = text.replace(clause.text, allowed)
    # A word can be split by markup, a line break or a hyphen: "tw**el**ve", "twenty-one".
    readings = {
        re.sub(r"\s+", " ", reading)
        for source in (text, _MARKUP_RE.sub("", text))
        for plain in (patterns.suffix.sub("", source),)
        for reading in (_MARKUP_RE.sub(" ", plain), re.sub(r"-\s*", "", plain))
    }
    found += [
        TextFinding(TextProblem.IMITATION, match[0].strip())
        for match in patterns.imitation.finditer(re.sub(r"[*_#]+", "", text))
    ]
    for reading in sorted(readings):
        for problem, words in patterns.lists.items():
            found += [TextFinding(problem, match[0]) for match in words.finditer(reading)]
        for numeral in (_ROMAN_RE, _LOOK_ALIKE_RE, patterns.spelled, patterns.number_with_unit):
            found += [TextFinding(TextProblem.NUMBER, m[0]) for m in numeral.finditer(reading)]
        found += [
            TextFinding(TextProblem.NUMBER, match[0])
            for match in patterns.glued_number.finditer(reading)
            if len(match["number"]) >= _GLUED_LETTERS
        ]
    for reading in (text, patterns.suffix.sub("", text)):
        found += _in_pieces(reading, patterns)
    found += _foreign(_MARKUP_RE.sub(" ", text.replace("|", "\n")), patterns)
    return tuple(dict.fromkeys(found))
