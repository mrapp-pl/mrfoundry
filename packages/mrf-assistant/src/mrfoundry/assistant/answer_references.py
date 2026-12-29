"""Puts the numbers of the call log into an answer of the model (AGENTS.md rule 6).

The model writes no number. It writes references, and the program writes the phrase for each:

=====================================  ==================================================
``[[call-2:/zones/0/modulus_m]]``      ``modulus of zone 1: 16.2 mm``
``[[call-2:/zones/0/zone]]``           ``zone 1``
``[[call-2:/zones:count]]``            ``number of feeding zones: 2``
``[[call-2:/zones/0/modulus_m:min]]``  ``modulus of zone 1, lower validity limit: 5 mm``
``[[call-3:/exceeds_limit]]``          ``exceeds limit: yes``
``[[quote:12 mm]]``                    ``you wrote: "Is it 12 mm?"``
``[[call-4:/smallest]]``               ``smallest of 2 compared values: modulus of zone 1 =
                                       16.2 mm``, for a call of the comparison tool
``[[program:freezing]]``               that there are no freezing times, as a sentence of the
                                       program
``[[program:trust]]``                  that the program cannot say whether the results for this
                                       question are right, and whether it warns about them
=====================================  ==================================================

The part before the colon is the id of a successful call, then comes the JSON Pointer of an
entry in its output. Numbers with the origin ``computed`` or ``entered``, yes/no results and
the lengths of lists can be shown; a repeated argument, a text, an empty entry, an infinite limit
and the number of coordinates cannot. A quote stands word for word in a message of the user; the
program shows the whole sentence, so that "not less than 12 s" does not become "12 s".

An answer is rejected as a whole when one reference is broken or unknown, or when the text
between the references has a number, a unit or a judging word (:mod:`.answer_text`).

A phrase is a statement of its own, so its reference stands on its own as well: at the start of a
line, a sentence or a table cell, or after a colon, comma, dash or bracket. "Raise the riser by
[[...]]" is rejected. Only parts may stand inside a sentence. Values that follow the name of
their part on the same line are written without it: ``zone 1: modulus 16.2 mm``.

The program adds a ``[[program:...]]`` statement itself when the answer has none and the question
has a word for freezing or trust (``needs_freezing_statement`` and ``needs_trust_statement`` in
:class:`~mrfoundry.assistant.wording.ClaimWords`): no list finds every claim in an answer ("the
riser in zone 1").

Warnings (AGENTS.md rule 11): a value outside its validity range, and every value of a call with
warnings, carries a mark. The warning stands under the line of the first such value, or under the
table, whether the model mentions it or not.

What this does not find: a wrong claim in words around a phrase ("the riser stands well"). The
phrase names its own quantity and part, so the reader can see what the number is about. When a
tool gave different results or got different inputs, the phrase names the calculation with its
inputs, also those that the model chose; when another tool has a value of the same name, it names
the tool. The last line of every answer says that its sentences are not checked.
"""

import re
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from itertools import islice
from typing import Final

from mrfoundry.assistant.answer_claims import (
    is_question_about_freezing,
    is_question_about_trust,
    speaks_about_the_text,
    verdict,
)
from mrfoundry.assistant.answer_text import TextFinding, TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog, LoggedNumber, LoggedWarning
from mrfoundry.assistant.comparison import (
    COMPARE_VALUES,
    COMPARISON_PATHS,
    UNKNOWN_ERROR_CODE,
    Comparison,
    logged_comparison,
    split_reference,
)
from mrfoundry.assistant.display_value import Limit, is_finite, write_range, write_value
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.logged_phrase import (
    CallView,
    Entry,
    UnclearPartError,
    count_name,
    entry_name,
    names_its_item,
    part_name,
    quantity_name,
    tool_name,
    without_unit,
)
from mrfoundry.assistant.wording import Wording

MAX_ANSWER_LENGTH: Final = 10_000
"""Longer answers are rejected unread."""
MAX_REFERENCES: Final = 200
MAX_QUOTE_LENGTH: Final = 300
"""Of the sentence of the user around a quote."""
MAX_FINDING_LENGTH: Final = 80
MAX_EXPLAINED: Final = 30
"""So many findings go to the model at once."""

_REFERENCE_RE: Final = re.compile(r"\[\[([^\[\]\n]*)\]\]")
_STAND_IN_RE: Final = re.compile(r"\[text [A-Z]+\]")
"""What the model gets instead of a text from a file."""
_LOG_RE: Final = re.compile(r"(?P<call>call-\d{1,9}):(?P<path>/[^:]*)(?::(?P<what>min|max|count))?")
_BRACKET_RE: Final = re.compile(r"[^\n]{0,30}[\[\]][^\n]{0,30}")
"""A bracket that is left over, with the text around it."""
_TYPED_NUMBER_RE: Final = re.compile(r"(?a:\d{1,20}(?:[.,]\d{1,20})?)")
_GROUPED_NUMBER_RE: Final = re.compile(
    r"(?a:(?<!\d)(\d{1,3}([ \u00a0\u2009\u202f.,'\u2019])\d{3}(?:\2\d{3}){0,5})(?!\d)"
    r"([.,]\d{1,20})?)"
)
"""A number with its digits in groups of three: "1 250,5", "1,250.5" or "1'250"."""
_MAX_TYPED_NUMBERS: Final = 100
"""So many numbers of the user are compared with a value."""
_QUOTE_RE: Final = re.compile(r"quote:(?P<text>.*\S.*)")
_USER_SENTENCE_END_RE: Final = re.compile(r"(?<=[.!?])\s+|\n[ \t]*\n\s*")
_DIAMETER_SIGNS: Final = "\u00d8\u2300"
"""They start no sentence: "approx. \u00d8 12 mm"."""
_TABLE_RULE_RE: Final = re.compile(r" *\|?[ :|-]*-[ :|-]*")
"""The line under the head of a table."""
_BEFORE_RE: Final = re.compile(
    r"(?:\A|\n|[.:;,!?(|\u2013\u2014])[ *_]*(?:(?:\A|(?<=\n))[ *_]*(?:[-#]+|\d+[.)]) +[*_]*)?\Z"
)
_AFTER_RE: Final = re.compile(r"[ *_]*(?:\Z|\n|[.;,!?)|]|[\u2013\u2014] )")
_PARAGRAPH_END_RE: Final = re.compile(r"\n[ \t]*\n")
_AFTER_COMPARISON_RE: Final = re.compile(r"[ *_.]*(?:\Z|\n[ \t]*(?:\n|\Z))")
"""A comparison ends its paragraph, or another value could look like a part of its list."""
_SAME_PART_RE: Final = re.compile(r"\x00[ *_]*[:,;(|\u2013\u2014][ *_]*")
"""Between the name of a part and its values: nothing but one mark on the same line."""
_GLUED_BEFORE_RE: Final = re.compile(r"(?:[^\W_]|[\x00\]]|(?<!\s)[.,])\Z")
_GLUED_AFTER_RE: Final = re.compile(r"[^\W_]|[\x00\[]|[.,](?![\s*_)]|\Z)")
"""What would change the number of a part: ``zone 1O``."""


FREEZING_STATEMENT: Final = "program:freezing"
TRUST_STATEMENT: Final = "program:trust"
PROGRAM_STATEMENTS: Final = frozenset({FREEZING_STATEMENT, TRUST_STATEMENT})
"""References to a sentence of the program, for the two questions that no tool answers: when
something freezes, and whether a result is right for the real casting."""


class SegmentKind(StrEnum):
    """Who wrote a part of the answer."""

    MODEL_TEXT = "model_text"
    """Text of the model, with the stand-ins of texts from files as they are."""
    LOGGED_VALUE = "logged_value"
    USER_QUOTE = "user_quote"
    WARNING = "warning"
    STATEMENT = "statement"
    """A sentence of the program (:data:`PROGRAM_STATEMENTS`): the model asked for it, or the
    program added it because of the question."""
    NOTE = "note"
    """The last line, :attr:`~mrfoundry.assistant.wording.Wording.note`."""


@dataclass(frozen=True, slots=True)
class Segment:
    """A part of an answer."""

    kind: SegmentKind
    text: str
    call_id: str | None = None
    path: str | None = None
    """The entry in the output of the call, for a logged value."""
    has_warning: bool = False
    compared: tuple[tuple[str, str], ...] = ()
    """The calls and paths of all values of a comparison, also of those that are not shown."""
    warning: LoggedWarning | None = None
    """The warning of the call. A value outside its own range has none."""


class ReferenceProblem(StrEnum):
    """Why a reference is rejected."""

    BROKEN = "broken"
    UNKNOWN_CALL = "unknown_call"
    FAILED_CALL = "failed_call"
    UNKNOWN_PATH = "unknown_path"
    ARGUMENT = "argument"
    NOT_SHOWABLE = "not_showable"
    NOT_FINITE = "not_finite"
    NO_COUNT = "no_count"
    UNCLEAR_PART = "unclear_part"
    NO_RANGE = "no_range"
    NOT_QUOTED = "not_quoted"
    LONG_QUOTE = "long_quote"
    PLACE = "place"
    PLACE_OF_COMPARISON = "place_of_comparison"
    PLACE_OF_STATEMENT = "place_of_statement"
    OTHER_TEXT = "other_text"
    GLUED = "glued"
    TOO_LONG = "too_long"


@dataclass(frozen=True, slots=True)
class ReferenceFinding:
    """A reference that cannot be shown."""

    problem: ReferenceProblem
    text: str


_REWORD: Final = "or write the sentence without it"
_EXPLANATIONS: Final[Mapping[ReferenceProblem | TextProblem, str]] = {
    ReferenceProblem.BROKEN: (
        "has a bracket that is no reference; copy the references of the tool results, and write "
        "no other square brackets"
    ),
    ReferenceProblem.UNKNOWN_CALL: "names a call that is not in the log",
    ReferenceProblem.FAILED_CALL: "names a call that failed and has no result",
    ReferenceProblem.UNKNOWN_PATH: "names an entry that the result does not have",
    ReferenceProblem.ARGUMENT: "repeats an argument that you chose; it is no result",
    ReferenceProblem.NOT_SHOWABLE: "is a text, a group or an empty entry; it cannot be shown",
    ReferenceProblem.NOT_FINITE: "has no finite value; say that there is none",
    ReferenceProblem.NO_COUNT: "asks for the length of something that is no list of parts",
    ReferenceProblem.UNCLEAR_PART: "belongs to a part without a number; it cannot be shown",
    ReferenceProblem.NO_RANGE: "asks for a validity limit that the value does not have",
    ReferenceProblem.NOT_QUOTED: "is not in a message of the user, word for word",
    ReferenceProblem.LONG_QUOTE: (
        f"stands in a sentence with more than {MAX_QUOTE_LENGTH} characters; do not quote it"
    ),
    ReferenceProblem.PLACE: (
        "is inside a sentence; it becomes a phrase such as 'modulus of zone 1: 16.2 mm', so put it "
        "on its own: before it the start of a line or a sentence, a colon, a comma or a bracket, "
        "after it the end of the line, a period, a comma or a bracket"
    ),
    ReferenceProblem.PLACE_OF_COMPARISON: (
        "is a comparison, which becomes a list of values; put it at the end of a paragraph of "
        "its own, with an empty line after it, without another reference and not in a table"
    ),
    ReferenceProblem.PLACE_OF_STATEMENT: (
        "is a statement of the program; put it once, in a paragraph of its own, with nothing "
        "before or after it, do not announce it with a colon, and do not write about "
        "other parts of the answer"
    ),
    ReferenceProblem.OTHER_TEXT: (
        "speaks about another part of the answer, which has a statement of the program; leave it "
        "out"
    ),
    ReferenceProblem.GLUED: "is written together with other text; put a space between them",
    ReferenceProblem.TOO_LONG: (
        f"is the start of an answer with more than {MAX_ANSWER_LENGTH} characters or "
        f"{MAX_REFERENCES} references; write a shorter one"
    ),
    TextProblem.CHARACTER: "may not be in an answer; write no digits and no symbols",
    TextProblem.LANGUAGE: "is not in the language of the answer, or too short of its usual words",
    TextProblem.NUMBER: f"is a number; use a reference to a tool result, {_REWORD}",
    TextProblem.UNIT: f"is a unit; a reference brings its own unit; leave it out, {_REWORD}",
    TextProblem.IMITATION: (
        "looks like a phrase of the program; use a reference to a result, or [[quote:...]] for "
        "words of the user"
    ),
    TextProblem.WARNING: (
        "is about warnings; the program shows them itself. When a result has one, you may write "
        "'Please read the warnings below.' as a sentence of its own, and nothing else about them"
    ),
    TextProblem.FREEZING: (
        "says when something freezes, or answers yes or no to that; no tool gives it. Put "
        "[[program:freezing]] in a paragraph of its own, or say that no tool can tell"
    ),
    TextProblem.TRUST: (
        "judges a result, or answers yes or no to that; no tool says whether it is right. "
        "Put [[program:trust]] in a paragraph of its own, or say that you cannot tell"
    ),
    TextProblem.JUDGMENT: (
        "compares or calculates; use a reference to a yes/no result or to a comparison of a tool "
        f"without this word, {_REWORD}"
    ),
}


def problems_of(explanation: str) -> frozenset[ReferenceProblem | TextProblem]:
    """Return the problems that :meth:`ResolvedAnswer.explanation` names, for statistics.

    It is empty when the answer was rejected for another reason, such as a copied note.
    """
    return frozenset(
        problem
        for line in explanation.splitlines()
        for problem, text in _EXPLANATIONS.items()
        if line.endswith(f" {text}")
    )


@dataclass(frozen=True, slots=True)
class ResolvedAnswer:
    """An answer with the values of the log in it, or the reasons against it."""

    segments: tuple[Segment, ...]
    """The parts in their order. Empty when the answer is rejected."""
    findings: tuple[ReferenceFinding | TextFinding, ...] = ()

    @property
    def is_accepted(self) -> bool:
        """Whether the answer may be shown."""
        return not self.findings

    @property
    def text(self) -> str:
        """The answer as Markdown, with every warning and the note as a paragraph."""
        parts = []
        for segment in self.segments:
            match segment.kind:
                case SegmentKind.WARNING:
                    parts.append(f"\n\n{segment.text}\n")
                case SegmentKind.NOTE:
                    parts.append(f"\n\n{segment.text}")
                case _:
                    parts.append(segment.text)
        return re.sub(r"\n{3,}", "\n\n", "".join(parts))

    def explanation(self) -> str:
        """Return one line for each finding, for the model and for the log.

        It quotes nothing but the answer: the model must not see texts of the log this way.
        """
        shown = self.findings[:MAX_EXPLAINED]
        return "\n".join(f"{f.text!r} {_EXPLANATIONS[f.problem]}" for f in shown)


class _RejectedError(Exception):
    def __init__(self, problem: ReferenceProblem) -> None:
        super().__init__(problem)
        self.problem = problem


def answer_check(
    log: CallLog, language: str, user_texts: Sequence[str], stand_ins: Container[str] = ()
) -> Callable[[str], str | None]:
    """Return a check of answers in ``language``: the reason against an answer, or ``None``.

    Raises:
        UnsupportedLanguageError: at once, if answers in this language cannot be checked.
    """
    wording = wording_for(language)

    def check(answer: str) -> str | None:
        result = resolve_answer(
            answer, log=log, wording=wording, user_texts=user_texts, stand_ins=stand_ins
        )
        return None if result.is_accepted else result.explanation()

    return check


def resolve_answer(
    answer: str,
    *,
    log: CallLog,
    wording: Wording,
    user_texts: Sequence[str] = (),
    stand_ins: Container[str] = (),
    first_call: int = 0,
) -> ResolvedAnswer:
    """Replace the references of ``answer`` and check the text around them.

    Args:
        answer: The answer as the model wrote it, with the stand-ins of texts from files.
        log: The calls of the conversation.
        wording: The words of the language of the answer.
        user_texts: The messages of the user, for quotes.
        stand_ins: The stand-ins that the model got, e.g. ``[text A]``. Any other is rejected.
        first_call: The index in ``log`` of the first call for the question. The statement on
            trust is about the results from there on.

    """
    answer = answer.replace("\r\n", "\n")
    if len(answer) > MAX_ANSWER_LENGTH or len(_REFERENCE_RE.findall(answer)) > MAX_REFERENCES:
        finding = ReferenceFinding(ReferenceProblem.TOO_LONG, answer[:MAX_FINDING_LENGTH])
        return ResolvedAnswer((), (finding,))
    question = user_texts[-1] if user_texts else ""
    # Whatever the model writes: "the riser in zone A" answers "which riser freezes last?" too.
    if is_question_about_freezing(question, wording) and f"[[{FREEZING_STATEMENT}]]" not in answer:
        answer += f"\n\n[[{FREEZING_STATEMENT}]]"
    if is_question_about_trust(question, wording) and f"[[{TRUST_STATEMENT}]]" not in answer:
        answer += f"\n\n[[{TRUST_STATEMENT}]]"
    pieces = _REFERENCE_RE.split(answer)
    texts, references = pieces[::2], pieces[1::2]
    resolver = _Resolver(log, wording, user_texts, first_call)
    lines: list[list[Segment]] = [[]]
    findings: list[ReferenceFinding | TextFinding] = []
    for index, text in enumerate(texts):
        first, *others = text.split("\n")
        lines[-1].append(Segment(SegmentKind.MODEL_TEXT, first))
        lines += [[Segment(SegmentKind.MODEL_TEXT, line)] for line in others]
        if index < len(references):
            try:
                before = f"\x00{text}" if index else text
                after = texts[index + 1] + ("\x00" if index + 1 < len(references) else "")
                lines[-1] += resolver.segments(references[index], before, after)
            except _RejectedError as error:
                findings.append(ReferenceFinding(error.problem, f"[[{references[index]}]]"))
    typed = _STAND_IN_RE.sub(
        lambda match: "\x00" if match[0] in stand_ins else match[0], "\x00".join(texts)
    )
    if "\x00" in answer:
        findings.append(ReferenceFinding(ReferenceProblem.BROKEN, "\x00"))
    for match in _BRACKET_RE.finditer(typed):
        place = match[0].replace("\x00", "\u2026").strip()
        findings.append(ReferenceFinding(ReferenceProblem.BROKEN, place))
    typed = re.sub(r"[\[\]]", " ", typed)
    findings += text_findings(typed, wording, has_warnings=resolver.has_warnings())
    findings += [
        ReferenceFinding(ReferenceProblem.BROKEN, name)
        for name in sorted(PROGRAM_STATEMENTS)
        if name in typed
    ]
    if said := verdict(typed, question, wording):
        problem = TextProblem.FREEZING if said.is_about_freezing else TextProblem.TRUST
        findings.append(TextFinding(problem, said.text))
    if PROGRAM_STATEMENTS & set(references) and (word := speaks_about_the_text(typed, wording)):
        findings.append(ReferenceFinding(ReferenceProblem.OTHER_TEXT, word))
    if findings:
        return ResolvedAnswer((), tuple(dict.fromkeys(findings)))
    note = Segment(SegmentKind.NOTE, wording.note)
    return ResolvedAnswer((*_with_warnings(lines, resolver.warnings), note))


def _with_warnings(
    lines: list[list[Segment]], warnings: dict[Segment, list[Segment]]
) -> list[Segment]:
    """Join the lines, with every warning once, under the first line or table that needs it."""
    result: list[Segment] = []
    waiting: dict[Segment, None] = {}
    told: set[str] = set()

    def add(segment: Segment) -> None:
        last = result[-1] if result else None
        if segment.kind is SegmentKind.MODEL_TEXT and last and last.kind is segment.kind:
            result[-1] = Segment(segment.kind, last.text + segment.text)
        elif segment.text:
            result.append(segment)

    is_row = _table_rows(lines)
    for index, line in enumerate(lines):
        if index:
            add(Segment(SegmentKind.MODEL_TEXT, "\n"))
        for segment in line:
            add(segment)
            waiting |= dict.fromkeys(warnings.get(segment, ()))
        if is_row[index] and index + 1 < len(lines) and is_row[index + 1]:
            continue  # a table is not cut
        for warning in waiting:
            if warning.text not in told:
                result.append(warning)
                told.add(warning.text)
        waiting.clear()
    return result


def _table_rows(lines: list[list[Segment]]) -> list[bool]:
    """Return for each line whether it is a row of a table with a head and without empty rows."""
    is_model = [[s.kind is SegmentKind.MODEL_TEXT for s in line] for line in lines]
    texts = [
        "".join(s.text if model else "\x00" for s, model in zip(line, kinds, strict=True))
        for line, kinds in zip(lines, is_model, strict=True)
    ]
    rows = [False] * len(lines)
    for index, text in enumerate(texts):
        if index and "|" in text and _TABLE_RULE_RE.fullmatch(text):
            rows[index - 1] = "|" in texts[index - 1]
            rows[index] = True
        elif index and rows[index - 1]:
            rows[index] = "|" in text and text.strip(" |") != ""
    return rows


def _sentences(text: str) -> list[str]:
    """Split a text of the user. "approx. 12 mm" is no end of a sentence.

    A line break alone is none either: it can stand between "not under" and "12 mm".
    """
    sentences, start = [], 0
    for match in _USER_SENTENCE_END_RE.finditer(text):
        is_paragraph = match[0].count("\n") > 1 and text[: match.start()].rstrip()[-1:] != ":"
        following = text[match.end() : match.end() + 1]
        if is_paragraph or (following.isupper() and following not in _DIAMETER_SIGNS):
            sentences.append(" ".join(text[start : match.start()].split()))
            start = match.end()
    return [*sentences, " ".join(text[start:].split())]


def _typed_numbers(texts: Sequence[str]) -> frozenset[Decimal]:
    """Return the numbers in the texts of the user, whatever their unit.

    Asked "is it at least 12 mm?", the answer must not round 11.97 mm to 12.0 mm. A number of
    another unit than the shown one only adds digits: "1.2 cm" is not taken as 12 mm. For the same
    reason "1,250" counts as both numbers that it can mean. The newest text comes first.
    """
    plain = (match[0] for text in reversed(texts) for match in _TYPED_NUMBER_RE.finditer(text))
    grouped = (
        re.sub(r"\D", "", match[1]) + (match[3] or "")
        for text in reversed(texts)
        for match in _GROUPED_NUMBER_RE.finditer(text)
    )
    # Each with a limit of its own, so that neither pushes out the other.
    found = (*islice(plain, _MAX_TYPED_NUMBERS), *islice(grouped, _MAX_TYPED_NUMBERS))
    return frozenset(Decimal(number.replace(",", ".")) for number in found)


class _Resolver:
    """Writes the phrases of one answer and remembers which warnings each of them needs."""

    def __init__(
        self, log: CallLog, wording: Wording, user_texts: Sequence[str], first_call: int
    ) -> None:
        self._records = {record.call_id: record for record in log}
        self._current = log.records[first_call:]
        self._stated: set[str] = set()
        self._views: dict[str, CallView] = {}
        self._runs: dict[str, str] = {}
        self._wording = wording
        self._user_sentences = [_sentences(text) for text in user_texts]
        self._typed = _typed_numbers(user_texts)
        self._comparisons: dict[str, Comparison | None] = {}
        self._named_part: tuple[str, tuple[str, ...]] | None = None
        """The part that the text right before names: the call and the keys of the item."""
        self._has_several_analyses: bool | None = None
        self._range_warnings: dict[str, list[Segment]] = {}
        self.warnings: dict[Segment, list[Segment]] = {}

    def _view(self, call_id: str) -> CallView:
        record = self._records.get(call_id)
        if record is None:
            raise _RejectedError(ReferenceProblem.UNKNOWN_CALL)
        if record.output is None:
            raise _RejectedError(ReferenceProblem.FAILED_CALL)
        if call_id not in self._views:
            self._views[call_id] = CallView(record)
        return self._views[call_id]

    def segments(self, reference: str, before: str, after: str) -> list[Segment]:
        """Return the phrase for a reference; a zero byte around it stands for another one."""
        if reference in PROGRAM_STATEMENTS:
            self._named_part = None
            start, end = _PARAGRAPH_END_RE.split(before)[-1], _PARAGRAPH_END_RE.split(after)[0]
            announced = before.rstrip(" *_\n").endswith(":")
            is_repeated = reference in self._stated
            self._stated.add(reference)
            if is_repeated or announced or start.strip(" *_\n") or end.strip(" *_.\n"):
                raise _RejectedError(ReferenceProblem.PLACE_OF_STATEMENT)
            return [self._statement(reference)]
        match = _LOG_RE.fullmatch(reference)
        if match is not None:
            view = self._view(match["call"])
            if view.record.tool_name == COMPARE_VALUES:
                self._named_part = None
                if match["path"] not in COMPARISON_PATHS or match["what"] is not None:
                    raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
                self._require_place(before, after)
                start = _PARAGRAPH_END_RE.split(before)[-1]
                # Another reference before it, or a cell of a table, could name another part.
                if {"\x00", "|"} & set(start) or not _AFTER_COMPARISON_RE.match(after):
                    raise _RejectedError(ReferenceProblem.PLACE_OF_COMPARISON)
                try:
                    return self._comparison(view, match["path"])
                except UnclearPartError:
                    raise _RejectedError(ReferenceProblem.UNCLEAR_PART) from None
        return [self._segment(reference, before, after)]

    def has_warnings(self) -> bool:
        """Whether the program shows a warning with the answer.

        That is a warning of a value in it, one of any call for the question, or a tool that gave
        no result. A failure that a later call made good is not shown, and neither is a comparison
        that was refused.
        """
        worked = {record.tool_name for record in self._current if record.output is not None}
        return any(self.warnings.values()) or any(
            record.warnings
            or (record.tool_name not in worked and record.tool_name != COMPARE_VALUES)
            for record in self._current
        )

    def _statement(self, reference: str) -> Segment:
        """Return a sentence of the program; the one on trust brings all warnings with it."""
        words = self._wording
        if reference == FREEZING_STATEMENT:
            return Segment(SegmentKind.STATEMENT, words.no_freezing_times)
        # A comparison has no result of its own, and one that was refused leaves none out.
        records = [record for record in self._current if record.tool_name != COMPARE_VALUES]
        used = {record.tool_name for record in records if record.output is not None}
        if not used:
            return Segment(SegmentKind.STATEMENT, words.trust_without_result)
        has_failure = any(record.tool_name not in used for record in records)
        warnings = [
            warning
            for record in self._current
            if record.output is not None
            for view in (self._view(record.call_id),)
            for warning in (*self._call_warnings(view), *self._all_range_warnings(view))
        ]
        text = [words.trust.format(tools=", ".join(sorted(used)))]
        if has_failure:
            text.append(words.trust_with_failures)
        if warnings:
            text.append(words.trust_with_warnings)
        elif not has_failure:
            text.append(words.trust_without_warnings)
        segment = Segment(SegmentKind.STATEMENT, " ".join(text), has_warning=bool(warnings))
        if warnings:
            self.warnings[segment] = warnings
        return segment

    def _comparison(self, view: CallView, path: str) -> list[Segment]:
        """Return a comparison, with each value as if the answer referred to it itself."""
        # Calculated again: the record could belong to another log.
        call_id = view.record.call_id
        if call_id not in self._comparisons:
            records = self._records.values()
            self._comparisons[call_id] = logged_comparison(records, view.record)
        result = self._comparisons[call_id]
        if result is None:
            raise _RejectedError(ReferenceProblem.UNKNOWN_PATH)
        words, count = self._wording, len(result.ascending)
        title = {
            "/smallest": words.smallest_of,
            "/largest": words.largest_of,
            "/ascending": words.ascending_of,
        }[path].format(count)
        is_uncertain = any(x.code == UNKNOWN_ERROR_CODE for x in view.record.warnings)
        marks = [words.uncertain_order] if is_uncertain else []
        marks += [
            mark.format(len(references))
            for mark, references in (
                (words.not_compared, result.not_compared),
                (words.without_value, result.without_value),
            )
            if references
        ]
        if view.record.warnings:
            marks.append(words.see_warning)
        if marks:
            title += f" ({'; '.join(marks)})"
        # All values that were compared, because a warning about one can change the order.
        values = {x.reference: self._compared_value(x.reference) for x in result.ascending}
        warnings = [
            *self._call_warnings(view),
            *(warning for value in values.values() for warning in self.warnings.get(value, ())),
        ]

        def own(text: str) -> Segment:
            return Segment(SegmentKind.LOGGED_VALUE, text, call_id, path)

        head = Segment(
            SegmentKind.LOGGED_VALUE,
            f"{title}: ",
            call_id,
            path,
            has_warning=bool(warnings),
            compared=tuple(split_reference(reference) for reference in values),
        )
        self.warnings[head] = list({warning.text: warning for warning in warnings}.values())
        segments = [head]
        for index, (reference, mark) in enumerate(self._ranked(result, path)):
            if index:
                segments.append(own(f"; {mark}: " if mark else "; "))
            segments.append(values[reference])
        return segments

    def _compared_value(self, reference: str) -> Segment:
        call_id, path = split_reference(reference)
        view = self._view(call_id)
        entry = view.entry(path)
        assert entry is not None
        return self._with_marks(self._phrase(view, entry, None, " = "), view, entry, path, None)

    def _ranked(self, result: Comparison, path: str) -> list[tuple[str, str]]:
        """Return the references of an entry in their order, with the mark before each."""
        words = self._wording
        if path == "/ascending":
            return [
                (value.reference, words.like_smaller if value.is_like_smaller else "")
                for value in result.ascending
            ]
        references = result.smallest if path == "/smallest" else result.largest
        return [
            (reference, words.like_it if index else "")
            for index, reference in enumerate(references)
        ]

    def _segment(self, reference: str, before: str, after: str) -> Segment:
        named, self._named_part = self._named_part, None
        if match := _QUOTE_RE.fullmatch(reference):
            self._require_place(before, after)
            return self._quote(" ".join(match["text"].split()))
        match = _LOG_RE.fullmatch(reference)
        if match is None:
            raise _RejectedError(ReferenceProblem.BROKEN)
        call_id, path, what = match["call"], match["path"], match["what"]
        view = self._view(call_id)
        entry = view.entry(path)
        if entry is None:
            raise _RejectedError(ReferenceProblem.UNKNOWN_PATH)
        if entry.number is not None and entry.number.origin == "argument":
            raise _RejectedError(ReferenceProblem.ARGUMENT)
        item = (call_id, entry.item)
        # "zone 1: modulus of zone 1 = 12.5 mm" reads better than two colons. The phrase still
        # names its part: a text before both can speak of another one.
        follows_part = named == item and _SAME_PART_RE.fullmatch(before) is not None
        try:
            if entry.number is not None and what is None:
                part = part_name(entry, self._wording)
                if part is not None:
                    if _GLUED_BEFORE_RE.search(before) or _GLUED_AFTER_RE.match(after):
                        raise _RejectedError(ReferenceProblem.GLUED)
                    self._named_part = item if names_its_item(entry) else None
                    return self._part(part, view, path)
            phrase = self._phrase(view, entry, what, " = " if follows_part else ": ")
        except UnclearPartError:
            raise _RejectedError(ReferenceProblem.UNCLEAR_PART) from None
        self._require_place(before, after)
        if follows_part:
            self._named_part = item
        return self._with_marks(phrase, view, entry, path, what)

    @staticmethod
    def _require_place(before: str, after: str) -> None:
        if not (_BEFORE_RE.search(before) and _AFTER_RE.match(after)):
            raise _RejectedError(ReferenceProblem.PLACE)

    def _part(self, name: str, view: CallView, path: str) -> Segment:
        """Return the name of a part, with the warnings of its call.

        Its only mark is the analysis: zone 2 of another analysis can be another zone.
        """
        if (analysis := self._analysis(view)) and analysis != name:
            name = f"{name} ({analysis})"
        call_id, warnings = view.record.call_id, self._call_warnings(view)
        kind, has_warning = SegmentKind.LOGGED_VALUE, bool(warnings)
        segment = Segment(kind, name, call_id, path, has_warning=has_warning)
        if warnings:
            self.warnings[segment] = warnings
        return segment

    def _phrase(self, view: CallView, entry: Entry, what: str | None, colon: str) -> str:
        """Return the phrase of an entry without its marks."""
        words, number, tool = self._wording, entry.number, view.record.tool_name
        if what == "count":
            name = count_name(entry, words, tool, view.unit_of_items(entry.path))
            if name is None:
                raise _RejectedError(ReferenceProblem.NO_COUNT)
            assert isinstance(entry.value, tuple)
            if view.has_arguments(entry.path):
                raise _RejectedError(ReferenceProblem.ARGUMENT)
            return f"{name}{colon}{len(entry.value)}"
        name = entry_name(entry, words, tool)
        if what is not None:
            limits = None if number is None else number.valid_range
            end = None if limits is None else limits.min if what == "min" else limits.max
            if number is None or end is None or not is_finite(end):
                raise _RejectedError(ReferenceProblem.NO_RANGE)
            of = words.lower_limit if what == "min" else words.upper_limit
            return f"{name}, {of}{colon}{write_value(end, number.unit, entry.quantity, words)}"
        if isinstance(entry.value, bool):
            if view.repeats_an_input(entry):
                raise _RejectedError(ReferenceProblem.ARGUMENT)
            return f"{name}{colon}{words.yes if entry.value else words.no}"
        if number is None:
            raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
        if not is_finite(number.value):
            raise _RejectedError(ReferenceProblem.NOT_FINITE)
        return f"{name}{colon}{self._value(view, entry, number)}"

    def _value(self, view: CallView, entry: Entry, number: LoggedNumber) -> str:
        limits = None if number.origin == "entered" else view.limits(number)
        return write_value(
            number.value, number.unit, entry.quantity, self._wording, limits, self._typed
        )

    def _with_marks(
        self, phrase: str, view: CallView, entry: Entry, path: str, what: str | None
    ) -> Segment:
        """Return the phrase with what the reader has to know about the value."""
        words, record, number = self._wording, view.record, entry.number
        marks = []
        if what is None and number is not None and number.origin == "entered":
            marks.append(words.entered)
        if run := self._run(view):
            marks.append(run)
        else:
            chosen = view.chosen_parts(words)
            name = f"{entry_name(entry, words)} " if chosen else ""
            marks += [x for x in chosen if f"{x} " not in name]
        analysis = self._analysis(view)
        # The mark of one of several calls names the inputs, so also a chosen analysis.
        is_named = run and view.input_value("/analysis_number") is not None
        if analysis and analysis not in marks and not is_named:
            marks.append(analysis)
        if self._is_in_other_tool(view, entry, phrase):
            marks.append(tool_name(record, words))
        warnings = self._call_warnings(view)
        if number is not None and number.in_valid_range is False:
            if what is None:
                marks.append(words.outside_range)
            warnings = [*self._range_warning(view, entry), *warnings]
        if isinstance(entry.value, bool):  # it can come from a value outside its range
            warnings += self._all_range_warnings(view)
        if record.warnings or (warnings and number is None):
            marks.append(words.see_warning)
        segment = Segment(
            SegmentKind.LOGGED_VALUE,
            f"{phrase} ({'; '.join(marks)})" if marks else phrase,
            record.call_id,
            path,
            has_warning=bool(warnings),
        )
        if warnings:
            self.warnings[segment] = warnings
        return segment

    def _analysis(self, view: CallView) -> str:
        """Return the analysis of a call when the log has results of several, else ``""``."""
        if self._has_several_analyses is None:
            numbers = {
                self._view(record.call_id).analysis_number
                for record in self._records.values()
                if record.output is not None
            }
            self._has_several_analyses = len(numbers - {None}) > 1
        return view.analysis_name(self._wording) if self._has_several_analyses else ""

    def _call_warnings(self, view: CallView) -> list[Segment]:
        return [self._warning(view, warning) for warning in view.record.warnings]

    def _is_in_other_tool(self, view: CallView, entry: Entry, phrase: str) -> bool:
        """Return whether a value of another tool is shown under the same name."""
        if self._run(view):  # it names the tool
            return False
        tool = view.record.tool_name
        name = entry_name(entry, self._wording, tool)
        if not phrase.startswith(name):  # the length of a list
            name = phrase.rpartition(":")[0] or phrase.rpartition(" =")[0]
        return any(
            self._view(other.call_id).has_name(name, self._wording)
            for other in self._records.values()
            if other.tool_name != tool and other.output is not None
        )

    def _run(self, view: CallView) -> str:
        """Return the mark of one of several calls that differ, else ``""``."""
        record = view.record
        if record.call_id not in self._runs:
            views = [
                self._view(other.call_id)
                for other in self._records.values()
                if other.tool_name == record.tool_name and other.output is not None
            ]
            results = [other.result() for other in views]
            for number, other in enumerate(views, 1):
                is_same = all(result == results[0] for result in results)
                self._runs[other.record.call_id] = (
                    "" if is_same else other.run_name(number, views, self._wording)
                )
        return self._runs[record.call_id]

    def _quote(self, text: str) -> Segment:
        """Return the sentence of the user around ``text``, from the last message that has it."""
        whole = re.compile(rf"(?<!\w){re.escape(text)}(?!\w)")
        for user_text in reversed(self._user_sentences):
            for sentence in user_text:
                if text in sentence and whole.search(sentence):
                    if len(sentence) > MAX_QUOTE_LENGTH:
                        raise _RejectedError(ReferenceProblem.LONG_QUOTE)
                    shown = self._wording.quote.format(sentence)
                    return Segment(SegmentKind.USER_QUOTE, shown)
        raise _RejectedError(ReferenceProblem.NOT_QUOTED)

    def _all_range_warnings(self, view: CallView) -> list[Segment]:
        call_id = view.record.call_id
        if call_id not in self._range_warnings:
            self._range_warnings[call_id] = [
                warning for x in view.out_of_range for warning in self._range_warning(view, x)
            ]
        return self._range_warnings[call_id]

    def _range_warning(self, view: CallView, entry: Entry) -> list[Segment]:
        """Return the warning about a value outside its range, unless the call has it already."""
        number, words = entry.number, self._wording
        assert number is not None
        assert number.valid_range is not None
        shown = self._value(view, entry, number) if is_finite(number.value) else "?"
        names = (entry.key, entry.quantity)
        for warning in view.record.warnings:
            is_same = warning.value == number.value or (
                shown == "?" and warning.value is not None and not is_finite(warning.value)
            )
            if is_same and warning.valid_range and warning.quantity in names:
                return []
        try:
            name = entry_name(entry, words, view.record.tool_name)
        except UnclearPartError:
            name = entry_name(entry, words, with_part=False)
        text = self._outside(name, shown, write_range(number.valid_range, entry.quantity, words))
        return [self._warning_segment(text, view, None)]

    def _outside(self, name: str, value: str, valid_range: str | None) -> str:
        if valid_range is None:  # not a number is outside an unlimited range too
            return f"{name}: {value}"
        return self._wording.is_outside.format(name=name, value=value, range=valid_range)

    def _warning(self, view: CallView, warning: LoggedWarning) -> Segment:
        """Return what a warning says in the language of the answer, then its own message.

        A stored analysis can hold any quantity and message, so an unknown quantity is left out
        and the message stands in quotes.
        """
        words, limits = self._wording, warning.valid_range
        text = words.message.format(" ".join(warning.message.split()))
        if warning.quantity is not None and limits is not None:
            name = without_unit(warning.quantity, limits.unit)
            is_known = name in words.quantities or name in view.quantities
            shown_range = write_range(limits, name, words)
            if is_known and shown_range is not None:
                value = "?"
                if warning.value is not None and is_finite(warning.value):
                    ends = [Limit(end, limits.unit, True) for end in (limits.min, limits.max)]
                    value = write_value(warning.value, limits.unit, name, words, ends)
                text = f"{self._outside(quantity_name(name, words), value, shown_range)}. {text}"
        return self._warning_segment(text, view, warning)

    def _warning_segment(self, text: str, view: CallView, warning: LoggedWarning | None) -> Segment:
        run = self._run(view)
        return Segment(
            SegmentKind.WARNING,
            f"{self._wording.warning}{f' ({run})' if run else ''}: {text}",
            view.record.call_id,
            has_warning=True,
            warning=warning,
        )
