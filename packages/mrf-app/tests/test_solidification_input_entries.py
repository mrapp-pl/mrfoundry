"""The lengths and temperatures of the form for a solidification run (needs Qt).

Every value is FICTITIOUS: the numbers only try the conversions.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from mrfoundry.app.input_entries import Allowed, NumberEntry
from mrfoundry.app.solidification_input_entries import length_entry, temperature_entry
from mrfoundry.app.solidification_input_panel import SolidificationInputPanel

pytestmark = pytest.mark.gui


@pytest.fixture
def parent(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[QWidget]:
    widget = QWidget()
    yield widget
    dispose_window(qapp, widget)


@pytest.fixture
def panel(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[SolidificationInputPanel]:
    widget = SolidificationInputPanel()
    yield widget
    dispose_window(qapp, widget)


def _tenths(count: int) -> str:
    """``count`` tenths as they are typed: ``49`` is ``4.9`` and ``50`` is ``5``."""
    whole, tenth = divmod(abs(count), 10)
    return ("-" if count < 0 else "") + (f"{whole}.{tenth}" if tenth else f"{whole}")


def _wrong(entry: NumberEntry, written: dict[str, str]) -> dict[str, tuple[float | None, str]]:
    """The typed texts that do not give the number written in SI, or do not come back.

    ``written`` has the text in SI, as a person would write it in the file, for each typed one.
    """
    wrong = {}
    for typed, in_si in written.items():
        entry.set_value(None, ".")
        entry.edit.setText(typed)
        value = entry.value
        entry.set_value(float(in_si), ".")  # as the saved file is opened
        if value != float(in_si) or entry.edit.text() != typed:
            wrong[typed] = value, entry.edit.text()
    return wrong


def test_a_typed_length_is_the_number_written_in_meters(parent: QWidget) -> None:
    written = {
        _tenths(count): f"{count // 10_000}.{count % 10_000:04d}" for count in range(1, 2001)
    }
    assert written["4.9"] == "0.0049"
    assert _wrong(length_entry(parent, Allowed.POSITIVE), written) == {}


def test_a_typed_temperature_is_the_number_written_in_kelvins(parent: QWidget) -> None:
    written = {}
    for count in range(-2731, 16_001):
        hundredths_k = 27_315 + 10 * count
        written[_tenths(count)] = f"{hundredths_k // 100}.{hundredths_k % 100:02d}"
    assert written["0.2"] == "273.35"
    assert _wrong(temperature_entry(parent), written) == {}


@pytest.mark.parametrize(
    ("value_k", "text"),
    [(273.34999999999997, "0.2"), (373.04999999999995, "99.9"), (-5.0, "-278.15")],
)
def test_a_loaded_temperature_keeps_its_tail_and_does_not_show_it(
    parent: QWidget, value_k: float, text: str
) -> None:
    entry = temperature_entry(parent)
    entry.set_value(value_k, ".")
    assert entry.edit.text() == text
    assert entry.value == value_k


@pytest.mark.parametrize("text", ["-273.15", "-273.2", "-300", "-1000000"])
def test_absolute_zero_and_below_is_refused(parent: QWidget, text: str) -> None:
    entry = temperature_entry(parent)
    entry.edit.setText(text)
    assert entry.value is not None
    assert not entry.allowed.holds(entry.value)


@pytest.mark.parametrize("text", ["", "abc", "1e3", "inf", "nan", "9" * 400])
def test_a_text_that_is_no_finite_number_has_no_value(parent: QWidget, text: str) -> None:
    for entry in (length_entry(parent, Allowed.ANY), temperature_entry(parent)):
        entry.edit.setText(text)
        assert entry.value is None


def test_a_negative_zero_and_a_huge_number_are_converted(parent: QWidget) -> None:
    length, temperature = length_entry(parent, Allowed.ANY), temperature_entry(parent)
    length.edit.setText("-0")
    assert length.value == 0.0
    assert math.copysign(1.0, length.value) == -1.0
    for entry in (length, temperature):
        entry.edit.setText("9" * 300)
        assert entry.value is not None
        assert math.isfinite(entry.value)


def test_the_file_has_the_numbers_as_a_person_writes_them(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    form = panel.form
    form.spacing.edit.setText("4.9")
    form.sand_thickness.edit.setText("32,3")
    form.pour_temperature.number.edit.setText("1550.1")
    form.mold_temperature.number.edit.setText("0,2")
    first, second = tmp_path / "first.toml", tmp_path / "second.toml"
    assert panel.save_file(first)
    text = first.read_text("utf-8")
    for written in ("spacing_m = 0.0049\n", "= 0.0323\n", "= 1823.25", "= 273.35"):
        assert written in text

    assert panel.open_file(first)
    entries = (
        form.spacing,
        form.sand_thickness,
        form.pour_temperature.number,
        form.mold_temperature.number,
    )
    shown = [entry.edit.text().replace(",", ".") for entry in entries]
    assert shown == ["4.9", "32.3", "1550.1", "0.2"]
    assert panel.save_file(second)
    assert second.read_text("utf-8") == text


def test_a_file_with_rounding_tails_is_saved_as_it_was(
    panel: SolidificationInputPanel, tmp_path: Path
) -> None:
    first, second = tmp_path / "first.toml", tmp_path / "second.toml"
    first.write_text(
        "spacing_m = 0.004900000000000001\nmold_temperature_k = { value = 273.34999999999997 }\n",
        "utf-8",
    )
    assert panel.open_file(first)
    assert panel.form.spacing.edit.text().replace(",", ".") == "4.9"
    assert panel.form.mold_temperature.number.edit.text().replace(",", ".") == "0.2"
    assert panel.save_file(second)
    saved = second.read_text("utf-8")
    assert "0.004900000000000001" in saved
    assert "273.34999999999997" in saved
