"""Tests for mrfoundry.assistant.shown_text."""

import pytest

from mrfoundry.assistant.shown_text import UNREADABLE, shown_text


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("plain 40.2 mm", "plain 40.2 mm"),
        ("40\u00a0mm and 1\u202f234", "40 mm and 1 234"),
        ("**40.2** mm, `7` s", "40.2 mm, 7 s"),
        ("\u22125", "-5"),
        ("cm\u00b2 m\u207b\u00b3", "cm^2 m^-3"),
        ("10\u207b\u00b3", "10^-3"),
        ("cm<sup>2</sup>", "cm^2"),
        ("&#52;&#48;&nbsp;mm", "40 mm"),
        ("$40.2\\,\\text{mm}$", "40.2 mm"),
        ("$1.5 \\times 10^{-3}$", "1.5 x 10^-3"),
        ("$20^\\circ$C", "20°C"),
        ("20 \u2103", "20 °C"),
        ("1\u00bd", "1 1/2"),
        ("\u00bd", "1/2"),
        ("\uff14\uff10 \U0001d7d2\U0001d7ce", "40 40"),
        ("CO\u2082", "CO2"),
        ("15 \u339c", "15 mm"),
        ("s\u0301rednica", "\u015brednica"),
        ("line<br>next", "line\nnext"),
    ],
)
def test_plain_form(source: str, expected: str) -> None:
    assert shown_text(source).text == expected


@pytest.mark.parametrize(
    "source",
    [
        "4**0** mm",  # shown as 40, written as 4 and 0
        "4\u200b0 mm",  # a zero-width space
        "4&#8203;0 mm",
        "4\u0336 mm",  # struck out
        "\u0664\u0660 mm",  # Arabic-Indic digits
        "\u2463 mm",  # a circled number
        "\u202e04\u202c mm",  # shown from right to left
        "10\u2082",  # a digit with a subscript
        "\u56db mm",  # a CJK number
    ],
)
def test_a_digit_that_cannot_be_read_is_marked(source: str) -> None:
    assert UNREADABLE in shown_text(source).text


def test_every_character_knows_its_place() -> None:
    source = "is **4&nbsp;020**\u00a0cm\u00b2"
    shown = shown_text(source)
    start = shown.text.index("4 020")
    assert source[slice(*shown.source_span(start, start + 5))] == "4&nbsp;020"
    unit = shown.text.index("cm^2")
    assert source[slice(*shown.source_span(unit, unit + 4))] == "cm\u00b2"
