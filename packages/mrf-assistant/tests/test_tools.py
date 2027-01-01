"""Tools, their registry, the confirmation of side effects and the record of every call."""

import copy
import dataclasses
import json
import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, ValidationError

from mrfoundry.assistant import tools
from mrfoundry.assistant.call_log import CallLog, LoggedData, LoggedWarning, ToolCallRecord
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
    RESULT_NOT_LOGGED,
    STOPPED,
    Confirmation,
    ConfirmationRequiredError,
    PendingCall,
    Tool,
    ToolContext,
    ToolRefusedError,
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
            origins={"/length_m": "argument"},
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


class Nested(ToolOutput):
    lengths_m: tuple[Meters, ...]
    length_m: Meters


class Origins(ToolOutput):
    part: Nested
    parts_m: Meters


def test_origin_is_that_of_the_longest_path() -> None:
    model = Origins(part=Nested(lengths_m=(1.0, 2.0), length_m=3.0), parts_m=4.0)
    logged = logged_data(model, {"/part/lengths_m/1": "argument", "/part": "entered"})
    assert {number.path: number.origin for number in logged.numbers()} == {
        "/part/lengths_m/0": "entered",
        "/part/lengths_m/1": "argument",
        "/part/length_m": "entered",
        "/parts_m": "computed",
    }


@pytest.mark.parametrize("path", ["/par", "part", "/part/length_m/0"])
def test_origin_of_no_number_is_refused(path: str) -> None:
    model = Origins(part=Nested(lengths_m=(), length_m=3.0), parts_m=4.0)
    with pytest.raises(ValueError, match="no number at"):
        logged_data(model, {path: "entered"})


def test_inputs_are_arguments() -> None:
    (number,) = logged_data(EchoInput(length_m=1.0)).numbers()
    assert number.origin == "argument"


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


def test_the_schemas_are_built_once(monkeypatch: pytest.MonkeyPatch) -> None:
    class Asked(EchoInput):
        pass

    class Answered(EchoOutput):
        pass

    built = []

    def watch(model: type[BaseModel]) -> None:
        build = model.model_json_schema

        def spy(**options: Any) -> dict[str, Any]:
            built.append((model, options["mode"]))
            return build(**options)

        monkeypatch.setattr(model, "model_json_schema", spy)

    watch(Asked)
    watch(Answered)
    tool = dataclasses.replace(_tool(Spy()), input_model=Asked, output_model=Answered)
    first = tool.definition()
    assert tool.definition() == first
    assert built == [(Asked, "validation"), (Answered, "serialization")]


def test_a_changed_definition_does_not_change_the_next_one() -> None:
    tool = _tool(Spy())
    definition = tool.definition()
    expected = json.dumps(definition)
    definition["inputSchema"]["properties"].clear()
    definition["outputSchema"]["properties"]["length_m"]["unit"] = "mm"
    assert json.dumps(tool.definition()) == expected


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
    assert [(n.path, n.value, n.unit, n.origin) for n in record.output.numbers()] == [
        ("/length_m", 0.1, "m", "argument")
    ]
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


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit])
def test_interrupted_call_is_recorded_and_still_stops(
    context: ToolContext, stop: type[BaseException]
) -> None:
    def interrupted(_inputs: EchoInput, _context: ToolContext) -> ToolResult[EchoOutput]:
        raise stop

    log = CallLog()
    registry = ToolRegistry([dataclasses.replace(_tool(Spy()), function=interrupted)])
    with pytest.raises(stop):
        execute(registry, log, context, "echo", {"length_m": 1.0})
    assert log.records[0].error is not None
    assert log.records[0].error.type == stop.__name__


def test_error_without_a_readable_message_is_recorded(context: ToolContext) -> None:
    class Unreadable(Exception):
        def __str__(self) -> str:
            raise RuntimeError

    record = execute(
        ToolRegistry([_tool(Spy(Unreadable()))]), CallLog(), context, "echo", {"length_m": 1.0}
    )
    assert record.error is not None
    assert record.error.type == "Unreadable"


@pytest.mark.parametrize(
    "result",
    [
        {"source_keys": ("Smith 2000",)},
        {"warnings": ("w",)},
        {"output": UntrustedText(untrusted_text="another model")},
        {"origins": {"/missing": "entered"}},
    ],
)
def test_side_effect_with_a_result_the_log_refuses_is_recorded(
    context: ToolContext, result: dict[str, Any]
) -> None:
    ran = []

    def save(inputs: EchoInput, _context: ToolContext) -> ToolResult[Any]:
        ran.append(inputs)
        output = EchoOutput(length_m=1.0, name=UntrustedText(untrusted_text="x"))
        warnings = (LoggedWarning(code="c", message="m"),)
        fields: dict[str, Any] = {"output": output, "warnings": warnings}
        return ToolResult(**(fields | result))

    log = CallLog()
    tool = dataclasses.replace(_tool(Spy(), side_effects=True), function=save)
    record = execute(
        ToolRegistry([tool]), log, context, "echo", {"length_m": 1.0}, confirm=Confirmation
    )
    assert len(ran) == len(log) == 1
    assert record.error is not None
    assert record.error.type == RESULT_NOT_LOGGED
    assert record.error.message.startswith("the tool ran, but")
    assert len(record.warnings) == (0 if "warnings" in result else 1)


def test_interrupt_after_the_tool_ran_is_recorded(
    context: ToolContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    log, spy = CallLog(), Spy()

    def interrupted(model: ToolInput | ToolOutput, *_origins: Any) -> LoggedData:
        if isinstance(model, ToolOutput):
            raise KeyboardInterrupt
        return logged_data(model)

    monkeypatch.setattr(tools, "logged_data", interrupted)
    with pytest.raises(KeyboardInterrupt):
        execute(ToolRegistry([_tool(spy)]), log, context, "echo", {"length_m": 1.0})
    assert spy.calls == len(log) == 1
    assert log.records[0].error is not None
    assert log.records[0].error.type == RESULT_NOT_LOGGED
    assert log.records[0].warnings


def test_interrupt_right_after_the_record_gives_no_second_one(context: ToolContext) -> None:
    class Interrupting(CallLog):
        __slots__ = ()

        def append(self, **fields: Any) -> ToolCallRecord:
            super().append(**fields)
            raise KeyboardInterrupt

    log = Interrupting()
    with pytest.raises(KeyboardInterrupt):
        execute(ToolRegistry([_tool(Spy())]), log, context, "echo", {"length_m": 1.0})
    assert len(log) == 1
    assert log.records[0].error is None


def test_other_error_with_the_name_of_an_own_one_is_told_apart(context: ToolContext) -> None:
    other = type("ToolRefusedError", (Exception,), {"__module__": "somewhere"})
    lost = type(RESULT_NOT_LOGGED, (Exception,), {"__module__": "somewhere"})
    for error, name in (
        (other("x"), "somewhere.ToolRefusedError"),
        (lost("x"), f"somewhere.{RESULT_NOT_LOGGED}"),
        (type(STOPPED, (Exception,), {"__module__": "somewhere"})("x"), f"somewhere.{STOPPED}"),
        (ToolRefusedError("x"), "ToolRefusedError"),
    ):
        registry = ToolRegistry([_tool(Spy(error))])
        record = execute(registry, CallLog(), context, "echo", {"length_m": 1.0})
        assert record.error is not None
        assert record.error.type == name


def test_clock_without_a_zone_stops_before_the_tool_runs(context: ToolContext) -> None:
    spy = Spy()
    with pytest.raises(ValueError, match="zone"):
        execute(
            ToolRegistry([_tool(spy)]),
            CallLog(),
            context,
            "echo",
            {"length_m": 1.0},
            now=lambda: datetime(2026, 1, 2),
        )
    assert spy.calls == 0


def test_clock_without_a_zone_after_the_confirmation_is_recorded(context: ToolContext) -> None:
    clock, log, spy = iter([NOW, datetime(2026, 1, 2)]), CallLog(), Spy()
    registry = ToolRegistry([_tool(spy, side_effects=True)])
    arguments = {"length_m": 1.0}
    execute(
        registry, log, context, "echo", arguments, confirm=Confirmation, now=lambda: next(clock)
    )
    assert spy.calls == 0
    assert log.records[0].error is not None


def test_logged_inputs_can_be_the_arguments_of_another_call(context: ToolContext) -> None:
    registry, log = ToolRegistry([_tool(Spy())]), CallLog()
    first = execute(registry, log, context, "echo", {"length_m": 0.1})
    assert first.inputs is not None
    assert execute(registry, log, context, "echo", first.inputs.data).error is None
    assert execute(registry, log, context, "echo", []).error is not None  # type: ignore[arg-type]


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
    confirmation = Confirmation(tool.pending(inputs, context))
    with pytest.raises(ConfirmationRequiredError):
        tool.run(EchoInput(length_m=0.2), context, confirmation)
    with pytest.raises(ConfirmationRequiredError):
        _tool(spy, side_effects=True, name="other").run(inputs, context, confirmation)
    with pytest.raises(ConfirmationRequiredError):  # another project
        tool.run(inputs, dataclasses.replace(context), confirmation)
    assert spy.calls == 0
    tool.run(inputs, context, confirmation)
    with pytest.raises(ConfirmationRequiredError):
        tool.run(inputs, context, confirmation)
    assert spy.calls == 1


def test_confirmation_cannot_be_copied_or_changed(context: ToolContext) -> None:
    tool = _tool(Spy(), side_effects=True)
    confirmation = Confirmation(tool.pending(EchoInput(length_m=0.1), context))
    with pytest.raises(TypeError):
        copy.copy(confirmation)
    with pytest.raises(AttributeError):
        confirmation.call = tool.pending(EchoInput(length_m=0.2), context)  # type: ignore[misc]


def test_arguments_cannot_confirm_a_call(context: ToolContext) -> None:
    spy = Spy()
    registry = ToolRegistry([_tool(spy, side_effects=True)])
    record = execute(
        registry, CallLog(), context, "echo", {"length_m": 0.1, "confirmation": {"_used": False}}
    )
    assert record.error is not None
    assert spy.calls == 0


@pytest.mark.parametrize(
    ("answer", "error", "expected"),
    [
        ("agree", None, None),
        ("agree", OSError("full"), "OSError"),
        ("refuse", None, "ConfirmationRequiredError"),
        ("fail", None, "RuntimeError"),
        ("interrupt", None, "KeyboardInterrupt"),
    ],
)
def test_call_logged_while_the_person_is_asked_hides_nothing(
    context: ToolContext, answer: str, error: Exception | None, expected: str | None
) -> None:
    log = CallLog()
    registry = ToolRegistry([_tool(Spy(error), side_effects=True, name="save"), _tool(Spy())])

    def confirm(call: PendingCall) -> Confirmation | None:
        execute(registry, log, context, "echo", {"length_m": 0.2})
        if answer == "fail":
            raise RuntimeError
        if answer == "interrupt":
            raise KeyboardInterrupt
        return Confirmation(call) if answer == "agree" else None

    arguments = {"length_m": 0.1}
    if answer == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            execute(registry, log, context, "save", arguments, confirm=confirm)
    else:
        record = execute(registry, log, context, "save", arguments, confirm=confirm)
        assert record is log.records[-1]
    assert [record.tool_name for record in log.records] == ["echo", "save"]
    last = log.records[-1]
    assert (last.error and last.error.type) == expected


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


@pytest.mark.parametrize("fields", [{"valid_min": 0.0}, {"value": 1.0, "unit": "mm"}])
def test_stored_warning_without_an_si_unit_is_kept_without_its_numbers(
    fields: dict[str, Any],
) -> None:
    logged = logged_warning(AnalysisWarning(code="x", message="y", quantity="", **fields))
    assert logged.message.startswith("y (the stored numbers")
    assert (logged.quantity, logged.value, logged.unit, logged.valid_range) == (None,) * 4


def test_import_warning_keeps_its_fields() -> None:
    logged = logged_warning(ImportWarning(ImportWarningCode.INVERTED, "inside out"))
    assert (logged.code, logged.message) == ("inverted", "inside out")


def test_wrong_output_type_is_refused() -> None:
    with pytest.raises(ValidationError):
        EchoOutput(length_m="1", name=UntrustedText(untrusted_text="x"))  # type: ignore[arg-type]
