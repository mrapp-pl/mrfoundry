"""Tests for mrfoundry.core.tables. The points are arbitrary numbers, not material data."""

import math

import pytest
from pydantic import ValidationError

from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import WarningCode


def table() -> PiecewiseLinearTable:
    return PiecewiseLinearTable.from_points(
        (300.0, 400.0, 600.0), (10.0, 20.0, 0.0), x_unit="K", y_unit="W/(m*K)"
    )


def test_points_are_returned_exactly() -> None:
    t = table()
    assert [t.evaluate(x) for x in t.x] == list(t.y)


def test_values_between_points_are_linear() -> None:
    t = table()
    assert t.evaluate(350.0) == pytest.approx(15.0)
    assert t.evaluate(500.0) == pytest.approx(10.0)
    assert t.evaluate(450.0) == pytest.approx(15.0)


def test_no_extrapolation() -> None:
    t = table()
    assert t.evaluate(299.999) is None
    assert t.evaluate(600.001) is None
    assert t.evaluate(math.nan) is None


def test_out_of_table_result_has_no_value_and_a_warning() -> None:
    result = table().evaluate_result(700.0, quantity="thermal_conductivity_w_per_m_k")
    assert result.value is None
    assert result.unit == "W/(m*K)"
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.max) == (300.0, 600.0)
    assert "not extrapolated" in warning.message
    assert warning.message.startswith(
        "thermal_conductivity_w_per_m_k is tabulated only for [300.0, 600.0] K; "
    )


def test_nan_query_is_a_non_finite_warning() -> None:
    result = table().evaluate_result(math.nan, quantity="q")
    assert result.value is None
    assert result.warnings[0].code is WarningCode.NON_FINITE


def test_inside_table_result_has_no_warning() -> None:
    result = table().evaluate_result(400.0, quantity="q")
    assert result.value == 20.0
    assert not result.has_warnings


def test_covers() -> None:
    t = table()
    assert t.covers(300.0, 600.0)
    assert t.covers(350.0, 360.0)
    assert not t.covers(250.0, 400.0)
    assert not t.covers(400.0, 650.0)


@pytest.mark.parametrize(
    ("x", "y", "message"),
    [
        ((300.0,), (1.0,), "at least 2"),
        ((300.0, 300.0), (1.0, 2.0), "strictly increasing"),
        ((400.0, 300.0), (1.0, 2.0), "strictly increasing"),
        ((300.0, 400.0), (1.0,), "at least 2"),
        ((300.0, 400.0, 500.0), (1.0, 2.0), "3 points but y has 2"),
        ((300.0, math.inf), (1.0, 2.0), "not a finite number"),
        ((300.0, 400.0), (1.0, math.nan), "not a finite number"),
    ],
)
def test_invalid_tables_are_rejected(
    x: tuple[float, ...], y: tuple[float, ...], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        PiecewiseLinearTable.from_points(x, y, x_unit="K", y_unit="1")


def test_units_must_be_si() -> None:
    with pytest.raises(ValidationError, match="not an SI unit"):
        PiecewiseLinearTable.from_points((1.0, 2.0), (1.0, 2.0), x_unit="degC", y_unit="1")
