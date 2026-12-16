"""``DecimalSpinBox``: both ``.`` and ``,`` are decimal separators, in any UI locale."""

from __future__ import annotations

import pytest

from mrfoundry.app.numeric_input import DecimalSpinBox, parse_decimal

pytestmark = pytest.mark.gui


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12.5", 12.5),
        ("12,5", 12.5),
        ("1,234", 1.234),  # decided: a separator is always decimal, never a group separator
        ("1.234", 1.234),
        ("-0,5", -0.5),
        ("+3", 3.0),
        (" 7,25 ", 7.25),
        (".5", 0.5),
        (",5", 0.5),
        ("5.", 5.0),
    ],
)
def test_parse_decimal_accepts_both_separators(text: str, expected: float) -> None:
    assert parse_decimal(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "abc",
        "-",
        ".",
        "1.234,5",
        "1,234.5",
        "1,2,3",
        "1..2",
        "1e3",
        "1E-2",
        "inf",
        "nan",
        "1 234",
        "1_0",
        "--1",
        "12 mm",
    ],
)
def test_parse_decimal_rejects_ambiguous_or_invalid_text(text: str) -> None:
    assert parse_decimal(text) is None


@pytest.fixture(scope="module", autouse=True)
def _app() -> object:
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _spin(language: str, decimals: int = 2) -> DecimalSpinBox:
    from PySide6.QtCore import QLocale

    spin = DecimalSpinBox()
    spin.setRange(-5000.0, 5000.0)
    spin.setDecimals(decimals)
    spin.setSuffix(" mm")
    spin.setLocale(QLocale(language))
    spin.setValue(10.0)
    return spin


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("typed", "expected"),
    [("12.5", 12.5), ("12,5", 12.5), ("-3,5", -3.5), ("12,5 mm", 12.5)],
)
def test_typed_number_is_read_the_same_in_every_locale(
    language: str, typed: str, expected: float
) -> None:
    spin = _spin(language)
    spin.lineEdit().setText(typed)
    spin.interpretText()
    assert spin.value() == pytest.approx(expected)


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("typed", ["abc", "1.234,5", "1e3", "1,2,3", "9999", "1,2345", "1,234"])
def test_rejected_text_keeps_the_previous_value(language: str, typed: str) -> None:
    spin = _spin(language)
    spin.lineEdit().setText(typed)
    spin.interpretText()
    assert spin.value() == pytest.approx(10.0)


@pytest.mark.parametrize(("language", "shown"), [("en", "12.50"), ("pl", "12,50")])
def test_display_follows_the_locale_without_exponent_or_grouping(language: str, shown: str) -> None:
    spin = _spin(language)
    spin.setValue(12.5)
    assert spin.text() == f"{shown} mm"
    spin.setValue(0.01)
    assert "e" not in spin.text().lower().replace("mm", "")
    spin.setValue(1234.5)
    assert spin.text() == f"1234{shown[2]}50 mm"


@pytest.mark.parametrize("language", ["en", "pl"])
def test_editing_finished_is_emitted_with_the_typed_value(language: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    spin = _spin(language)
    seen: list[float] = []
    spin.editingFinished.connect(lambda: seen.append(spin.value()))
    spin.lineEdit().setText("12,5")
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Return)
    assert seen == [pytest.approx(12.5)]


@pytest.mark.parametrize("language", ["en", "pl"])
def test_three_decimals_box_reads_1_comma_234_as_1_234(language: str) -> None:
    spin = _spin(language, decimals=3)
    spin.lineEdit().setText("1,234")
    spin.interpretText()
    assert spin.value() == pytest.approx(1.234)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_qt_internal_interpretation_also_rejects_a_group_separated_reading(
    language: str,
) -> None:
    from PySide6.QtWidgets import QDoubleSpinBox

    spin = _spin(language)
    spin.lineEdit().setText("1,2,3")
    QDoubleSpinBox.interpretText(spin)  # the C++ path, bypassing any Python override
    assert spin.value() == pytest.approx(10.0)


def _type_keys(spin: DecimalSpinBox, typed: str) -> None:
    """Type ``typed`` key by key into the box's line edit, replacing the number."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    edit = spin.lineEdit()
    spin.selectAll()
    for character in typed:
        if not character.isascii():  # QTest.keyClicks crashes on non-ASCII (U+2212, digits)
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                event = QKeyEvent(
                    kind, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, character
                )
                QApplication.sendEvent(edit, event)
        else:
            QTest.keyClicks(edit, character)


def _confirm(spin: DecimalSpinBox) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Return)


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("1 234,5", 1234.5),  # the space key is refused, the digits go on: the number meant
        ("1 234.5", 1234.5),
        ("12 5", 125.0),
        (" 12,5", 12.5),
        ("12,5 ", 12.5),
        ("12.5", 12.5),
        ("12,5", 12.5),
        ("1\u00a0234,5", 1234.5),  # a non-breaking space is whitespace too
        ("\u221212,5", -12.5),  # U+2212 is a minus sign, not dropped
        ("-12,5", -12.5),
    ],
)
def test_keystrokes_read_the_number_the_user_meant(
    language: str, typed: str, expected: float
) -> None:
    spin = _spin(language)
    _type_keys(spin, typed)
    _confirm(spin)
    assert spin.value() == pytest.approx(expected)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_keystroke_space_is_not_shown_and_suffix_stays(language: str) -> None:
    spin = _spin(language)
    _type_keys(spin, "1 234,5")
    assert spin.lineEdit().text() == "1234,5 mm"


@pytest.mark.parametrize("language", ["en", "pl"])
def test_keystroke_arabic_indic_and_fullwidth_digits_are_refused(language: str) -> None:
    spin = _spin(language)
    _type_keys(spin, "\u0661\u0662")  # Arabic-Indic 12
    _type_keys(spin, "\uff11\uff12")  # fullwidth 12
    _confirm(spin)
    assert spin.value() == pytest.approx(10.0)


def test_parse_decimal_is_ascii_only_and_reads_u2212_as_minus() -> None:
    assert parse_decimal("\u0661\u0662") is None
    assert parse_decimal("\uff11\uff12") is None
    assert parse_decimal("\u221212,5") == pytest.approx(-12.5)
    assert parse_decimal("\u221212.5") == pytest.approx(-12.5)
    assert parse_decimal("1 234,5") is None


@pytest.mark.parametrize("language", ["en", "pl"])
def test_suffix_is_removed_exactly(language: str) -> None:
    spin = _spin(language)
    assert spin._bare("12,5 mm") == "12,5"
    assert spin._bare("12,5  mm") == "12,5 "  # the typed space stays, to be refused


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("typed", ["2e1", "1e1", "2E1", "12abc", "3,5e1", "e5", "2x2"])
def test_keystroke_letter_inside_a_number_is_not_dropped_silently(
    language: str, typed: str
) -> None:
    spin = _spin(language)
    _type_keys(spin, typed)
    assert typed in spin.lineEdit().text()  # shown as typed, the letter is not dropped
    _confirm(spin)
    # not 11 / 21 (letter dropped), not exponent notation (2e1 = 20): value is unchanged
    assert spin.value() == pytest.approx(10.0)


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    "typed",
    [
        "1\u01195",  # Polish e with ogonek: AltGr+E on the Polish (programmer) keyboard
        "1\u00e95",  # e with acute
        "2\u04351",  # Cyrillic ie, looks like a Latin e
        "1\u00b55",  # micro sign
        "12\u01053",  # Polish a with ogonek
    ],
)
def test_keystroke_non_ascii_letter_inside_a_number_is_not_dropped_silently(
    language: str, typed: str
) -> None:
    spin = _spin(language)
    _type_keys(spin, typed)  # non-ASCII characters are sent as QKeyEvents with their text
    assert typed in spin.lineEdit().text()  # a letter of any script is kept, as typed
    _confirm(spin)
    # not 15 / 21 / 123 (letter dropped, digits joined): the value is unchanged
    assert spin.value() == pytest.approx(10.0)
