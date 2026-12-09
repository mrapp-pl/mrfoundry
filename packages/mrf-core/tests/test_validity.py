"""Tests for mrfoundry.core.validity: ranges, warnings and results (rule 11)."""

import math
import sys

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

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
