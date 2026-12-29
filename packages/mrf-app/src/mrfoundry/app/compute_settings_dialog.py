"""Choice of the number of threads and the memory mode for heavy computations.

:class:`ComputeSettingsDialog` lets the user edit a
:class:`~mrfoundry.app.compute_settings.ComputeSettings`:

* threads: all available, or a number from 1 to the available count,
* memory: the maximum, or a custom value in GiB. The dialog converts it to bytes (AGENTS.md
  rule 1); 1 GiB is 1024**3 bytes, the unit of ``mrf hardware`` and of the app's other memory
  texts.

The dialog also shows the hardware the caller found with
:func:`mrfoundry.app.hardware.detect_hardware`; it detects nothing itself. The available count
is the number of logical cores, unless the caller gives the number this process may use. Where
neither is known, any number from 1 is accepted; where the operating system does not
report the total memory, a custom value is not compared.

The threads group says what uses the number: the distance field, the checks of the analysis for
narrow gaps (between bodies and within a body) and the solidification simulation. The distance
transforms run on :data:`mrfoundry.mesh.resolution.EDT_THREADS`, and the convergence check makes its
grids, with the gap checks that belong to them, on one thread. Change that text when another step
uses the number.

A choice that is not kept as given says so (AGENTS.md rule 11): a stored number of threads
above the available count is shown reduced, with the warning of
:func:`~mrfoundry.app.compute_settings.threads_to_use`, and a custom memory value above the
total memory shows a warning but is accepted, because
:func:`~mrfoundry.app.compute_budget.memory_budget` lowers it to the maximum. The dialog names
no number for the maximum: the reserve it depends on has no measured value yet.

The dialog reads and writes no ``QSettings``. OK gives the choice in
:attr:`ComputeSettingsDialog.compute_settings`; after Cancel that is still the initial one.

:func:`choose_compute_settings_dialog` opens the dialog for the main window (Analysis >
Computation settings) and stores the choice. It hides the memory group, because no computation
uses the memory mode yet and a choice without an effect would mislead; the stored memory mode
stays as it is. The threads group stays visible.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Final, Literal

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.compute_budget import MAXIMUM, BudgetMode, CustomBudget
from mrfoundry.app.compute_settings import (
    ComputeSettings,
    load_compute_settings,
    save_compute_settings,
    threads_to_use,
)
from mrfoundry.app.hardware import HardwareInfo, detect_hardware
from mrfoundry.app.hot_spot_cost import BYTES_PER_GIB
from mrfoundry.app.main_window_solidification import update_state
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.numeric_input import parse_decimal
from mrfoundry.app.shortcuts import without_mnemonic

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = [
    "ComputeSettingsDialog",
    "choose_compute_settings_dialog",
    "parse_memory_gib",
    "parse_threads",
]

_BYTE_EXACT_DECIMALS: Final = 10
"""Decimals of a GiB value that tell every byte apart (1 byte is about 9.3e-10 GiB)."""


def parse_threads(text: str, available_threads: int | None) -> int:
    """Return the number of threads ``text`` states.

    Raises:
        ValueError: ``text`` is not a whole number from 1 to ``available_threads`` (without an
            upper limit of the computer when that is ``None``).
    """
    value = parse_decimal(text)
    if value is None or not value.is_integer():
        raise ValueError(f"not a whole number: {text.strip()!r}")
    threads = int(value)
    limit = sys.maxsize if available_threads is None else available_threads
    if not 1 <= threads <= limit:
        raise ValueError(f"not from 1 to {limit}: {threads}")
    return threads


def parse_memory_gib(text: str) -> int:
    """Return the memory in bytes that ``text`` states in GiB, rounded to a whole byte.

    Both ``.`` and ``,`` are the decimal separator (see
    :func:`~mrfoundry.app.numeric_input.parse_decimal`). A value above ``sys.maxsize`` bytes,
    the most that :class:`~mrfoundry.app.compute_settings.ComputeSettings` holds, gives
    ``sys.maxsize``: it is above the memory of any computer either way.

    Raises:
        ValueError: ``text`` is not a number, or it is less than one byte.
    """
    value_gib = parse_decimal(text)
    if value_gib is None:
        raise ValueError(f"not a number: {text.strip()!r}")
    if value_gib * BYTES_PER_GIB >= sys.maxsize:  # also an infinite product
        return sys.maxsize
    size_bytes = round(value_gib * BYTES_PER_GIB)
    if size_bytes < 1:
        raise ValueError(f"not a positive memory size: {text.strip()!r}")
    return size_bytes


def _memory_input_text(size_bytes: int) -> str:
    """The shortest GiB text that :func:`parse_memory_gib` reads back as ``size_bytes``.

    So a stored value comes back as it was typed (``4.7``), and OK without an edit keeps every
    byte. (Above 2**53 bytes a float does not tell every byte apart; the text is then the
    nearest one.)
    """
    text = ""
    for decimals in range(_BYTE_EXACT_DECIMALS + 1):
        text = f"{size_bytes / BYTES_PER_GIB:.{decimals}f}"
        try:
            if parse_memory_gib(text) == size_bytes:
                break
        except ValueError:  # still rounded to zero
            continue
    return text


def _memory_display_text(size_bytes: int) -> str:
    """``size_bytes`` in GiB with two decimals, rounded down.

    Rounded down so that a user who types the total memory as shown is not above it.
    """
    hundredths = size_bytes * 100 // BYTES_PER_GIB
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def _dot() -> str:
    return C_DECIMAL_POINT


def _wrapping_label() -> QLabel:
    label = QLabel()
    # Device names come from the drivers: never read them as rich text.
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _focus(edit: QLineEdit) -> None:
    """Move focus to ``edit`` (a module function: a slot must not keep the dialog alive)."""
    edit.setFocus(Qt.FocusReason.OtherFocusReason)


class ComputeSettingsDialog(QDialog):
    """Modal dialog that asks for the number of threads and the memory mode.

    ``decimal_point`` gives the decimal separator of the current UI language; it is called
    again when the language changes while the dialog is open. ``available_threads`` is the number
    of threads computations may use; the logical cores of ``hardware`` when it is ``None``.
    Without ``show_memory`` the memory group is hidden and the memory mode of ``initial`` is kept.
    """

    def __init__(
        self,
        hardware: HardwareInfo,
        initial: ComputeSettings,
        *,
        decimal_point: Callable[[], str] = _dot,
        available_threads: int | None = None,
        show_memory: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("computeSettingsDialog")
        self._hardware = hardware
        self._available_threads = (
            hardware.cpu.logical_cores if available_threads is None else available_threads
        )
        self._show_memory = show_memory
        self._compute_settings = initial
        self._decimal_point = decimal_point
        self._error: Literal["threads", "memory"] | None = None
        self._chosen_above_available: int | None = None
        """The initial number of threads when it is above the available count."""

        self.hardware_box = QGroupBox()
        self.cores_label = _wrapping_label()
        self.memory_label = _wrapping_label()
        self.devices_label = _wrapping_label()
        self.threads_box = QGroupBox()
        self.threads_hint_label = _wrapping_label()
        self.all_threads_radio = QRadioButton()
        self.threads_radio = QRadioButton()
        self.threads_edit = QLineEdit()
        self.threads_warning_label = _wrapping_label()
        self.memory_box = QGroupBox()
        self.maximum_radio = QRadioButton()
        self.maximum_hint_label = _wrapping_label()
        self.custom_radio = QRadioButton()
        self.memory_edit = QLineEdit()
        self.memory_warning_label = _wrapping_label()
        self.error_label = _wrapping_label()
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._lay_out()
        self.memory_box.setVisible(show_memory)
        self._show_choice(initial)

        self.threads_radio.toggled.connect(self._input_changed)
        self.custom_radio.toggled.connect(self._input_changed)
        self.threads_edit.textChanged.connect(self._input_changed)
        self.memory_edit.textChanged.connect(self._input_changed)
        # ``clicked``, not ``toggled``: only a choice by the user moves focus. Qt emits it
        # after ``toggled``, so the field is already enabled and can take focus.
        self.threads_radio.clicked.connect(lambda _checked, edit=self.threads_edit: _focus(edit))
        self.custom_radio.clicked.connect(lambda _checked, edit=self.memory_edit: _focus(edit))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._input_changed()
        self.retranslate_ui()

    def _lay_out(self) -> None:
        hardware_layout = QVBoxLayout(self.hardware_box)
        for label in (self.cores_label, self.memory_label, self.devices_label):
            hardware_layout.addWidget(label)
        threads_row = QHBoxLayout()
        threads_row.addWidget(self.threads_radio)
        threads_row.addWidget(self.threads_edit, 1)
        threads_layout = QVBoxLayout(self.threads_box)
        threads_layout.addWidget(self.threads_hint_label)
        threads_layout.addWidget(self.all_threads_radio)
        threads_layout.addLayout(threads_row)
        threads_layout.addWidget(self.threads_warning_label)
        memory_row = QHBoxLayout()
        memory_row.addWidget(self.custom_radio)
        memory_row.addWidget(self.memory_edit, 1)
        memory_layout = QVBoxLayout(self.memory_box)
        memory_layout.addWidget(self.maximum_radio)
        memory_layout.addWidget(self.maximum_hint_label)
        memory_layout.addLayout(memory_row)
        memory_layout.addWidget(self.memory_warning_label)
        layout = QVBoxLayout(self)
        layout.addWidget(self.hardware_box)
        layout.addWidget(self.threads_box)
        layout.addWidget(self.memory_box)
        layout.addWidget(self.error_label)
        layout.addWidget(self.buttons)

    def _show_choice(self, compute: ComputeSettings) -> None:
        """Fill the fields from ``compute``, with the number of threads this computer allows."""
        threads = compute.threads
        if threads is not None and self._available_threads is not None:
            choice = threads_to_use(compute, available_threads=self._available_threads)
            if choice.warning is not None:
                self._chosen_above_available = threads
            threads = choice.threads
        self.all_threads_radio.setChecked(threads is None)
        self.threads_radio.setChecked(threads is not None)
        self.threads_edit.setText("" if threads is None else str(threads))
        mode = compute.memory_mode
        self.maximum_radio.setChecked(not isinstance(mode, CustomBudget))
        self.custom_radio.setChecked(isinstance(mode, CustomBudget))
        if isinstance(mode, CustomBudget):
            # With a dot: retranslate_ui() sets the decimal separator of the language.
            self.memory_edit.setText(_memory_input_text(mode.requested_bytes))

    # -- state -------------------------------------------------------------------------

    @property
    def compute_settings(self) -> ComputeSettings:
        """The accepted choice; the initial one until the dialog is accepted."""
        return self._compute_settings

    def accept(self) -> None:
        """Validate the input; accept only a valid choice, else show the reason."""
        threads: int | None = None
        memory_mode: BudgetMode = (
            MAXIMUM if self._show_memory else self._compute_settings.memory_mode
        )
        if self.threads_radio.isChecked():
            try:
                threads = parse_threads(self.threads_edit.text(), self._available_threads)
            except ValueError:
                self._show_error("threads", self.threads_edit)
                return
        if self._show_memory and self.custom_radio.isChecked():
            try:
                memory_mode = CustomBudget(parse_memory_gib(self.memory_edit.text()))
            except ValueError:
                self._show_error("memory", self.memory_edit)
                return
        self._compute_settings = ComputeSettings(threads=threads, memory_mode=memory_mode)
        super().accept()

    def _show_error(self, field: Literal["threads", "memory"], edit: QLineEdit) -> None:
        """Show what is wrong with ``field`` and select its text, to be retyped at once."""
        self._error = field
        self._update_messages()
        _focus(edit)
        edit.selectAll()

    def _input_changed(self) -> None:
        self.threads_edit.setEnabled(self.threads_radio.isChecked())
        self.memory_edit.setEnabled(self.custom_radio.isChecked())
        self._error = None
        self._update_messages()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        # Qt sends LayoutRequest after a text changed or a warning appeared. It does not count
        # the lines of word-wrapped text in the minimum height, so texts could be clipped.
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            self._keep_texts_visible()
        return handled

    def _keep_texts_visible(self) -> None:
        """Keep the dialog at least as high as its texts need at the current width."""
        layout = self.layout()
        if layout is not None:
            self.setMinimumHeight(layout.totalHeightForWidth(self.width()))

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("Computation settings"))
        self.hardware_box.setTitle(self.tr("This computer"))
        cpu, memory = self._hardware.cpu, self._hardware.memory
        self.cores_label.setText(
            self.tr("Processor cores: {logical} logical, {physical} physical").format(
                logical=self._count_text(cpu.logical_cores),
                physical=self._count_text(cpu.physical_cores),
            )
        )
        self.memory_label.setText(
            self.tr("Memory: {total} in total, {available} available now").format(
                total=self._size_text(memory.total_bytes),
                available=self._size_text(memory.available_bytes),
            )
        )
        # A driver string may hold line breaks and runs of spaces.
        devices = ", ".join(
            " ".join(device.name.split()) for device in self._hardware.opencl_devices
        )
        self.devices_label.setText(
            self.tr("OpenCL devices (not used by computations): {devices}").format(
                devices=devices or self.tr("none found")
            )
        )
        self.threads_box.setTitle(self.tr("Threads"))
        self.threads_hint_label.setText(
            self.tr(
                "The distance field, the narrow gap checks of the analysis and the solidification "
                "simulation use this number of threads; the other steps use one."
            )
        )
        self.all_threads_radio.setText(self.tr("&All available threads"))
        self.threads_radio.setText(self.tr("&Number of threads:"))
        self.memory_box.setTitle(self.tr("Memory"))
        self.maximum_radio.setText(self.tr("&Maximum"))
        self.maximum_hint_label.setText(
            self.tr(
                "The maximum is the total memory minus a reserve for the operating system and "
                "other programs."
            )
        )
        self.custom_radio.setText(self.tr("C&ustom value (GiB):"))
        # A screen reader names each field after its radio button, in the same language.
        for radio, edit in (
            (self.threads_radio, self.threads_edit),
            (self.custom_radio, self.memory_edit),
        ):
            edit.setAccessibleName(without_mnemonic(radio.text()))
        self._localize_memory_input()
        self._update_messages()

    def _localize_memory_input(self) -> None:
        """Show the entered memory with the current decimal separator; keep a bad entry as is."""
        text = self.memory_edit.text()
        if parse_decimal(text) is None:
            return
        localized = localize_number(text.replace(",", C_DECIMAL_POINT), self._decimal_point())
        if localized != text:
            # Not an edit by the user: an error message on another field stays.
            blocked = self.memory_edit.blockSignals(True)
            self.memory_edit.setText(localized)
            self.memory_edit.blockSignals(blocked)

    def _update_messages(self) -> None:
        for label, text in (
            (self.threads_warning_label, self._threads_warning()),
            (self.memory_warning_label, self._memory_warning()),
            (self.error_label, self._error_text()),
        ):
            label.setText(text)
            label.setVisible(bool(text))

    def _threads_warning(self) -> str:
        """The warning of ``threads_to_use`` while the reduced number is in the field."""
        chosen, available = self._chosen_above_available, self._available_threads
        if (
            chosen is None
            or not self.threads_radio.isChecked()
            or self.threads_edit.text() != str(available)
        ):
            return ""
        return self.tr(
            "The chosen number of threads ({chosen}) is above the number available "
            "({available}); it is reduced to {available}."
        ).format(chosen=chosen, available=available)

    def _memory_warning(self) -> str:
        """The warning for an entered value above the total memory."""
        total_bytes = self._hardware.memory.total_bytes
        if total_bytes is None or not self.custom_radio.isChecked():
            return ""
        try:
            requested_bytes = parse_memory_gib(self.memory_edit.text())
        except ValueError:
            return ""
        if requested_bytes <= total_bytes:
            return ""
        return self.tr(
            "This value is above the total memory of this computer ({total}); the maximum "
            "will be used."
        ).format(total=self._size_text(total_bytes))

    def _error_text(self) -> str:
        if self._error == "memory":
            return self.tr("Invalid memory size: enter a positive number, for example 7.5.")
        if self._error == "threads":
            if self._available_threads is None:
                return self.tr("Invalid number of threads: enter a whole number, at least 1.")
            return self.tr(
                "Invalid number of threads: enter a whole number from 1 to {available}."
            ).format(available=self._available_threads)
        return ""

    def _count_text(self, count: int | None) -> str:
        return self.tr("not reported") if count is None else str(count)

    def _size_text(self, size_bytes: int | None) -> str:
        if size_bytes is None:
            return self.tr("not reported")
        number = localize_number(_memory_display_text(size_bytes), self._decimal_point())
        return f"{number} GiB"


def choose_compute_settings_dialog(window: MainWindow) -> bool:
    """Show the stored settings with this computer's hardware; store the choice after OK.

    The solidification window then drops an estimate that was made with another number of threads.

    The hardware is detected here, when the user opens the dialog, not when the app starts.
    Returns whether the user accepted the dialog; ``False`` while a background job
    runs. A failed write to the settings file is reported by
    :func:`~mrfoundry.app.compute_settings.save_compute_settings`.
    """
    if window.is_busy:
        return False
    settings = window._settings
    dialog = ComputeSettingsDialog(
        detect_hardware(),
        load_compute_settings(settings),
        decimal_point=window.decimal_point,
        available_threads=analysis_threads(),
        show_memory=False,
        parent=window,
    )
    try:
        if dialog.exec() != ComputeSettingsDialog.DialogCode.Accepted:
            return False
        save_compute_settings(settings, dialog.compute_settings)
        update_state(window)
        return True
    finally:
        dialog.deleteLater()
