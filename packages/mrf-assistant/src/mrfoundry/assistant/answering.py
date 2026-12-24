"""Answers a question of the engineer: the loop, the check of the answer and what is shown.

:func:`answer_question` is what an application calls. It runs
:func:`~mrfoundry.assistant.tool_loop.run_tool_loop` with the check of
:mod:`mrfoundry.assistant.answer_references` and returns the finished answer in parts, each with
its origin (:class:`AnswerPartKind`).

An answer uses only results of calls made for its question: the engineer may have changed the
project or an input since an earlier one, and the log does not show that. The warnings of all
these calls follow the text, also when the answer names no value of a call (rule 11 in AGENTS.md).

The last part is always :data:`ANSWER_NOTE`, a line of the
program that says what was checked. No text of the model can stand in its place: an answer that
repeats it is rejected, and so is one with so many lines that nobody would read down to it.

Answers are in English only.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mrfoundry.assistant.answer_references import ResolvedAnswer, SegmentKind, resolve_answer
from mrfoundry.assistant.call_log import CallLog, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.provider import LLMProvider, Message, UserMessage
from mrfoundry.assistant.tool_loop import StandIns, StopReason, run_tool_loop
from mrfoundry.assistant.tools import Confirmation, PendingCall, ToolContext, ToolRegistry


class _All:
    def __contains__(self, item: object) -> bool:
        return True


__all__ = [
    "ANSWER_NOTE",
    "MAX_ANSWER_LINES",
    "Answer",
    "AnswerPart",
    "AnswerPartKind",
    "AnsweredQuestion",
    "answer_question",
]

ANSWER_NOTE: Final = (
    "Values and warnings come from the program's calculations. The text around them was written "
    "by a language model and is not checked."
)
"""The program writes this line under every answer."""

MAX_ANSWER_LINES: Final = 100
"""A longer answer is rejected."""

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
    WARNING = "warning"
    """Written by the program, with the message of the warning in quotes: that of a stored
    analysis comes from the project."""
    NOTE = "note"
    """:data:`ANSWER_NOTE`. Always visible: an application that shortens or scrolls a long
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
        """The answer as plain text: a text from a file is in quotes, and every warning and the
        note have a paragraph of their own."""
        shown = ""
        for part in self.parts:
            match part.kind:
                case AnswerPartKind.FILE_TEXT:
                    shown += f"\u201c{part.text}\u201d"
                case AnswerPartKind.WARNING | AnswerPartKind.NOTE:
                    shown += f"\n\n{part.text}"
                case _:
                    shown += part.text
        return shown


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
    instructions: str,
    max_turns: int,
    max_tool_calls: int,
    confirm: Callable[[PendingCall], Confirmation | None] | None = None,
) -> AnsweredQuestion:
    """Answer the last message of ``conversation``.

    The arguments and the errors are those of
    :func:`~mrfoundry.assistant.tool_loop.run_tool_loop`. The model may quote every message of
    the engineer in the conversation.
    """
    user_texts = [message.text for message in conversation if isinstance(message, UserMessage)]
    calls_before = len(log)
    accepted: ResolvedAnswer | None = None

    def check(answer: str) -> str | None:
        nonlocal accepted
        if problem := _problem_with_the_note(answer):
            return problem
        if unknown := stand_ins.unknown(answer):
            return f"{', '.join(unknown)}: no text has this stand-in"
        resolved = resolve_answer(
            answer, log=log, wording=wording_for("en"), user_texts=user_texts, stand_ins=_All()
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

    result = run_tool_loop(
        provider,
        registry,
        log,
        context,
        conversation,
        stand_ins,
        instructions=f"{instructions}\n\nAnswer in English.",
        check_answer=check,
        max_turns=max_turns,
        max_tool_calls=max_tool_calls,
        confirm=confirm,
    )
    if result.answer is None or accepted is None:
        return AnsweredQuestion(result.stop_reason, None)
    return AnsweredQuestion(
        result.stop_reason, _shown(accepted, log.records[calls_before:], stand_ins)
    )


def _words(text: str) -> str:
    """Return the words of a text with one space around each, without markup."""
    return f" {' '.join(re.findall(r'[a-z]+', re.sub(r"[*_'\u2019]", '', text.lower())))} "


def _problem_with_the_note(answer: str) -> str | None:
    """Say why the note of the program would be repeated or hidden."""
    if len(answer.splitlines()) > MAX_ANSWER_LINES:
        return f"the answer has more than {MAX_ANSWER_LINES} lines"
    note, words = _words(ANSWER_NOTE).split(), _words(answer)
    runs = (note[start : start + _REPEATED_WORDS] for start in range(len(note)))
    if any(len(run) == _REPEATED_WORDS and f" {' '.join(run)} " in words for run in runs):
        return "it repeats the line that the program writes under every answer; leave it out"
    return None


def _one_line(text: str) -> str:
    """Return a text without line breaks, so that it cannot look like a paragraph of its own."""
    return " ".join(text.split())


def _shown(
    resolved: ResolvedAnswer, calls: Sequence[ToolCallRecord], stand_ins: StandIns
) -> Answer:
    parts: list[AnswerPart] = []
    for segment in resolved.segments:
        if segment.warning is not None or segment.kind is SegmentKind.NOTE:
            continue  # with those of all calls below
        if segment.kind is SegmentKind.MODEL_TEXT:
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
    warned: list[LoggedWarning] = []  # two calls often have the same warning
    for record in calls:
        for warning in record.warnings:
            if warning not in warned:
                warned.append(warning)
                # In quotes: a stored warning comes from the project and can hold any sentence.
                text = f"Warning: \u201c{_one_line(warning.message)}\u201d"
                parts.append(AnswerPart(AnswerPartKind.WARNING, text, record.call_id))
    return Answer((*parts, AnswerPart(AnswerPartKind.NOTE, ANSWER_NOTE)))
