"""Tools, their registry, the confirmation of side effects and the record of every call."""

import json
import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import pytest
from pydantic import ValidationError

from mrfoundry.assistant.call_log import CallLog, LoggedWarning
from mrfoundry.assistant.tool_data import (
    Count,
    Meters,
    Ratio,
    Seconds,
    SiUnit,
    ToolInput,
    ToolOutput,
    UntrustedText,
    logged_data,
    logged_warning,
)
from mrfoundry.assistant.tools import (
    Confirmation,
    ConfirmationRequiredError,
    PendingCall,
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
    execute,
)
from mrfoundry.core.validity import ValidityRange
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.project import AnalysisWarning, LoadedProject, Project, Provenance

NOW = datetime(2026, 1, 2, tzinfo=UTC)


class EchoInput(ToolInput):
    length_m: Meters
    corner_m: tuple[Meters, Meters] | None = None


class EchoOutput(ToolOutput):
    length_m: Meters
    name: UntrustedText


@pytest.fixture
def context() -> ToolContext:
    project = Project(schema_version=3, name="p", created_at=NOW, modified_at=NOW)
    loaded = LoadedProject(project=project, provenance=Provenance(tool_versions={}, steps=[]))
    return ToolContext(loaded=loaded, readers=ReaderRegistry())


class Spy:
    """The function behind a test tool. It counts its calls."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls = 0
        self.error = error

    def __call__(self, inputs: EchoInput, _context: ToolContext) -> ToolResult[EchoOutput]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return ToolResult(
            output=EchoOutput(
                length_m=inputs.length_m, name=UntrustedText(untrusted_text="part 80")
            ),
            warnings=(LoggedWarning(code="c", message="m"),),
            source_keys=("Fake2000",),
        )


def _tool(function: Spy, *, side_effects: bool = False, name: str = "echo") -> Tool[Any, Any]:
    return Tool(
        name=name,
        version="3",
        description="Returns its input.",
        input_model=EchoInput,
        output_model=EchoOutput,
        function=function,
        side_effects=side_effects,
    )


# --- units --------------------------------------------------------------------------------


def test_every_number_gets_the_unit_of_its_type() -> None:
    class Inner(ToolOutput):
        ratio: Ratio
        area: Annotated[float, SiUnit("m2")] | None

    class Outer(ToolOutput):
        count: Count
        times: tuple[Seconds, ...]
        items: tuple[Inner, ...]
        pair: tuple[Meters, Seconds]
        kind: Literal["a", "b"]
        ok: bool

    logged = logged_data(
        Outer(
            count=2,
            times=(1.0, 2.0),
            items=(Inner(ratio=0.5, area=None), Inner(ratio=math.nan, area=3.0)),
            pair=(4.0, 5.0),
            kind="a",
            ok=True,
        )
    )
    assert {number.path: number.unit for number in logged.numbers()} == {
        "/count": "1",
        "/times/0": "s",
        "/times/1": "s",
        "/items/0/ratio": "1",
        "/items/1/ratio": "1",
        "/items/1/area": "m2",
        "/pair/0": "m",
        "/pair/1": "s",
    }


def test_number_without_a_unit_in_its_type_is_refused() -> None:
    class NoUnit(ToolOutput):
        length: float

    with pytest.raises(TypeError, match=r"/length names no unit"):
        logged_data(NoUnit(length=1.0))


def test_number_whose_type_has_two_units_is_refused() -> None:
    class TwoUnits(ToolOutput):
        value: Meters | Seconds

    with pytest.raises(TypeError, match="names no unit"):
        logged_data(TwoUnits(value=1.0))


def test_unit_must_be_si() -> None:
    with pytest.raises(ValueError, match="SI"):
        SiUnit("mm")


# --- definition ---------------------------------------------------------------------------


def test_definition_has_the_schemas_and_the_units() -> None:
    definition = _tool(Spy()).definition()
    json.dumps(definition)
    assert definition["name"] == "echo"
    assert definition["annotations"] == {"readOnlyHint": True}
    assert definition["inputSchema"]["type"] == "object"
    assert definition["inputSchema"]["additionalProperties"] is False
    assert definition["inputSchema"]["properties"]["length_m"]["unit"] == "m"
    assert definition["outputSchema"]["properties"]["length_m"]["unit"] == "m"
    side = _tool(Spy(), side_effects=True).definition()
    assert side["annotations"] == {"readOnlyHint": False}


@pytest.mark.parametrize("name", ["", "Echo", "a b", "1a", "a\n"])
def test_bad_tool_name_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="tool name"):
        _tool(Spy(), name=name)


def test_registry_keeps_the_two_kinds_apart() -> None:
    read, write = _tool(Spy()), _tool(Spy(), side_effects=True, name="save")
    registry = ToolRegistry([read, write])
    assert registry.read_only == (read,)
    assert registry.with_side_effects == (write,)
    assert [item["name"] for item in registry.definitions()] == ["echo", "save"]
    with pytest.raises(ValueError, match="already"):
        registry.register(read)


# --- execute ------------------------------------------------------------------------------


def test_call_is_recorded(context: ToolContext) -> None:
    log, spy = CallLog(), Spy()
    arguments = {"length_m": 0.1, "corner_m": [1.0, 2.0]}
    record = execute(ToolRegistry([_tool(spy)]), log, context, "echo", arguments, now=lambda: NOW)
    assert log.records == (record,)
    assert (record.tool_name, record.tool_version, record.started_at) == ("echo", "3", NOW)
    assert record.inputs is not None
    assert record.inputs.data == {"length_m": 0.1, "corner_m": (1.0, 2.0)}
    assert record.output is not None
    assert [(n.path, n.value, n.unit) for n in record.output.numbers()] == [("/length_m", 0.1, "m")]
    assert record.output.data["name"] == {"untrusted_text": "part 80"}
    assert record.warnings == (LoggedWarning(code="c", message="m"),)
    assert record.source_keys == ("Fake2000",)
    assert record.error is None
    assert CallLog.from_json(log.to_json()).records == log.records


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"length_m": "0.1"},
        {"length_m": True},
        {"length_m": math.nan},
        {"length_m": 0.1, "length_mm": 100},
        {"length_m": 0.1, "corner_m": [1.0]},
        {"length_m": object()},
    ],
)
def test_wrong_arguments_are_recorded_and_nothing_runs(
    context: ToolContext, arguments: dict[str, Any]
) -> None:
    log, spy = CallLog(), Spy()
    record = execute(ToolRegistry([_tool(spy)]), log, context, "echo", arguments)
    assert spy.calls == 0
    assert record.error is not None
    assert record.inputs is None
    assert record.tool_version == "3"
    assert len(log) == 1


@pytest.mark.parametrize("name", ["nope", "", "bad\udcff"])
def test_unknown_tool_is_recorded(context: ToolContext, name: str) -> None:
    log = CallLog()
    record = execute(ToolRegistry(), log, context, name, {})
    assert record.error is not None
    assert record.error.type == "UnknownToolError"
    assert record.tool_version is None
    assert len(log) == 1


def test_error_of_the_function_is_recorded_unchanged(context: ToolContext) -> None:
    log = CallLog()
    spy = Spy(ValueError("the metal level, 0.1 m, must be above the gate"))
    record = execute(ToolRegistry([_tool(spy)]), log, context, "echo", {"length_m": 1.0})
    assert record.error is not None
    assert record.error.type == "ValueError"
    assert record.error.message == "the metal level, 0.1 m, must be above the gate"
    assert record.inputs is not None
    assert record.output is None


# --- side effects -------------------------------------------------------------------------


def _agree(call: PendingCall) -> Confirmation:
    return Confirmation(call)


def test_side_effect_runs_only_when_confirmed(context: ToolContext) -> None:
    log, spy = CallLog(), Spy()
    registry = ToolRegistry([_tool(spy, side_effects=True)])
    arguments = {"length_m": 0.1}
    for confirm in (None, lambda _call: None, lambda _call: True):
        refused = execute(registry, log, context, "echo", arguments, confirm=confirm)  # type: ignore[arg-type]
        assert refused.error is not None
        assert refused.error.type == "ConfirmationRequiredError"
    assert spy.calls == 0
    seen: list[PendingCall] = []

    def confirm_seen(call: PendingCall) -> Confirmation:
        seen.append(call)
        return Confirmation(call)

    assert execute(registry, log, context, "echo", arguments, confirm=confirm_seen).error is None
    assert spy.calls == 1
    assert [(c.tool_name, c.tool_version) for c in seen] == [("echo", "3")]
    assert seen[0].inputs.data["length_m"] == 0.1
    assert len(log) == 4


def test_side_effect_cannot_run_directly_without_a_confirmation(context: ToolContext) -> None:
    spy = Spy()
    with pytest.raises(ConfirmationRequiredError):
        _tool(spy, side_effects=True).run(EchoInput(length_m=0.1), context)
    assert spy.calls == 0


def test_confirmation_is_for_one_call_only(context: ToolContext) -> None:
    spy = Spy()
    tool = _tool(spy, side_effects=True)
    inputs = EchoInput(length_m=0.1)
    confirmation = Confirmation(tool.pending(inputs))
    with pytest.raises(ConfirmationRequiredError):
        tool.run(EchoInput(length_m=0.2), context, confirmation)
    with pytest.raises(ConfirmationRequiredError):
        _tool(spy, side_effects=True, name="other").run(inputs, context, confirmation)
    assert spy.calls == 0
    tool.run(inputs, context, confirmation)
    with pytest.raises(ConfirmationRequiredError):
        tool.run(inputs, context, confirmation)
    assert spy.calls == 1


def test_arguments_cannot_confirm_a_call(context: ToolContext) -> None:
    spy = Spy()
    registry = ToolRegistry([_tool(spy, side_effects=True)])
    record = execute(
        registry, CallLog(), context, "echo", {"length_m": 0.1, "confirmation": {"_used": False}}
    )
    assert record.error is not None
    assert spy.calls == 0


def test_waiting_for_a_person_is_not_the_time_of_the_call(context: ToolContext) -> None:
    clock = iter([NOW, NOW + timedelta(hours=1)])
    record = execute(
        ToolRegistry([_tool(Spy(), side_effects=True)]),
        CallLog(),
        context,
        "echo",
        {"length_m": 0.1},
        confirm=_agree,
        now=lambda: next(clock),
    )
    assert record.started_at == NOW + timedelta(hours=1)


# --- warnings -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (0.1, None, ValidityRange(min=0.1, max=math.inf, unit="m")),
        (None, 0.2, ValidityRange(min=-math.inf, max=0.2, unit="m")),
        (0.1, 0.2, ValidityRange(min=0.1, max=0.2, unit="m")),
        (None, None, None),
    ],
)
def test_stored_warning_keeps_its_fields(
    low: float | None, high: float | None, expected: ValidityRange | None
) -> None:
    stored = AnalysisWarning(
        code="x", message="y", quantity="q", value=0.05, valid_min=low, valid_max=high, unit="m"
    )
    logged = logged_warning(stored)
    assert (logged.code, logged.message, logged.quantity) == ("x", "y", "q")
    assert (logged.value, logged.unit, logged.valid_range) == (0.05, "m", expected)


def test_stored_range_without_a_unit_is_refused() -> None:
    with pytest.raises(ValueError, match="no unit"):
        logged_warning(AnalysisWarning(code="x", message="y", valid_min=0.0))


def test_import_warning_keeps_its_fields() -> None:
    logged = logged_warning(ImportWarning(ImportWarningCode.INVERTED, "inside out"))
    assert (logged.code, logged.message) == ("inverted", "inside out")


def test_wrong_output_type_is_refused() -> None:
    with pytest.raises(ValidationError):
        EchoOutput(length_m="1", name=UntrustedText(untrusted_text="x"))  # type: ignore[arg-type]
