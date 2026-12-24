"""Answers a question of the engineer: the loop, the check of the answer and what is shown.

:func:`answer_question` is what an application calls. It runs
:func:`~mrfoundry.assistant.tool_loop.run_tool_loop` with the check of
:mod:`mrfoundry.assistant.answer_references` and returns the finished answer in parts, each with
its origin (:class:`AnswerPartKind`).

An answer uses only results of calls made for its question: the engineer may have changed the
project or an input since an earlier one, and the log does not show that. The warnings of all
these calls are in the answer, also when it names no value of a call (rule 11 in AGENTS.md),
and so is every tool that only failed.

The last part is always the note of the program
(:attr:`~mrfoundry.assistant.wording.Wording.note`) that says what was checked. No text of the
model can stand in its place: an answer that repeats it is rejected, and so is one with so many
lines that nobody would read down to it.
"""

import re
import unicodedata
from collections.abc import Callable, Container, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mrfoundry.assistant.answer_references import ResolvedAnswer, SegmentKind, resolve_answer
from mrfoundry.assistant.call_log import CallLog, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.provider import LLMProvider, Message, UserMessage
from mrfoundry.assistant.tool_loop import StandIns, StopReason, run_tool_loop
from mrfoundry.assistant.tools import Confirmation, PendingCall, ToolContext, ToolRegistry

__all__ = [
    "MAX_ANSWER_LINES",
    "Answer",
    "AnswerPart",
    "AnswerPartKind",
    "AnsweredQuestion",
    "answer_question",
]

MAX_ANSWER_LINES: Final = 100
"""An answer with more lines of :data:`LINE_LENGTH` characters is rejected."""

LINE_LENGTH: Final = 100

MAX_FILE_TEXT_LENGTH: Final = 500
"""A longer text from a file is cut, so that it cannot push the rest of the answer away."""

_GLUED_STAND_IN_RE: Final = re.compile(r"\w\[text [A-Z]+\]|\[text [A-Z]+\]\w")
"""A blank text from a file would split a number word: ``fif[text A]teen``."""

_REPEATED_WORDS: Final = 4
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
        """The answer as Markdown: a text from a file is in quotes, and every warning and the
        note have a paragraph of their own."""
        shown = ""
        for part in self.parts:
            match part.kind:
                case AnswerPartKind.FILE_TEXT:
                    shown += f"\u201c{part.text}\u201d"
                case AnswerPartKind.WARNING:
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
    model may quote every message of the engineer in the conversation.

    Raises:
        UnsupportedLanguageError: before the model is asked, if answers in this language cannot
            be checked.
        Exception: what :func:`~mrfoundry.assistant.tool_loop.run_tool_loop` raises.
    """
    wording = wording_for(language)
    user_texts = [message.text for message in conversation if isinstance(message, UserMessage)]
    calls_before = len(log)
    accepted: ResolvedAnswer | None = None

    def check(answer: str) -> str | None:
        nonlocal accepted
        if problem := _problem_with_the_note(answer, wording.note):
            return problem
        if glued := _GLUED_STAND_IN_RE.search(answer):
            return f"{glued[0]!r}: a stand-in needs a space or a mark before and after it"
        resolved = resolve_answer(
            answer, log=log, wording=wording, user_texts=user_texts, stand_ins=stand_ins
        )
        if not resolved.is_accepted:
            return resolved.explanation()
        current = {record.call_id for record in log.records[calls_before:]}
        old = {part.call_id for part in resolved.segments} - current - {None}
        if old:
            return (
                f"results of an earlier question are used ({', '.join(sorted(map(str, old)))}); "
                "the project may have changed since, so call the tool again"
            )
        accepted = resolved
        return None

    stored = {
        warning.message
        for analysis in context.loaded.project.analyses
        for warning in analysis.warnings
    }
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
        result.stop_reason, _shown(accepted, log.records[calls_before:], stand_ins, stored)
    )


def _words(text: str) -> str:
    """Return the words of a text with one space around each, without markup."""
    return f" {' '.join(re.findall(r'[a-z]+', re.sub(r"[*_'\u2019]", '', text.lower())))} "


def _problem_with_the_note(answer: str, own_note: str) -> str | None:
    """Say why the note of the program would be repeated or hidden."""
    if sum(len(line) // LINE_LENGTH + 1 for line in answer.splitlines()) > MAX_ANSWER_LINES:
        return "the answer is too long; write a shorter one"
    note, words = _words(own_note).split(), _words(answer)
    runs = (note[start : start + _REPEATED_WORDS] for start in range(len(note)))
    if any(len(run) == _REPEATED_WORDS and f" {' '.join(run)} " in words for run in runs):
        return "it repeats the line that the program writes under every answer; leave it out"
    return None


def _one_line(text: str) -> str:
    """Return a text from a file so that it cannot look like a paragraph of its own.

    It has no line breaks, no invisible characters and none that turn the direction of the text.
    """
    visible = (" " if unicodedata.category(char)[0] == "C" else char for char in text)
    line = " ".join("".join(visible).split())
    return line if len(line) <= MAX_FILE_TEXT_LENGTH else f"{line[:MAX_FILE_TEXT_LENGTH]}\u2026"


def _shown(
    resolved: ResolvedAnswer,
    calls: Sequence[ToolCallRecord],
    stand_ins: StandIns,
    stored: Container[str],
) -> Answer:
    """Return the parts of an answer; ``stored`` has the messages of the project's warnings."""
    *segments, note = resolved.segments
    parts: list[AnswerPart] = []
    warned: list[LoggedWarning] = []  # two calls often have the same warning

    def warn(warning: LoggedWarning, call_id: str | None) -> None:
        if warning not in warned:
            warned.append(warning)
            # In quotes and without its quantity: a stored warning comes from the project, and
            # both can hold any sentence.
            source = "stored in the project" if warning.message in stored else "from the program"
            text = f"Warning {source}: \u201c{_one_line(warning.message)}\u201d"
            parts.append(AnswerPart(AnswerPartKind.WARNING, text, call_id))

    for segment in segments:
        if segment.warning is not None:
            warn(segment.warning, segment.call_id)
        elif segment.kind is SegmentKind.MODEL_TEXT:
            # The texts from files come back last: nothing in them is read as a reference.
            parts += (
                AnswerPart(AnswerPartKind.FILE_TEXT, _one_line(part.text))
                if part.is_untrusted
                else AnswerPart(AnswerPartKind.MODEL_TEXT, part.text)
                for part in stand_ins.segments(segment.text)
            )
        else:
            kind = AnswerPartKind(segment.kind.value)
            parts.append(AnswerPart(kind, segment.text, segment.call_id, segment.path))
    for record in calls:
        for warning in record.warnings:
            warn(warning, record.call_id)
    worked = {record.tool_name for record in calls if record.output is not None}
    failed = {record.tool_name: record.call_id for record in calls if record.output is None}
    for tool_name, call_id in failed.items():
        if tool_name not in worked:
            text = f"Warning from the program: \u201c{_one_line(tool_name)}\u201d gave no result"
            parts.append(AnswerPart(AnswerPartKind.WARNING, text, call_id))
    return Answer((*parts, AnswerPart(AnswerPartKind.NOTE, note.text)))
