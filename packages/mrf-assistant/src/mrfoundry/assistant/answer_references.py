"""Puts the numbers of the call log into an answer of the model (AGENTS.md rule 6).

The model writes no number. It writes references, and the program writes the phrase for each:

=====================================  ==================================================
``[[call-2:/zones/0/modulus_m]]``      ``modulus of zone 1: 16.2 mm``
``[[call-2:/zones/0/zone]]``           ``zone 1``
``[[call-2:/zones:count]]``            ``number of feeding zones: 2``
``[[call-2:/zones/0/modulus_m:min]]``  ``modulus of zone 1, lower validity limit: 5 mm``
``[[call-3:/exceeds_limit]]``          ``exceeds limit: yes``
``[[quote:12 mm]]``                    ``"12 mm" (from your question)``
=====================================  ==================================================

The part before the colon is the id of a successful call, then comes the JSON Pointer of an
entry in its output. Numbers with the origin ``computed`` or ``entered``, yes/no results and
the lengths of lists can be shown; a repeated argument, a text, an empty entry, an infinite limit
and the number of coordinates cannot. A quote stands word for word in a message of the user.

An answer is rejected as a whole when one reference is broken or unknown, or when the text
between the references has a number, a unit or a judging word (:mod:`.answer_text`).

A phrase is a statement of its own, so its reference stands on its own as well: at the start of a
line, a sentence or a table cell, or after a colon, comma, dash or bracket. "Raise the riser by
[[...]]" is rejected. Parts and quotes may stand inside a sentence. Values that follow the name of
their part on the same line are written without it: ``zone 1: modulus 16.2 mm``.

Warnings (AGENTS.md rule 11): a value outside its validity range, and every value of a call with
warnings, carries a mark. The warning stands under the line of the first such value, or under the
table, whether the model mentions it or not.

What this does not find: a wrong claim in words around a phrase ("this zone freezes last"). The
phrase names its own quantity and part, so the reader can see what the number is about. When a
tool ran several times with different inputs, the phrase names the calculation as well. The last
line of every answer says that its sentences are not checked.
"""

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, assert_never

from mrfoundry.assistant.answer_text import TextFinding, TextProblem, text_findings
from mrfoundry.assistant.call_log import CallLog, LoggedNumber, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.logged_phrase import (
    Entry,
    entry_name,
    find_entry,
    is_vector,
    leaf_key,
    names_its_item,
    part_name,
    quantity_name,
    run_name,
    value_text,
    without_unit,
    write_range,
    write_value,
)
from mrfoundry.assistant.wording import Wording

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
_SAME_PART_RE: Final = re.compile(r"[ *_]*[:,;(|\u2013\u2014][ *_]*")
"""Between the name of a part and its values: nothing but one mark on the same line."""


class SegmentKind(StrEnum):
    """Who wrote a part of the answer."""

    MODEL_TEXT = "model_text"
    """Text of the model, with the stand-ins of texts from files as they are."""
    LOGGED_VALUE = "logged_value"
    USER_QUOTE = "user_quote"
    WARNING = "warning"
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
    TextProblem.LANGUAGE: "is not in the language of the answer",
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
        return "\n".join(f"{f.text!r} {_EXPLANATIONS[f.problem]}" for f in self.findings)


class _RejectedError(Exception):
    def __init__(self, problem: ReferenceProblem) -> None:
        super().__init__(problem)
        self.problem = problem


def answer_check(
    log: CallLog, language: str, user_texts: Sequence[str]
) -> Callable[[str], str | None]:
    """Return a check of answers in ``language``: the reason against an answer, or ``None``.

    Raises:
        UnsupportedLanguageError: at once, if answers in this language cannot be checked.
    """
    wording = wording_for(language)

    def check(answer: str) -> str | None:
        result = resolve_answer(answer, log=log, wording=wording, user_texts=user_texts)
        return None if result.is_accepted else result.explanation()

    return check


def resolve_answer(
    answer: str, *, log: CallLog, wording: Wording, user_texts: Sequence[str] = ()
) -> ResolvedAnswer:
    """Replace the references of ``answer`` and check the text around them.

    Args:
        answer: The answer as the model wrote it, with the stand-ins of texts from files.
        log: The calls of the conversation.
        wording: The words of the language of the answer.
        user_texts: The messages of the user, for quotes.

    """
    pieces = _REFERENCE_RE.split(answer) if len(answer) <= MAX_ANSWER_LENGTH else []
    if not pieces or len(pieces) // 2 > MAX_REFERENCES:
        finding = ReferenceFinding(ReferenceProblem.TOO_LONG, answer[:MAX_QUOTE_LENGTH])
        return ResolvedAnswer((), (finding,))
    texts, references = pieces[::2], pieces[1::2]
    resolver = _Resolver(log, wording, user_texts)
    lines: list[list[Segment]] = [[]]
    findings: list[ReferenceFinding | TextFinding] = []
    for index, text in enumerate(texts):
        first, *others = text.split("\n")
        lines[-1].append(Segment(SegmentKind.MODEL_TEXT, first))
        lines += [[Segment(SegmentKind.MODEL_TEXT, line)] for line in others]
        if index < len(references):
            try:
                lines[-1].append(resolver.segment(references[index], text, texts[index + 1]))
            except _RejectedError as error:
                findings.append(ReferenceFinding(error.problem, f"[[{references[index]}]]"))
    typed = _STAND_IN_RE.sub("\x00", "\x00".join(texts).replace("\r\n", "\n"))
    if "\x00" in answer or "[" in typed or "]" in typed:
        findings.append(ReferenceFinding(ReferenceProblem.BROKEN, "a single bracket"))
        typed = re.sub(r"[\[\]]", " ", typed)
    findings += text_findings(typed, wording)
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
    told: set[Segment] = set()

    def add(segment: Segment) -> None:
        last = result[-1] if result else None
        if segment.kind is SegmentKind.MODEL_TEXT and last and last.kind is segment.kind:
            result[-1] = Segment(segment.kind, last.text + segment.text)
        elif segment.text:
            result.append(segment)

    is_row = [any(s.kind is SegmentKind.MODEL_TEXT and "|" in s.text for s in x) for x in lines]
    for index, line in enumerate(lines):
        if index:
            add(Segment(SegmentKind.MODEL_TEXT, "\n"))
        for segment in line:
            add(segment)
            waiting |= dict.fromkeys(warnings.get(segment, ()))
        if is_row[index] and index + 1 < len(lines) and is_row[index + 1]:
            continue  # a table is not cut
        result += [warning for warning in waiting if warning not in told]
        told |= waiting.keys()
        waiting.clear()
    return result


class _Resolver:
    """Writes the phrases of one answer and remembers which warnings each of them needs."""

    def __init__(self, log: CallLog, wording: Wording, user_texts: Sequence[str]) -> None:
        self._records = {record.call_id: record for record in log}
        self._wording = wording
        self._user_texts = user_texts
        self._named_part: tuple[str, tuple[str, ...]] | None = None
        """The part that the text right before names: the call and the keys of the item."""
        self.warnings: dict[Segment, list[Segment]] = {}

    def segment(self, reference: str, before: str, after: str) -> Segment:
        """Return the phrase for the text between the double brackets."""
        named, self._named_part = self._named_part, None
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
        item = (record.call_id, entry.keys[:-1])
        is_value = number is not None and number.origin != "argument" and match["what"] is None
        if is_value and (part := part_name(entry, self._wording)):
            self._named_part = item if names_its_item(entry) else None
            return Segment(SegmentKind.LOGGED_VALUE, part, record.call_id, entry.path)
        follows_part = named == item and _SAME_PART_RE.fullmatch(before) is not None
        phrase = self._phrase(entry, number, match["what"], with_part=not follows_part)
        if not (_BEFORE_RE.search(before) and _AFTER_RE.match(after)):
            raise _RejectedError(ReferenceProblem.PLACE)
        if follows_part:
            self._named_part = item
        return self._with_marks(phrase, entry, number)

    def _with_marks(self, phrase: str, entry: Entry, number: LoggedNumber | None) -> Segment:
        """Return the phrase with what the reader has to know about the value."""
        words, record = self._wording, entry.record
        marks = []
        if number is not None and number.origin == "entered":
            marks.append(words.entered)
        if run := run_name(record, tuple(self._records.values()), words):
            marks.append(run)
        warnings = [self._warning(record, warning) for warning in record.warnings]
        if number is not None and number.in_valid_range is False:
            marks.append(words.outside_range)
            warnings.insert(0, self._range_warning(entry, number))
        if record.warnings:
            marks.append(words.see_warning)
        text = f"{phrase} ({'; '.join(marks)})" if marks else phrase
        segment = Segment(
            SegmentKind.LOGGED_VALUE, text, record.call_id, entry.path, has_warning=bool(warnings)
        )
        if warnings:
            self.warnings[segment] = warnings
        return segment

    def _phrase(
        self, entry: Entry, number: LoggedNumber | None, what: str | None, *, with_part: bool
    ) -> str:
        """Return the phrase of an entry without its marks."""
        words = self._wording
        if what == "count":
            key = entry.keys[-1]
            if not isinstance(entry.value, tuple) or is_vector(key):
                raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
            counted = words.counted.get(key, key.replace("_", " "))
            of = entry_name(entry, words).removeprefix(quantity_name(key, None, words))
            return f"{words.count.format(counted)}{of}: {len(entry.value)}"
        between = ": " if with_part else " "
        if isinstance(entry.value, bool):
            if what is not None:
                raise _RejectedError(ReferenceProblem.NO_RANGE)
            answer = words.yes if entry.value else words.no
            return f"{entry_name(entry, words, with_part=with_part)}: {answer}"
        if number is None:
            raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
        match number.origin:
            case "argument":
                raise _RejectedError(ReferenceProblem.ARGUMENT)
            case "computed" | "entered":
                pass
            case _:
                assert_never(number.origin)
        name = entry_name(entry, words, number.unit, with_part=with_part)
        if what is not None:
            limits = number.valid_range
            end = None if limits is None else limits.min if what == "min" else limits.max
            if end is None or not math.isfinite(end):
                raise _RejectedError(ReferenceProblem.NO_RANGE)
            of = words.lower_limit if what == "min" else words.upper_limit
            bare = without_unit(leaf_key(entry.path), number.unit)
            return f"{name}, {of}: {write_value(end, number.unit, bare, words)}"
        if not math.isfinite(number.value):
            raise _RejectedError(ReferenceProblem.NOT_SHOWABLE)
        return f"{name}{between}{value_text(entry, number, words)}"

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

    def _range_warning(self, entry: Entry, number: LoggedNumber) -> Segment:
        assert number.valid_range is not None
        bare = without_unit(leaf_key(number.path), number.unit)
        text = self._wording.is_outside.format(
            name=entry_name(entry, self._wording, number.unit),
            value=value_text(entry, number, self._wording),
            range=write_range(number.valid_range, bare, self._wording),
        )
        return self._warning_segment(text, entry.record, None)

    def _warning(self, record: ToolCallRecord, warning: LoggedWarning) -> Segment:
        """Return what a warning says in the language of the answer, then its own message."""
        words, limits = self._wording, warning.valid_range
        text = warning.message
        if warning.quantity is not None and limits is not None:
            bare = without_unit(warning.quantity, limits.unit)
            value = "?"
            if warning.value is not None and math.isfinite(warning.value):
                ends = [end for end in (limits.min, limits.max) if math.isfinite(end)]
                value = write_value(warning.value, limits.unit, bare, words, ends)
            outside = words.is_outside.format(
                name=quantity_name(warning.quantity, limits.unit, words),
                value=value,
                range=write_range(limits, bare, words),
            )
            text = f"{outside}. {text}"
        return self._warning_segment(text, record, warning)

    def _warning_segment(
        self, text: str, record: ToolCallRecord, warning: LoggedWarning | None
    ) -> Segment:
        return Segment(
            SegmentKind.WARNING,
            f"{self._wording.warning}: {text}",
            record.call_id,
            has_warning=True,
            warning=warning,
        )
