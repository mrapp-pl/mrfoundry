"""Tests of the TOML text of one value; the numbers and the source keys are fictitious."""

import math
import tomllib

import pytest

from mrfoundry.app.toml_text import toml_value
from mrfoundry.workflow import SourcedValue


def _read_back(value: object) -> object:
    return tomllib.loads(f"value = {toml_value(value)}")["value"]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (True, "true"),
        (False, "false"),
        (2, "2"),
        (10**22, "1" + "0" * 22),
        (2.0, "2.0"),
        (-0.0, "-0.0"),
        (0.1 + 0.2, "0.30000000000000004"),
        (5e-324, "5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e+308"),
        ('a"b\\c', '"a\\"b\\\\c"'),
        ("a\x00\n\x7fb", '"a\\u0000\\n\\u007fb"'),
        ("Żółć \u2028", '"Żółć \u2028"'),
        ((), "[]"),
        ([(0.0, 1.0), (2, 3)], "[[0.0, 1.0], [2, 3]]"),
        (("a", "b"), '["a", "b"]'),
    ],
)
def test_the_text_of_a_value(value: object, text: str) -> None:
    assert toml_value(value) == text


def test_every_character_reads_back() -> None:
    text = "".join(map(chr, range(0x100))) + "\u2028\ufeff\U0001f600"
    assert _read_back(text) == text


@pytest.mark.parametrize("number", [math.inf, -math.inf, math.nan])
def test_a_number_that_is_not_finite_is_left_to_the_reader(number: float) -> None:
    assert repr(_read_back(number)) == repr(number)


def test_half_of_a_surrogate_pair_is_left_to_the_encoding() -> None:
    assert toml_value("a\ud800") == '"a\ud800"'


def test_a_sourced_value_is_an_inline_table() -> None:
    text = toml_value(SourcedValue(0.5, ("FakeA2000", 'b"c')))
    assert text == '{ value = 0.5, source_keys = ["FakeA2000", "b\\"c"] }'
    assert toml_value(SourcedValue(2, ())) == "{ value = 2, source_keys = [] }"


@pytest.mark.parametrize("value", [None, {"a": 1}, b"a", [None]])
def test_a_type_without_a_form_is_refused(value: object) -> None:
    with pytest.raises(TypeError, match="has no place in the input file"):
        toml_value(value)
