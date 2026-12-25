"""Tests for the digits of positions in model coordinates and of a value next to its limit."""

import math

import pytest

from mrfoundry.core.units import format_significant
from mrfoundry.report.digits import level_digits, pair_digits


@pytest.mark.parametrize(
    ("levels", "height", "min_digits", "digits"),
    [
        ((250.0, 40.0, 0.0), 40.0, 4, (5, 4, 4)),
        ((250.0, 40.0, 0.0), 40.0, 6, (6, 6, 6)),
        ((1234567.75, -1234567.75), 40.0, 4, (9, 9)),
        ((1234567.75, -1234567.75), 40.0, 6, (9, 9)),
        # A height a rounding residue below 100 counts as 100.
        ((1234567.75,), 99.99999999, 4, (8,)),
        ((1e14,), 1e-3, 4, (17,)),
        ((math.inf, math.nan, 1.0), 40.0, 4, (4, 4, 4)),
        ((), 40.0, 4, ()),
    ],
)
def test_level_digits_follow_the_height(
    levels: tuple[float, ...], height: float, min_digits: int, digits: tuple[int, ...]
) -> None:
    assert level_digits(levels, height, min_digits=min_digits) == digits


def test_level_digits_tell_levels_one_step_of_the_height_apart() -> None:
    # A height of 100 is shown in steps of 0.1. Both levels round to 1000.8.
    levels = (1000.75, 1000.8499999999999)
    assert len({format_significant(level, 5) for level in levels}) == 1
    digits = level_digits(levels, 100.0)
    texts = [format_significant(level, count) for level, count in zip(levels, digits, strict=True)]
    assert texts[0] != texts[1]
    # Closer than a step, two levels may read the same.
    assert level_digits((1000.21, 1000.22), 100.0) == (5, 5)


@pytest.mark.parametrize(
    ("value", "limit", "min_digits", "digits"),
    [
        (1.000004, 1.0, 6, 7),
        (1.000004, 1.0, 4, 7),
        (1.0, 1.000004, 6, 7),
        (0.5, 1.0, 6, 6),
        (1.0, 1.0, 6, 6),
        (1.23456789, 1.23456789, 4, 4),
        (math.nextafter(1.0, 2.0), 1.0, 6, 17),
        (math.nextafter(0.3, 1.0), 0.3, 6, 17),
    ],
)
def test_pair_digits_tell_a_value_from_its_limit(
    value: float, limit: float, min_digits: int, digits: int
) -> None:
    assert pair_digits(value, limit, min_digits=min_digits) == digits
    texts = [format_significant(number, digits) for number in (value, limit)]
    assert (texts[0] == texts[1]) is (value == limit)
