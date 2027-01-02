"""The dialog that reads a measured cooling curve from a CSV file.

It shows the first lines of the file as they are, and asks for the separator, the decimal mark, the
columns with their units and the thermocouple of the simulation that the curve belongs to. A field
starts with a proposal where the first lines say it (:mod:`mrfoundry.app.measured_curve`) and
empty where they do not, and nothing is read before every field is filled. Another separator
makes other columns, so it sets them again; otherwise a field that the user has set stays.

The file is read in the thread of a :class:`~mrfoundry.app.background_jobs.JobWorker`. A file that
cannot be read with the choices leaves the dialog open, with the reason in the language of the
window. While a file is read, the dialog does not close, and it must not be deleted.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Final, cast

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.analysis.thermal_analysis import (
    CoolingCurve,
    CsvFormatError,
    DecimalMark,
    Separator,
    TemperatureUnit,
    TimeUnit,
)
from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.error_texts import describe_error, log_error
from mrfoundry.app.measured_curve import (
    CsvChoices,
    MeasuredCurve,
    ReadProblem,
    ReadProblemKind,
    first_lines,
    header_cells,
    propose,
    propose_thermocouple,
    propose_units,
    read_curve,
    read_problem,
)
from mrfoundry.app.side_panel import WrapAnywhereLabel
from mrfoundry.app.solidification_series import ThermocoupleCurve
from mrfoundry.workflow import StageReporter

__all__ = ["MeasuredCurveDialog"]

_log = logging.getLogger(__name__)

_WIDTH_PX: Final = 560
_PREVIEW_HEIGHT_PX: Final = 150
_COMBO_LETTERS: Final = 16
"""Letters that a field has room for; a longer name of a column does not widen the dialog."""


def _read(
    path: Path, choices: CsvChoices, _report_stage: StageReporter
) -> CoolingCurve | CsvFormatError:
    """The job of the worker; it returns a wrong file, which is no failure of the program."""
    try:
        return read_curve(path, choices)
    except CsvFormatError as error:
        return error


class MeasuredCurveDialog(QDialog):
    """Reads ``path`` and assigns it to one of ``thermocouples``.

    Show it with ``open()``. Once it is accepted, :attr:`measured` is the curve.
    """

    busy_changed = Signal()
    """The reading of the file has started or ended."""

    def __init__(
        self, path: Path, thermocouples: Sequence[ThermocoupleCurve], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("measuredCurveDialog")
        self._path = path
        self._thermocouples = tuple(thermocouples)
        self._worker: JobWorker | None = None
        self._choices: CsvChoices | None = None
        self._outcome: object = None
        self._problem: BaseException | None = None
        self._set_by_user: set[QComboBox] = set()
        self._is_proposing = False
        self._columns: tuple[str, ...] = ()
        self.measured: MeasuredCurve | None = None
        try:
            self._lines = first_lines(path)
        except OSError as error:
            log_error(_log, f"Measured curve {path.name} not read", error)
            self._lines = ()
            self._problem = CsvFormatError(f"{path}: cannot read file: {error}")

        layout = QVBoxLayout(self)
        self.file_label = WrapAnywhereLabel(self)
        layout.addWidget(self.file_label)
        self.preview_label = QLabel(self)
        layout.addWidget(self.preview_label)
        self.preview = QPlainTextEdit(self)
        self.preview.setReadOnly(True)
        self.preview.setTabChangesFocus(True)
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.preview.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.preview.setMinimumHeight(_PREVIEW_HEIGHT_PX)
        self.preview.setPlainText("\n".join(self._lines))
        self.preview_label.setBuddy(self.preview)
        layout.addWidget(self.preview, 1)
        self.proposal_label = self._text_label()
        layout.addWidget(self.proposal_label)

        form = QFormLayout()
        layout.addLayout(form)
        self._labels: dict[QComboBox, QLabel] = {}
        self.separator_combo = self._combo(form, (";", ","))
        self.decimal_combo = self._combo(form, (".", ","))
        self.time_combo = self._combo(form, ())
        self.time_unit_combo = self._combo(form, ("s", "ms"))
        self.temperature_combo = self._combo(form, ())
        self.temperature_unit_combo = self._combo(form, ("degC", "K"))
        self.thermocouple_combo = self._combo(form, tuple(range(len(self._thermocouples))))

        self.message_label = self._text_label()
        layout.addWidget(self.message_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.read_button = self.buttons.addButton("", QDialogButtonBox.ButtonRole.AcceptRole)
        self.read_button.setDefault(True)
        self.buttons.accepted.connect(self.read)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self._propose()
        for combo in self._labels:
            combo.currentIndexChanged.connect(partial(self._on_changed, combo))
        self.retranslate_ui()
        self.resize(_WIDTH_PX, self.sizeHint().height())

    def _text_label(self) -> QLabel:
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _combo(self, form: QFormLayout, values: Sequence[object]) -> QComboBox:
        """A field without a choice yet; the texts are set with the language."""
        combo = QComboBox(self)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(_COMBO_LETTERS)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for value in values:
            combo.addItem("", value)
        combo.setCurrentIndex(-1)
        label = QLabel(self)
        label.setBuddy(combo)
        form.addRow(label, combo)
        self._labels[combo] = label
        return combo

    # -- the choices -------------------------------------------------------------------

    def _propose(self) -> None:
        """Set the fields that the user has not set to what the first lines say."""

        def set_value(combo: QComboBox, value: object) -> None:
            if combo not in self._set_by_user:
                combo.setCurrentIndex(-1 if value is None else combo.findData(value))

        self._is_proposing = True
        try:
            chosen = None
            if self.separator_combo in self._set_by_user:
                chosen = cast("Separator", self.separator_combo.currentData())
            proposal = propose(self._lines, chosen)
            set_value(self.separator_combo, proposal.separator)
            set_value(self.decimal_combo, proposal.decimal_mark)
            separator = proposal.separator
            columns = () if separator is None else header_cells(self._lines, separator)
            if columns != self._columns:
                self._columns = columns
                for combo in (self.time_combo, self.temperature_combo):
                    self._set_by_user.discard(combo)
                    combo.clear()
                    for number in range(len(columns)):
                        combo.addItem(self._column_text(number), number)
            set_value(self.time_combo, proposal.time_column)
            set_value(self.temperature_combo, proposal.temperature_column)
            temperature_name = self._column_name(self.temperature_combo)
            time_unit, temperature_unit = propose_units(
                self._column_name(self.time_combo), temperature_name
            )
            set_value(self.time_unit_combo, time_unit)
            set_value(self.temperature_unit_combo, temperature_unit)
            names = [curve.name for curve in self._thermocouples]
            set_value(
                self.thermocouple_combo, propose_thermocouple(names, temperature_name, self._path)
            )
        finally:
            self._is_proposing = False

    def _column_name(self, combo: QComboBox) -> str:
        number = combo.currentData()
        return "" if number is None else self._columns[number]

    def _on_changed(self, combo: QComboBox, _index: int) -> None:
        if self._is_proposing:
            return
        self._set_by_user.add(combo)
        self._propose()
        self._problem = None  # it was about other choices
        self._update_state()

    def choices(self) -> CsvChoices | None:
        """The choices for the reader; ``None`` while a field is empty."""
        if any(combo.currentIndex() < 0 for combo in self._labels):
            return None
        return CsvChoices(
            separator=cast("Separator", self.separator_combo.currentData()),
            decimal_mark=cast("DecimalMark", self.decimal_combo.currentData()),
            time_column=self.time_combo.currentData(),
            time_unit=cast("TimeUnit", self.time_unit_combo.currentData()),
            temperature_column=self.temperature_combo.currentData(),
            temperature_unit=cast("TemperatureUnit", self.temperature_unit_combo.currentData()),
        )

    # -- reading -----------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether the file is being read."""
        return self._worker is not None

    @property
    def file_name(self) -> str:
        """The name of the file."""
        return self._path.name

    def read(self) -> None:
        """Read the file with the choices; the dialog is accepted when that succeeds."""
        choices = self.choices()
        if self.is_busy or choices is None:
            return
        self._problem = self._outcome = None
        worker = JobWorker(partial(_read, self._path, choices))
        # Bound methods of the dialog: the signals come from the worker thread and are queued.
        worker.succeeded.connect(self._keep_outcome)
        worker.failed.connect(self._keep_outcome)
        worker.finished.connect(self._reading_ended)
        self._worker = worker
        self._update_state()
        worker.start()
        self.busy_changed.emit()

    def _keep_outcome(self, outcome: object) -> None:
        self._outcome = outcome

    def _reading_ended(self) -> None:
        worker, outcome = self._worker, self._outcome
        if worker is None:
            return
        self._worker = self._outcome = None
        worker.deleteLater()
        if isinstance(outcome, CoolingCurve):
            self.measured = MeasuredCurve(
                self._path.name, outcome, self.thermocouple_combo.currentData()
            )
        elif isinstance(outcome, BaseException):
            log_error(_log, f"Measured curve {self._path.name} not read", outcome)
            self._problem = outcome
        self._update_state()
        self.busy_changed.emit()
        if self.measured is not None:
            self.accept()

    def reject(self) -> None:
        """Close without a curve, but not while the file is read."""
        if not self.is_busy:
            super().reject()

    # -- texts -------------------------------------------------------------------------

    def _update_state(self) -> None:
        busy = self.is_busy
        for combo in self._labels:
            combo.setEnabled(not busy)
        self.read_button.setEnabled(not busy and self.choices() is not None)
        cancel = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setEnabled(not busy)
        self.message_label.setText(self.message_text())

    def message_text(self) -> str:
        """What is missing or wrong, or that the file is being read."""
        if self.is_busy:
            return self.tr("Reading {file}...").format(file=self._path.name)
        if isinstance(self._problem, CsvFormatError):
            return self._problem_text(read_problem(self._problem, self._path))
        if isinstance(self._problem, MemoryError):
            return self.tr("There is not enough memory to read the file. Close other programs.")
        if self._problem is not None:
            return describe_error(self._problem)
        if self.choices() is None:
            return self.tr("Fill in every field to read the file.")
        return ""

    def _problem_text(self, problem: ReadProblem) -> str:
        kind = ReadProblemKind
        text = {
            kind.NO_ACCESS: self.tr("The file cannot be read. Check that it exists."),
            kind.NOT_UTF8: self.tr(
                "The file is not UTF-8 text. Save it again as CSV with the encoding UTF-8."
            ),
            kind.COMMA_TWICE: self.tr(
                "The comma cannot be the separator and the decimal mark at the same time."
            ),
            kind.SAME_COLUMN: self.tr("The time and the temperature are the same column."),
            kind.TOO_SHORT: self.tr("The file has fewer than two rows with values."),
            kind.NO_HEADER: self.tr(
                "The file has no names of the columns. Its first row must hold them."
            ),
            kind.TIME_UNIT: self.tr("The name of the time column says another unit."),
            kind.TEMPERATURE_UNIT: self.tr("The name of the temperature column says another unit."),
            kind.OPEN_QUOTE: self.tr("A quotation mark is not closed in this line."),
            kind.CELL_COUNT: self.tr(
                "The line does not have as many cells as the row with the names of the columns."
            ),
            kind.DECIMAL_MARK: self.tr("A number has another decimal mark than the chosen one."),
            kind.TIME_NO_NUMBER: self.tr("The cell in the time column is not a number."),
            kind.TEMPERATURE_NO_NUMBER: self.tr(
                "The cell in the temperature column is not a number."
            ),
            kind.TIME_ORDER: self.tr("The time is not later than in the row before."),
            kind.BELOW_ZERO: self.tr("The temperature is below absolute zero."),
            kind.OTHER: self.tr("The file cannot be read with these choices."),
        }[problem.kind]
        if problem.line is None:
            return text
        return self.tr("Line {line}: {problem}").format(line=problem.line, problem=text)

    def _column_text(self, number: int) -> str:
        return f"{number + 1}: {self._columns[number]}"

    def _thermocouple_text(self, number: int) -> str:
        curve = self._thermocouples[number]
        text = self.tr("{number}: {name}")
        if not curve.interpolated:
            text = self.tr("{number} (voxel): {name}")
        return text.format(number=number + 1, name=" ".join(curve.name.split()))

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every text in the current language."""
        self.setWindowTitle(self.tr("Load measured curve"))
        self.file_label.set_full_text(self.tr("File: {file}").format(file=self._path.name))
        self.preview_label.setText(self.tr("&First lines of the file:"))
        self.proposal_label.setText(
            self.tr(
                "What is filled in below is a proposal from these lines and the names. Check every "
                "field before you read the file."
            )
        )
        for combo, text in {
            self.separator_combo: self.tr("&Separator:"),
            self.decimal_combo: self.tr("&Decimal mark:"),
            self.time_combo: self.tr("&Time column:"),
            self.time_unit_combo: self.tr("&Unit of the time:"),
            self.temperature_combo: self.tr("T&emperature column:"),
            self.temperature_unit_combo: self.tr("U&nit of the temperature:"),
            self.thermocouple_combo: self.tr("Thermocouple of the si&mulation:"),
        }.items():
            self._labels[combo].setText(text)
            combo.setPlaceholderText(self.tr("Choose..."))
        texts = {
            ";": self.tr("Semicolon ;"),
            ",": self.tr("Comma ,"),
            ".": self.tr("Point ."),
            "s": "s",
            "ms": "ms",
            "degC": "°C",
            "K": "K",
        }
        for combo in (
            self.separator_combo,
            self.decimal_combo,
            self.time_unit_combo,
            self.temperature_unit_combo,
        ):
            for item in range(combo.count()):
                combo.setItemText(item, texts[combo.itemData(item)])
        for number in range(len(self._thermocouples)):
            self.thermocouple_combo.setItemText(number, self._thermocouple_text(number))
        self.read_button.setText(self.tr("&Read"))
        self._update_state()
