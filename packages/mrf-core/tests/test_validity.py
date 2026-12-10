"""Tests for mrfoundry.core.validity: ranges, warnings and results (rule 11)."""

import json
import math
import sys
from typing import NoReturn

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, ValidationError

from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    check_range,
    is_normal_positive,
)

UNIT_RANGE = ValidityRange(min=0.0, max=1.0, unit="m")


def test_range_rejects_non_si_unit() -> None:
    with pytest.raises(ValidationError, match="not an SI unit"):
        ValidityRange(min=0.0, max=1.0, unit="mm")


def test_range_rejects_reversed_bounds() -> None:
    with pytest.raises(ValidationError, match="greater than max"):
        ValidityRange(min=2.0, max=1.0, unit="m")


def test_range_rejects_nan_bound() -> None:
    with pytest.raises(ValidationError, match="NaN"):
        ValidityRange(min=math.nan, max=1.0, unit="m")


def test_range_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ValidityRange.model_validate({"min": 0.0, "max": 1.0, "unit": "m", "step": 0.1})


def test_open_range() -> None:
    open_range = ValidityRange(min=0.0, max=math.inf, unit="m")
    assert open_range.contains(1e300)
    assert not open_range.contains(-1e-300)


@given(value=st.floats(min_value=0.0, max_value=1.0))
def test_inside_gives_no_warning(value: float) -> None:
    assert UNIT_RANGE.check(value, quantity="length_m") is None
    result = check_range(value, unit="m", valid_range=UNIT_RANGE, quantity="length_m")
    assert result.value == value
    assert not result.has_warnings


@given(
    value=st.floats(allow_nan=False, allow_infinity=False).filter(
        lambda value: value < 0.0 or value > 1.0
    )
)
def test_outside_gives_warning(value: float) -> None:
    result = check_range(value, unit="m", valid_range=UNIT_RANGE, quantity="length_m")
    assert result.value == value
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == "length_m"
    assert warning.value == value
    assert warning.valid_range == UNIT_RANGE
    assert "outside the validity range" in warning.message


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_gives_warning(value: float) -> None:
    warning = UNIT_RANGE.check(value, quantity="length_m")
    assert warning is not None
    assert warning.code is WarningCode.NON_FINITE


def test_messages_name_the_unit() -> None:
    out = UNIT_RANGE.check(2.0, quantity="length_m")
    assert out is not None
    assert out.message == "length_m = 2.0 m is outside the validity range [0.0, 1.0] m"
    non_finite = UNIT_RANGE.check(math.inf, quantity="length_m")
    assert non_finite is not None
    assert non_finite.message == "length_m = inf m is not a finite number"


def test_messages_leave_out_the_dimensionless_unit() -> None:
    # "0.9 1" would read as 0.91 (issue #246).
    ratio_range = ValidityRange(min=1.0, max=math.inf, unit="1")
    out = ratio_range.check(0.9, quantity="margin")
    assert out is not None
    assert out.message == "margin = 0.9 is outside the validity range [1.0, inf]"
    non_finite = ratio_range.check(math.nan, quantity="margin")
    assert non_finite is not None
    assert non_finite.message == "margin = nan is not a finite number"


@pytest.mark.parametrize(
    ("valid_range", "text"),
    [
        (UNIT_RANGE, "[0.0, 1.0] m"),
        (ValidityRange(min=0.5, max=2.5, unit="1"), "[0.5, 2.5]"),
        (ValidityRange(min=1.0, max=math.inf, unit="1"), "[1.0, inf]"),
        (ValidityRange(min=-math.inf, max=1800.0, unit="K"), "[-inf, 1800.0] K"),
        (ValidityRange(min=0.0, max=math.inf, unit="W/(m2*K)"), "[0.0, inf] W/(m2*K)"),
    ],
    ids=["dimensional", "dimensionless", "dimensionless-open-max", "open-min", "open-max"],
)
def test_format_bounds(valid_range: ValidityRange, text: str) -> None:
    # The dimensionless unit "1" is left out, as in check (issues #246 and #509).
    assert valid_range.format_bounds() == text


def test_check_writes_the_range_with_format_bounds() -> None:
    for valid_range in (UNIT_RANGE, ValidityRange(min=1.0, max=math.inf, unit="1")):
        out = valid_range.check(-1.0, quantity="q")
        assert out is not None
        assert out.message.endswith(f"outside the validity range {valid_range.format_bounds()}")


def test_check_range_rejects_unit_mismatch() -> None:
    with pytest.raises(ValueError, match="does not match"):
        check_range(0.5, unit="s", valid_range=UNIT_RANGE, quantity="time_s")


def test_check_range_keeps_source_keys() -> None:
    result = check_range(
        0.5, unit="m", valid_range=UNIT_RANGE, quantity="length_m", source_keys=("Key2001",)
    )
    assert result.source_keys == ("Key2001",)
    assert result.unit == "m"


def test_result_rejects_non_si_unit() -> None:
    with pytest.raises(ValidationError, match="not an SI unit"):
        Result[float](value=1.0, unit="mm")


def test_result_is_immutable_and_derives_copies() -> None:
    result = Result[float](value=1.0, unit="m", source_keys=("A",))
    warning = RuleWarning(code=WarningCode.OUT_OF_RANGE, message="m", quantity="x")
    with_warning = result.with_warnings(warning)
    with_keys = with_warning.with_source_keys("B", "A", "B")
    assert result.warnings == ()
    assert with_warning.warnings == (warning,)
    assert with_keys.source_keys == ("A", "B")
    assert with_keys.warnings == (warning,)
    with pytest.raises(ValidationError):
        result.value = 2.0


def test_result_is_generic() -> None:
    result = Result[tuple[float, float]](value=(1.0, 2.0), unit="m")
    assert result.value == (1.0, 2.0)
    with pytest.raises(ValidationError):
        Result[float].model_validate({"value": "not a number", "unit": "m"})


def test_result_json_round_trip() -> None:
    result = check_range(2.0, unit="m", valid_range=UNIT_RANGE, quantity="length_m")
    restored = Result[float].model_validate_json(result.model_dump_json())
    assert restored == result


@pytest.mark.parametrize(
    "valid_range",
    [
        ValidityRange(min=1.0, max=math.inf, unit="1"),
        ValidityRange(min=-math.inf, max=1800.0, unit="K"),
        ValidityRange(min=-math.inf, max=math.inf, unit="m"),
    ],
    ids=["open-max", "open-min", "open-both"],
)
def test_open_range_json_round_trip(valid_range: ValidityRange) -> None:
    # Finding 2 of #247: an open side was written as null and could not be read back.
    text = valid_range.model_dump_json()
    assert "null" not in text
    assert ValidityRange.model_validate_json(text) == valid_range


def test_out_of_range_result_with_an_open_range_json_round_trip() -> None:
    open_range = ValidityRange(min=1.0, max=math.inf, unit="1")
    result = check_range(0.5, unit="1", valid_range=open_range, quantity="margin")
    assert result.warnings[0].valid_range == open_range
    restored = Result[float].model_validate_json(result.model_dump_json())
    assert restored == result


@pytest.mark.parametrize("value", [math.inf, -math.inf], ids=["inf", "-inf"])
def test_infinite_result_json_round_trip(value: float) -> None:
    result = check_range(value, unit="m", valid_range=UNIT_RANGE, quantity="length_m")
    restored = Result[float].model_validate_json(result.model_dump_json())
    assert restored == result
    assert restored.value == value
    assert restored.warnings[0].value == value


def test_nan_result_json_round_trip() -> None:
    # NaN stays NaN; it must not come back as None (warning value) or fail (result value).
    result = check_range(math.nan, unit="m", valid_range=UNIT_RANGE, quantity="length_m")
    restored = Result[float].model_validate_json(result.model_dump_json())
    assert math.isnan(restored.value)
    (warning,) = restored.warnings
    assert warning.code is WarningCode.NON_FINITE
    assert warning.value is not None
    assert math.isnan(warning.value)
    assert warning.valid_range == UNIT_RANGE
    assert warning.message == result.warnings[0].message


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf], ids=str)
def test_rule_warning_json_round_trip_keeps_a_non_finite_value(value: float) -> None:
    warning = RuleWarning(
        code=WarningCode.NON_FINITE,
        message="m",
        quantity="q",
        value=value,
        valid_range=ValidityRange(min=0.0, max=math.inf, unit="m"),
    )
    restored = RuleWarning.model_validate_json(warning.model_dump_json())
    assert restored.value is not None
    assert math.isnan(restored.value) if math.isnan(value) else restored.value == value
    assert restored.valid_range == warning.valid_range


def _reject_non_finite_constant(literal: str) -> NoReturn:
    raise ValueError(f"{literal} is not a JSON number")


@pytest.mark.parametrize(
    "model",
    [
        ValidityRange(min=-math.inf, max=math.inf, unit="m"),
        check_range(math.nan, unit="m", valid_range=UNIT_RANGE, quantity="length_m"),
        check_range(
            0.5,
            unit="1",
            valid_range=ValidityRange(min=1.0, max=math.inf, unit="1"),
            quantity="margin",
        ),
        Result[tuple[float, ...]](value=(math.nan, math.inf, -math.inf), unit="m"),
    ],
    ids=["open-range", "nan-result", "open-range-result", "tuple-result"],
)
def test_json_dump_is_strict_json(model: BaseModel) -> None:
    # RFC 8259 has no NaN or Infinity literals; the project reader rejects them as damage
    # (mrf-project archive.py), so the dump writes non-finite floats as strings instead.
    text = model.model_dump_json()
    json.loads(text, parse_constant=_reject_non_finite_constant)
    assert "null" not in text


def test_tuple_result_json_round_trip_keeps_non_finite_values() -> None:
    result = Result[tuple[float, ...]](value=(math.nan, math.inf, -math.inf), unit="m")
    restored = Result[tuple[float, ...]].model_validate_json(result.model_dump_json())
    nan, inf, minus_inf = restored.value
    assert math.isnan(nan)
    assert (inf, minus_inf) == (math.inf, -math.inf)


@pytest.mark.parametrize(
    ("text", "bound"),
    [
        ('{"min": "-Infinity", "max": 1.0, "unit": "m"}', -math.inf),
        ('{"min": 0.0, "max": "Infinity", "unit": "m"}', math.inf),
    ],
    ids=["-Infinity", "Infinity"],
)
def test_range_reads_an_open_side_written_as_a_json_string(text: str, bound: float) -> None:
    valid_range = ValidityRange.model_validate_json(text)
    assert bound in (valid_range.min, valid_range.max)


def test_range_reads_an_open_side_written_as_a_json_constant() -> None:
    # A dump made with ser_json_inf_nan="constants" (or by another writer) still loads.
    valid_range = ValidityRange.model_validate_json('{"min": -Infinity, "max": 1, "unit": "m"}')
    assert valid_range.min == -math.inf


@pytest.mark.parametrize(
    "text",
    [
        '{"min": "NaN", "max": 1.0, "unit": "m"}',
        '{"min": NaN, "max": 1.0, "unit": "m"}',
    ],
    ids=["string", "constant"],
)
def test_range_rejects_a_nan_bound_in_json(text: str) -> None:
    with pytest.raises(ValidationError, match="NaN"):
        ValidityRange.model_validate_json(text)


@pytest.mark.parametrize(
    "bound", ['"inf"', '"infinity"', '"1e999"', '" Infinity"', '["Infinity"]', '{"a": 1}']
)
def test_range_accepts_only_the_serializer_spelling_of_infinity_in_json(bound: str) -> None:
    with pytest.raises(ValidationError, match="must be a number"):
        ValidityRange.model_validate_json(f'{{"min": 0.0, "max": {bound}, "unit": "m"}}')


@pytest.mark.parametrize("bound", ["Infinity", "-Infinity", "NaN"])
def test_range_rejects_the_serializer_strings_outside_json(bound: str) -> None:
    # Only model_validate_json reads the strings back; Python input must be a number.
    with pytest.raises(ValidationError, match="must be a number"):
        ValidityRange.model_validate({"min": 0.0, "max": bound, "unit": "m"})


def test_python_json_mode_dump_is_unchanged() -> None:
    # Only model_dump_json changes; model_dump(mode="json") keeps the float values.
    warning = UNIT_RANGE.check(math.inf, quantity="length_m")
    assert warning is not None
    dumped = warning.model_dump(mode="json")
    assert dumped["value"] == math.inf
    assert dumped["valid_range"] == {"min": 0.0, "max": 1.0, "unit": "m"}


@pytest.mark.parametrize(
    "bound", [True, False, "0.5", "inf", b"0.5"], ids=["true", "false", "str", "str-inf", "bytes"]
)
@pytest.mark.parametrize("side", ["min", "max"])
def test_range_rejects_bool_and_string_bounds(side: str, bound: object) -> None:
    # Finding 5 of #247: a TOML true or "0.5" was coerced to a float bound.
    data: dict[str, object] = {"min": 0.0, "max": 1.0, "unit": "m", side: bound}
    with pytest.raises(ValidationError, match="must be a number"):
        ValidityRange.model_validate(data)


def test_range_rejects_bool_and_string_bounds_in_json() -> None:
    with pytest.raises(ValidationError, match="must be a number"):
        ValidityRange.model_validate_json('{"min": "0.0", "max": 1.0, "unit": "m"}')
    with pytest.raises(ValidationError, match="must be a number"):
        ValidityRange.model_validate_json('{"min": 0.0, "max": true, "unit": "m"}')


def test_range_accepts_int_bounds() -> None:
    valid_range = ValidityRange.model_validate({"min": 0, "max": 2, "unit": "m"})
    assert valid_range == ValidityRange(min=0.0, max=2.0, unit="m")
    assert isinstance(valid_range.min, float)
    assert isinstance(valid_range.max, float)


def test_with_warnings_validates_the_warnings() -> None:
    # Finding 10 of #247: model_copy(update=...) let anything through.
    result = Result[float](value=1.0, unit="m")
    with pytest.raises(ValidationError):
        result.with_warnings("not a warning")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        result.with_warnings(5)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "key",
    [5, None, "", "has space", "a,b", "TODO(source)", "{key}"],
    ids=["int", "none", "empty", "space", "comma", "todo", "braces"],
)
def test_with_source_keys_validates_the_keys(key: object) -> None:
    result = Result[float](value=1.0, unit="m")
    with pytest.raises(ValidationError):
        result.with_source_keys(key)  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["TODO(source)", "", "has space"], ids=["todo", "empty", "space"])
def test_result_rejects_invalid_source_keys(key: str) -> None:
    with pytest.raises(ValidationError):
        Result[float](value=1.0, unit="m", source_keys=(key,))


def test_result_accepts_profile_source_keys() -> None:
    # Profile entries are cited as profile:<id>@r<revision>#<entry id> (ADR 0017).
    key = "profile:foundry_a@r3#pour_time"
    assert Result[float](value=1.0, unit="m", source_keys=(key,)).source_keys == (key,)


def test_source_key_pattern_matches_the_constants_pattern() -> None:
    # validity.py cannot import constants.py (which imports it), so the pattern is repeated.
    from mrfoundry.core import validity
    from mrfoundry.core.constants import BIBTEX_KEY_PATTERN

    assert validity._SOURCE_KEY_PATTERN == BIBTEX_KEY_PATTERN


def test_derived_copies_keep_the_generic_type() -> None:
    result = Result[float](value=1.0, unit="m")
    warning = RuleWarning(code=WarningCode.OUT_OF_RANGE, message="m", quantity="x")
    assert type(result.with_warnings(warning)) is Result[float]
    assert type(result.with_source_keys("A")) is Result[float]


@pytest.mark.parametrize(
    ("code", "value"),
    [
        (WarningCode.INGATE_VELOCITY_EXCEEDED, "ingate_velocity_exceeded"),
        (WarningCode.UNVERIFIED_THRESHOLD, "unverified_threshold"),
        (WarningCode.NO_VELOCITY_REDUCER, "no_velocity_reducer"),
        (WarningCode.FILTER_FREE_FALL, "filter_free_fall"),
        (WarningCode.FILTER_REQUIRES_SPRUE_CHOKE, "filter_requires_sprue_choke"),
        (WarningCode.SERIES_RUNNER_SPLIT, "series_runner_split"),
    ],
)
def test_gating_warning_codes_keep_their_adr_0016_names(code: WarningCode, value: str) -> None:
    # ADR 0016 names these codes; results and reports will carry the strings unchanged.
    assert code.value == value
    assert WarningCode(value) is code


@pytest.mark.parametrize(
    "value",
    [sys.float_info.min, 1e-300, 1.0, 1e300, sys.float_info.max],
)
def test_positive_normal_floats_are_normal_positive(value: float) -> None:
    assert is_normal_positive(value)


@pytest.mark.parametrize(
    "value",
    [
        math.nextafter(sys.float_info.min, 0.0),  # the largest subnormal float
        1e-310,
        math.ulp(0.0),  # the smallest subnormal float, 5e-324
        0.0,
        -0.0,
        -sys.float_info.min,
        -1.0,
        math.inf,
        -math.inf,
        math.nan,
    ],
)
def test_subnormal_zero_negative_and_non_finite_floats_are_not_normal_positive(
    value: float,
) -> None:
    assert not is_normal_positive(value)


@pytest.mark.parametrize(
    ("unit", "suffix"), [("m", " m"), ("W/(m2*K)", " W/(m2*K)"), ("1", "")], ids=str
)
def test_unit_suffix_leaves_out_the_dimensionless_unit(unit: str, suffix: str) -> None:
    assert ValidityRange(min=0.0, max=1.0, unit=unit).unit_suffix() == suffix
