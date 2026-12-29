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
- Show :attr:`AnswerPartKind.STATEMENT` as a sentence of the program, like a remark.
- Keep the warnings next to the values they follow, and the note always in view.
- When there is no answer, also after an exception, show the results of the call log and the parts
  of :func:`warnings_without_an_answer`.

:attr:`Answer.text` is for a log or a terminal and separates the parts less clearly.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mrfoundry.assistant.answer_references import ResolvedAnswer, SegmentKind, resolve_answer
from mrfoundry.assistant.call_log import CallLog, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.comparison import COMPARE_VALUES
from mrfoundry.assistant.languages import wording_for
from mrfoundry.assistant.logged_phrase import CallView
from mrfoundry.assistant.provider import (
    LLMProvider,
    Message,
    ToolMessage,
    ToolReply,
    UserMessage,
)
from mrfoundry.assistant.read_tools import CASTING_MASS, GATING_CALCULATION, GRID_CHECK
from mrfoundry.assistant.tool_data import logged_warning
from mrfoundry.assistant.tool_loop import StandIns, StopReason, run_tool_loop
from mrfoundry.assistant.tools import (
    Confirmation,
    PendingCall,
    ToolContext,
    ToolRefusedError,
    ToolRegistry,
)
from mrfoundry.assistant.wording import Wording

__all__ = [
    "LINE_LENGTH",
    "MAX_ANSWER_LINES",
    "MAX_FILE_TEXT_LENGTH",
    "MAX_SHOWN_LENGTH",
    "MAX_STORED_WARNINGS",
    "MAX_STORED_WARNING_LENGTH",
    "Answer",
    "AnswerPart",
    "AnswerPartKind",
    "AnsweredQuestion",
    "answer_question",
    "warnings_without_an_answer",
]

MAX_ANSWER_LINES: Final = 100
"""An answer with more lines of :data:`LINE_LENGTH` characters is rejected."""

LINE_LENGTH: Final = 100
"""A longer line counts as several ones."""

MAX_SHOWN_LENGTH: Final = 20_000
"""An answer with more characters is rejected, counted with its values and quotes."""

MAX_FILE_TEXT_LENGTH: Final = 500
"""A longer text from a file is cut, so that it cannot push the rest of the answer away."""

MAX_STORED_WARNING_LENGTH: Final = 2_000
"""A longer warning of the project is cut, for the same reason.

The longest warnings that the program stores must fit, because their advice stands at the end
(issue #2989). They have about 1600 characters: the one about separate bodies that nearly touch
(:mod:`mrfoundry.mesh.near_bodies`) and the one about turned triangles
(:mod:`mrfoundry.geometry.triangle_orientation`), each with as many places as it lists.
"""

MAX_STORED_WARNINGS: Final = 20
"""More different warnings of the project are counted, not listed.

One that the program gave again counts as stored too, but the tools name it before the others.
"""

_INGATE_RE: Final = re.compile(
    r"/(?:(?:entered/)?ingates|sizing/ingate_areas_m2)/(?P<index>\d+)(?:/|\Z)"
)
"""The path of an ingate or of a value of one ingate."""

_INSCRIBED_RADIUS_RE: Final = re.compile(
    r"/(?:(?:hot_spots|zones)/\d+/inscribed_radius_m|routes/\d+/necks/\d+/far_peak_radius_m)\Z"
)
_NECK_RADIUS_RE: Final = re.compile(
    r"((?:/routes/\d+)?/necks/\d+/neck_radius|/routes/\d+/bottleneck_radius)_m\Z"
)
_NECK_RE: Final = re.compile(r"/necks/\d+(?=/)")
_ROUTE_RE: Final = re.compile(r"/routes/\d+(?=/)")
_OF_ROUTES_RE: Final = re.compile(r"/(?:(?:checked_)?routes|riser_zones)(?:/|\Z)")
_DEFICIT_RE: Final = re.compile(r"(/routes/\d+/(?:max_|necks/\d+/)deficit)_m\Z")

_CHECKED_RE: Final = re.compile(
    r"(?P<item>/(?P<list>matched_zones|checked_[a-z]+)/\d+)/(?P<key>\w+)\Z"
)
"""A value of a zone, neck or route in the result of a grid check."""
_CHECKED_STATES: Final[Mapping[str, tuple[str, ...]]] = {
    "checked_necks": ("coarse_is_metal_certain", "fine_is_metal_certain"),
    "checked_routes": (
        "coarse_is_connected_to_riser",
        "fine_is_connected_to_riser",
        "coarse_is_metal_certain",
        "fine_is_metal_certain",
    ),
}
"""What an answer about a neck or a route has to say when it is false."""

_GATING_MASSES: Final = frozenset({"/casting_mass_kg", "/gross_poured_mass_kg", "/yield_fraction"})
"""The values of the gating calculation that contain the mass of the casting."""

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
    STATEMENT = "statement"
    """Written by the program, because of the question or where the model asked for it: that there
    are no freezing times, or that it cannot say whether the results are right."""
    REMARK = "remark"
    """Written by the program: how far the point of an ingate in the answer was moved, or how far
    an inscribed radius or the radius of a neck in it can be from the true one, or a
    deficit from them, which neck may be a gap, which zones with a riser a
    feeding route was found for, and what a grid check does not show."""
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
                case AnswerPartKind.WARNING | AnswerPartKind.REMARK | AnswerPartKind.STATEMENT:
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
    Then show the results in the call log and :func:`warnings_without_an_answer` instead."""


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
    report_tool: Callable[[str], None] | None = None,
) -> AnsweredQuestion:
    """Answer the last message of ``conversation`` in ``language``.

    The other arguments are those of :func:`~mrfoundry.assistant.tool_loop.run_tool_loop`. The
    model may quote every message of the engineer in the conversation. After an exception the
    same conversation can be used to go on; :func:`warnings_without_an_answer`
    returns the warnings of the calls that ran until then.

    Raises:
        UnsupportedLanguageError: before the model is asked, if answers in this language cannot
            be checked.
        BaseException: what :func:`~mrfoundry.assistant.tool_loop.run_tool_loop` raises.
    """
    wording = wording_for(language)
    user_texts = [message.text for message in conversation if isinstance(message, UserMessage)]
    first_call = _first_call(conversation, log)
    stored = _stored_warnings(context)  # before a tool can change the project
    accepted: ResolvedAnswer | None = None

    def check(answer: str) -> str | None:
        nonlocal accepted
        if problem := _problem_with_the_note(answer, wording.note, stand_ins):
            return problem
        if glued := _GLUED_STAND_IN_RE.search(answer):
            return f"{glued[0]!r}: a stand-in needs a space or a mark before and after it"
        given = {
            stand_in
            for reply in _replies(conversation)
            if not reply.is_error  # an error repeats what the model wrote
            for stand_in in _STAND_IN_RE.findall(reply.content)
            if stand_in in stand_ins
        }
        resolved = resolve_answer(
            answer,
            log=log,
            wording=wording,
            user_texts=user_texts,
            stand_ins=given,
            first_call=first_call,
        )
        if not resolved.is_accepted:
            return resolved.explanation()
        # Without the warnings, which the model cannot make shorter; they have their own limits.
        written = (segment.text for segment in resolved.segments if segment.warning is None)
        if sum(map(len, written)) > MAX_SHOWN_LENGTH:
            return "the answer is too long with its values and quotes; write a shorter one"
        current = {record.call_id for record in log.records[first_call:]}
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
        instructions=f"{instructions}\n\nAnswer in the language {language!r}.",
        check_answer=check,
        max_turns=max_turns,
        max_tool_calls=max_tool_calls,
        confirm=confirm,
        report_tool=report_tool,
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
            [
                *_moved_points(accepted, log, wording, user_texts),
                *_radius_errors(accepted, log, wording, user_texts),
                *_neck_errors(accepted, log, wording, user_texts),
                *_necks_not_shown(accepted, log, wording, user_texts),
                *_deficit_errors(accepted, log, wording, user_texts),
                *_riser_selections(accepted, log, wording),
                *_checked_states(accepted, log, wording, user_texts),
                *_grid_checks(log.records[first_call:], wording),
                *_casting_masses(accepted, log, first_call, wording, user_texts),
            ],
            _tool_names(registry),
            wording,
        ),
    )


def warnings_without_an_answer(
    registry: ToolRegistry,
    log: CallLog,
    context: ToolContext,
    conversation: Sequence[Message],
    *,
    language: str,
) -> tuple[AnswerPart, ...]:
    """Return the warnings of the calls for the last message of the engineer.

    For a question without an answer: :func:`answer_question` raised an exception or gave
    ``None``. The warnings are those that an answer would show, followed by a line for every tool
    that gave no result.

    Call it before the next message of the engineer is added; after that it returns the warnings
    of the new question. The other arguments are the same as before: with another project, a stored
    warning would look like one of the program.

    Raises:
        UnsupportedLanguageError: as :func:`answer_question`.
    """
    wording = wording_for(language)
    calls = log.records[_first_call(conversation, log) :]
    warnings = _Warnings(calls, _stored_warnings(context), wording)
    return tuple(_warning_parts(calls, warnings, _tool_names(registry), wording))


def _stored_warnings(context: ToolContext) -> set[LoggedWarning]:
    """Return the warnings of the analyses in the project."""
    return {
        logged_warning(warning)
        for analysis in context.loaded.project.analyses
        for warning in analysis.warnings
    }


def _tool_names(registry: ToolRegistry) -> set[str]:
    return {definition["name"] for definition in registry.definitions()}


def _replies(conversation: Sequence[Message]) -> list[ToolReply]:
    """Return the replies of the tools since the last message of the engineer."""
    replies: list[ToolReply] = []
    for message in reversed(conversation):
        if isinstance(message, UserMessage):
            break
        if isinstance(message, ToolMessage):
            replies += message.replies
    return replies


def _first_call(conversation: Sequence[Message], log: CallLog) -> int:
    """Return the index in ``log`` of the first call for the last message of the engineer.

    There are such calls already when the application goes on after an exception.
    """
    first = len(log)
    for message in reversed(conversation):
        if isinstance(message, UserMessage):
            break
        if isinstance(message, ToolMessage):
            first = message.log_length
    return first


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


def _file_text(text: str, max_length: int = MAX_FILE_TEXT_LENGTH) -> str:
    """Return a text from a file as it is shown: on one line and not too long."""
    line = _one_line(text)
    return line if len(line) <= max_length else f"{line[:max_length]}\u2026"


class _Warnings:
    """Writes every warning of the calls once, and counts the stored ones that it leaves out.

    ``stored`` has the warnings of the analyses in the project. A project can hold any text, also
    that of a warning of the program. So a text is the program's own as soon as one call has a
    warning with it that is not stored in the same way.
    """

    def __init__(
        self, calls: Sequence[ToolCallRecord], stored: Container[LoggedWarning], wording: Wording
    ) -> None:
        self._wording = wording
        self._times: Counter[str] = Counter()
        self._own: set[str] = set()
        for record in calls:  # two calls often have the same warning, which is not a second one
            self._times |= Counter(_one_line(warning.message) for warning in record.warnings)
            self._own |= {
                _one_line(warning.message) for warning in record.warnings if warning not in stored
            }
        # A tool names its own warnings first, also those that the project has a copy of.
        ranked = sorted(
            (index, _one_line(warning.message))
            for record in calls
            for index, warning in enumerate(record.warnings)
        )
        others = dict.fromkeys(text for _, text in ranked if text not in self._own)
        self._listed = self._own | set(list(others)[:MAX_STORED_WARNINGS])
        self._told: set[str] = set()
        self.left_out = 0

    def part(self, warning: LoggedWarning, call_id: str | None) -> AnswerPart | None:
        """Return the part for a warning, or ``None`` if it was told or is left out."""
        text = _one_line(warning.message)
        if text in self._told:
            return None
        self._told.add(text)
        times = self._times[text]
        if text not in self._listed:
            self.left_out += times
            return None
        line = self._wording.program_warning
        if text not in self._own:
            line = self._wording.stored_warning
            text = _file_text(warning.message, MAX_STORED_WARNING_LENGTH)
        count = self._wording.times.format(times) if times > 1 else ""
        # In quotes and without its quantity: a stored warning comes from the project, and both
        # can hold any sentence.
        message = self._wording.message.format(text) if text else self._wording.no_message
        shown = line.format(times=count, message=message)
        return AnswerPart(AnswerPartKind.WARNING, shown, call_id)


def _shown(
    resolved: ResolvedAnswer,
    calls: Sequence[ToolCallRecord],
    stand_ins: StandIns,
    stored: Container[LoggedWarning],
    remarks: Sequence[AnswerPart],
    tool_names: Container[str],
    wording: Wording,
) -> Answer:
    """Return the parts of an answer; ``stored`` has the warnings of the project."""
    *segments, note = resolved.segments
    parts: list[AnswerPart | None] = []
    warnings = _Warnings(calls, stored, wording)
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
    parts += remarks
    parts += _warning_parts(calls, warnings, tool_names, wording)
    parts.append(AnswerPart(AnswerPartKind.NOTE, note.text))
    return Answer(tuple(part for part in parts if part is not None))


def _warning_parts(
    calls: Sequence[ToolCallRecord],
    warnings: _Warnings,
    tool_names: Container[str],
    wording: Wording,
) -> list[AnswerPart]:
    """Return the warnings that were not told yet and the tools that gave no result."""
    told = (
        warnings.part(warning, record.call_id) for record in calls for warning in record.warnings
    )
    parts = [part for part in told if part is not None]
    if warnings.left_out:
        text = wording.not_listed.format(warnings.left_out)
        parts.append(AnswerPart(AnswerPartKind.WARNING, text))
    worked = {record.tool_name for record in calls if record.output is not None}
    failed: dict[str, dict[str | None, ToolCallRecord]] = {}
    for record in calls:
        # A comparison that was refused leaves no result out: its values are there.
        if record.tool_name not in worked and record.tool_name != COMPARE_VALUES:
            error = record.error
            is_refused = error is not None and error.type == ToolRefusedError.__name__
            reason = error.message if error is not None and is_refused else None
            failed.setdefault(record.tool_name, {})[reason] = record
    for tool_name, reasons in failed.items():
        for reason, record in reasons.items():
            if reason is None and len(reasons) > 1:
                continue  # a refusal says more
            # The model can ask for a tool with any name, also with a number in it.
            name = tool_name if tool_name in tool_names else wording.unknown_tool
            message = wording.no_result.format(name)
            if reason is not None:
                message = wording.refused.format(tool=name, reason=reason)
            text = wording.program_warning.format(times="", message=message)
            parts.append(AnswerPart(AnswerPartKind.WARNING, text, record.call_id))
    return parts


def _entries(resolved: ResolvedAnswer) -> list[tuple[str | None, str]]:
    """Return the call and the path of every value in an answer, also of the compared ones."""
    return [
        (call_id, path)
        for segment in resolved.segments
        for call_id, path in ((segment.call_id, segment.path), *segment.compared)
        if path is not None
    ]


def _moved_points(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Say for every ingate in an answer how far its point was moved to the casting.

    The calculation gives no warning for a large distance, so the answer has to show it.
    """
    paths = dict.fromkeys(
        (call_id, f"/ingates/{match['index']}/snap_distance_m")
        for call_id, path in _entries(resolved)
        if (match := _INGATE_RE.match(path))
    )
    shown = {(segment.call_id, segment.path) for segment in resolved.segments}
    return [
        AnswerPart(
            AnswerPartKind.REMARK,
            wording.moved_point.format(_logged(call_id, path, log, wording, user_texts)),
            call_id,
            path,
        )
        for call_id, path in paths
        if (call_id, path) not in shown
    ]


def _radius_errors(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Say for every call with an inscribed radius in an answer how far off the radius can be.

    The analysis knows the distance to the surface only at the voxel centers and gives no warning
    for that.
    """
    call_ids = {call_id for call_id, path in _entries(resolved) if _INSCRIBED_RADIUS_RE.match(path)}
    parts = []
    for record in log.records:
        if record.call_id not in call_ids or record.output is None:
            continue
        path = "/max_radius_shortfall_m"
        data = record.output.data
        number = data["analysis_number"]
        if data.get(path[1:]) is not None:
            value = _logged(record.call_id, path, log, wording, user_texts)
            text = wording.radius_bound.format(analysis=number, value=value)
        # A log of an earlier version of the tools does not say what the distance was measured to.
        elif path[1:] in data:
            text = wording.radius_to_voxels.format(analysis=number)
        else:
            text = wording.radius_without_bound.format(analysis=number)
        parts.append(AnswerPart(AnswerPartKind.REMARK, text, record.call_id, path))
    # A call that was repeated gives the same text again.
    return list({part.text: part for part in reversed(parts)}.values())[::-1]


def _views(resolved: ResolvedAnswer, log: CallLog) -> dict[str | None, CallView]:
    """Return the calls with a value in an answer."""
    call_ids = {call_id for call_id, _ in _entries(resolved)}
    return {one.call_id: CallView(one) for one in log.records if one.call_id in call_ids}


def _neck_errors(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Say for every radius of a neck in an answer how far off it can be."""
    views = _views(resolved, log)
    parts = []
    for call_id, path in _entries(resolved):
        if (match := _NECK_RADIUS_RE.match(path)) is None:
            continue
        view = views[call_id]
        bounds = [f"{match[1]}_uncertainty_above_m", f"{match[1]}_uncertainty_m"]
        # A log of an earlier version of the tools has no such entries.
        if any((entry := view.entry(one)) is None or entry.value is None for one in bounds):
            value = _logged(call_id, path, log, wording, user_texts)
            text = wording.neck_without_bound.format(value=value)
        else:
            shortfall, excess = (_logged(call_id, x, log, wording, user_texts) for x in bounds)
            text = wording.neck_bound.format(shortfall=shortfall, excess=excess)
        parts.append(AnswerPart(AnswerPartKind.REMARK, text, call_id, path))
    return list({part.text: part for part in reversed(parts)}.values())[::-1]


def _necks_behind(view: CallView, path: str) -> list[str]:
    """Return the paths of the necks that the value at ``path`` rests on."""
    if match := _NECK_RE.match(path):
        return [match[0]]
    if match := _ROUTE_RE.match(path):
        path = f"{match[0]}/necks"
    necks = view.entry(path)
    if necks is None or necks.key != "necks" or not isinstance(necks.value, tuple):
        return []
    return [f"{path}/{index}" for index in range(len(necks.value))]


def _necks_not_shown(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Name the necks behind the values of an answer that may not exist in the casting.

    Every value of a feeding route rests on all necks of the route.
    """
    views = _views(resolved, log)
    parts = []
    for call_id, path in _entries(resolved):
        view = views[call_id]
        for neck in _necks_behind(view, path):
            shown = view.entry(f"{neck}/is_connection_shown")
            if shown is None or shown.value is True:
                continue
            value = _logged(call_id, f"{neck}/neck_radius_m", log, wording, user_texts)
            text = wording.neck_not_shown.format(value=value)
            parts.append(AnswerPart(AnswerPartKind.REMARK, text, call_id, shown.path))
    return list({part.text: part for part in reversed(parts)}.values())[::-1]


def _deficit_errors(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Say for every deficit of a feeding route in an answer how far off it can be."""
    records: dict[str | None, ToolCallRecord] = {one.call_id: one for one in log.records}
    paths = dict.fromkeys(
        (call_id, f"{match[1]}_error_m")
        for call_id, path in _entries(resolved)
        if (match := _DEFICIT_RE.match(path))
    )
    parts = []
    for call_id, path in paths:
        record = records.get(call_id)
        if record is None or record.output is None:
            continue
        # The engineer can change the selection between two calls.
        risers = _risers(record)
        entry = CallView(record).entry(path)
        if entry is None or entry.value is None:
            text = wording.deficit_without_bound.format(risers=risers)
        else:
            value = _logged(call_id, path, log, wording, user_texts)
            text = wording.deficit_bound.format(risers=risers, value=value)
        parts.append(AnswerPart(AnswerPartKind.REMARK, text, call_id, path))
    return list({part.text: part for part in reversed(parts)}.values())[::-1]


def _riser_selections(resolved: ResolvedAnswer, log: CallLog, wording: Wording) -> list[AnswerPart]:
    """Say which zones with a riser the routes in an answer were found for.

    The remark on a deficit says it already.
    """
    shown = _entries(resolved)
    named = {call_id for call_id, path in shown if _DEFICIT_RE.match(path)}
    call_ids = {call_id for call_id, path in shown if _OF_ROUTES_RE.match(path)} - named
    texts = {
        wording.riser_selection.format(risers=_risers(record)): record.call_id
        for record in log.records
        if record.call_id in call_ids
    }
    return [AnswerPart(AnswerPartKind.REMARK, text, call_id) for text, call_id in texts.items()]


def _checked_states(
    resolved: ResolvedAnswer, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> list[AnswerPart]:
    """Add what the values of a grid check in an answer would hide.

    Those are a neck or a route that one of the grids does not have or that may be a gap, and
    how far apart the hot spots are that count as the same one.
    """
    views = _views(resolved, log)
    entries = _entries(resolved)
    paths: dict[tuple[str | None, str], None] = {}
    for call_id, path in entries:
        if (match := _CHECKED_RE.match(path)) is None:
            continue
        item = match["item"]
        for key in _CHECKED_STATES.get(match["list"], ()):
            state = views[call_id].entry(f"{item}/{key}")
            if state is not None and state.value is False:
                paths[call_id, state.path] = None
        if match["key"] == "is_position_confirmed":
            paths[call_id, f"{item}/hot_spot_shift_m"] = None
    return [
        AnswerPart(
            AnswerPartKind.REMARK,
            wording.grid_check_value.format(_logged(call_id, path, log, wording, user_texts)),
            call_id,
            path,
        )
        for call_id, path in paths
        if (call_id, path) not in entries
    ]


def _grid_checks(calls: Sequence[ToolCallRecord], wording: Wording) -> list[AnswerPart]:
    """Say what a grid check does not show, also when the answer names no value of it."""
    checks = [x for x in calls if x.tool_name == GRID_CHECK.name and x.output is not None]
    return [
        AnswerPart(AnswerPartKind.REMARK, wording.grid_check, record.call_id)
        for record in checks[:1]
    ]


def _casting_masses(
    resolved: ResolvedAnswer,
    log: CallLog,
    first_call: int,
    wording: Wording,
    user_texts: Sequence[str],
) -> list[AnswerPart]:
    """Say what a mass belongs to and the density behind it.

    It follows every result of the tool for the mass, and those of the gating calculation when the
    answer has a mass of the casting from it.
    """
    of_gating = {call_id for call_id, path in _entries(resolved) if path in _GATING_MASSES}
    parts = {}
    for record in log.records[first_call:]:
        if record.output is None:
            continue
        if record.tool_name == CASTING_MASS.name:
            path = "/density_solid_kg_per_m3"
        elif record.tool_name == GATING_CALCULATION.name and record.call_id in of_gating:
            path = "/entered/density_solid_kg_per_m3"
        else:
            continue
        density = _logged(record.call_id, path, log, wording, user_texts)
        text = wording.casting_mass.format(density)
        parts[text] = AnswerPart(AnswerPartKind.REMARK, text, record.call_id, path)
    return list(parts.values())


def _risers(record: ToolCallRecord) -> str:
    assert record.output is not None  # a value of it is in the answer
    return ", ".join(map(str, record.output.data["riser_zones"]))


def _logged(
    call_id: str | None, path: str, log: CallLog, wording: Wording, user_texts: Sequence[str]
) -> str:
    """Return the logged value at ``path`` with its name, as an answer shows it."""
    # The numbers of the engineer are limits for the rounding.
    phrases = resolve_answer(
        f"[[{call_id}:{path}]]", log=log, wording=wording, user_texts=user_texts
    )
    (value,) = (one.text for one in phrases.segments if one.kind is SegmentKind.LOGGED_VALUE)
    return value
