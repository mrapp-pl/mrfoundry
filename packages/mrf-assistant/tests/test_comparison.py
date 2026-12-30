"""The comparison of logged results. All values are fictitious."""

import json
import math
from collections.abc import Sequence
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.assistant import answer_references
from mrfoundry.assistant.answer_references import ReferenceProblem, ResolvedAnswer, resolve_answer
from mrfoundry.assistant.call_log import (
    CallLog,
    LoggedData,
    LoggedNumber,
    LoggedWarning,
    NumberOrigin,
    ToolCallRecord,
)
from mrfoundry.assistant.comparison import (
    _EXACT_TOOLS,
    COMPARE_VALUES,
    MAX_COMPARED,
    UNKNOWN_ERROR,
    CompareInput,
    compare,
    comparison_tool,
    logged_comparison,
)
from mrfoundry.assistant.display_value import is_beyond_rounding
from mrfoundry.assistant.read_tools import NoInput, read_only_registry
from mrfoundry.assistant.tool_data import Count, Meters, Ratio, SquareMeters, ToolOutput
from mrfoundry.assistant.tool_loop import StandIns, reply_content
from mrfoundry.assistant.tools import (
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
    execute,
)
from mrfoundry.assistant.wording_en import ENGLISH
from mrfoundry.core.validity import ValidityRange
from mrfoundry.geometry.model_readers import ReaderRegistry


class Zone(ToolOutput):
    zone: Count
    modulus_m: Meters | None
    modulus_uncertainty_m: Meters | None = None
    radius_m: Meters = 0.01
    radius_uncertainty_m: Meters | None = None
    radius_uncertainty_above_m: Meters | None = None
    area_m2: SquareMeters = 1.0
    position_m: tuple[Meters, Meters, Meters] = (0.0, 0.0, 0.0)


class Zones(ToolOutput):
    zones: tuple[Zone, ...]
    limit_m: Meters = 0.01
    cells: tuple[Count, ...] = (5, 6)
    share: Ratio = 0.5


WARNING = LoggedWarning(code="coarse_grid", message="The grid is coarse.")


class Chat:
    """A log with a registry of one tool that returns what a test wants, and the comparison."""

    def __init__(self, tool_name: str = "gating_calculation") -> None:
        self.tool_name = tool_name
        self.log = CallLog()
        self.result: ToolResult[Zones] = ToolResult(output=Zones(zones=()))
        zones = Tool(
            name=tool_name,
            version="1",
            description="Fictitious zones.",
            input_model=NoInput,
            output_model=Zones,
            function=lambda _inputs, _context: self.result,
            side_effects=False,
        )
        self.registry = ToolRegistry([zones, comparison_tool(self.log)])
        # Neither tool looks at the project.
        self.context: Any = ToolContext(loaded=None, readers=ReaderRegistry(()))  # type: ignore[arg-type]

    def zones(self, *moduli_m: float | None, **options: Any) -> ToolCallRecord:
        zones = tuple(Zone(zone=n, modulus_m=x) for n, x in enumerate(moduli_m, 1))
        return self.call_zones(Zones(zones=zones), **options)

    def call_zones(self, output: Zones, **options: Any) -> ToolCallRecord:
        self.result = ToolResult(output=output, **options)
        return execute(self.registry, self.log, self.context, self.tool_name, {})

    def compare(self, *paths: str, call: int = 1) -> ToolCallRecord:
        return self.compare_references([f"[[call-{call}:{path}]]" for path in paths])

    def compare_references(self, references: Sequence[Any]) -> ToolCallRecord:
        arguments = {"references": references}
        return execute(self.registry, self.log, self.context, COMPARE_VALUES, arguments)

    def show(self, answer: str) -> ResolvedAnswer:
        return resolve_answer(answer, log=self.log, wording=ENGLISH)

    def shown(self, answer: str) -> str:
        resolved = self.show(answer)
        assert resolved.is_accepted, resolved.explanation()
        return resolved.text.removesuffix(ENGLISH.note).strip()


def moduli(*numbers: int) -> list[str]:
    return [f"/zones/{number - 1}/modulus_m" for number in numbers]


@pytest.fixture
def chat() -> Chat:
    return Chat()


def test_the_program_names_the_smallest_the_largest_and_the_order(chat: Chat) -> None:
    chat.zones(0.012, 0.02, 0.0084)
    record = chat.compare(*moduli(1, 2, 3))
    assert record.error is None
    assert chat.shown("Here it is: [[call-2:/smallest]].") == (
        "Here it is: smallest of 3 compared values: modulus of zone 3 = 8.40 mm."
    )
    assert chat.shown("[[call-2:/largest]]") == (
        "largest of 3 compared values: modulus of zone 2 = 20.0 mm"
    )
    assert chat.shown("[[call-2:/ascending]]") == (
        "3 compared values, the smallest first: modulus of zone 3 = 8.40 mm; "
        "modulus of zone 1 = 12.0 mm; modulus of zone 2 = 20.0 mm"
    )


def test_the_result_has_no_number(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    record = chat.compare(*moduli(1, 2))
    assert record.output is not None
    assert record.output.numbers() == ()


def test_a_tie_is_named_as_a_tie(chat: Chat) -> None:
    chat.zones(0.012, 0.012, 0.02)
    chat.compare(*moduli(1, 2, 3))
    assert chat.shown("[[call-2:/smallest]]") == (
        "smallest of 3 compared values: modulus of zone 1 = 12.0 mm; "
        "equal to it within rounding and stated uncertainty: modulus of zone 2 = 12.0 mm"
    )
    assert chat.shown("[[call-2:/ascending]]") == (
        "3 compared values, the smallest first: modulus of zone 1 = 12.0 mm; "
        "equal to a smaller one within rounding and stated uncertainty: "
        "modulus of zone 2 = 12.0 mm; modulus of zone 3 = 20.0 mm"
    )


def test_a_difference_of_one_shown_digit_is_a_tie_and_does_not_carry_over(chat: Chat) -> None:
    chat.zones(0.01200, 0.01209, 0.01218)
    chat.compare(*moduli(1, 2, 3))
    assert chat.shown("[[call-2:/smallest]]").count("modulus of zone") == 2
    assert chat.shown("[[call-2:/largest]]").count("modulus of zone") == 2
    assert chat.shown("[[call-2:/ascending]]").count(ENGLISH.like_smaller) == 2


@pytest.mark.parametrize(
    ("uncertainties_m", "is_tie"),
    [
        ((None, None), False),
        ((0.001, None), False),
        ((0.001, 0.0011), True),
        ((0.0025, None), True),
        ((math.nan, None), True),
        ((math.inf, None), True),
    ],
)
def test_stated_uncertainties_make_a_tie(
    chat: Chat, uncertainties_m: tuple[float | None, float | None], is_tie: bool
) -> None:
    zones = tuple(
        Zone(zone=n, modulus_m=modulus_m, modulus_uncertainty_m=uncertainty_m)
        for n, modulus_m, uncertainty_m in zip((1, 2), (0.010, 0.012), uncertainties_m, strict=True)
    )
    chat.call_zones(Zones(zones=zones))
    chat.compare(*moduli(1, 2))
    assert (ENGLISH.like_it in chat.shown("[[call-2:/smallest]]")) is is_tie


def test_values_that_were_left_out_are_counted(chat: Chat) -> None:
    chat.zones(0.012, 0.02, 0.0084, None)
    record = chat.compare(*moduli(1, 2))
    assert record.output is not None
    assert record.output.data["not_compared"] == (f"[[call-1:{moduli(3)[0]}]]",)
    assert record.output.data["without_value"] == (f"[[call-1:{moduli(4)[0]}]]",)
    assert chat.shown("[[call-2:/smallest]]").startswith(
        "smallest of 2 compared values (not compared: 1 more; without a value: 1 more): "
    )


def test_the_warnings_and_sources_of_the_values_are_carried_on(chat: Chat) -> None:
    source = chat.zones(0.012, 0.02, warnings=(WARNING,), source_keys=("somebook",))
    record = chat.compare(*moduli(1, 2))
    assert record.warnings == source.warnings == (WARNING,)
    assert record.source_keys == ("somebook",)
    text = chat.shown("[[call-2:/smallest]]")
    assert "(see the warning)" in text
    assert text.count("The grid is coarse.") == 1


def test_a_value_outside_its_range_keeps_its_warning(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    first = chat.log.records[0]
    assert first.output is not None
    limits = ValidityRange(min=0.0, max=0.015, unit="m")
    specs = tuple(
        spec.model_copy(update={"valid_range": limits}) if spec.path == moduli(2)[0] else spec
        for spec in first.output.number_specs
    )
    chat.log.append(
        tool_name=chat.tool_name,
        tool_version="1",
        inputs=first.inputs,
        output=LoggedData(number_specs=specs, data=first.output.data),
        started_at=first.started_at,
        duration_s=0.0,
    )
    chat.compare(*moduli(1, 2), call=2)
    text = chat.shown("[[call-3:/largest]]")
    assert "outside its validity range" in text
    assert "validity range: 0 mm to 15 mm" in text


@pytest.mark.parametrize(
    ("references", "reason"),
    [
        (["[[call-1:/zones/0/modulus_m]]"] * 2, "twice"),
        (
            ["[[call-1:/zones/0/modulus_m]]", "[[call-2:/zones/0/modulus_m]]"],
            "two calculations can differ",
        ),
        (["[[call-9:/zones/0/modulus_m]]", "[[call-9:/zones/1/modulus_m]]"], "no call"),
        (["[[call-3:/zones/0/modulus_m]]", "[[call-3:/zones/1/modulus_m]]"], "no call"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/0/area_m2]]"], "the same field"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/limit_m]]"], "the same field"),
        (["[[call-1:/zones/0/zone]]", "[[call-1:/zones/1/zone]]"], "number of a part"),
        (["[[call-1:/zones/0/position_m/0]]", "[[call-1:/zones/1/position_m/0]]"], "a point"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/2/modulus_m]]"], "no finite"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/3/modulus_m]]"], "no value"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/7/modulus_m]]"], "no number"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/01/modulus_m]]"], "no number"),
        (["[[call-1:/zones/0]]", "[[call-1:/zones/1]]"], "no number"),
        (["[[call-1:/zones/0/modulus_m]]"], "too_short"),
        (["[[call-1:/zones/0/modulus_m]]", "0.012"], "pattern"),
        (["[[call-1:/zones/0/modulus_m]]", 0.012], "string"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/1/modulus_m:min]]"], "pattern"),
        (["[[call-1:/zones/0/modulus_m]]", "[[quote:12 mm]]"], "pattern"),
        (["[[call-1:/zones/0/modulus_m]]", "[[call-1:/zones/1/modulus_m]]\n"], "pattern"),
    ],
)
def test_what_cannot_be_compared_is_refused(chat: Chat, references: list[Any], reason: str) -> None:
    chat.zones(0.012, 0.02, math.nan, None)
    chat.zones(0.012, 0.02)
    chat.compare("/zones/0/modulus_m", "/zones/0/area_m2")  # call-3 fails
    record = chat.compare_references(references)
    assert record.output is None
    assert record.error is not None
    assert reason in record.error.message


def test_a_comparison_cannot_be_compared(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    record = chat.compare("/smallest/0", "/largest/0", call=2)
    assert record.error is not None


def test_a_number_that_the_model_gave_is_refused(chat: Chat) -> None:
    chat.zones(0.012, 0.02, origins={"/zones/0/modulus_m": "argument"})
    record = chat.compare(*moduli(1, 2))
    assert record.error is not None
    assert "you chose" in record.error.message


def test_too_many_values_are_refused(chat: Chat) -> None:
    chat.zones(*(0.01 * n for n in range(1, MAX_COMPARED + 2)))
    assert chat.compare(*moduli(*range(1, MAX_COMPARED + 1))).error is None
    assert chat.compare(*moduli(*range(1, MAX_COMPARED + 2))).error is not None


@pytest.mark.parametrize(
    ("reference", "problem"),
    [
        ("/not_compared", ReferenceProblem.NOT_SHOWABLE),
        ("/smallest/0", ReferenceProblem.NOT_SHOWABLE),
        ("/smallest:count", ReferenceProblem.NOT_SHOWABLE),
        ("/ascending/0/is_like_smaller", ReferenceProblem.NOT_SHOWABLE),
    ],
)
def test_other_entries_of_a_comparison_are_not_shown(
    chat: Chat, reference: str, problem: ReferenceProblem
) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    (finding,) = chat.show(f"[[call-2:{reference}]]").findings
    assert finding.problem is problem


def test_a_comparison_stands_on_its_own(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    (finding,) = chat.show("The riser needs the [[call-2:/smallest]].").findings
    assert finding.problem is ReferenceProblem.PLACE


def test_a_comparison_that_the_log_does_not_confirm_is_rejected(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    record = chat.compare(*moduli(1, 2))
    other = Chat()
    other.zones(0.02, 0.012)
    other.log.append(
        tool_name=record.tool_name,
        tool_version=record.tool_version,
        inputs=record.inputs,
        output=record.output,
        started_at=record.started_at,
        duration_s=0.0,
    )
    (finding,) = other.show("[[call-2:/smallest]]").findings
    assert finding.problem is ReferenceProblem.UNKNOWN_PATH


def test_the_model_gets_the_references_of_a_comparison(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    record = chat.compare(*moduli(1, 2))
    output = json.loads(reply_content(record, StandIns()))["output"]
    assert output["smallest"] == {
        "ref": "[[call-2:/smallest]]",
        "items": ["[[call-1:/zones/0/modulus_m]]"],
    }
    assert output["ascending"]["ref"] == "[[call-2:/ascending]]"
    assert output["not_compared"] == []


def test_the_read_only_tools_compare_when_they_have_the_log() -> None:
    with_log = read_only_registry(CallLog())
    names = {definition["name"] for definition in with_log.definitions()}
    assert COMPARE_VALUES in names
    assert all(not tool.side_effects for tool in (with_log.get(COMPARE_VALUES),))
    assert COMPARE_VALUES not in {d["name"] for d in read_only_registry().definitions()}


VALUES = st.one_of(
    st.floats(allow_nan=False, allow_infinity=False, width=32),
    st.sampled_from([0.0, 0.012, 0.01201, 0.0121, 1e-9, 9.996e-3, 0.01]),
)


@given(st.lists(VALUES, min_size=2, max_size=8))
def test_every_order_is_the_order_of_the_values(values_m: list[float]) -> None:
    chat = Chat()
    chat.zones(*values_m)
    paths = moduli(*range(1, len(values_m) + 1))
    value_of = dict(zip([f"[[call-1:{path}]]" for path in paths], values_m, strict=True))
    _, forward = compare(chat.log, list(value_of))
    assert value_of[forward.smallest[0]] == min(values_m)
    assert value_of[forward.largest[0]] == max(values_m)
    order = [value_of[item.reference] for item in forward.ascending]
    assert order == sorted(values_m)
    assert {item.reference for item in forward.ascending} == value_of.keys()
    # Another order of the references changes nothing but the order of equal values.
    _, backward = compare(chat.log, list(value_of)[::-1])
    assert [value_of[item.reference] for item in backward.ascending] == order
    assert [x.is_like_smaller for x in backward.ascending] == [
        x.is_like_smaller for x in forward.ascending
    ]


@pytest.mark.parametrize(
    ("first", "second", "unit", "origin", "expected"),
    [
        (0.0120, 0.01211, "m", "computed", True),
        (0.0120, 0.01210, "m", "computed", False),
        (0.0120, 0.01201, "m", "entered", True),
        (0.0999, 0.10001, "m", "computed", False),
        (1000, 1001, "1", "computed", True),
        (1000, 1000, "1", "computed", False),
        (0.0, 1e-15, "m", "computed", False),
        (0.0, 0.0, "m", "computed", False),
        (0.70, 0.71, "1", "computed", True),
        (12345.0, 12390.0, "m", "computed", False),
        (0.700, 0.701, "1", "computed", False),
        (-0.012, 0.012, "m", "computed", True),
    ],
)
def test_values_that_differ_by_one_shown_step_are_not_beyond_rounding(
    first: float, second: float, unit: str, origin: NumberOrigin, expected: bool
) -> None:
    one, other = (LoggedNumber("/x", x, unit, origin, None) for x in (first, second))
    assert is_beyond_rounding(one, other) is expected
    assert is_beyond_rounding(other, one) is expected


def test_the_inputs_are_only_references() -> None:
    schema = CompareInput.model_json_schema()
    assert list(schema["properties"]) == ["references"]


def test_values_from_a_grid_carry_a_warning_about_their_error() -> None:
    chat = Chat("feeding_zones")
    chat.zones(0.012, 0.02, warnings=(WARNING,))
    record = chat.compare(*moduli(1, 2))
    assert record.warnings == (UNKNOWN_ERROR, WARNING)
    text = chat.shown("[[call-2:/smallest]].")
    assert text.startswith(
        "smallest of 2 compared values (order not certain; see the warning): modulus of zone 1"
    )
    assert text.count(UNKNOWN_ERROR.message) == 1


@pytest.mark.parametrize(
    ("first", "second", "is_tie"),
    [  # how much smaller and how much larger the true radius can be
        ((0.0, 0.003), (0.0, 0.0), True),
        ((0.0, 0.0), (0.003, 0.0), True),
        ((0.0, 0.0012), (0.0012, 0.0), True),
        ((0.003, 0.0), (0.0, 0.003), False),  # both errors move the values apart
        ((0.0009, 0.0009), (0.0009, 0.0009), False),
    ],
)
def test_uncertainties_of_each_direction_are_told_apart(
    first: tuple[float, float], second: tuple[float, float], is_tie: bool
) -> None:
    chat = Chat("feeding_zones")
    zones = tuple(
        Zone(
            zone=n,
            modulus_m=None,
            radius_m=radius_m,
            radius_uncertainty_m=below_m,
            radius_uncertainty_above_m=above_m,
        )
        for n, radius_m, (below_m, above_m) in ((1, 0.010, first), (2, 0.012, second))
    )
    chat.call_zones(Zones(zones=zones))
    record = chat.compare("/zones/0/radius_m", "/zones/1/radius_m")
    assert record.output is not None
    assert len(record.output.data["smallest"]) == (2 if is_tie else 1)
    assert UNKNOWN_ERROR not in record.warnings


@pytest.mark.parametrize("bounds_m", [(None, None), (0.001, None), (None, 0.001)])
def test_both_directions_must_be_stated(bounds_m: tuple[float | None, float | None]) -> None:
    chat = Chat("feeding_zones")
    below_m, above_m = bounds_m
    zones = tuple(
        Zone(
            zone=n,
            modulus_m=None,
            radius_m=0.01 * n,
            radius_uncertainty_m=below_m,
            radius_uncertainty_above_m=above_m,
        )
        for n in (1, 2)
    )
    chat.call_zones(Zones(zones=zones))
    assert UNKNOWN_ERROR in chat.compare("/zones/0/radius_m", "/zones/1/radius_m").warnings


def test_values_that_all_state_their_uncertainty_need_no_such_warning() -> None:
    for second_m, warnings in ((0.001, ()), (None, (UNKNOWN_ERROR,))):
        chat = Chat("feeding_zones")
        zones = (
            Zone(zone=1, modulus_m=0.01, modulus_uncertainty_m=0.001),
            Zone(zone=2, modulus_m=0.02, modulus_uncertainty_m=second_m),
        )
        chat.call_zones(Zones(zones=zones))
        assert chat.compare(*moduli(1, 2)).warnings == warnings


def test_only_known_tools_are_taken_as_exact() -> None:
    known = {definition["name"] for definition in read_only_registry().definitions()}
    assert known >= _EXACT_TOOLS
    chat = Chat("a_new_tool")
    chat.zones(0.012, 0.02)
    assert chat.compare(*moduli(1, 2)).warnings == (UNKNOWN_ERROR,)


@pytest.mark.parametrize(
    "answer",
    [
        "[[call-2:/ascending]]; [[call-1:/zones/2/modulus_m]]",
        "[[call-2:/ascending]], [[call-1:/zones/2/modulus_m]]",
        "[[call-2:/ascending]], and so on",
        "[[call-1:/zones/0/zone]]: [[call-2:/smallest]]",
        "[[call-1:/zones/0/zone]], here: [[call-2:/smallest]]",
        "[[call-1:/zones/0/modulus_m]]; [[call-2:/smallest]]",
        "[[call-2:/ascending]].; [[call-1:/zones/2/modulus_m]]",
        "([[call-2:/ascending]]); [[call-1:/zones/2/modulus_m]]",
        "[[call-2:/ascending]]\n; [[call-1:/zones/2/modulus_m]]",
        "[[call-2:/ascending]]. And then: [[call-1:/zones/2/modulus_m]]",
        "1. [[call-2:/ascending]]\n2. [[call-1:/zones/2/modulus_m]]",
        "[[call-1:/zones/0/zone]]:\n[[call-2:/smallest]]",
        "| [[call-1:/zones/0/zone]] | [[call-2:/smallest]] |",
        "| It |\n|---|\n| [[call-2:/smallest]] |",
        "[[call-2:/smallest]]. This is not so.",
    ],
)
def test_no_other_value_can_join_the_list_of_a_comparison(chat: Chat, answer: str) -> None:
    chat.zones(0.012, 0.02, 0.0084)
    chat.compare(*moduli(1, 2))
    problems = {finding.problem for finding in chat.show(answer).findings}
    assert ReferenceProblem.PLACE_OF_COMPARISON in problems


def test_a_comparison_stands_at_the_end_of_its_paragraph(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    chat.shown("[[call-1:/zones/0/modulus_m]].\n\nThis is it:\n[[call-2:/smallest]].\n")
    chat.shown("**[[call-2:/smallest]]**\n \n- [[call-1:/zones/0/modulus_m]]")


def test_a_comparison_without_its_own_warning_is_rejected() -> None:
    chat = Chat("feeding_zones")
    chat.zones(0.012, 0.02)
    record = chat.compare(*moduli(1, 2))
    source = chat.log.records[0]
    assert logged_comparison([source], record) is not None
    changed = record.model_copy(update={"warnings": ()})
    assert logged_comparison([source], changed) is None


def test_the_text_cannot_turn_a_comparison_around(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    for text in ("False", "The opposite is right", "It is the reverse"):
        assert not chat.show(f"{text}: [[call-2:/smallest]]").is_accepted


def test_a_warning_about_a_value_that_is_not_shown_is_given(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    first = chat.log.records[0]
    assert first.output is not None
    limits = ValidityRange(min=0.0, max=0.015, unit="m")
    specs = tuple(
        spec.model_copy(update={"valid_range": limits}) if spec.path == moduli(2)[0] else spec
        for spec in first.output.number_specs
    )
    chat.log.append(
        tool_name=chat.tool_name,
        tool_version="1",
        inputs=first.inputs,
        output=LoggedData(number_specs=specs, data=first.output.data),
        started_at=first.started_at,
        duration_s=0.0,
    )
    chat.compare(*moduli(1, 2), call=2)
    text = chat.shown("[[call-3:/smallest]]")
    assert "modulus of zone 2: 20.0 mm, validity range: 0 mm to 15 mm" in text


def test_the_values_of_a_comparison_are_known_to_the_program(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    head = chat.show("[[call-2:/smallest]]").segments[0]
    assert head.compared == tuple(("call-1", path) for path in moduli(1, 2))


def test_a_long_comparison_is_calculated_once(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    chat.zones(0.012, 0.02)
    chat.compare(*moduli(1, 2))
    calls = []

    def counted(*arguments: Any) -> Any:
        calls.append(arguments)
        return logged_comparison(*arguments)

    monkeypatch.setattr(answer_references, "logged_comparison", counted)
    chat.shown("[[call-2:/smallest]].\n\n[[call-2:/largest]].")
    assert len(calls) == 1


def test_three_values_that_are_alike_are_all_named(chat: Chat) -> None:
    chat.zones(0.01200, 0.01201, 0.01202, 0.02, 0.02001, 0.02002)
    chat.compare(*moduli(1, 2, 3, 4, 5, 6))
    tie = f"; {ENGLISH.like_it}: modulus of zone"
    assert chat.shown("[[call-2:/smallest]]") == (
        "smallest of 6 compared values: modulus of zone 1 = 12.0 mm"
        f"{tie} 2 = 12.0 mm{tie} 3 = 12.0 mm"
    )
    assert chat.shown("[[call-2:/largest]]") == (
        "largest of 6 compared values: modulus of zone 6 = 20.0 mm"
        f"{tie} 5 = 20.0 mm{tie} 4 = 20.0 mm"
    )
    assert chat.shown("[[call-2:/ascending]]").count(ENGLISH.like_smaller) == 4


def test_a_value_can_be_like_a_smaller_one_that_is_not_its_neighbor(chat: Chat) -> None:
    zones = (
        Zone(zone=1, modulus_m=0.010, modulus_uncertainty_m=0.005),
        Zone(zone=2, modulus_m=0.011),
        Zone(zone=3, modulus_m=0.014),
    )
    chat.call_zones(Zones(zones=zones))
    record = chat.compare(*moduli(1, 2, 3))
    assert record.output is not None
    marks = [value["is_like_smaller"] for value in record.output.data["ascending"]]
    assert marks == [False, True, True]


def test_a_difference_as_large_as_the_uncertainties_is_a_tie(chat: Chat) -> None:
    for second_m, is_tie in ((0.75, True), (0.7500001, False)):
        zones = (
            Zone(zone=1, modulus_m=0.5, modulus_uncertainty_m=0.25),
            Zone(zone=2, modulus_m=second_m),
        )
        call = len(chat.log) + 1
        chat.call_zones(Zones(zones=zones), origins={"/zones": "entered"})
        record = chat.compare(*moduli(1, 2), call=call)
        assert record.output is not None
        assert (len(record.output.data["smallest"]) == 2) is is_tie


def test_parts_without_clear_numbers_are_refused(chat: Chat) -> None:
    zones = tuple(Zone(zone=1, modulus_m=x) for x in (0.01, 0.02))
    chat.call_zones(Zones(zones=zones))
    record = chat.compare(*moduli(1, 2))
    assert record.error is not None
    assert "without a clear number" in record.error.message


def test_a_record_about_an_unknown_call_is_rejected(chat: Chat) -> None:
    chat.zones(0.012, 0.02)
    record = chat.compare(*moduli(1, 2))
    assert logged_comparison([record], record) is None


def test_the_model_does_not_get_thousands_of_references(chat: Chat) -> None:
    chat.zones(*(0.001 * n for n in range(1, 2 * MAX_COMPARED + 4)))
    record = chat.compare(*moduli(1, 2))
    output = json.loads(reply_content(record, StandIns()))["output"]
    assert len(output["not_compared"]) == MAX_COMPARED
    assert f"not compared: {2 * MAX_COMPARED + 1} more" in chat.shown("[[call-2:/smallest]]")
