"""Answers a question of the engineer: the loop, the check of the answer and what is shown.

:func:`answer_question` is what an application calls. It runs
:func:`~mrfoundry.assistant.tool_loop.run_tool_loop` with the check of
:mod:`mrfoundry.assistant.answer_references` and returns the finished answer in parts, each with
its origin (:class:`AnswerPartKind`).

An answer uses only results and texts of calls made for its question: the engineer may have
changed the project or an input since an earlier one, and the log does not show that. The warnings
of all these calls are in the answer, also when it names no value of a call (rule 11 in
AGENTS.md), and so is every tool that only failed.

The last part is always the note of the program
(:attr:`~mrfoundry.assistant.wording.Wording.note`) that says what was checked. No text of the
model can stand in its place: an answer that repeats it is rejected, and so is one with so many
lines that nobody would read down to it.

What a display has to do, because no check can find a wrong claim in words ("the casting is safe
to pour") or a wrong frame around a true value ("modulus of the riser you need: ..."):

- Show :attr:`AnswerPartKind.MODEL_TEXT` so that nobody takes it for a value of the program, for
  example values, remarks and warnings in boxes of their own. Color alone is not enough.
- Show :attr:`AnswerPartKind.FILE_TEXT` and quotes as such, and no part as Markdown or HTML: a
  part named ``flange <v2>`` would hide everything after its name.
- Keep the warnings next to the values they follow, and the note always in view.
- Show the results and warnings of the call log when there is no answer.

:attr:`Answer.text` is for a log or a terminal and separates the parts less clearly.
"""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mrfoundry.assistant.answer_references import ResolvedAnswer, SegmentKind, resolve_answer
from mrfoundry.assistant.call_log import CallLog, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.provider import LLMProvider, Message, ToolMessage, UserMessage
from mrfoundry.assistant.tool_data import logged_warning
from mrfoundry.assistant.tool_loop import StandIns, StopReason, run_tool_loop
from mrfoundry.assistant.tools import Confirmation, PendingCall, ToolContext, ToolRegistry
from mrfoundry.assistant.wording import Wording

__all__ = [
    "LINE_LENGTH",
    "MAX_ANSWER_LINES",
    "MAX_FILE_TEXT_LENGTH",
    "MAX_STORED_WARNINGS",
    "Answer",
    "AnswerPart",
    "AnswerPartKind",
    "AnsweredQuestion",
    "answer_question",
]

MAX_ANSWER_LINES: Final = 100
"""An answer with more lines of :data:`LINE_LENGTH` characters is rejected."""

LINE_LENGTH: Final = 100
"""A longer line counts as several ones."""

MAX_FILE_TEXT_LENGTH: Final = 500
"""A longer text from a file is cut, so that it cannot push the rest of the answer away."""

MAX_STORED_WARNINGS: Final = 20
"""More different warnings of the project are counted, not listed.

One that the program gave again counts as stored too, but the tools name it before the others.
"""

_INGATE_RE: Final = re.compile(r"/(?:ingates|sizing/ingate_areas_m2)/(?P<index>\d+)(?:/|\Z)")
"""The path of an ingate or of a value of one ingate."""

_STAND_IN_RE: Final = re.compile(r"\[text [A-Z]+\]")
_GLUED_STAND_IN_RE: Final = re.compile(r"\w\[text [A-Z]+\]|\[text [A-Z]+\]\w")
"""A blank text from a file would split a number word: ``fif[text A]teen``."""

_BLANK_LETTERS: Final = "\u115f\u1160\u2800\u3164\uffa0"
"""Characters that look like a space and are none for Unicode."""

_REPEATED_WORDS: Final = 7
"""An answer with so many words of the note in a row imitates it."""


class AnswerPartKind(StrEnum):
    """Where a part of an answer comes from. Show the kinds so that a person can tell them apart."""

    MODEL_TEXT = "model_text"
    """Written by the language model and not checked, apart from the words it must not use."""
    FILE_TEXT = "file_text"
    """From a file or the project, such as a name. It can hold any sentence."""
    LOGGED_VALUE = "logged_value"
    """Written by the program from the call log."""
    USER_QUOTE = "user_quote"
    """A sentence of the engineer, copied by the program."""
    WARNING = "warning"
    """Written by the program: a warning of a call, with its message in quotes because that of a
    stored analysis comes from the project, or a tool that gave no result."""
    REMARK = "remark"
    """Written by the program: how far the point of an ingate in the answer was moved."""
    NOTE = "note"
    """The note of the program. Always visible: an application that shortens or scrolls a long
    answer must not hide it."""


@dataclass(frozen=True, slots=True)
class AnswerPart:
    """A part of an answer as it is shown."""

    kind: AnswerPartKind
    text: str
    call_id: str | None = None
    """The record in the call log, for a value and a warning."""
    path: str | None = None
    """The entry in the output of the call, for a value."""


@dataclass(frozen=True, slots=True)
class Answer:
    """An accepted answer. Its last part is always the note of the program."""

    parts: tuple[AnswerPart, ...]

    @property
    def text(self) -> str:
        """The answer as plain text, not to be rendered as Markdown or HTML.

        A text from a file is in quotes, and every warning and the note have a paragraph of
        their own.
        """
        shown = ""
        for part in self.parts:
            match part.kind:
                case AnswerPartKind.FILE_TEXT:
                    shown += f"\u201c{part.text}\u201d"
                case AnswerPartKind.WARNING | AnswerPartKind.REMARK:
                    shown += f"\n\n{part.text}\n"
                case AnswerPartKind.NOTE:
                    shown += f"\n\n{part.text}"
                case _:
                    shown += part.text
        return re.sub(r"\n{3,}", "\n\n", shown)


@dataclass(frozen=True, slots=True)
class AnsweredQuestion:
    """What came out of a question."""

    stop_reason: StopReason
    answer: Answer | None
    """``None`` unless the reason is :attr:`~mrfoundry.assistant.tool_loop.StopReason.ANSWERED`.
    Then show the results and the warnings in the call log instead."""


def answer_question(
    provider: LLMProvider,
    registry: ToolRegistry,
    log: CallLog,
    context: ToolContext,
    conversation: list[Message],
    stand_ins: StandIns,
    *,
    language: str,
    instructions: str,
    max_turns: int,
    max_tool_calls: int,
    confirm: Callable[[PendingCall], Confirmation | None] | None = None,
) -> AnsweredQuestion:
    """Answer the last message of ``conversation`` in ``language``.

    The other arguments are those of :func:`~mrfoundry.assistant.tool_loop.run_tool_loop`. The
    model may quote every message of the engineer in the conversation. After an exception the
    same conversation can be used to go on.

    Raises:
        UnsupportedLanguageError: before the model is asked, if answers in this language cannot
            be checked.
        BaseException: what :func:`~mrfoundry.assistant.tool_loop.run_tool_loop` raises.
    """
    wording = wording_for(language)
    user_texts = [message.text for message in conversation if isinstance(message, UserMessage)]
    first_call = _first_call(conversation, log)
    accepted: ResolvedAnswer | None = None

    def check(answer: str) -> str | None:
        nonlocal accepted
        if problem := _problem_with_the_note(answer, wording.note, stand_ins):
            return problem
        if glued := _GLUED_STAND_IN_RE.search(answer):
            return f"{glued[0]!r}: a stand-in needs a space or a mark before and after it"
        given = {
            stand_in
            for content in _replies(conversation)
            for stand_in in _STAND_IN_RE.findall(content)
            if stand_in in stand_ins
        }
        resolved = resolve_answer(
            answer, log=log, wording=wording, user_texts=user_texts, stand_ins=given
        )
        if not resolved.is_accepted:
            return resolved.explanation()
        current = {record.call_id for record in log.records[first_call:]}
        old = {part.call_id for part in resolved.segments} - current - {None}
        if old:
            return (
                f"results of an earlier question are used ({', '.join(sorted(map(str, old)))}); "
                "the project may have changed since, so call the tool again"
            )
        accepted = resolved
        return None

    stored: Counter[LoggedWarning] = Counter()
    for analysis in context.loaded.project.analyses:
        stored |= Counter(logged_warning(warning) for warning in analysis.warnings)
    result = run_tool_loop(
        provider,
        registry,
        log,
        context,
        conversation,
        stand_ins,
        instructions=f"{instructions}\n\nAnswer in the language {language!r}.",
        check_answer=check,
        max_turns=max_turns,
        max_tool_calls=max_tool_calls,
        confirm=confirm,
    )
    if result.answer is None or accepted is None:
        return AnsweredQuestion(result.stop_reason, None)
    return AnsweredQuestion(
        result.stop_reason,
        _shown(
            accepted,
            log.records[first_call:],
            stand_ins,
            stored,
            _moved_points(accepted, log, wording),
            {definition["name"] for definition in registry.definitions()},
        ),
    )


def _replies(conversation: Sequence[Message]) -> list[str]:
    """Return the replies of the tools since the last message of the engineer."""
    contents: list[str] = []
    for message in reversed(conversation):
        if isinstance(message, UserMessage):
            break
        if isinstance(message, ToolMessage):
            contents += (reply.content for reply in message.replies)
    return contents


def _first_call(conversation: Sequence[Message], log: CallLog) -> int:
    """Return the index in ``log`` of the first call for the last message of the engineer.

    There are such calls already when the application goes on after an exception.
    """
    replies = _replies(conversation)
    known = {json.loads(content).get("call_id") for content in replies}
    for index, record in enumerate(log):
        if record.call_id in known:
            return index
    # The reply to an interrupted call has no id, but the call is in the log.
    was_interrupted = bool(replies) and len(log) > 0 and log.records[-1].output is None
    return len(log) - was_interrupted


def _words(text: str) -> str:
    """Return the words of a text with one space around each, without markup."""
    return f" {' '.join(re.findall(r'[a-z]+', re.sub(r"[*_'\u2019]", '', text.lower())))} "


def _problem_with_the_note(answer: str, own_note: str, stand_ins: StandIns) -> str | None:
    """Say why the note of the program would be repeated or hidden."""
    shown = "".join(
        _file_text(part.text) if part.is_untrusted else part.text
        for part in stand_ins.segments(answer)
    )
    if sum(len(line) // LINE_LENGTH + 1 for line in shown.splitlines()) > MAX_ANSWER_LINES:
        return "the answer is too long; write a shorter one"
    note, words = _words(own_note).split(), _words(answer)
    for start in range(len(note) - _REPEATED_WORDS + 1):
        run = " ".join(note[start : start + _REPEATED_WORDS])
        if f" {run} " in words:
            return (
                f"it repeats {run!r} from the line that the program writes under every answer; "
                "leave it out"
            )
    return None


def _one_line(text: str) -> str:
    """Return a text so that it cannot look like a paragraph of its own or end its quotes.

    It has no line breaks, no double quotes, no invisible characters and none that turn the
    direction of the text.
    """
    visible = (
        " " if unicodedata.category(char)[0] == "C" or char in _BLANK_LETTERS else char
        for char in text
    )
    line = " ".join("".join(visible).split())
    return re.sub('["\u201c-\u201f\u00ab\u00bb\u2033\uff02]', "'", line)


def _file_text(text: str) -> str:
    """Return a text from a file as it is shown: on one line and not too long."""
    line = _one_line(text)
    return line if len(line) <= MAX_FILE_TEXT_LENGTH else f"{line[:MAX_FILE_TEXT_LENGTH]}\u2026"


class _Warnings:
    """Writes every warning of the calls once, and counts the stored ones that it leaves out.

    ``stored`` has the warnings of the analyses in the project. A project can hold any text, also
    that of a warning of the program. So a text is the program's own as soon as one call has a
    warning with it that is not stored, or has it more often than an analysis.
    """

    def __init__(
        self, calls: Sequence[ToolCallRecord], stored: Mapping[LoggedWarning, int]
    ) -> None:
        self._times: Counter[str] = Counter()
        self._own: set[str] = set()
        for record in calls:  # two calls often have the same warning, which is not a second one
            self._times |= Counter(_one_line(warning.message) for warning in record.warnings)
            self._own |= {
                _one_line(warning.message)
                for warning, times in Counter(record.warnings).items()
                if times > stored.get(warning, 0)
            }
        self._told: set[str] = set()
        self._stored_told = 0
        self.left_out = 0

    def is_own(self, warning: LoggedWarning) -> bool:
        """Return whether the program gave the warning in one of the calls."""
        return _one_line(warning.message) in self._own

    def part(self, warning: LoggedWarning, call_id: str | None) -> AnswerPart | None:
        """Return the part for a warning, or ``None`` if it was told or is left out."""
        text = _one_line(warning.message)
        if text in self._told:
            return None
        self._told.add(text)
        times = self._times[text]
        source = "from the program"
        if not self.is_own(warning):
            source = "stored in the project"
            if self._stored_told == MAX_STORED_WARNINGS:
                self.left_out += times
                return None
            self._stored_told += 1
            text = _file_text(warning.message)
        count = f", {times} times" if times > 1 else ""
        # In quotes and without its quantity: a stored warning comes from the project, and both
        # can hold any sentence.
        quoted = f"\u201c{text}\u201d" if text else "it has no text"
        return AnswerPart(AnswerPartKind.WARNING, f"Warning {source}{count}: {quoted}", call_id)


def _shown(
    resolved: ResolvedAnswer,
    calls: Sequence[ToolCallRecord],
    stand_ins: StandIns,
    stored: Mapping[LoggedWarning, int],
    moved_points: Sequence[AnswerPart],
    tool_names: Container[str],
) -> Answer:
    """Return the parts of an answer; ``stored`` counts the warnings of the project."""
    *segments, note = resolved.segments
    parts: list[AnswerPart | None] = []
    warnings = _Warnings(calls, stored)
    for segment in segments:
        if segment.warning is not None:
            parts.append(warnings.part(segment.warning, segment.call_id))
        elif segment.kind is SegmentKind.MODEL_TEXT:
            # The texts from files come back last: nothing in them is read as a reference.
            parts += (
                AnswerPart(AnswerPartKind.FILE_TEXT, _file_text(part.text))
                if part.is_untrusted
                else AnswerPart(AnswerPartKind.MODEL_TEXT, part.text)
                for part in stand_ins.segments(segment.text)
            )
        else:
            kind = AnswerPartKind(segment.kind.value)
            parts.append(AnswerPart(kind, segment.text, segment.call_id, segment.path))
    parts += moved_points
    others = [(warning, record.call_id) for record in calls for warning in record.warnings]
    others.sort(key=lambda other: not warnings.is_own(other[0]))  # those of the program first
    parts += (warnings.part(warning, call_id) for warning, call_id in others)
    if warnings.left_out:
        text = f"{warnings.left_out} more warnings stored in the project are not listed here."
        parts.append(AnswerPart(AnswerPartKind.WARNING, text))
    worked = {record.tool_name for record in calls if record.output is not None}
    failed = {record.tool_name: record.call_id for record in calls if record.output is None}
    for tool_name, call_id in failed.items():
        if tool_name not in worked:
            # The model can ask for a tool with any name, also with a number in it.
            name = tool_name if tool_name in tool_names else "a tool that does not exist"
            text = f"Warning from the program: {name} gave no result"
            parts.append(AnswerPart(AnswerPartKind.WARNING, text, call_id))
    parts.append(AnswerPart(AnswerPartKind.NOTE, note.text))
    return Answer(tuple(part for part in parts if part is not None))


def _moved_points(resolved: ResolvedAnswer, log: CallLog, wording: Wording) -> list[AnswerPart]:
    """Say for every ingate in an answer how far its point was moved to the casting.

    The calculation gives no warning for a large distance, so the answer has to show it.
    """
    paths = dict.fromkeys(
        (segment.call_id, f"/ingates/{match['index']}/snap_distance_m")
        for segment in resolved.segments
        if segment.path is not None and (match := _INGATE_RE.match(segment.path))
    )
    shown = {(segment.call_id, segment.path) for segment in resolved.segments}
    parts = []
    for call_id, path in paths:
        if (call_id, path) in shown:
            continue
        phrases = resolve_answer(f"[[{call_id}:{path}]]", log=log, wording=wording)
        parts += [
            AnswerPart(
                AnswerPartKind.REMARK,
                f"Entered point moved to the casting: {segment.text}",
                call_id,
                path,
            )
            for segment in phrases.segments
            if segment.kind is SegmentKind.LOGGED_VALUE
        ]
    return parts
