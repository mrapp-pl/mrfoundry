"""Puts the numbers of the call log into an answer of the model (AGENTS.md rule 6).

The model writes no number. It writes references, and the program writes the phrase for each:

=====================================  ==================================================
``[[call-2:/zones/0/modulus_m]]``      ``modulus of zone 1: 16.2 mm``
``[[call-2:/zones/0/label]]``          ``zone 1``
``[[call-2:/zones:count]]``            ``number of feeding zones: 2``
``[[call-2:/zones/0/modulus_m:min]]``  ``modulus of zone 1, lower validity limit: 5.00 mm``
``[[call-3:/exceeds_limit]]``          ``exceeds limit: yes``
``[[quote:12 mm]]``                    ``"12 mm" (from your question)``
=====================================  ==================================================

The part before the colon is the id of a successful call, then comes the JSON Pointer of an
entry in its output. Numbers with the origin ``computed`` or ``entered``, yes/no results and
the lengths of lists can be shown; a repeated argument, a text, an empty entry, an infinite limit
and the number of coordinates cannot. A
quote stands word for word in a message of the user.

An answer is rejected as a whole when one reference is broken or unknown, or when the text
between the references has a number, a unit or a judging word (:mod:`.answer_text`).

A phrase is a statement of its own, so its reference stands on its own as well: at the start of a
line, a sentence or a table cell, or after a colon, comma, dash or bracket. "Raise the riser by
[[...]]" is rejected. Parts and quotes may stand inside a sentence.

Warnings (AGENTS.md rule 11): a value outside its validity range, and every value of a call with
warnings, carries a mark. The warnings follow the answer, whether the model names them or not.

What this does not find: a wrong claim in words around a phrase ("this zone freezes last"). The
phrase names its own quantity and part, so the reader can see what the number is about. When a
tool ran several times with different inputs, the phrase names the calculation as well.
"""

import math
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, assert_never

from mrfoundry.assistant.answer_text import TextFinding, TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog, LoggedNumber, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.logged_phrase import (
    Entry,
    entry_name,
    find_entry,
    is_vector,
    leaf_key,
    part_name,
    quantity_name,
    run_name,
    value_text,
    without_unit,
    write_range,
    write_value,
)
from mrfoundry.assistant.wording import WORDINGS
from mrfoundry.assistant.wording_types import AnswerLanguage, Wording

MAX_ANSWER_LENGTH: Final = 10_000
"""Longer answers are rejected unread."""
MAX_REFERENCES: Final = 200
MAX_QUOTE_LENGTH: Final = 80

_REFERENCE_RE: Final = re.compile(r"\[\[([^\[\]\n]*)\]\]")
_STAND_IN_RE: Final = re.compile(r"\[text [A-Z]+\]")
"""What :mod:`mrfoundry.assistant.tool_loop` shows instead of a text from a file."""
_LOG_RE: Final = re.compile(r"(?P<call>call-\d{1,9}):(?P<path>/[^:]*)(?::(?P<what>min|max|count))?")
_QUOTE_RE: Final = re.compile(r"quote:(?P<text>.*\S.*)")


_BEFORE_RE: Final = re.compile(
    r"(?:\A|\n|[.:;,!?(|\u2013\u2014])[ *_]*(?:(?:\A|(?<=\n))[ *_]*(?:[-#]+|\d+[.)]) +[*_]*)?\Z"
)
_AFTER_RE: Final = re.compile(r"[ *_]*(?:\Z|\n|[.;,!?)|]|[\u2013\u2014] )")


class SegmentKind(StrEnum):
    """Who wrote a part of the answer."""

    MODEL_TEXT = "model_text"
    """Text of the model, with the stand-ins of texts from files as they are."""
    LOGGED_VALUE = "logged_value"
    USER_QUOTE = "user_quote"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Segment:
    """A part of an answer."""

    kind: SegmentKind
    text: str
    call_id: str | None = None
    path: str | None = None
    """The entry in the output of the call, for a logged value."""
    is_statement: bool = False
    """Whether the text says something on its own: ``modulus of zone 1: 16.2 mm``."""
    has_warning: bool = False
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
    NO_RANGE = "no_range"
    NOT_QUOTED = "not_quoted"
    PLACE = "place"
    TOO_LONG = "too_long"


@dataclass(frozen=True, slots=True)
class ReferenceFinding:
    """A reference that cannot be shown."""

    problem: ReferenceProblem
    text: str


_EXPLANATIONS: Final = {
    ReferenceProblem.BROKEN: "is not a reference; copy the references of the tool results",
    ReferenceProblem.UNKNOWN_CALL: "names a call that is not in the log",
    ReferenceProblem.FAILED_CALL: "names a call that failed and has no result",
    ReferenceProblem.UNKNOWN_PATH: "names an entry that the result does not have",
    ReferenceProblem.ARGUMENT: "repeats an argument that you chose; it is no result",
    ReferenceProblem.NOT_SHOWABLE: "is no number and no yes/no result",
    ReferenceProblem.NO_RANGE: "asks for a validity limit that the value does not have",
    ReferenceProblem.NOT_QUOTED: "is not in a message of the user, word for word",
    ReferenceProblem.PLACE: (
        "is inside a sentence; it becomes a phrase such as 'modulus of zone 1: 16.2 mm', so put it "
        "on its own: at the start of a line or a sentence, or after a colon, a comma or a bracket"
    ),
    ReferenceProblem.TOO_LONG: "the answer is too long or has too many references",
    TextProblem.CHARACTER: "is a character that an answer may not have; write no digits",
    TextProblem.NUMBER: "is a number; use a reference to a tool result instead",
    TextProblem.UNIT: "is a unit; a reference brings its own unit",
    TextProblem.WARNING: "is about warnings; the program adds them itself, so leave them out",
    TextProblem.JUDGMENT: (
        "compares or calculates; leave it out, or use a reference to a yes/no result of a tool"
    ),
}


@dataclass(frozen=True, slots=True)
class ResolvedAnswer:
    """An answer with the values of the log in it, or the reasons against it."""

    segments: tuple[Segment, ...]
    """The parts in their order, then the warnings. Empty when the answer is rejected."""
    findings: tuple[ReferenceFinding | TextFinding, ...] = ()

    @property
    def is_accepted(self) -> bool:
        """Whether the answer may be shown."""
        return not self.findings

    @property
    def text(self) -> str:
        """The answer as plain text, with every warning on a line of its own."""
        return "".join(
            f"\n\n{part.text}" if part.kind is SegmentKind.WARNING else part.text
            for part in self.segments
        )

    def explanation(self) -> str:
        """Return one line for each finding, for the model and for the log."""
        return "\n".join(f"{f.text!r} {_EXPLANATIONS[f.problem]}" for f in self.findings)


def _stands_alone(before: str, after: str) -> bool:
    """Whether a reference between two texts is no part of a sentence."""
    return bool(_BEFORE_RE.search(before) and _AFTER_RE.match(after))


class _RejectedError(Exception):
    def __init__(self, problem: ReferenceProblem) -> None:
        super().__init__(problem)
        self.problem = problem


def resolve_answer(
    answer: str, *, log: CallLog, language: AnswerLanguage, user_texts: Sequence[str] = ()
) -> ResolvedAnswer:
    """Replace the references of ``answer`` and check the text around them.

    Args:
        answer: The answer as the model wrote it, with the stand-ins of texts from files.
        log: The calls of the conversation.
        language: The language of the phrases that the program writes.
        user_texts: The messages of the user, for quotes.

    """
    pieces = _REFERENCE_RE.split(answer) if len(answer) <= MAX_ANSWER_LENGTH else []
    if not pieces or len(pieces) // 2 > MAX_REFERENCES:
        finding = ReferenceFinding(ReferenceProblem.TOO_LONG, answer[:MAX_QUOTE_LENGTH])
        return ResolvedAnswer((), (finding,))
    resolver = _Resolver(log, language, user_texts)
    segments: list[Segment] = []
    findings: list[ReferenceFinding | TextFinding] = []
    for index, piece in enumerate(pieces):
        if index % 2 == 0:
            if piece:
                segments.append(Segment(SegmentKind.MODEL_TEXT, piece))
            continue
        try:
            segment = resolver.segment(piece)
            if segment.is_statement and not _stands_alone(pieces[index - 1], pieces[index + 1]):
                raise _RejectedError(ReferenceProblem.PLACE)
            segments.append(segment)
        except _RejectedError as error:
            findings.append(ReferenceFinding(error.problem, f"[[{piece}]]"))
    typed = _STAND_IN_RE.sub("\x00", "\x00".join(pieces[::2]).replace("\r\n", "\n"))
    if "\x00" in answer or "[" in typed or "]" in typed:
        findings.append(ReferenceFinding(ReferenceProblem.BROKEN, "a single bracket"))
        typed = re.sub(r"[\[\]]", " ", typed)
    findings += text_findings(typed, language)
    if findings:
        return ResolvedAnswer((), tuple(dict.fromkeys(findings)))
    return ResolvedAnswer((*segments, *resolver.warnings()))


class _Resolver:
    """Writes the phrases of one answer and remembers which warnings it needs."""

    def __init__(self, log: CallLog, language: AnswerLanguage, user_texts: Sequence[str]) -> None:
        self._records = {record.call_id: record for record in log}
        self._language: AnswerLanguage = language
        self._wording: Wording = WORDINGS[language]
        self._user_texts = user_texts
        self._warnings: dict[Segment, None] = {}

    def warnings(self) -> tuple[Segment, ...]:
        return tuple(self._warnings)

    def segment(self, reference: str) -> Segment:
        """Return the phrase for the text between the double brackets."""
        if match := _QUOTE_RE.fullmatch(reference):
            return self._quote(match["text"].strip())
        match = _LOG_RE.fullmatch(reference)
        if match is None:
            raise _RejectedError(ReferenceProblem.BROKEN)
        record = self._records.get(match["call"])
        if record is None:
            raise _RejectedError(ReferenceProblem.UNKNOWN_CALL)
        if record.output is None:
            raise _RejectedError(ReferenceProblem.FAILED_CALL)
        entry = find_entry(record, match["path"])
        if entry is None:
            raise _RejectedError(ReferenceProblem.UNKNOWN_PATH)
        number = next((n for n in record.output.numbers() if n.path == entry.path), None)
        is_value = number is not None and number.origin != "argument" and match["what"] is None
        if is_value and (part := part_name(entry, self._language)):
            return Segment(SegmentKind.LOGGED_VALUE, part, record.call_id, entry.path)
        text, marks = self._phrase(entry, number, match["what"])
        marks += [run_name(record, tuple(self._records.values()), self._wording)]
        if number is not None and number.in_valid_range is False:
            marks.append(self._wording.outside_range)
            self._add_range_warning(entry, number)
        if record.warnings:
            marks.append(self._wording.see_warning)
            for warning in record.warnings:
                self._add_warning(record, warning)
        note = "; ".join(mark for mark in marks if mark)
        return Segment(
            SegmentKind.LOGGED_VALUE,
            f"{text} ({note})" if note else text,
            record.call_id,
            entry.path,
            is_statement=True,
            has_warning=bool(record.warnings)
            or (number is not None and number.in_valid_range is False),
        )

    def _phrase(
        self, entry: Entry, number: LoggedNumber | None, what: str | None
    ) -> tuple[str, list[str]]:
        """Return the phrase of an entry without its marks, and the mark of an entered value."""
        words = self._wording
        if what == "count":
            key = entry.keys[-1]
            if not isinstance(entry.value, tuple) or is_vector(key):
                raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
            counted = words.counted.get(key, key.replace("_", " "))
            of = entry_name(entry, self._language).removeprefix(quantity_name(key, None, words))
            return f"{words.count.format(counted)}{of}: {len(entry.value)}", []
        if isinstance(entry.value, bool):
            if what is not None:
                raise _RejectedError(ReferenceProblem.NO_RANGE)
            answer = words.yes if entry.value else words.no
            return f"{entry_name(entry, self._language)}: {answer}", []
        if number is None:
            raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
        match number.origin:
            case "argument":
                raise _RejectedError(ReferenceProblem.ARGUMENT)
            case "computed":
                marks = []
            case "entered":
                marks = [words.entered]
            case _:
                assert_never(number.origin)
        name = entry_name(entry, self._language, number)
        if what is not None:
            limits = number.valid_range
            end = None if limits is None else limits.min if what == "min" else limits.max
            if end is None or not math.isfinite(end):
                raise _RejectedError(ReferenceProblem.NO_RANGE)
            of = words.lower_limit if what == "min" else words.upper_limit
            bare = without_unit(leaf_key(entry.path), number.unit)
            return f"{name}, {of}: {write_value(end, number.unit, bare, words)}", []
        if not math.isfinite(number.value):
            raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
        return f"{name}: {value_text(entry, number, words)}", marks

    def _quote(self, text: str) -> Segment:
        if len(text) > MAX_QUOTE_LENGTH:
            raise _RejectedError(ReferenceProblem.NOT_QUOTED)
        # Not a part of a number: "2 mm" is no quote of "12 mm", "1.2 mm" or "1 002 mm".
        digit_before = r"(?<!\d[ \u00a0\u202f])" if text[0].isdigit() else ""
        digit_after = r"(?![ \u00a0\u202f]\d)" if text[-1].isdigit() else ""
        whole = re.compile(
            rf"(?<![\w.,/^\-\u2212\u2013]){digit_before}{re.escape(text)}"
            rf"{digit_after}(?!\w|[.,/^\-\u2212\u2013]\w)"
        )
        if not any(whole.search(user_text) for user_text in self._user_texts):
            raise _RejectedError(ReferenceProblem.NOT_QUOTED)
        return Segment(
            SegmentKind.USER_QUOTE, f"\u201c{text}\u201d ({self._wording.from_question})"
        )

    def _add_range_warning(self, entry: Entry, number: LoggedNumber) -> None:
        assert number.valid_range is not None
        name = entry_name(entry, self._language, number)
        self._warn(name, value_text(entry, number, self._wording), number, entry.record)

    def _warn(self, name: str, value: str, number: LoggedNumber, record: ToolCallRecord) -> None:
        assert number.valid_range is not None
        bare = without_unit(leaf_key(number.path), number.unit)
        shown_range = write_range(number.valid_range, bare, self._wording)
        text = self._wording.is_outside.format(name=name, value=value, range=shown_range)
        self._warnings[self._segment_of(text, record, None)] = None

    def _add_warning(self, record: ToolCallRecord, warning: LoggedWarning) -> None:
        self._warnings[
            self._segment_of(" ".join(self._warning_texts(warning)), record, warning)
        ] = None

    def _warning_texts(self, warning: LoggedWarning) -> Iterator[str]:
        """Yield what a warning says in the language of the answer, then its own message."""
        if warning.quantity is not None and warning.valid_range is not None:
            words, unit = self._wording, warning.valid_range.unit
            bare = without_unit(warning.quantity, unit)
            value = warning.value
            is_shown = value is not None and math.isfinite(value)
            ends = (warning.valid_range.min, warning.valid_range.max)
            shown = (
                write_value(value, unit, bare, words, [e for e in ends if math.isfinite(e)])
                if value is not None and is_shown
                else "?"
            )
            yield (
                words.is_outside.format(
                    name=quantity_name(warning.quantity, unit, words),
                    value=shown,
                    range=write_range(warning.valid_range, bare, words),
                )
                + "."
            )
        yield warning.message

    def _segment_of(
        self, text: str, record: ToolCallRecord, warning: LoggedWarning | None
    ) -> Segment:
        return Segment(
            SegmentKind.WARNING,
            f"{self._wording.warning}: {text}",
            record.call_id,
            has_warning=True,
            warning=warning,
        )
