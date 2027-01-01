"""The call log: one immutable record per tool call, kept without losing a digit."""

import contextlib
import json
import math
import tracemalloc
from collections import deque
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum, StrEnum
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from mrfoundry.assistant import call_log
from mrfoundry.assistant.call_log import (
    MAX_NESTING,
    CallLog,
    LoggedData,
    LoggedWarning,
    NumberSpec,
    ToolCallRecord,
    ToolError,
)
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode

STARTED_AT = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=UTC)
MODULUS_RANGE = ValidityRange(min=0.0, max=0.5, unit="m")


def _inputs() -> LoggedData:
    return LoggedData(
        number_specs=(NumberSpec(path="/spacing_m", unit="m", origin="argument"),),
        data={"project": "part.mrcast", "spacing_m": 0.1 + 0.2},
    )


def _output() -> LoggedData:
    return LoggedData(
        number_specs=(
            NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=MODULUS_RANGE),
            NumberSpec(path="/zones/0/volume_m3", unit="m3", origin="computed"),
            NumberSpec(path="/zones/1/volume_m3", unit="m3", origin="computed"),
            NumberSpec(path="/zone_count", unit="1", origin="computed"),
        ),
        data={
            "modulus_m": 1 / 3,
            "zones": [{"volume_m3": 1e-300}, {"volume_m3": 5e-324}],
            "zone_count": 2,
            "is_closed": True,
            "name": None,
        },
    )


def _append(log: CallLog, **changes: Any) -> ToolCallRecord:
    arguments: dict[str, Any] = {
        "tool_name": "modulus",
        "tool_version": "1",
        "inputs": _inputs(),
        "output": _output(),
        "started_at": STARTED_AT,
        "duration_s": 0.25,
    }
    return log.append(**(arguments | changes))


# --- LoggedData: every number has a unit --------------------------------------------------


def test_numbers_carry_value_unit_and_range() -> None:
    numbers = {number.path: number for number in _output().numbers()}
    assert numbers["/modulus_m"].value == 1 / 3
    assert numbers["/modulus_m"].unit == "m"
    assert numbers["/modulus_m"].valid_range == MODULUS_RANGE
    assert numbers["/zones/1/volume_m3"].value == 5e-324
    assert numbers["/zones/1/volume_m3"].valid_range is None
    assert numbers["/modulus_m"].origin == "computed"
    assert type(numbers["/zone_count"].value) is int


def test_number_without_a_unit_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"/b/0.*no unit"):
        LoggedData(
            number_specs=(NumberSpec(path="/a", unit="m", origin="computed"),),
            data={"a": 1.0, "b": [2.0]},
        )


def test_number_needs_a_known_origin() -> None:
    with pytest.raises(ValidationError, match="origin"):
        NumberSpec(path="/a", unit="m")  # type: ignore[call-arg]
    with pytest.raises(ValidationError, match="origin"):
        NumberSpec(path="/a", unit="m", origin="model")  # type: ignore[arg-type]


@pytest.mark.parametrize("origin", ["computed", "entered"])
def test_number_in_the_inputs_is_always_an_argument(origin: Any) -> None:
    spec = NumberSpec(path="/a", unit="m", origin=origin)
    with pytest.raises(ValidationError, match="argument"):
        _append(CallLog(), inputs=LoggedData(number_specs=(spec,), data={"a": 1.0}))


@pytest.mark.parametrize("origin", ["computed", "entered", "argument"])
def test_origin_of_an_output_survives_the_round_trip(origin: Any) -> None:
    log = CallLog()
    spec = NumberSpec(path="/a", unit="m", origin=origin)
    _append(log, output=LoggedData(number_specs=(spec,), data={"a": 1.0}))
    (record,) = CallLog.from_json(log.to_json()).records
    assert record.output is not None
    assert record.output.numbers()[0].origin == origin


def test_true_is_not_a_number() -> None:
    assert LoggedData(data={"ok": True}).numbers() == ()
    with pytest.raises(ValidationError, match="/ok"):
        LoggedData(
            number_specs=(NumberSpec(path="/ok", unit="1", origin="computed"),), data={"ok": True}
        )


def test_number_in_a_text_or_a_key_is_not_a_logged_number() -> None:
    assert LoggedData(data={"4711": "the riser is 80 mm high"}).numbers() == ()


@pytest.mark.parametrize("path", ["/missing", "/name", "a", "", "b/a", "/a~2", "/a~", "/a/"])
def test_spec_that_points_at_no_number_is_refused(path: str) -> None:
    with pytest.raises(ValidationError):
        LoggedData(
            number_specs=(
                NumberSpec(path="/a", unit="m", origin="computed"),
                NumberSpec(path=path, unit="m", origin="computed"),
            ),
            data={"a": 1.0, "name": "x"},
        )


def test_two_specs_for_one_number_are_refused() -> None:
    spec = NumberSpec(path="/a", unit="m", origin="computed")
    with pytest.raises(ValidationError, match="more than one"):
        LoggedData(
            number_specs=(spec, NumberSpec(path="/a", unit="s", origin="computed")), data={"a": 1.0}
        )


def test_keys_are_escaped_as_in_a_json_pointer() -> None:
    logged = LoggedData(
        number_specs=(NumberSpec(path="/a~1b~0c", unit="m", origin="computed"),),
        data={"a/b~c": 1.0},
    )
    assert logged.numbers()[0].value == 1.0


@pytest.mark.parametrize("unit", ["mm", "degC", "", "min"])
def test_only_si_units(unit: str) -> None:
    with pytest.raises(ValidationError):
        NumberSpec(path="/a", unit=unit, origin="computed")


def test_range_in_another_unit_is_refused() -> None:
    with pytest.raises(ValidationError, match="unit"):
        NumberSpec(path="/a", unit="s", origin="computed", valid_range=MODULUS_RANGE)


@pytest.mark.parametrize(
    "value", [np.float32(0.1), np.int64(1), np.array([1.0]), object(), {"a"}, b"a", 1j]
)
def test_value_that_json_would_change_is_refused(value: object) -> None:
    with pytest.raises(ValidationError, match="which JSON cannot keep"):
        LoggedData(
            number_specs=(NumberSpec(path="/a", unit="m", origin="computed"),), data={"a": value}
        )


def test_key_that_is_not_a_text_is_refused() -> None:
    with pytest.raises(ValidationError, match="a key must be a text"):
        LoggedData(data={"a": {1: "x"}})


def test_integer_too_long_to_be_written_is_refused() -> None:
    with pytest.raises(ValidationError, match="digits"):
        LoggedData(
            number_specs=(NumberSpec(path="/a", unit="1", origin="computed"),), data={"a": 10**5000}
        )


def test_text_nan_is_a_number_only_in_json() -> None:
    with pytest.raises(ValidationError, match="no number"):
        LoggedData(
            number_specs=(NumberSpec(path="/a", unit="m", origin="computed"),), data={"a": "NaN"}
        )
    with pytest.raises(ValidationError):
        LoggedWarning(code="c", message="m", value="NaN")  # type: ignore[arg-type]


def test_key_of_a_text_enum_has_the_path_of_its_text() -> None:
    class Key(str, Enum):  # noqa: UP042 - str() of a StrEnum member is its text already
        MODULUS = "modulus_m"

    logged = LoggedData(
        number_specs=(NumberSpec(path="/modulus_m", unit="m", origin="computed"),),
        data={Key.MODULUS: 1.0},
    )
    assert logged.numbers()[0].value == 1.0


def test_key_given_twice_is_refused() -> None:
    class Twice(dict[str, object]):
        def items(self) -> Any:
            return [("a", 1.0), ("a", "80")]

    with pytest.raises(ValidationError, match="twice"):
        LoggedData(number_specs=(NumberSpec(path="/a", unit="m", origin="computed"),), data=Twice())


@pytest.mark.parametrize(("value", "inside"), [(0.5, True), (0.6, False), (math.nan, False)])
def test_number_tells_whether_it_is_in_its_range(value: float, inside: bool) -> None:
    spec = NumberSpec(path="/a", unit="m", origin="computed", valid_range=MODULUS_RANGE)
    assert LoggedData(number_specs=(spec,), data={"a": value}).numbers()[0].in_valid_range is inside


def test_range_that_skipped_its_validation_is_refused() -> None:
    with pytest.raises(ValidationError, match="NaN"):
        NumberSpec(
            path="/a",
            unit="m",
            origin="computed",
            valid_range=MODULUS_RANGE.model_copy(update={"max": math.nan}),
        )


def test_number_without_a_range_is_neither_in_nor_out() -> None:
    spec = NumberSpec(path="/a", unit="m", origin="computed")
    assert LoggedData(number_specs=(spec,), data={"a": 1.0}).numbers()[0].in_valid_range is None


def test_subclasses_are_stored_as_the_plain_types() -> None:
    class Kind(StrEnum):
        OPEN = "open"

    logged = LoggedData(
        number_specs=(NumberSpec(path="/x", unit="m", origin="computed"),),
        data={"kind": Kind.OPEN, "x": np.float64(0.1)},
    )
    assert type(logged.data["kind"]) is str
    assert type(logged.data["x"]) is float


def test_text_that_is_not_utf8_is_refused() -> None:
    with pytest.raises(ValidationError, match="UTF-8"):
        LoggedData(data={"name": "\ud800"})
    with pytest.raises(ValidationError, match="UTF-8"):
        LoggedData(data={"\ud800": "name"})


def test_too_deep_nesting_is_refused() -> None:
    nested: object = "x"
    for _ in range(MAX_NESTING + 1):
        nested = [nested]
    with pytest.raises(ValidationError, match="nested"):
        LoggedData(data={"a": nested})


def test_deepest_nesting_survives_the_round_trip() -> None:
    nested: object = "x"
    for _ in range(MAX_NESTING - 1):
        nested = [nested]
    log = CallLog()
    _append(log, output=LoggedData(data={"a": nested}))
    assert CallLog.from_json(log.to_json()).records == log.records


# --- immutability -------------------------------------------------------------------------


def test_record_cannot_be_changed() -> None:
    record = _append(CallLog())
    assert record.output is not None
    data: Any = record.output.data
    with pytest.raises(ValidationError):
        record.tool_name = "other"
    with pytest.raises(TypeError):
        data["modulus_m"] = 0.0
    with pytest.raises(TypeError):
        data["zones"][0]["volume_m3"] = 0.0
    with pytest.raises(AttributeError):
        data["zones"].append({})


def test_record_does_not_follow_the_callers_objects() -> None:
    zones = [{"volume_m3": 1.0}]
    source = {"zones": zones}
    logged = LoggedData(
        number_specs=(NumberSpec(path="/zones/0/volume_m3", unit="m3", origin="computed"),),
        data=source,
    )
    zones[0]["volume_m3"] = 2.0
    source.clear()
    assert logged.numbers()[0].value == 1.0


def test_data_that_skipped_the_validation_is_checked_by_the_log() -> None:
    log = CallLog()
    with pytest.raises(ValidationError, match="no unit"):
        _append(log, output=LoggedData(data={}).model_copy(update={"data": {"x": 80.0}}))
    with pytest.raises(ValidationError, match="not an SI unit"):
        _append(
            log,
            output=LoggedData.model_construct(
                number_specs=(
                    NumberSpec.model_construct(
                        path="/x", unit="mm", origin="computed", valid_range=None
                    ),
                ),
                data={"x": 80.0},
            ),
        )
    data = {"x": 1.0}
    record = _append(
        log,
        output=LoggedData.model_construct(
            number_specs=(NumberSpec(path="/x", unit="m", origin="computed"),), data=data
        ),
    )
    data["x"] = 2.0
    assert record.output is not None
    assert record.output.numbers()[0].value == 1.0


def test_log_only_grows() -> None:
    log = CallLog()
    first = _append(log)
    before = log.records
    second = _append(log)
    assert before == (first,)
    assert log.records == (first, second)
    assert len(log) == 2
    assert isinstance(log.records, tuple)
    assert not any(hasattr(log, name) for name in ("pop", "remove", "clear", "__setitem__"))


# --- records ------------------------------------------------------------------------------


def test_ids_are_unique_and_found() -> None:
    log = CallLog()
    first, second = _append(log), _append(log)
    assert (first.call_id, second.call_id) == ("call-1", "call-2")
    assert log.get("call-2") is second
    with pytest.raises(KeyError):
        log.get("call-3")


def test_failed_call_keeps_the_message_and_the_warnings() -> None:
    warning = LoggedWarning(code="c", message="m")
    record = _append(
        CallLog(),
        output=None,
        error=ToolError(type="ValueError", message="gate_level_m is NaN"),
        warnings=(warning,),
    )
    assert record.output is None
    assert record.error == ToolError(type="ValueError", message="gate_level_m is NaN")
    assert record.warnings == (warning,)


@pytest.mark.parametrize(
    "changes",
    [
        {"output": None},
        {"error": ToolError(type="ValueError", message="x")},
        {"inputs": None},
        {"tool_version": None},
        {"tool_version": ""},
        {"tool_version": None, "output": None, "error": ToolError(type="E", message="x")},
    ],
)
def test_record_has_an_output_or_an_error(changes: dict[str, Any]) -> None:
    log = CallLog()
    with pytest.raises(ValidationError):
        _append(log, **changes)
    assert len(log) == 0


def test_refused_call_is_logged_without_inputs() -> None:
    record = _append(
        CallLog(),
        tool_name="no_such_tool",
        tool_version=None,
        inputs=None,
        output=None,
        error=ToolError(type="UnknownToolError", message="no tool named no_such_tool"),
    )
    assert record.inputs is None


@pytest.mark.parametrize("name", ["", "bad\udcff"])
def test_failed_call_is_logged_whatever_its_texts_hold(name: str) -> None:
    log = CallLog()
    record = _append(
        log,
        tool_name=name,
        tool_version=None,
        inputs=None,
        output=None,
        error=ToolError(type="E", message="cannot read bad\udcff.mrcast"),
    )
    assert record.error is not None
    assert record.error.message == r"cannot read bad\udcff.mrcast"
    assert CallLog.from_json(log.to_json()).records == log.records


@pytest.mark.parametrize("keys", [("TODO(source)",), ("a b",), ("",), "abc2020", (1,)])
def test_only_source_keys_that_a_result_accepts(keys: Any) -> None:
    with pytest.raises(ValidationError):
        _append(CallLog(), source_keys=keys)


def test_source_keys_are_kept_in_order() -> None:
    record = _append(CallLog(), source_keys=deque(["b2020", "a2020"]))
    assert record.source_keys == ("b2020", "a2020")


def test_time_is_stored_in_utc() -> None:
    local = STARTED_AT.astimezone(timezone(timedelta(hours=1, seconds=1)))
    record = _append(CallLog(), started_at=local)
    assert record.started_at == STARTED_AT
    assert record.started_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize("started_at", [datetime(2026, 1, 2), 0, "0", None])
def test_time_without_a_zone_is_refused(started_at: object) -> None:
    with pytest.raises(ValidationError):
        _append(CallLog(), started_at=started_at)


@pytest.mark.parametrize("text", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"])
def test_time_that_utc_cannot_hold_is_refused(text: str) -> None:
    with pytest.raises(ValidationError, match="UTC"):
        _append(CallLog(), started_at=datetime.fromisoformat(text))


@pytest.mark.parametrize("duration_s", [-1.0, math.nan, math.inf, True, "1", 2**53 + 1])
def test_impossible_duration_is_refused(duration_s: object) -> None:
    with pytest.raises(ValidationError):
        _append(CallLog(), duration_s=duration_s)


def test_rule_warning_is_taken_over_unchanged() -> None:
    rule_warning = MODULUS_RANGE.check(0.7, quantity="modulus_m")
    assert rule_warning is not None
    logged = LoggedWarning.from_rule_warning(rule_warning)
    assert logged.code == "out_of_range"
    assert logged.message == rule_warning.message
    assert logged.quantity == "modulus_m"
    assert logged.value == 0.7
    assert logged.unit == "m"
    assert logged.valid_range == MODULUS_RANGE


def test_warning_without_a_range_has_no_unit() -> None:
    logged = LoggedWarning.from_rule_warning(
        RuleWarning(code=WarningCode.NON_FINITE, message="m", quantity="q", value=math.nan)
    )
    assert logged.unit is None
    assert logged.value is not None
    assert math.isnan(logged.value)


@pytest.mark.parametrize(
    "fields",
    [
        {"unit": "s", "valid_range": MODULUS_RANGE},
        {"unit": None, "valid_range": MODULUS_RANGE},
        {"unit": "mm"},
        {"value": 2**53 + 1},
        {"value": np.int64(2**53 + 1)},
        {"unit": "m", "valid_range": MODULUS_RANGE.model_copy(update={"max": math.nan})},
        {"value": 10**400},
        {"value": Decimal("0.12345678901234567890123")},
        {"value": Fraction(1, 3)},
        {"value": np.bool_(True)},
        {"value": True},
        {"code": ""},
        {"code": "\udcff"},
        {"message": ""},
    ],
)
def test_wrong_warning_is_refused(fields: dict[str, Any]) -> None:
    arguments: dict[str, Any] = {"code": "c", "message": "m", "value": 1.0}
    with pytest.raises(ValidationError):
        LoggedWarning(**(arguments | fields))


# --- JSON ---------------------------------------------------------------------------------


def test_round_trip_of_a_whole_log() -> None:
    log = CallLog()
    _append(log, warnings=(LoggedWarning(code="c", message="ż 模", value=0.1, unit="m"),))
    _append(log, output=None, error=ToolError(type="E", message=""), source_keys=("key2020",))
    text = log.to_json()
    read = CallLog.from_json(text)
    assert read.records == log.records
    assert read.to_json() == text
    assert _append(read).call_id == "call-3"


def test_json_is_strict() -> None:
    log = CallLog()
    _append(
        log,
        output=LoggedData(
            number_specs=tuple(
                NumberSpec(path=f"/x/{i}", unit="m", origin="computed") for i in range(3)
            ),
            data={"x": [math.inf, -math.inf, math.nan], "text": "NaN"},
        ),
        warnings=(
            LoggedWarning(
                code="c",
                message="m",
                value=math.nan,
                valid_range=ValidityRange(min=0.0, max=math.inf, unit="m"),
                unit="m",
            ),
        ),
    )

    def refuse(literal: str) -> None:
        raise AssertionError(literal)

    text = log.to_json()
    json.loads(text, parse_constant=refuse)
    (record,) = CallLog.from_json(text).records
    assert record.output is not None
    positive, negative, nan = (number.value for number in record.output.numbers())
    assert (positive, negative) == (math.inf, -math.inf)
    assert math.isnan(nan)
    assert record.output.data["text"] == "NaN"
    (warning,) = record.warnings
    assert warning.value is not None
    assert math.isnan(warning.value)
    assert warning.valid_range == ValidityRange(min=0.0, max=math.inf, unit="m")
    assert CallLog.from_json(text).to_json() == text


@given(
    st.lists(
        st.one_of(
            st.floats(allow_nan=False),
            st.integers(),
            st.integers(min_value=-(10**400), max_value=10**400),
        ),
        max_size=20,
    ),
    st.text(st.characters(exclude_categories=["Cs"])),
)
def test_no_digit_is_lost(values: list[float | int], text: str) -> None:
    log = CallLog()
    _append(
        log,
        output=LoggedData(
            number_specs=tuple(
                NumberSpec(path=f"/x/{i}", unit="m", origin="computed") for i in range(len(values))
            ),
            data={"x": values, "text": text},
        ),
        warnings=tuple(
            LoggedWarning(code="c", message="m", value=v) for v in values if isinstance(v, float)
        ),
    )
    (record,) = CallLog.from_json(log.to_json()).records
    assert record.output is not None
    read = [number.value for number in record.output.numbers()]
    assert [(type(v), repr(v)) for v in read] == [(type(v), repr(v)) for v in values]
    assert record.output.data["text"] == text
    assert [repr(w.value) for w in record.warnings] == [
        repr(v) for v in values if isinstance(v, float)
    ]


def _edited(edit: str) -> str:
    log = CallLog()
    _append(log)
    _append(log)
    document = json.loads(log.to_json())
    records = document["records"]
    match edit:
        case "record removed":
            del records[0]
        case "records swapped":
            records.reverse()
        case "id repeated":
            records[1]["call_id"] = "call-1"
        case "unknown field":
            records[0]["note"] = "x"
        case "unknown field in a number":
            records[0]["output"]["number_specs"][0]["note"] = "x"
        case "origin removed":
            del records[0]["output"]["number_specs"][0]["origin"]
        case "argument called computed":
            records[0]["inputs"]["number_specs"][0]["origin"] = "computed"
        case "nested too deeply":
            nested: object = "x"
            for _ in range(MAX_NESTING):
                nested = [nested]
            records[0]["output"]["data"]["name"] = nested
        case "unit removed":
            del records[0]["output"]["number_specs"][0]
        case "newer schema":
            document["schema_version"] += 1
        case "another format":
            document["format"] = "x"
        case "text as a number":
            records[0]["output"]["data"]["modulus_m"] = "0.3"
        case "time as a number":
            records[0]["started_at"] = 0
        case "range as a text":
            records[0]["output"]["number_specs"][0]["valid_range"]["max"] = "0.5"
    return json.dumps(document)


@pytest.mark.parametrize(
    "edit",
    [
        "record removed",
        "records swapped",
        "id repeated",
        "unknown field",
        "unknown field in a number",
        "origin removed",
        "argument called computed",
        "nested too deeply",
        "unit removed",
        "newer schema",
        "another format",
        "text as a number",
        "time as a number",
        "range as a text",
    ],
)
def test_damaged_log_is_refused(edit: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - the message depends on the damage
        CallLog.from_json(_edited(edit))


def test_edit_helper_changes_nothing_by_itself() -> None:
    assert len(CallLog.from_json(_edited("nothing"))) == 2


@pytest.mark.parametrize("text", ["", "[]", "{", '{"records": NaN}', "[" * 100_000])
def test_text_that_is_not_a_log_is_refused(text: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - the message depends on the text
        CallLog.from_json(text)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('"modulus_m":0.', '"modulus_m":9.0,"modulus_m":0.', "twice"),
        ('"duration_s":', '"duration_s":9.0,"duration_s":', "twice"),
        ('"volume_m3":1e-300', '"volume_m3":1e999', "too large"),
        ('"volume_m3":1e-300', '"volume_m3":1.0E-999', "too small"),
        ('"volume_m3":1e-300', '"volume_m3":NaN', "not JSON"),
        ('"max":0.5', '"max":9007199254740993', "more digits"),
    ],
)
def test_json_that_would_be_read_as_something_else_is_refused(
    old: str, new: str, message: str
) -> None:
    log = CallLog()
    _append(log)
    text = log.to_json()
    assert text.count(old) == 1
    with pytest.raises(ValueError, match=message):
        CallLog.from_json(text.replace(old, new))


def test_too_long_log_is_refused() -> None:
    log = CallLog()
    _append(log)
    text = log.to_json()
    assert len(CallLog.from_json(text, max_characters=len(text))) == 1
    with pytest.raises(ValueError, match="longer than"):
        CallLog.from_json(text, max_characters=len(text) - 1)


@pytest.mark.parametrize(
    "inputs",
    [
        {"number_specs": [], "data": {"k" * 20_000: [1] * 20_000}},
        {"number_specs": [], "data": {"k" * 20_000: [None] * 20_000}},
        {"number_specs": [{}] * 20_000, "data": {}},
    ],
    ids=["numbers", "nulls", "specs"],
)
def test_small_file_does_not_fill_the_memory(inputs: dict[str, Any]) -> None:
    # Every one of 20000 paths would hold the long key: 400 MB for a file of 0.1 MB.
    log = CallLog()
    _append(log)
    document = json.loads(log.to_json())
    document["records"][0]["inputs"] = inputs
    text = json.dumps(document)
    limit_bytes = 200 * len(text)
    tracemalloc.start()
    try:
        with contextlib.suppress(ValueError):
            CallLog.from_json(text)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak_bytes < limit_bytes


def test_texts_under_a_long_key_are_read_without_writing_their_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Time would grow with the length of the key times the number of texts.
    log = CallLog()
    _append(log, inputs=LoggedData(data={}), output=LoggedData(data={"k": ["NaN"] * 10}))
    text = log.to_json()
    monkeypatch.setattr(call_log, "_path", None)
    assert CallLog.from_json(text).records == log.records


def test_only_the_first_wrong_source_key_is_reported() -> None:
    with pytest.raises(ValidationError) as raised:
        _append(CallLog(), source_keys=(1, 1, 1))
    assert raised.value.error_count() == 1


def test_only_the_first_wrong_record_is_reported() -> None:
    document = {"format": "mrfoundry-call-log", "schema_version": 1, "records": [{}] * 100}
    with pytest.raises(ValidationError) as raised:
        CallLog.from_json(json.dumps(document))
    assert {error["loc"][1] for error in raised.value.errors()} == {0}
