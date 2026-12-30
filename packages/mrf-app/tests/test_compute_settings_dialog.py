"""The dialog that chooses the number of threads and the memory mode (offscreen).

The hardware is always a made-up :class:`HardwareInfo`: no test detects the real computer.
"""

import sys
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.compute_budget import MAXIMUM, CustomBudget
from mrfoundry.app.compute_settings import ComputeSettings, threads_to_use
from mrfoundry.app.hardware import CpuInfo, HardwareInfo, MemoryInfo, OpenCLDevice

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog

pytestmark = pytest.mark.gui

_GIB = 1024**3
_CORES = 16
_TOTAL_BYTES = 32 * _GIB
_DEFAULT = ComputeSettings()

OpenDialog = Callable[..., "ComputeSettingsDialog"]


def _hardware(
    *,
    logical_cores: int | None = _CORES,
    total_bytes: int | None = _TOTAL_BYTES,
    available_bytes: int | None = 20 * _GIB + _GIB // 2,
    device_names: tuple[str, ...] = (),
) -> HardwareInfo:
    return HardwareInfo(
        cpu=CpuInfo(
            logical_cores=logical_cores,
            physical_cores=None if logical_cores is None else 8,
            processor_groups=None,
            efficiency_classes=None,
        ),
        memory=MemoryInfo(
            total_bytes=total_bytes, available_bytes=available_bytes, commit_limit_bytes=None
        ),
        opencl_devices=tuple(
            OpenCLDevice(
                name=name,
                vendor="Vendor",
                device_type="GPU",
                global_memory_bytes=_GIB,
                max_allocation_bytes=_GIB,
                compute_units=1,
                fp64=True,
            )
            for name in device_names
        ),
        notes=(),
    )


@pytest.fixture
def set_language(qapp: "QApplication") -> Iterator[Callable[[str], None]]:
    """Switch the language of the application; English again after the test."""
    from mrfoundry.app.languages import LanguageSwitcher

    switcher = LanguageSwitcher(qapp)

    def switch(language: str) -> None:
        switcher.set_language(language)
        qapp.processEvents()

    switch.switcher = switcher  # type: ignore[attr-defined]
    yield switch
    switch("en")


@pytest.fixture
def open_dialog(
    qapp: "QApplication",
    set_language: Callable[[str], None],
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> Iterator[OpenDialog]:
    """Build and show a dialog that takes its decimal separator from the current language."""
    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog
    from mrfoundry.app.languages import language_decimal_point

    switcher = set_language.switcher  # type: ignore[attr-defined]
    dialogs: list[ComputeSettingsDialog] = []

    def make(
        initial: ComputeSettings = _DEFAULT, hardware: HardwareInfo | None = None
    ) -> ComputeSettingsDialog:
        dialog = ComputeSettingsDialog(
            _hardware() if hardware is None else hardware,
            initial,
            decimal_point=lambda: language_decimal_point(switcher.language),
        )
        dialogs.append(dialog)
        dialog.show()
        qapp.processEvents()
        return dialog

    yield make
    for dialog in dialogs:
        dispose_window(qapp, dialog)


def _accepted(dialog: "ComputeSettingsDialog") -> bool:
    return dialog.result() == dialog.DialogCode.Accepted


def _assert_focus(dialog: "ComputeSettingsDialog", widget: "QWidget") -> None:
    # Not hasFocus(), which also needs the window to be active: not guaranteed on Windows CI.
    assert dialog.focusWidget() is widget


def _click_ok(dialog: "ComputeSettingsDialog") -> None:
    dialog.buttons.button(dialog.buttons.StandardButton.Ok).click()


def test_the_defaults_are_all_threads_and_the_maximum(open_dialog: OpenDialog) -> None:
    dialog = open_dialog()
    assert dialog.all_threads_radio.isChecked()
    assert dialog.maximum_radio.isChecked()
    assert not dialog.threads_edit.isEnabled()
    assert not dialog.memory_edit.isEnabled()
    for label in (dialog.threads_warning_label, dialog.memory_warning_label, dialog.error_label):
        assert label.isHidden()
    _click_ok(dialog)
    assert _accepted(dialog)
    assert dialog.compute_settings == ComputeSettings(threads=None, memory_mode=MAXIMUM)


def test_the_dialog_shows_the_given_hardware(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(hardware=_hardware(device_names=("Card\n  <b>One</b>", "Card Two")))
    assert dialog.cores_label.text() == "Processor cores: 16 logical, 8 physical"
    assert dialog.memory_label.text() == "Memory: 32.00 GiB in total, 20.50 GiB available now"
    assert dialog.devices_label.text().endswith(": Card <b>One</b>, Card Two")
    from PySide6.QtCore import Qt

    assert dialog.devices_label.textFormat() == Qt.TextFormat.PlainText


def test_hardware_that_is_not_reported_says_so(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(
        hardware=_hardware(logical_cores=None, total_bytes=None, available_bytes=None)
    )
    assert dialog.cores_label.text() == (
        "Processor cores: not reported logical, not reported physical"
    )
    assert dialog.memory_label.text() == (
        "Memory: not reported in total, not reported available now"
    )
    assert dialog.devices_label.text().endswith(": none found")


def test_a_number_of_threads_and_a_custom_memory_are_chosen(open_dialog: OpenDialog) -> None:
    dialog = open_dialog()
    dialog.threads_radio.click()
    _assert_focus(dialog, dialog.threads_edit)
    dialog.threads_edit.setText("6")
    dialog.custom_radio.click()
    _assert_focus(dialog, dialog.memory_edit)
    dialog.memory_edit.setText("7.5")
    _click_ok(dialog)
    assert _accepted(dialog)
    assert dialog.compute_settings == ComputeSettings(6, CustomBudget(15 * _GIB // 2))


def test_a_stored_choice_is_shown_and_can_be_reset(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(ComputeSettings(4, CustomBudget(8 * _GIB)))
    assert dialog.threads_radio.isChecked()
    assert dialog.threads_edit.text() == "4"
    assert dialog.custom_radio.isChecked()
    assert dialog.memory_edit.text() == "8"
    dialog.all_threads_radio.click()
    dialog.maximum_radio.click()
    _click_ok(dialog)
    assert dialog.compute_settings == _DEFAULT


@pytest.mark.parametrize(
    "size_bytes",
    [1, 1023, 5_000_000_000, round(4.7 * _GIB), 8 * _GIB, 8 * _GIB + 1, 2**50 + 1, sys.maxsize],
)
@pytest.mark.parametrize("language", ["en", "pl"])
def test_ok_without_an_edit_keeps_every_byte(
    open_dialog: OpenDialog, set_language: Callable[[str], None], language: str, size_bytes: int
) -> None:
    set_language(language)
    stored = ComputeSettings(3, CustomBudget(size_bytes))
    dialog = open_dialog(stored)
    _click_ok(dialog)
    assert _accepted(dialog)
    assert dialog.compute_settings == stored


def test_a_custom_memory_comes_back_as_it_was_typed(open_dialog: OpenDialog) -> None:
    first = open_dialog()
    first.custom_radio.click()
    first.memory_edit.setText("4.7")
    _click_ok(first)
    assert open_dialog(first.compute_settings).memory_edit.text() == "4.7"


@pytest.mark.parametrize(
    "bad", ["", "abc", "0", "-1", "2.5", "17", "1,5", "1 2", "1e1", "nan", "9" * 400]
)
def test_a_bad_number_of_threads_is_refused(open_dialog: OpenDialog, bad: str) -> None:
    dialog = open_dialog()
    dialog.threads_radio.click()
    dialog.threads_edit.setText(bad)
    _click_ok(dialog)
    assert not _accepted(dialog)
    assert dialog.isVisible()
    assert dialog.compute_settings == _DEFAULT
    assert dialog.error_label.isVisible()
    assert dialog.error_label.text() == (
        "Invalid number of threads: enter a whole number from 1 to 16."
    )
    _assert_focus(dialog, dialog.threads_edit)
    assert dialog.threads_edit.selectedText() == bad
    dialog.threads_edit.setText("16")
    assert dialog.error_label.isHidden()
    _click_ok(dialog)
    assert dialog.compute_settings.threads == 16


@pytest.mark.parametrize("bad", ["", "abc", "0", "-1", "1.234,5", "1e1", "inf", "0.0000000001"])
def test_a_bad_memory_size_is_refused(open_dialog: OpenDialog, bad: str) -> None:
    dialog = open_dialog()
    dialog.custom_radio.click()
    dialog.memory_edit.setText(bad)
    _click_ok(dialog)
    assert not _accepted(dialog)
    assert dialog.compute_settings == _DEFAULT
    assert dialog.error_label.text() == (
        "Invalid memory size: enter a positive number, for example 7.5."
    )
    _assert_focus(dialog, dialog.memory_edit)
    assert dialog.memory_edit.selectedText() == bad


def test_a_bad_entry_of_an_option_not_chosen_does_not_matter(open_dialog: OpenDialog) -> None:
    dialog = open_dialog()
    dialog.threads_radio.click()
    dialog.threads_edit.setText("abc")
    dialog.all_threads_radio.click()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("abc")
    dialog.maximum_radio.click()
    _click_ok(dialog)
    assert _accepted(dialog)
    assert dialog.compute_settings == _DEFAULT


def test_cancel_keeps_the_initial_choice(open_dialog: OpenDialog) -> None:
    stored = ComputeSettings(64, CustomBudget(8 * _GIB))
    dialog = open_dialog(stored)
    dialog.threads_edit.setText("2")
    dialog.maximum_radio.click()
    dialog.buttons.button(dialog.buttons.StandardButton.Cancel).click()
    assert not dialog.isVisible()
    assert dialog.result() == dialog.DialogCode.Rejected
    assert dialog.compute_settings == stored


@pytest.mark.parametrize(
    ("language", "text"),
    [
        (
            "en",
            "The distance field, the narrow gap checks of the analysis and the solidification "
            "simulation use this number of threads; the other steps use one.",
        ),
        (
            "pl",
            "Pole odległości, sprawdzanie wąskich szczelin podczas analizy i symulacja "
            "krzepnięcia używają tej liczby wątków; pozostałe kroki używają jednego.",
        ),
    ],
)
def test_the_threads_group_says_what_uses_the_number(
    open_dialog: OpenDialog, set_language: Callable[[str], None], language: str, text: str
) -> None:
    dialog = open_dialog()
    set_language(language)
    assert dialog.threads_hint_label.isVisible()
    assert dialog.threads_box.isAncestorOf(dialog.threads_hint_label)
    assert dialog.threads_hint_label.text() == text
    dialog.threads_radio.click()
    assert dialog.threads_hint_label.isVisible()


def test_threads_above_the_available_count_are_shown_reduced(open_dialog: OpenDialog) -> None:
    stored = ComputeSettings(threads=64)
    dialog = open_dialog(stored)
    assert dialog.threads_radio.isChecked()
    assert dialog.threads_edit.text() == "16"
    warning = threads_to_use(stored, available_threads=_CORES).warning
    assert warning is not None
    assert dialog.threads_warning_label.isVisible()
    assert "will be used" not in warning
    # The same warning, as a sentence.
    assert dialog.threads_warning_label.text() == f"{warning[0].upper()}{warning[1:]}."

    dialog.all_threads_radio.click()
    assert dialog.threads_warning_label.isHidden()
    dialog.threads_radio.click()
    assert dialog.threads_warning_label.isVisible()
    dialog.threads_edit.setText("8")
    assert dialog.threads_warning_label.isHidden()
    dialog.threads_edit.setText("16")
    _click_ok(dialog)
    assert dialog.compute_settings.threads == 16


def test_an_unknown_number_of_cores_sets_no_upper_limit(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(ComputeSettings(threads=64), _hardware(logical_cores=None))
    assert dialog.threads_edit.text() == "64"
    assert dialog.threads_warning_label.isHidden()
    dialog.threads_edit.setText("0")
    _click_ok(dialog)
    assert dialog.error_label.text() == (
        "Invalid number of threads: enter a whole number, at least 1."
    )
    dialog.threads_edit.setText("128")
    _click_ok(dialog)
    assert dialog.compute_settings.threads == 128


def test_memory_above_the_total_warns_and_is_accepted(open_dialog: OpenDialog) -> None:
    dialog = open_dialog()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("32")
    assert dialog.memory_warning_label.isHidden()
    dialog.memory_edit.setText("32.1")
    assert dialog.memory_warning_label.isVisible()
    assert dialog.memory_warning_label.text() == (
        "This value is above the total memory of this computer (32.00 GiB); the maximum "
        "will be used."
    )
    dialog.maximum_radio.click()
    assert dialog.memory_warning_label.isHidden()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("9" * 300)
    assert dialog.memory_warning_label.isVisible()
    _click_ok(dialog)
    assert _accepted(dialog)
    assert dialog.compute_settings.memory_mode == CustomBudget(sys.maxsize)


def test_a_hidden_memory_group_keeps_the_memory_mode(
    qapp: "QApplication", dispose_window: Callable[["QApplication", "QWidget"], None]
) -> None:
    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog

    initial = ComputeSettings(threads=2, memory_mode=CustomBudget(2 * _TOTAL_BYTES + 1))
    dialog = ComputeSettingsDialog(_hardware(), initial, show_memory=False)
    try:
        dialog.show()
        qapp.processEvents()
        assert dialog.memory_box.isHidden()
        dialog.all_threads_radio.click()
        _click_ok(dialog)
        assert _accepted(dialog)
        assert dialog.compute_settings == ComputeSettings(None, initial.memory_mode)
    finally:
        dispose_window(qapp, dialog)


def test_the_available_threads_can_be_fewer_than_the_cores(
    qapp: "QApplication", dispose_window: Callable[["QApplication", "QWidget"], None]
) -> None:
    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog

    initial = ComputeSettings(threads=_CORES)
    dialog = ComputeSettingsDialog(_hardware(), initial, available_threads=4)
    try:
        assert dialog.threads_edit.text() == "4"
        assert f"({_CORES})" in dialog.threads_warning_label.text()
    finally:
        dispose_window(qapp, dialog)


def test_a_stored_memory_above_the_total_warns_at_once(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(ComputeSettings(memory_mode=CustomBudget(_TOTAL_BYTES + 1)))
    assert dialog.memory_warning_label.isVisible()


def test_the_total_memory_typed_as_shown_is_not_above_it(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(hardware=_hardware(total_bytes=round(15.687 * _GIB)))
    assert "15.68 GiB in total" in dialog.memory_label.text()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("15.68")
    assert dialog.memory_warning_label.isHidden()


def test_an_unknown_total_memory_is_not_compared(open_dialog: OpenDialog) -> None:
    dialog = open_dialog(hardware=_hardware(total_bytes=None))
    assert "not reported in total" in dialog.memory_label.text()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("4096")
    assert dialog.memory_warning_label.isHidden()
    _click_ok(dialog)
    assert dialog.compute_settings.memory_mode == CustomBudget(4096 * _GIB)


def test_an_open_dialog_follows_the_language(
    open_dialog: OpenDialog, set_language: Callable[[str], None]
) -> None:
    from PySide6.QtWidgets import QLabel, QRadioButton

    dialog = open_dialog(ComputeSettings(64, CustomBudget(65 * _GIB // 2)))
    assert dialog.memory_edit.text() == "32.5"
    english = [w.text() for w in dialog.findChildren(QLabel) + dialog.findChildren(QRadioButton)]

    set_language("pl")

    assert dialog.windowTitle() == "Ustawienia obliczeń"
    assert dialog.threads_box.title() == "Wątki"
    assert dialog.memory_box.title() == "Pamięć"
    assert dialog.hardware_box.title() == "Ten komputer"
    polish = [w.text() for w in dialog.findChildren(QLabel) + dialog.findChildren(QRadioButton)]
    assert not {text for text in english if text} & set(polish)
    assert dialog.memory_label.text() == "Pamięć: łącznie: 32,00 GiB, teraz dostępne: 20,50 GiB"
    assert "(32,00 GiB)" in dialog.memory_warning_label.text()
    assert dialog.threads_warning_label.text() == (
        "Wybrana liczba wątków (64) jest większa niż dostępna (16); zmniejszono ją do 16."
    )
    assert dialog.memory_edit.text() == "32,5"
    assert dialog.threads_edit.accessibleName() == "Liczba wątków:"
    assert dialog.memory_edit.accessibleName() == "Własna wartość (GiB):"

    dialog.memory_edit.setText("1,25")
    set_language("en")
    assert dialog.memory_edit.text() == "1.25"
    assert dialog.threads_edit.accessibleName() == "Number of threads:"
    _click_ok(dialog)
    assert dialog.compute_settings == ComputeSettings(16, CustomBudget(5 * _GIB // 4))


def test_a_language_change_keeps_the_error_and_the_bad_entry(
    open_dialog: OpenDialog, set_language: Callable[[str], None]
) -> None:
    dialog = open_dialog(ComputeSettings(4, CustomBudget(3 * _GIB // 2)))
    dialog.threads_edit.setText("2.5.1")
    _click_ok(dialog)
    set_language("pl")
    assert dialog.memory_edit.text() == "1,5"
    assert dialog.threads_edit.text() == "2.5.1"
    assert dialog.error_label.isVisible()
    assert dialog.error_label.text() == (
        "Nieprawidłowa liczba wątków: wpisz liczbę całkowitą od 1 do 16."
    )
    dialog.maximum_radio.click()
    dialog.all_threads_radio.click()
    dialog.custom_radio.click()
    dialog.memory_edit.setText("1.2,3")
    _click_ok(dialog)
    assert dialog.error_label.text() == (
        "Nieprawidłowy rozmiar pamięci: wpisz liczbę dodatnią, na przykład 7,5."
    )
    set_language("en")
    assert dialog.memory_edit.text() == "1.2,3"


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_dialog_grows_so_that_no_text_is_clipped(
    qapp: "QApplication",
    open_dialog: OpenDialog,
    set_language: Callable[[str], None],
    language: str,
) -> None:
    from PySide6.QtWidgets import QLabel

    dialog = open_dialog(ComputeSettings(threads=64))
    height_before = dialog.height()
    set_language(language)
    dialog.custom_radio.click()
    dialog.memory_edit.setText("-1")
    _click_ok(dialog)  # the error stays until the next edit
    qapp.processEvents()
    assert dialog.error_label.isVisible()
    assert dialog.height() > height_before
    dialog.memory_edit.setText("40")
    qapp.processEvents()
    assert dialog.memory_warning_label.isVisible()
    assert dialog.threads_warning_label.isVisible()
    for label in dialog.findChildren(QLabel):
        if label.isVisible():
            assert label.height() >= label.heightForWidth(label.width()), label.text()

    dialog.resize(1, 1)  # as low and narrow as the user can make it
    qapp.processEvents()
    for label in dialog.findChildren(QLabel):
        if label.isVisible():
            assert label.height() >= label.heightForWidth(label.width()), label.text()
