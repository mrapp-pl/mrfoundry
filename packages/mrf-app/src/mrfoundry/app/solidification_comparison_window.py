"""A window that shows two results files of the solidification simulation side by side.

:class:`SolidificationComparisonWindow` takes two results files, A and B, and shows the rows of
:mod:`mrfoundry.app.solidification_comparison`: the times of both runs with the difference B minus
A, and the inputs that differ. It gives no verdict, and no color says that a run is better. What a
file does not hold is called unknown. Above the tables are the notes: what stands against a
comparison, such as another casting or another voxel size. The warnings of both files have a tab of
their own.

**Reading.** One file at a time is read in the thread of a
:class:`~mrfoundry.app.background_jobs.JobWorker`, as in
:mod:`mrfoundry.app.solidification_results_window`. Only a small record of it stays in memory, not
its fields. While a file is read, the window refuses to close. A file that cannot be read, or that
is replaced meanwhile, gives a message, and both runs that are shown stay.

**The window does not follow its files.** It keeps the runs that it has read. When it reads one
file, it also looks whether the other one was replaced since, and says so.

**Closing** only hides the window: the two records are small, so they are there again when the
window is opened the next time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtGui import QCloseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.error_texts import describe_error, log_error
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.project_panel import DATE_TIME_FORMAT, format_analysis_time
from mrfoundry.app.side_panel import WrapAnywhereLabel
from mrfoundry.app.solidification_comparison import (
    Cell,
    Comparison,
    InputKind,
    InputRow,
    Note,
    NoteKind,
    ResultKind,
    ResultRow,
    RunRecord,
    Word,
    compare_runs,
    load_run_record,
)
from mrfoundry.app.solidification_dialog_texts import _property_label
from mrfoundry.app.solidification_job import FileMark, file_mark
from mrfoundry.app.solidification_texts import kind_text, time_text
from mrfoundry.app.window_placement import fit_to_screen
from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import (
    NewerResultsVersionError,
    ResultsFileError,
    ResultsFileTooLargeError,
    UnsupportedResultsVersionError,
)
from mrfoundry.workflow import StageReporter, format_megabytes

__all__ = ["RUN_NAMES", "SolidificationComparisonWindow"]

_log = logging.getLogger(__name__)

RUN_NAMES: Final = ("A", "B")
"""What the two runs are called, in every language."""

_DEFAULT_SIZE_PX: Final = (960, 720)
_MIN_WIDTH_PX: Final = 560
_TABLE_MIN_HEIGHT_PX: Final = 90
"""Least height of a table; it scrolls."""
_WRAP_WIDTH_PX: Final = 160
"""A word of the texts with a file name breaks anywhere when it is wider than this."""
_NS_PER_S: Final = 1e9
_RESULT_COLUMNS: Final = 5
_INPUT_COLUMNS: Final = 3


class _FileChangedError(Exception):
    """The file was replaced while it was read, so it is not known which run was read."""


@dataclass(frozen=True)
class _Run:
    """A file that has been read."""

    path: Path
    record: RunRecord
    mark: FileMark | None


@dataclass(frozen=True)
class _Reading:
    """What the job found: the run or why there is none, and whether the other file is the same."""

    outcome: _Run | Exception
    other_changed: bool


def _read(path: Path, other: _Run | None, _report_stage: StageReporter) -> _Reading:
    """The job of the worker thread.

    Every error is returned, not raised: the window logs it itself, and the other file is looked at
    in any case. The look is here because a file on a network share can take long to answer.
    """
    outcome: _Run | Exception
    before = file_mark(path)
    try:
        record = load_run_record(path)
        if file_mark(path) != before:
            raise _FileChangedError(path.name)
        outcome = _Run(path, record, before)
    except Exception as error:  # the window says what failed, whatever it is
        outcome = error
    return _Reading(outcome, other is not None and file_mark(other.path) != other.mark)


class SolidificationComparisonWindow(QWidget):
    """Compares two results files; see the module docstring.

    ``near`` gives the folder in which the file dialog starts while no file is open here.

    The window must not be deleted while :attr:`is_busy`: Qt ends the process when the thread of a
    job is destroyed. It refuses to close then, but Qt does not ask it when its parent closes or is
    deleted, so whoever owns the window has to check.
    """

    busy_changed = Signal()
    """A file begins to be read, or has been read."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT,
        near: Callable[[], Path | None] = lambda: None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("solidificationComparisonWindow")
        self._decimal_point = decimal_point
        self._near = near
        self._runs: list[_Run | None] = [None, None]
        self._changed = [False, False]
        self._comparison: Comparison | None = None
        self._worker: JobWorker | None = None
        self._reading: tuple[int, Path] | None = None
        self._next: Path | None = None
        """The file that is read as run B after the present one."""
        self._outcome: object = None
        self._problem: tuple[Path, BaseException] | None = None
        self._close_refused = False
        self._blocked_text = ""

        layout = QVBoxLayout(self)
        layout.addStrut(_MIN_WIDTH_PX)
        files = QGridLayout()
        files.setColumnStretch(1, 1)
        self.open_buttons: list[QPushButton] = []
        self.file_labels: list[WrapAnywhereLabel] = []
        for number in range(len(RUN_NAMES)):
            button = QPushButton(self)
            button.setAutoDefault(False)
            button.clicked.connect(partial(self._on_open_clicked, number))
            files.addWidget(button, number, 0)
            label = self._file_text_label()
            files.addWidget(label, number, 1)
            self.open_buttons.append(button)
            self.file_labels.append(label)
        layout.addLayout(files)
        self.message_label = self._file_text_label()
        layout.addWidget(self.message_label)
        self.notes_label = self._file_text_label()
        layout.addWidget(self.notes_label)

        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs, 1)
        self.results_table = self._table(_RESULT_COLUMNS)
        self.inputs_label = QLabel(self)
        self.inputs_label.setTextFormat(Qt.TextFormat.PlainText)
        self.inputs_label.setWordWrap(True)
        self.inputs_table = self._table(_INPUT_COLUMNS)
        lower = QWidget(self)
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.addWidget(self.inputs_label)
        lower_layout.addWidget(self.inputs_table, 1)
        self.tables = QSplitter(Qt.Orientation.Vertical, self)
        self.tables.addWidget(self.results_table)
        self.tables.addWidget(lower)
        self.tables.setChildrenCollapsible(False)
        for index in range(self.tables.count()):
            self.tables.setStretchFactor(index, 1)
        self.tables.setSizes([_DEFAULT_SIZE_PX[1]] * self.tables.count())  # equal shares
        self.tabs.addTab(self.tables, "")

        page = QWidget(self)
        page_layout = QHBoxLayout(page)
        self.warnings_labels: list[QLabel] = []
        self.warnings_texts: list[QPlainTextEdit] = []
        for _run in RUN_NAMES:
            column = QVBoxLayout()
            heading = QLabel(page)
            heading.setWordWrap(True)
            text = QPlainTextEdit(page)
            text.setReadOnly(True)
            text.setTabChangesFocus(True)
            heading.setBuddy(text)
            column.addWidget(heading)
            column.addWidget(text, 1)
            page_layout.addLayout(column, 1)
            self.warnings_labels.append(heading)
            self.warnings_texts.append(text)
        self.tabs.addTab(page, "")

        fit_to_screen(self, _DEFAULT_SIZE_PX)
        self.retranslate_ui()

    def _file_text_label(self) -> WrapAnywhereLabel:
        """A label for a text with a file name, which is never markup and can be one long word."""
        label = WrapAnywhereLabel(self)
        label.wrap_width_px = _WRAP_WIDTH_PX
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        return label

    def _table(self, columns: int) -> QTableWidget:
        table = QTableWidget(0, columns, self)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Tab leaves the table; the arrow keys move in it.
        table.setTabKeyNavigation(False)
        table.setMinimumHeight(_TABLE_MIN_HEIGHT_PX)
        table.verticalHeader().hide()
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setHighlightSections(False)
        return table

    # -- size --------------------------------------------------------------------------

    def _keep_texts_whole(self) -> None:
        """Let the window be no lower than its texts need at the present width.

        Qt takes the least height of a window from texts of one line, which cuts off wrapped ones.
        """
        layout = self.layout()
        if layout is not None:
            height = layout.totalMinimumHeightForWidth(self.width())
            if height != self.minimumHeight():
                self.setMinimumHeight(height)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._keep_texts_whole()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:  # a text or a part has changed
            self._keep_texts_whole()
        return handled

    # -- reading -----------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether a file is being read."""
        return self._worker is not None

    @property
    def paths(self) -> tuple[Path | None, ...]:
        """The files that are shown."""
        return tuple(None if run is None else run.path for run in self._runs)

    @property
    def comparison(self) -> Comparison | None:
        """What is shown; ``None`` until both files have been read."""
        return self._comparison

    def set_blocked(self, reason: str) -> None:
        """Let no file be opened while another job runs; ``reason`` is empty when none does."""
        self._blocked_text = reason
        self._update_buttons()

    def _update_buttons(self) -> None:
        for button in self.open_buttons:
            button.setEnabled(not self.is_busy and not self._blocked_text)
            button.setToolTip(self._blocked_text)

    def _on_open_clicked(self, number: int, _checked: bool = False) -> None:
        self.choose_file(number)

    def choose_file(self, number: int) -> None:
        """Ask for the results file of run ``number``, 0 or 1, and read it."""
        shown = [run.path for run in (self._runs[number], self._runs[1 - number]) if run]
        near = shown[0] if shown else self._near()
        name, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Open results file {run}").format(run=RUN_NAMES[number]),
            "" if near is None else str(near.parent),
            QCoreApplication.translate(
                "SolidificationResultsWindow", "Results files (*.h5);;All files (*)"
            ),
        )
        if name:
            self.open_file(number, Path(name))

    def open_file(self, number: int, path: Path) -> bool:
        """Start reading ``path`` as run ``number``, 0 or 1; :attr:`busy_changed` tells the end.

        Returns ``False``, and does nothing, while any job runs.
        """
        if self.is_busy or self._blocked_text:
            return False
        self._next = None
        self._begin_reading(number, path)
        return True

    def open_files(self, first: Path, second: Path) -> bool:
        """Show the runs of two files in place of those that are shown, as A and B.

        They are read one after the other. When the first one cannot be read, the second one is not
        read: the message is about one file. Returns as :meth:`open_file`.
        """
        if self.is_busy or self._blocked_text:
            return False
        self._runs = [None, None]
        self._changed = [False, False]
        self._compare()
        self._update_texts()
        self._next = second
        self._begin_reading(0, first)
        return True

    def _begin_reading(self, number: int, path: Path) -> None:
        self._problem = None
        self._outcome = None
        self._reading = number, path
        worker = JobWorker(partial(_read, path, self._runs[1 - number]))
        # Bound methods of the window: the signals come from the worker thread and are queued.
        worker.succeeded.connect(self._keep_outcome)
        worker.failed.connect(self._keep_outcome)
        worker.finished.connect(self._reading_ended)
        self._worker = worker
        self._update_buttons()
        self._update_message()
        worker.start()
        self.busy_changed.emit()

    def _keep_outcome(self, outcome: object) -> None:
        """Keep what the job returned until its thread has ended."""
        self._outcome = outcome

    def _reading_ended(self) -> None:
        worker, reading = self._worker, self._reading
        outcome, self._outcome = self._outcome, None
        if worker is None or reading is None:
            return
        number, path = reading
        self._worker = self._reading = None
        self._close_refused = False
        worker.deleteLater()
        if isinstance(outcome, _Reading):
            self._changed[1 - number] = outcome.other_changed
            outcome = outcome.outcome
        if isinstance(outcome, _Run):
            before = self._runs[number]
            self._runs[number] = outcome
            try:
                self._compare()
                self._changed[number] = False
            except Exception as error:  # whatever fails, the window must say so and go on
                self._runs[number] = before
                self._compare()
                outcome = error
        if isinstance(outcome, BaseException):
            # It also frees the traceback, which holds the arrays that were read.
            log_error(_log, f"Results file {path.name} not compared", outcome)
            self._problem = (path, outcome)
        following, self._next = self._next, None
        if following is not None and self._problem is None:
            self._update_texts()
            self._begin_reading(1, following)
            return
        self._update_buttons()
        self._update_message()
        self._update_texts()
        self.busy_changed.emit()

    def _compare(self) -> None:
        first, second = self._runs
        self._comparison = (
            None
            if first is None or second is None
            else compare_runs(first.record, second.record, self._decimal_point())
        )

    # -- closing -----------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Refuse while a file is read."""
        if self.is_busy:
            event.ignore()
            self._close_refused = True
            self._update_message()
            return
        super().closeEvent(event)

    # -- texts -------------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        self.setWindowTitle(self.tr("Compare solidification results"))
        # The mnemonics are the names of the runs.
        self.open_buttons[0].setText(self.tr("Open file &A..."))
        self.open_buttons[1].setText(self.tr("Open file &B..."))
        self.tabs.setTabText(0, self.tr("Comparison"))
        self.tabs.setTabText(1, self.tr("Warnings"))
        self.results_table.setAccessibleName(self.tr("Results of both runs"))
        self.inputs_table.setAccessibleName(self.tr("Inputs that differ"))
        self.results_table.setHorizontalHeaderLabels(
            [
                self.tr("Result"),
                *RUN_NAMES,
                self.tr("B minus A [s]"),
                self.tr("B minus A [% of A]"),
            ]
        )
        self.inputs_table.setHorizontalHeaderLabels([self.tr("Input"), *RUN_NAMES])
        self._compare()  # the decimal separator can be another one
        self._update_message()
        self._update_texts()

    def _update_message(self) -> None:
        text = self.message_text()
        self.message_label.set_full_text(text)
        self.message_label.setVisible(bool(text))

    def message_text(self) -> str:
        """What happens to the file that was asked for last, and which shown file was replaced."""
        if self._reading is not None:
            _number, path = self._reading
            if self._close_refused:
                return QCoreApplication.translate(
                    "SolidificationResultsWindow",
                    "{file} is still being read. Close the window when it has been read.",
                ).format(file=path.name)
            return QCoreApplication.translate(
                "SolidificationResultsWindow", "Reading {file}..."
            ).format(file=path.name)
        lines = []
        if self._problem is not None:
            path, error = self._problem
            lines.append(
                QCoreApplication.translate(
                    "SolidificationResultsWindow", "{file} was not opened. {reason}"
                ).format(file=path.name or str(path), reason=self._reason(error))
            )
        lines += [
            self.tr(
                "File {run} was changed or removed after it was read. The window shows the run "
                "that it has read. Open the file again to compare the new one."
            ).format(run=name)
            for name, run, changed in zip(RUN_NAMES, self._runs, self._changed, strict=True)
            if run is not None and changed
        ]
        return "\n".join(lines)

    def _reason(self, error: BaseException) -> str:
        """Why a file was not opened, in the words of the results window."""
        if isinstance(error, _FileChangedError):
            return self.tr("It was changed while it was being read. Open it again.")
        if isinstance(error, ImportError):
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "This installation cannot read results files, because it has no h5py component.",
            )
        if isinstance(error, NewerResultsVersionError):
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "It was made by a newer version of mrFOUNDRY. Update mrFOUNDRY to open it.",
            )
        if isinstance(error, UnsupportedResultsVersionError):
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "This version of mrFOUNDRY does not read its format. Run the simulation again.",
            )
        if isinstance(error, ResultsFileTooLargeError):
            size, limit = (
                localize_number(text, self._decimal_point())
                for text in format_megabytes(error.size_bytes, error.limit_bytes)
            )
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "It holds {size} MB of data, more than the {limit} MB that can be read.",
            ).format(size=size, limit=limit)
        if isinstance(error, ResultsFileError):
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "It is damaged or is not a results file of a solidification run.",
            )
        if isinstance(error, MemoryError):
            return QCoreApplication.translate(
                "SolidificationResultsWindow",
                "There is not enough memory to read it. Close other programs.",
            )
        return describe_error(error)

    def _file_text(self, number: int) -> str:
        run = self._runs[number]
        if run is None:
            return self.tr("No results file is open.")
        written = None if run.mark is None else _date_of(run.mark)
        if written is None:
            return run.path.name
        return self.tr("{file}, written {time}").format(
            file=run.path.name, time=format_analysis_time(written, DATE_TIME_FORMAT)
        )

    def _update_texts(self) -> None:
        """Everything that is shown of the two runs."""
        for number, run in enumerate(self._runs):
            self.file_labels[number].set_full_text(self._file_text(number))
            warnings = () if run is None else run.record.warnings
            if run is None:
                heading = self.tr("{run}: no file is open.")
            elif warnings:
                heading = self.tr("{run}: warnings in the file, in English ({count}):")
            else:
                heading = self.tr("{run}: the file holds no warnings.")
            self.warnings_labels[number].setText(
                heading.format(run=RUN_NAMES[number], count=len(warnings))
            )
            text = "\n".join(f"• {warning}" for warning in warnings)
            if self.warnings_texts[number].toPlainText() != text:
                self.warnings_texts[number].setPlainText(text)
        comparison = self._comparison
        notes = self.notes_text()
        self.notes_label.set_full_text(notes)
        self.notes_label.setVisible(bool(notes))
        self._fill(
            self.results_table,
            [] if comparison is None else [self.result_texts(row) for row in comparison.results],
        )
        self._fill(
            self.inputs_table,
            [] if comparison is None else [self.input_texts(row) for row in comparison.inputs],
        )
        self.inputs_label.setText(self.inputs_text())
        self.inputs_table.setVisible(comparison is not None and bool(comparison.inputs))

    @staticmethod
    def _fill(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
        table.setRowCount(len(rows))
        for number, texts in enumerate(rows):
            for column, text in enumerate(texts):
                table.setItem(number, column, QTableWidgetItem(text))

    def notes_text(self) -> str:
        """What has to be known about the comparison, one note per line."""
        if self._comparison is None:
            return self.tr("Open two results files to compare them.")
        return "\n".join(
            [
                # The same words as in the results window.
                QCoreApplication.translate(
                    "SolidificationResultsWindow",
                    "Simulation of the heat flow, not compared with measured castings.",
                ),
                *(self._note_text(note) for note in self._comparison.notes),
            ]
        )

    def _note_text(self, note: Note) -> str:
        run = RUN_NAMES[note.runs[0]]
        both = len(note.runs) == len(RUN_NAMES)
        time = "" if note.time is None else time_text(note.time)
        first, second = note.texts or ("", "")
        match note.kind:
            case NoteKind.CASTING_DIFFERS:
                text = self.tr("The casting is not the same in both runs.")
            case NoteKind.CASTING_UNKNOWN:
                text = (
                    self.tr("Neither file says which casting it is for: it may not be the same.")
                    if both
                    else self.tr(
                        "File {run} does not say which casting it is for: it may not be the same."
                    )
                )
            case NoteKind.VOXEL_SIZE_DIFFERS:
                text = self.tr(
                    "The voxel size differs (A: {first}, B: {second}). That alone changes the "
                    "times."
                )
            case NoteKind.SOLVER_DIFFERS:
                text = self.tr(
                    "Different versions of the solver calculated the runs (A: {first}, B: "
                    "{second}). That alone can change the times."
                )
            case NoteKind.SOLVER_UNKNOWN:
                text = (
                    self.tr("Neither file says which version of the solver calculated it.")
                    if both
                    else self.tr(
                        "File {run} does not say which version of the solver calculated it."
                    )
                )
            case NoteKind.STOPPED:
                text = self.tr("Run {run} was stopped by the user at {time}.")
            case NoteKind.UNFINISHED:
                text = self.tr("Run {run} ended at {time}, before all metal was solid.")
            case NoteKind.UNEXPLAINED:
                text = self.tr(
                    "The runs calculated different times although no input that the files hold "
                    "differs. A results file does not hold everything, for example not the exact "
                    "shape of the risers."
                )
            case NoteKind.BODIES_UNKNOWN:
                text = (
                    self.tr("Neither file holds the times of the single bodies.")
                    if both
                    else self.tr("File {run} does not hold the times of the single bodies.")
                )
            case NoteKind.NO_WORKFLOW_RECORD:
                text = (
                    self.tr(
                        "Neither file says how its run was prepared, so warnings of the runs can "
                        "be missing."
                    )
                    if both
                    else self.tr(
                        "File {run} does not say how its run was prepared, so warnings of the run "
                        "can be missing."
                    )
                )
        return text.format(run=run, time=time, first=first, second=second)

    def inputs_text(self) -> str:
        """The line above the inputs that differ."""
        if self._comparison is None:
            return ""
        count = len(self._comparison.inputs)
        if not count:
            return self.tr("No input that the files hold differs.")
        return self.tr(
            "Inputs that differ or are not known ({count}). The other inputs that are compared are "
            "equal; sources, notes and labels of the values are not compared."
        ).format(count=count)

    def result_texts(self, row: ResultRow) -> tuple[str, ...]:
        """The cells of a row of the results."""
        titles = {
            ResultKind.ALL_METAL: self.tr("All metal solid after"),
            ResultKind.UNFINISHED: self.tr("Metal not solid at the end"),
            ResultKind.END: self.tr("End of the run"),
            ResultKind.VOXEL_SIZE: self.tr("Voxel size"),
            ResultKind.SOLVER: self.tr("Version of the solver"),
        }
        if row.kind is ResultKind.BODY:
            title = self.tr("{body} solid after").format(body=_body_name(row.name, row.category))
        else:
            title = titles[row.kind]
        cells = (row.first, row.second, row.difference, row.percent)
        return (title, *(self.cell_text(cell) for cell in cells))

    def input_texts(self, row: InputRow) -> tuple[str, ...]:
        """The cells of a row of the inputs."""
        return self._input_title(row), self.cell_text(row.first), self.cell_text(row.second)

    def _input_title(self, row: InputRow) -> str:
        titles = {
            InputKind.CASTING: self.tr("Surface of the casting"),
            InputKind.VOXEL_SIZE: self.tr("Voxel size"),
            InputKind.BODIES: self.tr("Bodies"),
            InputKind.BODY: self.tr("Body: {subject}"),
            InputKind.BODY_SHAPE: self.tr("Shape and place of the body: {subject}"),
            InputKind.OPEN_TOPS: self.tr("Bodies with an open top"),
            InputKind.CUT_FACES: self.tr("Bodies cut at a side without sand"),
            InputKind.ALLOY: self.tr("Alloy"),
            InputKind.SAND: self.tr("Sand"),
            InputKind.MATERIALS: self.tr("Material data"),
            InputKind.THERMAL_MODEL: self.tr("{subject}: thermal model"),
            InputKind.PROPERTY: self.tr("{subject}: {property}"),
            InputKind.CONTACT: self.tr("Contact {subject}: {property}"),
            InputKind.POUR_TEMPERATURE: self.tr("Pouring temperature"),
            InputKind.MOLD_TEMPERATURE: self.tr("Mold temperature"),
            InputKind.SAND_THICKNESS: self.tr("Sand thickness (x min; x max; y min; ...)"),
            InputKind.SAND_USED: self.tr(
                "Sand thickness in whole voxels (x min; x max; y min; ...)"
            ),
            InputKind.MOLD_ABOVE_TOP: self.tr("Mold above the open top"),
            InputKind.OUTER_SIDE: self.tr("Outer side of the mold {subject}"),
            InputKind.OPEN_METAL: self.tr("Open metal surface"),
            InputKind.END_TIME: self.tr("Latest end of the run"),
            InputKind.OUTPUT_TIMES: self.tr("Times of stored states"),
            InputKind.STOP_WHEN_SOLID: self.tr("End when all metal is solid"),
            InputKind.LONG_STEPS: self.tr("Longer time steps in the mold"),
            InputKind.TIME_STEP: self.tr("Time step (share of the largest possible)"),
            InputKind.SETTING: self.tr("Setting {subject}"),
            InputKind.GRID_PLACEMENT: self.tr("Placement of the voxel grid"),
            InputKind.MAX_VOXELS: self.tr("Limit of the number of voxels"),
            InputKind.THERMOCOUPLE: self.tr("Thermocouple {subject} (x; y; z)"),
            InputKind.OBSERVERS: self.tr("Additional evaluations"),
            InputKind.UPDATE_STEP: self.tr("Calculation step of the solver"),
            InputKind.GRID_VERSION: self.tr("Version of the voxel grid generator"),
            InputKind.CONTACT_AREA: self.tr("Correction of the contact area (version)"),
            InputKind.WORKFLOW_VERSION: self.tr("Version of the preparation of the run"),
        }
        # A contact whose data are missing has no property.
        prop = _property_label(row.prop) if row.prop else MISSING
        # One pass, so that braces in the name of a body stay as they are.
        return titles[row.kind].format(subject=row.subject, property=prop).strip()

    def cell_text(self, cell: Cell) -> str:
        """One cell of a row in the current language."""
        match cell.word:
            case Word.TEXT:
                return cell.text
            case Word.UNKNOWN:
                return self.tr("unknown")
            case Word.ABSENT:
                return self.tr("not in this run")
            case Word.NOT_GIVEN:
                return self.tr("not given")
            case Word.NOTHING:
                return MISSING
            case Word.TIME:
                assert cell.time is not None  # Word.TIME always has one
                return time_text(cell.time)
            case Word.NOT_SOLID:
                text = self.tr("{volume} cm³ ({percent} %) not solid at the end")
                return text.format(volume=cell.text, percent=cell.more)
            case Word.ALL_SOLID:
                return self.tr("none")
            case Word.NO_VOXEL:
                return self.tr("no voxel, so no time")
            case Word.YES:
                return self.tr("yes")
            case Word.NO:
                return self.tr("no")
            case Word.BODY:
                kind = self._kind(cell.category)
                volume = f"{cell.more} cm³" if cell.more else self.tr("volume unknown")
                return ", ".join(text for text in (kind, cell.text, volume) if text)
            case Word.RANGE:
                text = self.tr("{low} to {high} ({count} points)")
                return text.format(low=cell.text, high=cell.more, count=cell.count)
            case Word.POINT:
                text = self.tr("{value} (point {number}, the first that differs)")
                return text.format(value=cell.text, number=cell.count)
            case Word.NO_HEAT:
                return self.tr("no heat passes")
            case Word.SYMMETRY:
                return self.tr("plane of symmetry")
            case Word.HELD_AT:
                return self.tr("held at {temperature}").format(temperature=cell.text)

    def _kind(self, category: MaterialCategory | None) -> str:
        if category is None:
            return self.tr("kind unknown")
        if category.is_metal:
            return kind_text(category)
        texts = {
            MaterialCategory.SAND: self.tr("Core"),
            MaterialCategory.CHILL: self.tr("Chill"),
            MaterialCategory.SLEEVE: self.tr("Sleeve"),
        }
        return texts[category]


def _date_of(mark: FileMark) -> datetime | None:
    try:
        return datetime.fromtimestamp(mark.modified_ns / _NS_PER_S, UTC)
    except (OverflowError, ValueError, OSError):  # a time that no calendar date has
        return None


def _body_name(name: str, category: MaterialCategory | None) -> str:
    """The kind of a metal body, with its name when it is not the casting."""
    if category is None:
        return name
    kind = kind_text(category)
    return kind if category is MaterialCategory.CASTING else f"{kind} ({name})"
