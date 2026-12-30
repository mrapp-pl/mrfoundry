"""Tests of the texts of a value outside its limit (issues #1765, #1997 and #2990)."""

import math
from decimal import Decimal

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from mrfoundry.core.limit_text import (
    at_least_text,
    distinct_texts,
    outside_limit_texts,
    percent_above_limit_text,
    value_text,
)


@pytest.mark.parametrize(
    ("value", "limit", "texts"),
    [
        (3.0, 4.0, ("3.00", "4")),
        (3.994, 4.0, ("3.99", "4")),
        (3.996, 4.0, ("3.996", "4")),
        (3.99996, 4.0, ("3.99996", "4")),
        # Six digits put this limit below the value, so digits of the value cannot help.
        (4.0000001, 4.0000049, ("4.00", "4.000005")),
    ],
)
def test_a_value_below_gets_digits_only_where_the_usual_ones_hide_it(
    value: float, limit: float, texts: tuple[str, str]
) -> None:
    assert outside_limit_texts(value, limit, side="below", value_spec=".2f") == texts


@pytest.mark.parametrize(
    ("value", "limit", "texts"),
    [
        (0.0002, 4.0, ("0.0002", "4")),
        (0.00346, 4.0, ("0.00346", "4")),
        (0.000123456, 4.0, ("0.000123", "4")),
        (1e-300, 4.0, ("1e-300", "4")),
        (0.00346, 0.004, ("0.00346", "0.004")),
        # Three digits would write the value above this limit, or as this limit.
        (0.003456, 0.003458, ("0.003456", "0.003458")),
        (0.001, 0.00100000049, ("0.001", "0.0010000005")),
        (0.005, 4.0, ("0.01", "4")),
        (0.0, 4.0, ("0.00", "4")),
    ],
)
def test_a_value_that_is_not_zero_never_reads_as_zero(
    value: float, limit: float, texts: tuple[str, str]
) -> None:
    # Issue #1997.
    assert outside_limit_texts(value, limit, side="below", value_spec=".2f") == texts


def test_a_negative_value_above_its_limit_never_reads_as_zero() -> None:
    assert outside_limit_texts(-0.0002, -1.0, side="above", value_spec=".2f") == ("-0.0002", "-1")


def test_a_value_above_a_limit_of_zero_gets_only_the_decimals_it_needs() -> None:
    # Two decimals read 0.00, the limit itself; the third is the first that reads above it.
    assert outside_limit_texts(0.00346, 0.0, side="above", value_spec=".2f") == ("0.003", "0")


def test_a_value_above_its_limit_with_significant_digits() -> None:
    assert outside_limit_texts(0.05, 0.04, side="above") == ("0.05", "0.04")
    assert outside_limit_texts(0.04000004, 0.04, side="above") == ("0.04000004", "0.04")
    assert outside_limit_texts(0.12345691, 0.12345678, side="above") == ("0.123457", "0.1234568")


def test_a_limit_in_full_is_written_with_all_its_digits() -> None:
    texts = outside_limit_texts(
        4.0000001, 4.0000049, side="below", value_spec=".2f", limit_in_full=True
    )
    assert texts == ("4.00", "4.0000049")


@pytest.mark.parametrize("value", [4.0, 4.001, 5.0, math.nan, math.inf])
def test_a_value_that_is_not_outside_keeps_the_usual_texts(value: float) -> None:
    texts = outside_limit_texts(value, 4.0, side="below", value_spec=".2f")
    assert texts == (f"{value:.2f}", "4")


@pytest.mark.parametrize("spec", ["", "g", ".2%", "+.2f", ".2e"])
def test_a_spec_that_cannot_be_extended_is_rejected(spec: str) -> None:
    with pytest.raises(ValueError, match="format spec"):
        outside_limit_texts(3.0, 4.0, side="below", value_spec=spec)


@given(
    value=st.floats(min_value=1e-9, max_value=1e9),
    limit=st.floats(min_value=1e-9, max_value=1e9),
    spec=st.sampled_from([".2f", ".6g"]),
    in_full=st.booleans(),
)
@example(value=4.0, limit=math.nextafter(4.0, 0.0), spec=".6g", in_full=False)
@example(value=4.0, limit=math.nextafter(4.0, 5.0), spec=".2f", in_full=True)
@example(value=0.3, limit=math.nextafter(0.3, 0.0), spec=".2f", in_full=False)
@example(value=0.0002, limit=4.0, spec=".2f", in_full=False)
@example(value=0.001, limit=math.nextafter(0.001, 1.0), spec=".2f", in_full=False)
def test_the_texts_are_in_the_order_of_the_numbers(
    value: float, limit: float, spec: str, in_full: bool
) -> None:
    assume(value != limit)
    side = "above" if value > limit else "below"
    value_text, limit_text = outside_limit_texts(
        value,
        limit,
        side=side,  # type: ignore[arg-type]
        value_spec=spec,
        limit_spec=spec,
        limit_in_full=in_full,
    )
    assert (Decimal(value_text) > Decimal(limit_text)) == (value > limit)
    assert Decimal(value_text) != Decimal(limit_text)
    assert Decimal(value_text) != 0
    # The usual text stays wherever it already reads outside the usual text of the limit and
    # does not write the value as zero.
    usual = f"{value:{spec}}", f"{limit:{spec}}"
    if Decimal(usual[0]) != Decimal(usual[1]) and Decimal(usual[0]) != 0:
        assert (value_text, limit_text) == usual


@pytest.mark.parametrize(
    ("fraction", "limit", "text"),
    [
        (0.25, 0.01, "25.0%"),
        (0.0106, 0.01, "1.1%"),
        (0.0104, 0.01, "1.04%"),
        (-0.3004, 0.3, "-30.04%"),
        (0.01, 0.01, "1.0%"),
        (0.002, 0.01, "0.2%"),
        (math.nan, 0.01, "nan%"),
    ],
)
def test_a_percentage_gets_decimals_only_just_above_its_limit(
    fraction: float, limit: float, text: str
) -> None:
    assert percent_above_limit_text(fraction, limit) == text


def test_a_percentage_can_carry_its_sign() -> None:
    assert percent_above_limit_text(0.3004, 0.3, sign="+") == "+30.04%"
    assert percent_above_limit_text(-0.3004, 0.3, sign="+") == "-30.04%"


@pytest.mark.parametrize("limit", [0.01, 0.08, 0.3])
def test_the_smallest_fraction_above_the_limit_reads_above_it(limit: float) -> None:
    text = percent_above_limit_text(math.nextafter(limit, 1.0), limit)
    assert Decimal(text.rstrip("%")) > 100 * Decimal(repr(limit))


@pytest.mark.parametrize(
    ("values", "texts"),
    [
        ((0.07000000074505806, 0.05), ("0.07", "0.05")),
        ((0.655694276244002, 0.5), ("0.655694", "0.5")),
        ((0.5000004, 0.5), ("0.5000004", "0.5")),  # six digits would write 0.5 twice
        ((1.0, 1.0, 0.99999999), ("1", "1", "0.99999999")),
        ((-0.00001234, 0.0), ("-0.00001234", "0")),  # no exponent
        ((0.1 + 0.2,), ("0.3",)),
        # The larger one gets an exponent, and with six digits both would be the same number.
        ((1e15, 999999999999999.0), ("1e+15", "999999999999999")),
        ((0.1 + 0.2, 0.3), ("0.30000000000000004", "0.29999999999999999")),
    ],
)
def test_compared_numbers_have_as_many_digits_as_they_need(
    values: tuple[float, ...], texts: tuple[str, ...]
) -> None:
    assert distinct_texts(*values) == texts


@pytest.mark.parametrize(
    ("minimum", "text"),
    [(0.0025, "0.0025"), (0.0337107401, "0.0337108"), (1234561.0, "1234570"), (1e-7, "0.0000001")],
)
def test_a_minimum_is_rounded_up(minimum: float, text: str) -> None:
    assert at_least_text(minimum) == text


@pytest.mark.parametrize(
    ("values", "text"),
    [
        ((1.0,), "1.0"),  # as Python writes it
        ((1e-05,), "1e-05"),
        ((25.123000000000005,), "25.123"),
        ((0.1 + 0.2,), "0.3"),
        ((0.6000004, 0.6), "0.6000004"),  # six digits would write the limit
        ((0.1 + 0.2, 0.3), "0.30000000000000004"),
        ((2.4051251060766923, 0.4, math.inf), "2.40513"),
        ((math.nan, 0.0, 1.0), "nan"),
        ((math.inf, 0.0, 1.0), "inf"),
    ],
)
def test_a_value_has_no_needless_digits(values: tuple[float, ...], text: str) -> None:
    assert value_text(*values) == text


@given(st.floats(-1e6, 1e6), st.integers(-5, 5))
def test_a_value_reads_on_its_side_of_a_limit_with_all_digits(limit: float, steps: int) -> None:
    value = limit
    for _ in range(abs(steps)):
        value = math.nextafter(value, math.copysign(math.inf, steps))
    text = Decimal(value_text(value, limit))
    assert (value < limit) == (text < Decimal(repr(limit)))
    assert (value > limit) == (text > Decimal(repr(limit)))


@given(st.lists(st.floats(-1e6, 1e6), min_size=2, max_size=3), st.integers(1, 5))
def test_compared_numbers_read_in_their_order(values: list[float], steps: int) -> None:
    near = values[0]
    for _ in range(steps):
        near = math.nextafter(near, math.inf)
    numbers = [*values, near]
    texts = [Decimal(text) for text in distinct_texts(*numbers)]
    for one, one_text in zip(numbers, texts, strict=True):
        for other, other_text in zip(numbers, texts, strict=True):
            assert (one < other) == (one_text < other_text)
