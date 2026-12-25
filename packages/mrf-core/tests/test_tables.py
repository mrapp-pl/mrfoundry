"""Tests for mrfoundry.core.tables. The points are arbitrary numbers, not material data."""

import math
from decimal import Decimal
from fractions import Fraction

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
    assert (warning.valid_range.unit, warning.value) == ("K", 700.0)
    assert "not extrapolated" in warning.message
    assert warning.message == (
        "thermal_conductivity_w_per_m_k is tabulated only for [300.0, 600.0] K; "
        "700.0 K is outside the table and it is not extrapolated"
    )


def test_dimensionless_table_message_leaves_out_the_unit() -> None:
    # The range and the value both leave out the dimensionless unit "1" (issue #509).
    t = PiecewiseLinearTable.from_points((0.0, 1.0), (5.0, 7.0), x_unit="1", y_unit="m")
    (warning,) = t.evaluate_result(2.0, quantity="q").warnings
    assert warning.message == (
        "q is tabulated only for [0.0, 1.0]; 2.0 is outside the table and it is not extrapolated"
    )
    (non_finite,) = t.evaluate_result(math.nan, quantity="q").warnings
    assert non_finite.message == (
        "q is tabulated only for [0.0, 1.0]; nan is outside the table and it is not extrapolated"
    )


def test_nan_query_is_a_non_finite_warning() -> None:
    result = table().evaluate_result(math.nan, quantity="q")
    assert result.value is None
    assert result.warnings[0].code is WarningCode.NON_FINITE


def test_an_overflowing_interpolation_is_a_non_finite_warning() -> None:
    # Finite points far apart can interpolate to inf (y1 - y0 overflows); the result
    # must not carry it silently (Result docstring, #569).
    wide = PiecewiseLinearTable(x=(0.0, 1.0), y=(-1.0e308, 1.0e308), x_unit="K", y_unit="W/(m*K)")
    result = wide.evaluate_result(0.5, quantity="q")
    assert result.value is not None
    assert not math.isfinite(result.value)
    assert result.unit == "W/(m*K)"
    (warning,) = result.warnings
    assert warning.code is WarningCode.NON_FINITE
    assert warning.quantity == "q"
    assert warning.value == result.value
    assert warning.message == (
        "q interpolated at 0.5 K is inf, not a finite number: the table values are too far "
        "apart to interpolate"
    )


def test_a_point_of_a_table_with_far_apart_values_is_returned_exactly() -> None:
    # y1 - y0 overflows to inf, and inf * 0 would be NaN; at a point nothing is interpolated.
    wide = PiecewiseLinearTable(x=(0.0, 1.0), y=(-1.0e308, 1.0e308), x_unit="K", y_unit="W/(m*K)")
    for at, value in zip(wide.x, wide.y, strict=True):
        result = wide.evaluate_result(at, quantity="q")
        assert result.value == value
        assert not result.has_warnings


def test_inside_table_result_has_no_warning() -> None:
    result = table().evaluate_result(400.0, quantity="q")
    assert (result.value, result.unit) == (20.0, "W/(m*K)")
    assert not result.has_warnings


def test_covers() -> None:
    t = table()
    assert t.covers(300.0, 600.0)
    assert t.covers(350.0, 360.0)
    assert t.covers(350.0, 350.0)  # one abscissa is an interval too
    assert not t.covers(360.0, 350.0)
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


# Bit identity (#712): the values below were printed with float.hex() on main before the
# overflow and strict-point fixes. Every table whose consecutive differences are finite
# must keep giving exactly these values; materials, profiles, gating charts and the
# golden files rely on them.
ORDINARY_TABLES: list[tuple[tuple[float, ...], tuple[float, ...], list[tuple[float, str]]]] = [
    (
        (300.0, 400.0, 600.0),
        (10.0, 20.0, 0.0),
        [
            (300.0, "0x1.4000000000000p+3"),
            (333.3, "0x1.aa8f5c28f5c2ap+3"),
            (350.0, "0x1.e000000000000p+3"),
            (399.9, "0x1.3fd70a3d70a3dp+4"),
            (450.0, "0x1.e000000000000p+3"),
            (500.0, "0x1.4000000000000p+3"),
            (599.0, "0x1.9999999999a00p-4"),
        ],
    ),
    (
        (293.15, 773.15, 1173.15, 1573.15),
        (0.72, 0.61, 0.53, 0.47),
        [
            (293.15, "0x1.70a3d70a3d70ap-1"),
            (300.0, "0x1.6fd6159280117p-1"),
            (500.0, "0x1.585e9e1b089a0p-1"),
            (1000.0, "0x1.21172ef0ae536p-1"),
            (1200.0, "0x1.0d4c447c30d31p-1"),
            (1500.0, "0x1.ec840e1719f80p-2"),
        ],
    ),
    (
        (10.0, 100.0),
        (5.0, 14.0),
        [
            (10.0, "0x1.4000000000000p+2"),
            (11.0, "0x1.4666666666666p+2"),
            (37.3, "0x1.eeb851eb851ecp+2"),
            (99.99, "0x1.bff7ced916872p+3"),
        ],
    ),
    (
        (1.0, 1e300),
        (1.0, 1e300),
        [
            (2.0, "0x1.0000000000000p+1"),
            (12345.678, "0x1.81cd6c8b43958p+13"),
            (1e7, "0x1.312d000000000p+23"),
        ],
    ),
    (
        (-3.5, 0.1, 0.2, 7.0),
        (-1e-3, 2.5e6, -7.25, 1e-9),
        [
            (-3.5, "-0x1.0624dd2f1a9fcp-10"),
            (-1.0, "0x1.a7daf1c5dc0bep+20"),
            (0.0, "0x1.28b2dc71b88c2p+21"),
            (0.15, "0x1.312cc60000001p+20"),
            (3.3, "-0x1.f8f0f0eff6514p+1"),
            (6.999, "-0x1.177dd31d4b000p-10"),
        ],
    ),
    (
        (1e-12, 3e-12),
        (1.0 / 3.0, 2.0 / 3.0),
        [
            (1e-12, "0x1.5555555555555p-2"),
            (1.5e-12, "0x1.aaaaaaaaaaaaap-2"),
            (2.9e-12, "0x1.4ccccccccccccp-1"),
        ],
    ),
]


@pytest.mark.parametrize(("x", "y", "expected"), ORDINARY_TABLES)
def test_ordinary_tables_are_bit_identical(
    x: tuple[float, ...], y: tuple[float, ...], expected: list[tuple[float, str]]
) -> None:
    t = PiecewiseLinearTable.from_points(x, y, x_unit="K", y_unit="1")
    for at, value in expected:
        assert t.evaluate(at) == float.fromhex(value), at
        result = t.evaluate_result(at, quantity="q")
        assert result.value == float.fromhex(value), at
        assert not result.has_warnings


@pytest.mark.parametrize(
    ("x", "message"),
    [
        ((-1.0e308, 1.0e308), "points 0 and 1 are too far apart"),
        ((-1.5e308, -1.0e308, 1.0e308, 1.5e308), "points 1 and 2 are too far apart"),
        ((-1.0e300, 1.7976931348623157e308), "points 0 and 1"),
    ],
)
def test_x_points_whose_difference_overflows_are_rejected(
    x: tuple[float, ...], message: str
) -> None:
    # x1 - x0 overflowed to inf, so (at - x0) / (x1 - x0) was 0 and evaluate returned y0
    # with no warning (#712). Such a table is rejected instead.
    with pytest.raises(ValidationError, match=message):
        PiecewiseLinearTable.from_points(x, (0.0,) * len(x), x_unit="K", y_unit="1")


def test_far_apart_x_points_with_finite_differences_interpolate() -> None:
    # Each consecutive difference is finite (the whole span is not): the table is valid
    # and interpolates without a warning.
    t = PiecewiseLinearTable.from_points(
        (-1.7e308, 0.0, 1.7e308), (0.0, 1.0, 2.0), x_unit="K", y_unit="1"
    )
    result = t.evaluate_result(-0.85e308, quantity="q")
    assert result.value == 0.5
    assert not result.has_warnings
    assert t.evaluate(0.85e308) == 1.5


def test_an_overflowing_y_product_with_a_finite_exact_value_is_a_non_finite_warning() -> None:
    # The exact value at 1e299 is about 1e299, but the partial product
    # (y1 - y0) * (at - x0) overflows (#707). The table keeps the plain formula, so every
    # other value stays bit-identical, and reports the overflow with a warning (#712).
    chart = PiecewiseLinearTable.from_points((1.0, 1e300), (1.0, 1e300), x_unit="kg", y_unit="s")
    result = chart.evaluate_result(1e299, quantity="pour_time_s")
    assert result.value == math.inf
    (warning,) = result.warnings
    assert warning.code is WarningCode.NON_FINITE


def _exact(t: PiecewiseLinearTable, at: float) -> Fraction:
    """The exact interpolated value at ``at``, in rational arithmetic (the test's oracle)."""
    index = next(i for i in range(1, len(t.x)) if at <= t.x[i])
    x0, x1 = Fraction(t.x[index - 1]), Fraction(t.x[index])
    y0, y1 = Fraction(t.y[index - 1]), Fraction(t.y[index])
    return y0 + (y1 - y0) * (Fraction(at) - x0) / (x1 - x0)


def test_the_issue_example_with_an_underflowing_product_interpolates() -> None:
    # (y1 - y0) * (at - x0) = 1e-300 * 5e-301 underflowed to 0, so evaluate returned a
    # silent 0.0 where the exact value is 5e-301 (#941).
    t = PiecewiseLinearTable.from_points((0.0, 1e-300), (0.0, 1e-300), x_unit="m", y_unit="m")
    assert t.evaluate(5e-301) == 5e-301
    result = t.evaluate_result(5e-301, quantity="q")
    assert result.value == 5e-301
    assert not result.has_warnings


@pytest.mark.parametrize(
    ("x", "y", "at"),
    [
        ((0.0, 1e-300), (1e-300, 0.0), 5e-301),
        ((0.0, 1e-300), (-1e-300, 1e-300), 2.5e-301),
        ((1e-300, 3e-300), (0.0, -1e-300), 2e-300),
        ((0.0, 1e-300, 2e-300), (0.0, 1e-300, 3e-300), 1.5e-300),
        ((-2.0e-300, -1.0e-300), (0.25, 0.25 + 2.0e-300), -1.5e-300),
    ],
)
def test_an_underflowing_product_uses_the_scaled_step(
    x: tuple[float, ...], y: tuple[float, ...], at: float
) -> None:
    # The product underflows to zero from two nonzero factors; the scaled form
    # (y1 - y0) * ((at - x0) / (x1 - x0)) gives the value within one unit in the last place.
    t = PiecewiseLinearTable.from_points(x, y, x_unit="m", y_unit="m")
    exact = _exact(t, at)
    value = t.evaluate(at)
    assert value is not None
    assert abs(Fraction(value) - exact) <= Fraction(math.ulp(float(exact)))
    result = t.evaluate_result(at, quantity="q")
    assert result.value == value
    assert not result.has_warnings


@pytest.mark.parametrize(
    ("x", "y", "at"),
    [
        ((0.0, 1.0), (0.0, 1e-320), 1e-10),
        ((0.0, 1.0), (0.0, -1e-320), 1e-10),
        ((0.0, 1.0), (1.0, 1.0 + 2.0**-52), 1e-310),
        ((0.0, 1e300), (0.0, 0.25), 5e-324),
    ],
)
def test_a_step_below_the_smallest_float_is_y0_within_one_ulp(
    x: tuple[float, ...], y: tuple[float, ...], at: float
) -> None:
    # The scaled step underflows too. The exact step is then smaller than the smallest
    # subnormal, so y0 is the exact value rounded to within one unit in the last place, not
    # a wrong result, and it carries no warning. It is also the value the old formula gave.
    t = PiecewiseLinearTable.from_points(x, y, x_unit="m", y_unit="m")
    x0, x1 = x
    y0, y1 = y
    value = t.evaluate(at)
    assert value is not None
    assert math.copysign(1.0, value) == math.copysign(1.0, y0 + (y1 - y0) * (at - x0) / (x1 - x0))
    assert value == y0 + (y1 - y0) * (at - x0) / (x1 - x0) == y0
    assert abs(Fraction(value) - _exact(t, at)) < Fraction(math.ulp(y0))
    assert not t.evaluate_result(at, quantity="q").has_warnings


@pytest.mark.parametrize(
    ("x", "y"),
    [
        ((True, 2.0), (1.0, 2.0)),
        ((1.0, "2"), (1.0, 2.0)),
        ((1.0, 2.0), ("1e0", 2.0)),
        ((1.0, 2.0), (1.0, False)),
        ((1.0, 2.0), (1.0, None)),
        ((1.0, b"2"), (1.0, 2.0)),
        ((1.0, 2.0), (1.0, Decimal("2"))),
        ((1.0, 2.0), (1.0, Fraction(2))),
    ],
)
def test_points_must_be_int_or_float(x: tuple[object, ...], y: tuple[object, ...]) -> None:
    # A bool or a string was coerced to a float (#712); like ValidityRange and Constant,
    # the table accepts only int and float points.
    with pytest.raises(ValidationError, match="must be a number"):
        PiecewiseLinearTable(x=x, y=y, x_unit="K", y_unit="1")  # type: ignore[arg-type]


def test_int_points_and_other_sequences_are_accepted() -> None:
    t = PiecewiseLinearTable(x=[1, 2], y=(3, 4.5), x_unit="K", y_unit="1")  # type: ignore[arg-type]
    assert t.x == (1.0, 2.0)
    assert t.y == (3.0, 4.5)
    assert all(type(value) is float for value in t.x + t.y)
    generated = PiecewiseLinearTable(
        x=(v for v in (1.0, 2.0)),  # type: ignore[arg-type]
        y=(v for v in (3.0, 4.0)),  # type: ignore[arg-type]
        x_unit="K",
        y_unit="1",
    )
    assert generated.y == (3.0, 4.0)


def test_strict_points_reject_a_mapping_and_a_string() -> None:
    with pytest.raises(ValidationError):
        PiecewiseLinearTable(x="12", y=(1.0, 2.0), x_unit="K", y_unit="1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        PiecewiseLinearTable(x={1.0: 1, 2.0: 2}, y=(1.0, 2.0), x_unit="K", y_unit="1")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "points",
    [b"\x01\x02", bytearray(b"\x01\x02"), memoryview(b"\x01\x02")],
    ids=["bytes", "bytearray", "memoryview"],
)
def test_strict_points_reject_a_byte_buffer(points: object) -> None:
    # Iterating over a byte buffer gives its bytes as ints; they are not points.
    with pytest.raises(ValidationError, match="points must be a sequence of numbers"):
        PiecewiseLinearTable(x=points, y=(1.0, 2.0), x_unit="K", y_unit="1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="points must be a sequence of numbers"):
        PiecewiseLinearTable(x=(1.0, 2.0), y=points, x_unit="K", y_unit="1")  # type: ignore[arg-type]
