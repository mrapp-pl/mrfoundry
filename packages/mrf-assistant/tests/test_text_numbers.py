"""Tests for mrfoundry.assistant.text_numbers. The Polish texts are test data."""

from fractions import Fraction

import pytest

from mrfoundry.assistant.shown_text import shown_text
from mrfoundry.assistant.text_numbers import (
    AnswerLanguage,
    NumberKind,
    TextNumber,
    names_with_digits,
    read_numbers,
)


def read(text: str, language: AnswerLanguage = "en", names: str = "") -> tuple[TextNumber, ...]:
    return read_numbers(
        shown_text(text).text, language=language, known_names=names_with_digits(names)
    )


def values(text: str, language: AnswerLanguage = "en") -> list[Fraction | None]:
    return [n.value for n in read(text, language) if n.kind is NumberKind.VALUE]


def kinds(text: str, language: AnswerLanguage = "en", names: str = "") -> list[str]:
    return [n.kind.value for n in read(text, language, names)]


@pytest.mark.parametrize(
    ("text", "language", "value", "half_step", "digits"),
    [
        ("1234.5 mm", "en", "1234.5", "0.05", 5),
        ("1,234.5 mm", "en", "1234.5", "0.05", 5),
        ("1,234 mm", "en", "1234", "0.5", 4),
        ("1,234 mm", "pl", "1.234", "0.0005", 4),
        ("1.234 mm", "en", "1.234", "0.0005", 4),
        ("12,5 mm", "en", "12.5", "0.05", 3),
        ("12.5 mm", "pl", "12.5", "0.05", 3),
        ("0,125 m", "en", "0.125", "0.0005", 3),
        ("0.125 m", "pl", "0.125", "0.0005", 3),
        ("1 234,5 mm", "pl", "1234.5", "0.05", 5),
        ("1\u00a0234,5 mm", "pl", "1234.5", "0.05", 5),
        ("1\u202f234\u202f567 mm", "pl", "1234567", "0.5", 7),
        ("1.234,5 mm", "pl", "1234.5", "0.05", 5),
        (".5 mm", "en", "0.5", "0.05", 1),
        ("-5 mm", "en", "-5", "0.5", 1),
        ("\u22125 mm", "en", "-5", "0.5", 1),
        ("minus 5 mm", "en", "-5", "0.5", 1),
        ("1.20e-3 m", "en", "0.0012", "0.000005", 3),
        ("1.2\u00b710\u207b\u00b3 m", "en", "0.0012", "0.00005", 2),
        ("1,2 \u00d7 10^3 kg", "pl", "1200", "50", 2),
        ("1.2 thousand kg", "en", "1200", "50", 2),
        ("1,2 tys. kg", "pl", "1200", "50", 2),
        ("1200 kg", "en", "1200", "0.5", 4),
        ("40-mm", "en", "40", "0.5", 2),
        ("twenty-five millimeters", "en", "25", "0.5", 2),
        ("one hundred and five kg", "en", "105", "0.5", 3),
        ("three hundred twenty-five kg", "en", "325", "0.5", 3),
        ("four point two five mm", "en", "4.25", "0.005", 3),
        ("two and a half minutes", "en", "2.5", "0", 1),
        ("dwadzie\u015bcia pi\u0119\u0107 milimetr\u00f3w", "pl", "25", "0.5", 2),
        ("sto pi\u0119\u0107 kg", "pl", "105", "0.5", 3),
        ("cztery przecinek pi\u0119\u0107 mm", "pl", "4.5", "0.05", 2),
        ("dwa i p\u00f3\u0142 minuty", "pl", "2.5", "0", 1),
        ("pi\u0119\u0107 tysi\u0119cy sto kg", "pl", "5100", "0.5", 4),
        ("2 min 30 s", "en", "150", "0.5", 3),
        ("3/4 inch", "en", "0.75", "0", 1),
        ("1\u00bd inch", "en", "1.5", "0", 1),
    ],
)
def test_one_value(
    text: str, language: AnswerLanguage, value: str, half_step: str, digits: int
) -> None:
    (number,) = read(text, language)
    assert number.kind is NumberKind.VALUE
    assert number.value == Fraction(value)
    assert number.half_step == Fraction(half_step)
    assert number.significant_digits == digits
    assert number.unit is not None


@pytest.mark.parametrize(
    "text",
    ["4 to 8 mm", "4-8 mm", "4\u20138 mm", "4 \u2013 8 mm", "between 4 and 8 mm", "4, 8 mm"],
)
def test_the_numbers_of_a_range_share_the_unit(text: str) -> None:
    first, second = read(text)
    assert (first.value, second.value) == (4, 8)
    assert first.unit == second.unit
    assert first.unit is not None


def test_the_dimensions_of_a_box_share_the_unit() -> None:
    for text in ("100 x 50 x 20 mm", "100x50x20 mm", "100 \u00d7 50 \u00d7 20 mm"):
        numbers = read(text)
        assert [n.value for n in numbers] == [100, 50, 20]
        assert all(n.unit is not None for n in numbers)


@pytest.mark.parametrize(
    "text",
    [
        "M8",
        "40x",
        "1.2.3",
        "1'234",
        "4**0** mm",
        "4\u200b0 mm",
        "\u0664\u0660 mm",
        "4O mm",
        "10^6^2",
        "5 -8 mm",
        "ratio 1:2:4",
        "dozens of parts",
        "twice",
        "half",
        "two thirds",
        "3-fold",
        "15 % more",
    ],
)
def test_what_cannot_be_a_value_is_still_reported(text: str) -> None:
    found = kinds(text)
    assert found
    assert "unreadable" in found or "relative" in found


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("1.234 mm", "unreadable"),
        ("po\u0142owa", "relative"),
        ("dwukrotnie", "relative"),
        ("dwie trzecie", "relative"),
        ("czterdziestomilimetrowa \u015bciana", "relative"),
        ("kilkana\u015bcie sztuk", "unreadable"),
        ("o 15% wi\u0119ksza", "relative"),
    ],
)
def test_polish_forms_without_a_value(text: str, kind: str) -> None:
    assert kinds(text, "pl") == [kind]


def test_names_need_to_be_known() -> None:
    text = "EN-GJS-500-7, M8 and ISO 8062-3"
    assert kinds(text, names=f"My part: {text}") == ["name"] * 3
    assert "name" not in kinds(text)


def test_names_with_digits() -> None:
    text = "an M8 bolt in EN-GJS-500-7, 40 cm2, 20 kg/m3, ISO 8062-3"
    assert names_with_digits(text) == {"m8", "en-gjs-500-7", "iso 8062-3"}


@pytest.mark.parametrize(
    "text", ["2026-12-03", "2026-12-03T10:00:00Z", "3 December 2026", "December 3, 2026"]
)
def test_dates(text: str) -> None:
    assert kinds(f"on {text}.") == ["date"]


@pytest.mark.parametrize("text", ["2026-13-03", "1.2.3000", "32 December 2026"])
def test_what_is_no_date(text: str) -> None:
    assert "date" not in kinds(text)


def test_list_markers_count_from_one() -> None:
    assert kinds("1. First\n2. Second\n3) Third") == ["list_marker"] * 3
    assert kinds("7. Seventh") == ["value"]


@pytest.mark.parametrize(
    ("text", "language", "numbers"),
    [
        ("zone 2", "en", [2]),
        ("zones 1, 2 and 3", "en", [1, 2, 3]),
        ("zone II", "en", [2]),
        ("the second zone", "en", [2]),
        ("the 2nd hot spot", "en", [2]),
        ("strefa nr 2", "pl", [2]),
        ("w 2. strefie", "pl", [2]),
        ("druga strefa", "pl", [2]),
    ],
)
def test_labels(text: str, language: AnswerLanguage, numbers: list[int]) -> None:
    found = read(text, language)
    assert [n.value for n in found] == numbers
    assert {n.kind for n in found} == {NumberKind.LABEL}


def test_a_number_with_a_unit_is_no_label() -> None:
    assert kinds("riser 40 mm") == ["value"]
    assert kinds("zone 1 and 15 mm") == ["label", "value"]


def test_one_and_ten_as_other_words() -> None:
    assert kinds("one of the zones, this one, on the one hand") == []
    assert kinds("one riser") == ["value"]
    assert kinds("ten nadlew", "pl") == []
    assert kinds("ten risers", "en") == ["value"]


def test_counts_of_the_text_itself() -> None:
    assert kinds("There are two options. Step 2 is next.") == ["text_label"] * 2


def test_a_time_with_too_many_seconds_stays_two_numbers() -> None:
    assert values("2 min 90 s") == [2, 90]
