"""Tools the assistant can call, and the one function that calls them.

A :class:`Tool` wraps an existing function of the program. It has a Pydantic model for its
inputs and one for its output; :meth:`Tool.definition` gives the JSON schemas in the form MCP
uses. A tool computes nothing itself (rule 6 in AGENTS.md): it passes the inputs on, and hands
back the numbers, the warnings and the errors of the function.

:func:`execute` runs one call and always writes one record to the call log, also when the tool
does not exist, the inputs are wrong or the function raises.

Origin of the numbers
---------------------

A tool that repeats an argument of the call, or a value the engineer entered, says so in
:attr:`ToolResult.origins`. Otherwise a language model could pass its own number off as a
result (:data:`~mrfoundry.assistant.call_log.NumberOrigin`).

Side effects
------------

A tool that changes anything outside its own result (a file, a project) has ``side_effects``.
It runs only with a :class:`Confirmation` of this very call: same tool, same version, same
inputs, same open project, used once. The application creates it after a person has agreed to the
:class:`PendingCall`; a language model has no way to create one.

Stopping
--------

The application can give a function that raises when the engineer wants to stop
(:attr:`ToolContext.check_cancelled`). A slow tool calls :meth:`ToolContext.raise_if_cancelled`
between its stages. The exception ends the call, gets a record, and leaves :func:`execute`, unlike
an error of the tool.
"""

import copy
import json
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property, lru_cache
from typing import Any, Final, Literal, NoReturn

from mrfoundry.assistant.call_log import (
    CallLog,
    LoggedData,
    LoggedWarning,
    NumberOrigin,
    ToolCallRecord,
    ToolError,
)
from mrfoundry.assistant.tool_data import ToolInput, ToolOutput, logged_data
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.project import AnalysisRecord, LoadedProject, MoldOrientation
from mrfoundry.workflow import (
    GatingInputs,
    ImportResult,
    SourcedValue,
    import_casting_model_from_project,
)

__all__ = [
    "RESULT_NOT_LOGGED",
    "STOPPED",
    "Confirmation",
    "ConfirmationRequiredError",
    "EnteredGating",
    "PendingCall",
    "Tool",
    "ToolContext",
    "ToolRefusedError",
    "ToolRegistry",
    "ToolResult",
    "UnknownToolError",
    "execute",
]

RESULT_NOT_LOGGED: Final = "ResultNotLoggedError"
"""``ToolError.type`` of a call whose tool ran, but whose result the log cannot keep."""

STOPPED: Final = "StoppedError"
"""``ToolError.type`` of a call that the engineer stopped."""

_NAME_RE: Final = re.compile(r"[a-z][a-z0-9_]*")


class UnknownToolError(LookupError):
    """The registry has no tool of this name."""


class ConfirmationRequiredError(PermissionError):
    """A tool with side effects was called without a valid confirmation of this call."""


class ToolRefusedError(ValueError):
    """A tool cannot do this call, e.g. because the project has no analysis.

    Its message is written by the program and never quotes text from a file or a person.
    """


class _Stop(BaseException):
    """Carries the exception of :attr:`ToolContext.check_cancelled` out of a tool.

    It is no ``Exception``, so that no tool takes it for an error of its own.
    """

    def __init__(self, reason: Exception) -> None:
        super().__init__()
        self.reason = reason


_OWN_ERRORS: Final = (UnknownToolError, ConfirmationRequiredError, ToolRefusedError)


@dataclass(frozen=True)
class EnteredGating:
    """The gating inputs the engineer entered.

    Attributes:
        inputs: The inputs of the calculation.
        mold_top: The mold top that the two levels in ``inputs`` were entered for. For another
            one the same numbers mean other heights in the casting.
    """

    inputs: GatingInputs
    mold_top: MoldOrientation


@dataclass(frozen=True)
class SelectedRisers:
    """The feeding zones that carry a riser, as the engineer selected them. There is no default.

    Attributes:
        zones: The labels of the zones.
        analysis: The analysis of the project that the zones were found on. In another one the
            same numbers can mean other zones.
        min_prominence_m: The hot spot threshold that they were found with, for the same reason.
    """

    zones: tuple[int, ...]
    analysis: AnalysisRecord
    min_prominence_m: float


@dataclass(frozen=True, eq=False)
class ToolContext:
    """What the application gives to the tools. The language model cannot choose any of it.

    Two contexts are equal only when they are the same object.

    Attributes:
        loaded: The open project.
        readers: Readers for the casting model of the project.
        gating: What the engineer entered for the gating calculation, or ``None``.
        risers: Which feeding zones carry a riser, or ``None``. The project does not store it.
        max_grid_check_voxels: Most voxels that the finer grid of a grid check may have, inside
            and outside the casting, or ``None`` for no grid check. The time and the memory go
            with it, and the engineer cannot be asked during a call.
        check_cancelled: Raises an exception when the engineer wants to stop, or ``None``. It is
            called before every turn of the model, before every call and between the stages of a
            slow tool.
        density_solid_kg_per_m3: The density of the solid metal that the engineer entered, or
            ``None``. The one in ``gating`` counts as entered too, so this is for a density
            without the other gating inputs. There is no default.
        current_analysis_number: The number, counted from 1, of the stored analysis that is
            current, or ``None``. The application decides which one it is
            (``current_field_analysis`` of ``mrfoundry.app.workflow_status``). The tools name it
            where they would ask for a new analysis otherwise.
    """

    loaded: LoadedProject
    readers: ReaderRegistry
    gating: EnteredGating | None = None
    risers: SelectedRisers | None = None
    max_grid_check_voxels: int | None = None
    check_cancelled: Callable[[], None] | None = None
    density_solid_kg_per_m3: SourcedValue | None = None
    current_analysis_number: int | None = None

    def raise_if_cancelled(self) -> None:
        """Stop the running tool if the engineer wants to. For the function of a tool."""
        if self.check_cancelled is None:
            return
        try:
            self.check_cancelled()
        except Exception as exc:
            raise _Stop(exc) from exc

    @cached_property
    def imported(self) -> ImportResult:
        """The casting model of the project, read once."""
        return import_casting_model_from_project(self.loaded, self.readers)


@dataclass(frozen=True, kw_only=True)
class ToolResult[OutputT: ToolOutput]:
    """What the function behind a tool returned.

    Attributes:
        output: The output.
        warnings: Every warning of the function.
        source_keys: Keys of the sources the output depends on.
        origins: Where the numbers of the output come from that the tool did not compute, as
            for :func:`~mrfoundry.assistant.tool_data.logged_data`.
    """

    output: OutputT
    warnings: tuple[LoggedWarning, ...] = ()
    source_keys: tuple[str, ...] = ()
    origins: Mapping[str, NumberOrigin] = field(default_factory=dict)


@dataclass(frozen=True)
class PendingCall:
    """A call of a tool with side effects that waits for a person, with its checked inputs."""

    tool_name: str
    tool_version: str
    inputs: LoggedData
    context: ToolContext


class Confirmation:
    """A person agreed to :attr:`call`. Only the application creates it. It is valid once."""

    def __init__(self, call: PendingCall) -> None:
        self._call = call
        self._used = False
        self._lock = threading.Lock()

    @property
    def call(self) -> PendingCall:
        """The call the person agreed to."""
        return self._call

    def __copy__(self) -> NoReturn:
        # A copy would be a second agreement that nobody gave.
        raise TypeError("a confirmation cannot be copied")

    def _use_for(self, call: PendingCall) -> bool:
        with self._lock:
            valid = not self._used and self._call == call
            self._used = self._used or valid
        return valid


@lru_cache(maxsize=256)
def _json_schema(
    model: type[ToolInput] | type[ToolOutput], mode: Literal["validation", "serialization"]
) -> dict[str, Any]:
    """The JSON schema of a model, built once, because every turn of a conversation sends the
    schemas of all tools."""
    return model.model_json_schema(mode=mode)


@dataclass(frozen=True, kw_only=True)
class Tool[InputT: ToolInput, OutputT: ToolOutput]:
    """An existing function of the program with typed inputs and a typed output.

    Attributes:
        name: Lower-case name with underscores.
        version: Raised when the inputs, the output or the meaning of the tool changes.
        description: What the tool does and what it does not do, for the language model.
        input_model: Model of the inputs.
        output_model: Model of the output.
        function: Calls the function of the program.
        side_effects: Whether the call changes anything outside its result.
    """

    name: str
    version: str
    description: str
    input_model: type[InputT]
    output_model: type[OutputT]
    function: Callable[[InputT, ToolContext], ToolResult[OutputT]]
    side_effects: bool

    def __post_init__(self) -> None:
        if not _NAME_RE.fullmatch(self.name):
            raise ValueError(f"a tool name has lower-case letters, digits and _: {self.name!r}")
        if not self.version or not self.description:
            raise ValueError(f"the tool {self.name} needs a version and a description")

    def definition(self) -> dict[str, Any]:
        """Return the tool as MCP describes one, with the JSON schemas of the models.

        The caller may change the dictionary: each call returns its own copy.
        """
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": copy.deepcopy(_json_schema(self.input_model, "validation")),
            "outputSchema": copy.deepcopy(_json_schema(self.output_model, "serialization")),
            "annotations": {"readOnlyHint": not self.side_effects},
        }

    def parse(self, arguments: Mapping[str, Any]) -> InputT:
        """Check the arguments of a call.

        Raises:
            ValueError: if they do not fit :attr:`input_model` (a ``pydantic.ValidationError``)
                or are not JSON.
            TypeError: if they are no mapping or hold an object that JSON does not have.
        """
        if not isinstance(arguments, Mapping):
            raise TypeError(f"arguments must be a mapping, not {type(arguments).__name__}")
        # Through JSON, so that a list is accepted for a tuple while a text or a boolean is
        # still refused for a number.
        return self.input_model.model_validate_json(json.dumps(dict(arguments), allow_nan=False))

    def pending(self, inputs: InputT, context: ToolContext) -> PendingCall:
        """Return the call that a person has to agree to."""
        return PendingCall(self.name, self.version, logged_data(inputs), context)

    def run(
        self, inputs: InputT, context: ToolContext, confirmation: Confirmation | None = None
    ) -> ToolResult[OutputT]:
        """Call the function.

        Raises:
            ConfirmationRequiredError: if the tool has side effects and ``confirmation`` is
                missing, was used before or belongs to another call. Nothing has run then.
            Exception: whatever the function raises, unchanged.
        """
        if self.side_effects and not (
            isinstance(confirmation, Confirmation)
            and confirmation._use_for(self.pending(inputs, context))
        ):
            raise ConfirmationRequiredError(
                f"the tool {self.name} has side effects and needs a confirmation of this call"
            )
        return self.function(inputs, context)


AnyTool = Tool[Any, Any]


class ToolRegistry:
    """The tools of one conversation, by name."""

    def __init__(self, tools: Iterable[AnyTool] = ()) -> None:
        self._tools: dict[str, AnyTool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: AnyTool) -> None:
        """Add a tool.

        Raises:
            ValueError: if there is one of this name.
        """
        if tool.name in self._tools:
            raise ValueError(f"there is already a tool named {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> AnyTool:
        """Return the tool of this name.

        Raises:
            UnknownToolError: if there is none.
        """
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(f"there is no tool named {name!r}") from None

    @property
    def read_only(self) -> tuple[AnyTool, ...]:
        """The tools without side effects, in the order they were added."""
        return tuple(tool for tool in self._tools.values() if not tool.side_effects)

    @property
    def with_side_effects(self) -> tuple[AnyTool, ...]:
        """The tools that need a confirmation, in the order they were added."""
        return tuple(tool for tool in self._tools.values() if tool.side_effects)

    def definitions(self) -> list[dict[str, Any]]:
        """Return :meth:`Tool.definition` of every tool, in the order they were added."""
        return [tool.definition() for tool in self._tools.values()]


_NOTHING: Final = object()
"""The result of a tool that has not returned."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _tool_error(exc: BaseException) -> ToolError:
    if isinstance(exc, _Stop):
        return ToolError(
            type=STOPPED, message="the engineer stopped the call; it may have run in part"
        )
    try:
        message = str(exc)
    except Exception:
        message = "the error has no readable message"
    kind = type(exc)
    name = kind.__name__
    own_names = {RESULT_NOT_LOGGED, STOPPED, *(own.__name__ for own in _OWN_ERRORS)}
    if name in own_names and kind not in _OWN_ERRORS:
        # Another class of the same name: its message may quote anything.
        name = f"{kind.__module__}.{name}"
    return ToolError(type=name, message=message)


def execute(
    registry: ToolRegistry,
    log: CallLog,
    context: ToolContext,
    name: str,
    arguments: Mapping[str, Any],
    *,
    confirm: Callable[[PendingCall], Confirmation | None] | None = None,
    now: Callable[[], datetime] = _utc_now,
) -> ToolCallRecord:
    """Run one tool call and write its record.

    Args:
        registry: The tools.
        log: The log the record is appended to. The tool must not write to it itself;
            ``confirm`` can, for example to show the person the result of another tool.
        context: What the application gives to the tools.
        name: Name the caller asked for.
        arguments: Arguments the caller gave, not checked yet.
        confirm: Asks a person about a call of a tool with side effects and returns the
            confirmation, or ``None`` when the person refuses. Without it no such tool runs.
        now: Clock for the time of the record.

    Returns:
        The record, with the output, or with the error of whatever step failed. An error of
        the function does not leave this function as an exception.

    Raises:
        ValueError: if ``now`` gives a time without a zone. Nothing has run then.
        Exception: that of :attr:`ToolContext.check_cancelled`, after its record was written.
        BaseException: one that is no ``Exception``, such as ``KeyboardInterrupt``, is raised
            again after its record was written. Only an interrupt during the few
            microseconds in which the record of an error is written leaves no record.
    """
    version: str | None = None
    inputs: LoggedData | None = None
    started_at, start_s = _aware(now()), time.perf_counter()
    # Length of the log right before this call writes its record. ``confirm`` can take long, and
    # other calls can be logged in the meantime.
    length_before: int | None = None

    def append(
        *,
        output: LoggedData | None = None,
        error: ToolError | None = None,
        warnings: tuple[LoggedWarning, ...] = (),
        source_keys: tuple[str, ...] = (),
    ) -> ToolCallRecord:
        nonlocal length_before
        length_before = len(log)
        return log.append(
            tool_name=name if isinstance(name, str) else repr(name),
            tool_version=version,
            inputs=inputs,
            output=output,
            error=error,
            warnings=warnings,
            source_keys=source_keys,
            started_at=started_at,
            duration_s=time.perf_counter() - start_s,
        )

    result: Any = _NOTHING
    try:
        tool = registry.get(name)
        version = tool.version
        parsed = tool.parse(arguments)
        inputs = logged_data(parsed)
        confirmation = None
        if tool.side_effects and confirm is not None:
            confirmation = confirm(tool.pending(parsed, context))
            # The time of the call, not of the person who thought about it.
            started_at, start_s = _aware(now()), time.perf_counter()
        result = tool.run(parsed, context, confirmation)
        if not isinstance(result.output, tool.output_model):
            raise TypeError(f"the output is a {type(result.output).__name__}")
        return append(
            output=logged_data(result.output, result.origins),
            warnings=result.warnings,
            source_keys=result.source_keys,
        )
    except BaseException as exc:
        # Otherwise the interrupt came right after the record.
        if length_before is None or len(log) == length_before:
            error = _tool_error(exc)
            if result is _NOTHING:
                append(error=error)
            else:
                # The tool ran, so the record must say so, above all after a side effect.
                lost = ToolError(
                    type=RESULT_NOT_LOGGED,
                    message=(
                        "the tool ran, but the log cannot keep its result: "
                        f"{error.type}: {error.message}"
                    ),
                )
                try:
                    append(error=lost, warnings=result.warnings)
                except Exception:  # the warnings can be what the log refuses
                    append(error=lost)
        if isinstance(exc, _Stop):
            raise exc.reason from exc.reason.__cause__
        if isinstance(exc, Exception):
            return log.records[-1]
        raise


def _aware(moment: datetime) -> datetime:
    if moment.utcoffset() is None:
        raise ValueError("the clock gives a time without a zone")
    return moment
