"""The window that runs several solidification simulations of the open project one by one.

:class:`SolidificationListWindow` shows the rows of a
:class:`~mrfoundry.app.solidification_list.SolidificationList`, which has the rules. The user adds
input files, each with a results file, presses "Estimate all" and then starts the list, which needs
nobody until its end. Two finished rows can be compared in the window of
:mod:`mrfoundry.app.solidification_comparison_window`. Nothing says which row is better.

**All questions come before the start**, also the one about results files that are there already.

**The lower part** has the texts of the chosen rows, which are those of the window for a single
simulation: the estimate with its warnings and missing inputs, the result with its warnings, or the
reason of an error. The sheet of a run can only be saved as long as its row is in the list; the
window asks before the sheet goes when it is all that is left of a run.

**The list is not stored,** and the program does not keep the computer awake. The window says both.

**The owner** (:mod:`mrfoundry.app.main_window_solidification`) gives the state of the main window
with :meth:`SolidificationListWindow.set_state` and must not delete the window while
:attr:`SolidificationListWindow.is_busy`: Qt does not ask it when its parent closes.

The warnings, the missing inputs and the reasons of errors are in English, as in the window for a
single simulation. Everything else is translated.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.cli_solidify import _unique
from mrfoundry.app.compute_settings import ThreadChoice
from mrfoundry.app.error_texts import plain_box_text
from mrfoundry.app.feeding_zone_rows import MISSING
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.app.side_panel import SelectableLabel, plain_tool_tip
from mrfoundry.app.solidification_dialog import RESULTS_SUFFIX
from mrfoundry.app.solidification_dialog_texts import (
    error_detail,
    error_message,
    obstacle_text,
    outcome_lines,
    preview_lines,
    run_stage_text,
    sheet_failure_lines,
)
from mrfoundry.app.solidification_job import _was_changed
from mrfoundry.app.solidification_list import (
    ListRow,
    ResultsFileReadError,
    ResultsFileTakenError,
    RowState,
    SolidificationList,
)
from mrfoundry.app.solidification_rows import duration_cell, progress_row
from mrfoundry.app.solidification_sheet import SheetFailure
from mrfoundry.app.solidification_sheet_saving import may_open_changed, save_sheet
from mrfoundry.app.solidification_texts import progress_text, time_text
from mrfoundry.app.window_placement import fit_to_screen
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import STAGE_RESULTS_FILE, BodyRole

__all__ = ["SolidificationListWindow"]

_DEFAULT_SIZE_PX: Final = (900, 760)
_PART_MIN_HEIGHT_PX: Final = 90
"""Least height of the table and of the texts below it; both scroll."""
_COLUMNS: Final = 5
_STATE_COLUMN: Final = 4
_COMPARED: Final = 2


class SolidificationListWindow(QWidget):
    """The list of simulations; see the module docstring.

    The arguments are those of :class:`~mrfoundry.app.solidification_dialog.SolidificationDialog`.
    """

    results_requested = Signal(object)
    """The user wants to see the results file with this :class:`~pathlib.Path`."""
    comparison_requested = Signal(object, object)
    """The user wants to compare the results files with these two paths."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT,
        has_public_materials: bool = True,
        threads: Callable[[], ThreadChoice] = lambda: ThreadChoice(1),
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("solidificationListWindow")
        self._decimal_point = decimal_point
        self._has_public_materials = has_public_materials
        self.list = SolidificationList(self, decimal_point=decimal_point, threads=threads)
        self._is_modified = False
        self._is_blocked = False
        self._profile_chosen = False
        self._close_refused = False
        self._rows_shown: tuple[ListRow, ...] = ()
        self._is_filling = False
        self.has_unsaved_inputs: Callable[[Path], bool] = lambda _inputs: False
        """Whether the form has changes of an input file that are not in the file."""
        self.outdated_bodies: Callable[[Path], Collection[BodyRole]] = lambda _inputs: ()
        """The roles of the bodies of an input file that are not those of their panel now."""
        self._build()
        self.list.changed.connect(self._update)
        self.list.progressed.connect(self._update_progress)
        self.list.busy_changed.connect(self._on_busy_changed)
        self.list.ended.connect(self._on_ended)
        fit_to_screen(self, _DEFAULT_SIZE_PX)
        self.retranslate_ui()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.notes_label = self._text_label()
        layout.addWidget(self.notes_label)

        files = QGridLayout()
        self.project_label, self.project_edit = self._path_row(files, 0)
        self.profile_label, self.profile_edit = self._path_row(files, 1)
        self.profile_button = self._button(self.choose_profile)
        files.addWidget(self.profile_button, 1, 2)
        self.public_label, self.public_edit = self._path_row(files, 2)
        self.public_button = self._button(self.choose_public_materials)
        files.addWidget(self.public_button, 2, 2)
        for widget in (self.public_label, self.public_edit, self.public_button):
            widget.setVisible(not self._has_public_materials)
        layout.addLayout(files)

        self.add_button = self._button(self.add_files)
        self.results_button = self._button(self.choose_results)
        self.remove_button = self._button(self.remove_rows)
        self.up_button = self._button(lambda: self._move(-1))
        self.down_button = self._button(lambda: self._move(1))
        layout.addLayout(
            _button_row(
                self.add_button,
                self.results_button,
                self.remove_button,
                self.up_button,
                self.down_button,
            )
        )

        parts = QSplitter(Qt.Orientation.Vertical, self)
        self.table = self._table()
        parts.addWidget(self.table)
        self.details_text = QPlainTextEdit(self)
        self.details_text.setReadOnly(True)
        self.details_text.setTabChangesFocus(True)
        self.details_text.setMinimumHeight(_PART_MIN_HEIGHT_PX)
        parts.addWidget(self.details_text)
        parts.setChildrenCollapsible(False)
        layout.addWidget(parts, 1)

        self.view_button = self._button(self.view_results)
        self.sheet_button = self._button(self.save_sheet)
        self.compare_button = self._button(self.compare)
        layout.addLayout(_button_row(self.view_button, self.sheet_button, self.compare_button))

        self.total_label = self._text_label()
        layout.addWidget(self.total_label)
        self.estimate_button = self._button(self.estimate_all)
        self.start_button = self._button(self.start)
        layout.addLayout(_button_row(self.estimate_button, self.start_button))

        self.message_label = self._text_label()
        layout.addWidget(self.message_label)
        # Apart from the message: it changes all the time, which drops a selection and makes a
        # screen reader begin again.
        self.progress_label = self._text_label()
        layout.addWidget(self.progress_label)
        self.progress_bar = QProgressBar(self)
        layout.addWidget(self.progress_bar)
        self.stop_button = self._button(self.list.stop_after_this)
        self.end_button = self._button(self.list.end_early)
        self.cancel_button = self._button(self.cancel)
        stops = _button_row(self.stop_button, self.end_button)
        stops.addWidget(self.cancel_button)  # at the other end, as in the window for one run
        layout.addLayout(stops)

    def _text_label(self) -> SelectableLabel:
        """A label for a text that can be long or hold a file name, which is never markup."""
        label = SelectableLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        return label

    def _button(self, pressed: Callable[[], object]) -> QPushButton:
        button = QPushButton(self)
        button.clicked.connect(lambda _checked=False: pressed())
        return button

    def _path_row(self, grid: QGridLayout, row: int) -> tuple[QLabel, QLineEdit]:
        label, edit = QLabel(self), QLineEdit(self)
        edit.setReadOnly(True)
        grid.addWidget(label, row, 0)
        grid.addWidget(edit, row, 1)
        return label, edit

    def _table(self) -> QTableWidget:
        table = QTableWidget(0, _COLUMNS, self)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # Tab leaves the table; the arrow keys move in it.
        table.setTabKeyNavigation(False)
        table.setMinimumHeight(_PART_MIN_HEIGHT_PX)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (0, 1, _STATE_COLUMN):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        table.itemSelectionChanged.connect(self._on_selection_changed)
        return table

    # -- state -------------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether the list estimates or runs."""
        return self.list.is_busy

    @property
    def is_running(self) -> bool:
        """Whether the list runs, and does not only estimate."""
        return self.list.is_running

    @property
    def chosen(self) -> tuple[ListRow, ...]:
        """The rows that are selected, from the top."""
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        return tuple(row for number, row in enumerate(self._rows_shown) if number in rows)

    def set_state(
        self,
        project: Path | None,
        *,
        saved: LoadedProject | None,
        modified: bool,
        blocked: bool,
        profile: Path | None,
    ) -> None:
        """Take over the state of the main window, as the window for a single simulation does.

        Ignored while the list works. Another project removes the rows: the owner asks with
        :meth:`may_drop_results` before.
        """
        if self.is_busy:
            return
        self._is_modified = modified
        self._is_blocked = blocked
        kept = self.list.profile if self._profile_chosen else profile
        self.list.set_state(project, saved=saved, profile=kept)

    def project_saved_as(self, project: Path, saved: LoadedProject) -> None:
        """Keep the rows when File > Save as has written the open project to ``project``."""
        self.list.project_saved_as(project, saved)

    def inputs_saved(self) -> None:
        """Take note that the form has saved an input file, or that models were written anew."""
        self.list.look_for_changes()

    def _obstacle_text(self) -> str:
        """Why nothing can start in this window now, apart from its own jobs; empty if it can."""
        return obstacle_text(
            self.list.project,
            needs_public_materials=(
                not self._has_public_materials and self.list.public_materials is None
            ),
            blocked=self._is_blocked,
            modified=self._is_modified,
            inputs_modified=any(
                self.has_unsaved_inputs(row.inputs) for row in self.list.unfinished
            ),
        )

    # -- rows --------------------------------------------------------------------------

    def add_files(self) -> None:
        """Ask for input files and add a row for each, with a results file beside it."""
        project = self.list.project
        rows = self.list.rows
        near = rows[-1].inputs if rows else project
        names, _filter = QFileDialog.getOpenFileNames(
            self,
            self.tr("Add input files"),
            "" if near is None else str(near.parent),
            self.tr("Input files (*.toml);;All files (*)"),
        )
        # Another project can open while the question is shown; the answer was about this one.
        if not names or self.is_busy or project != self.list.project:
            return
        refused: list[Path] = []
        for name in names:
            path = Path(name)
            try:
                self.list.add(path, path.with_suffix(RESULTS_SUFFIX))
            except ResultsFileTakenError as error:
                refused.append(error.path)
        self.table.selectRow(self.table.rowCount() - 1)
        if refused:
            self._show_taken(refused)

    def choose_results(self) -> None:
        """Ask for the results file of the chosen row."""
        row = self._one_unfinished()
        if row is None:
            return
        name, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Choose the results file"),
            str(row.results),
            self.tr("Results files (*.h5);;All files (*)"),
            options=QFileDialog.Option.DontConfirmOverwrite,  # start() asks, for all rows
        )
        if not name or self.is_busy or row not in self.list.rows:
            return
        path = Path(name)
        try:
            self.list.set_results(
                row, path if file_suffix(path) else path.with_name(path.name + RESULTS_SUFFIX)
            )
        except ResultsFileTakenError as error:
            self._show_taken([error.path])

    def _show_taken(self, files: list[Path]) -> None:
        text = self.tr(
            "Another simulation of the list already has this results file, so nothing was changed "
            "for it:\n{files}\n\nGive every simulation a results file of its own."
        ).format(files="\n".join(str(path) for path in files))
        QMessageBox.warning(self, self.tr("Results file used twice"), plain_box_text(text))

    def remove_rows(self) -> None:
        """Remove the chosen rows; no file is deleted."""
        rows = self.chosen
        if self.is_busy or not rows or not self._may_drop_sheets(rows):
            return
        if self.is_busy or any(row not in self.list.rows for row in rows):
            return  # the main window went on while the question was open
        place = self._rows_shown.index(rows[0])
        self.list.remove(rows)
        if self._rows_shown:
            self.table.selectRow(min(place, len(self._rows_shown) - 1))

    def _move(self, places: int) -> None:
        rows = self.chosen
        if self.is_busy or len(rows) != 1:
            return
        self.list.move(rows[0], places)
        self.table.selectRow(self._rows_shown.index(rows[0]))

    def _one_unfinished(self) -> ListRow | None:
        rows = self.chosen
        return rows[0] if len(rows) == 1 and not self.is_busy and not rows[0].is_finished else None

    def choose_profile(self) -> None:
        """Ask for the folder of a foundry profile, for this window only."""
        profile = self.list.profile
        name = QFileDialog.getExistingDirectory(
            self,
            self.tr("Choose the foundry profile"),
            "" if profile is None else str(profile),
        )
        if name and not self.is_busy:
            self._profile_chosen = True
            self.list.set_profile(Path(name))

    def choose_public_materials(self) -> None:
        """Ask for the folder of the public materials, for this window only."""
        folder = self.list.public_materials
        name = QFileDialog.getExistingDirectory(
            self,
            self.tr("Choose the folder of the public materials"),
            "" if folder is None else str(folder),
        )
        if name and not self.is_busy:
            self.list.set_public_materials(Path(name))

    # -- jobs --------------------------------------------------------------------------

    @property
    def can_estimate(self) -> bool:
        """Whether the estimates can start now."""
        return bool(self.list.unfinished) and not self.is_busy and not self._obstacle_text()

    @property
    def can_start(self) -> bool:
        """Whether the list can start now."""
        return self.list.can_start and not self._obstacle_text()

    def estimate_all(self) -> bool:
        """Estimate all rows without a result; return whether that has begun."""
        if not self.can_estimate or not self._may_drop_sheets(self.list.unfinished):
            return False
        # Again: the main window went on while the question was open.
        return self.can_estimate and self.list.estimate_all()

    def start(self) -> bool:
        """Run the list, after the question about results files that are there already."""
        if not self.can_start:
            return False
        self.list.look_for_changes(for_run=True)  # before the question, which would be for nothing
        if not self.can_start:
            return False
        replaced = self.list.files_to_replace()
        if replaced and not self._may_replace(replaced):
            return False
        return self.can_start and self.list.start(replaced)

    def _may_replace(self, files: Iterable[Path]) -> bool:
        text = self.tr(
            "These results files exist already:\n{files}\n\nReplace each of them when its "
            "simulation has ended? With No, the list does not start."
        ).format(files="\n".join(str(path) for path in files))
        return self._ask(self.tr("Replace files"), text)

    def cancel(self) -> None:
        """Cancel the estimates at once, and the runs after a question."""
        if self.is_running and not self._ask(
            self.tr("Cancel the list"),
            self.tr(
                "The simulation that is running ends without a result, and those after it do not "
                "start. The results files that are already written stay. Cancel the list?"
            ),
        ):
            return
        self.list.cancel()  # does nothing when the list ended while the question was open

    def _ask(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self,
            title,
            plain_box_text(text),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_busy_changed(self) -> None:
        self._close_refused = False
        self._update()

    def _on_ended(self, _was_running: bool) -> None:
        if not self.isActiveWindow():
            QApplication.alert(self, 0)

    # -- results -----------------------------------------------------------------------

    def view_results(self) -> None:
        """Ask to show the results file of the chosen row."""
        rows = self.chosen
        if self._can_view(rows) and self._may_show(rows) and rows[0].written is not None:
            self.results_requested.emit(rows[0].written)

    def compare(self) -> None:
        """Ask to compare the two chosen rows, the upper one as A."""
        rows = self.chosen
        if self._can_compare(rows) and self._may_show(rows):
            self.comparison_requested.emit(rows[0].written, rows[1].written)

    def _may_show(self, rows: tuple[ListRow, ...]) -> bool:
        """Ask about files that are not as their runs wrote them."""
        return all(
            row.written is None
            or row.outcome is None
            or not _was_changed(row.written, row.outcome.mark)
            or may_open_changed(self, row.written)
            for row in rows
        )

    def _is_idle(self) -> bool:
        return not self.is_busy and not self._is_blocked

    def _can_view(self, rows: tuple[ListRow, ...]) -> bool:
        return self._is_idle() and len(rows) == 1 and rows[0].written is not None

    def _can_compare(self, rows: tuple[ListRow, ...]) -> bool:
        return self._is_idle() and len(rows) == _COMPARED and all(row.is_finished for row in rows)

    def _can_save_sheet(self, rows: tuple[ListRow, ...]) -> bool:
        return self._is_idle() and len(rows) == 1 and _has_sheet(rows[0])

    def save_sheet(self) -> bool:
        """Ask for a file and write the sheet of the chosen row to it."""
        rows = self.chosen
        if not self._can_save_sheet(rows):
            return False
        row, outcome, estimate = rows[0], rows[0].outcome, rows[0].estimate
        assert outcome is not None  # _has_sheet
        assert estimate is not None  # every run has one
        output = save_sheet(self, outcome, estimate)
        if output is None:
            return False
        if outcome is row.outcome:  # else another project was opened during a question
            row.sheet_file = output
            self._update()
        return True

    def _may_drop_sheets(self, rows: Iterable[ListRow], *, in_front: bool = False) -> bool:
        """Whether the results of ``rows`` can go; asks when a run would then leave nothing."""
        left = self.list.rows_with_only_a_sheet(rows)
        if not left:
            return True
        if in_front:
            _bring_to_front(self)
        text = self.tr(
            "These simulations of the list have no results file of their own any more, and their "
            "sheets are not saved:\n{files}\n\nThe sheets cannot be made later. Go on without them?"
        ).format(files="\n".join(self._name(row.inputs) for row in left))
        return self._ask(self.tr("Sheets not saved"), text)

    def may_drop_results(self) -> bool:
        """Whether the owner can go on with what drops the results, as another project does.

        After Yes a window that was closed or minimized is so again.
        """
        was_closed, was_minimized = self.isHidden(), self.isMinimized()
        if not self._may_drop_sheets(self.list.rows, in_front=True):
            return False
        if was_closed:
            self.hide()
        elif was_minimized:
            self.showMinimized()
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        """Hide the window, which keeps its rows; refuse while the list works."""
        if self.is_busy:
            event.ignore()
            self._close_refused = True
            self._update()
            return
        super().closeEvent(event)

    # -- texts -------------------------------------------------------------------------

    def _name(self, path: Path) -> str:
        """A file as the window shows it: from the folder of the project on, if it is there."""
        project = self.list.project
        if project is not None and path.is_relative_to(project.parent):
            return str(path.relative_to(project.parent))
        return str(path)

    def _error_text(self, row: ListRow) -> str:
        error = row.error
        if error is None:
            return ""
        if isinstance(error, ResultsFileReadError):
            return self.tr(
                "{file} is a file that a simulation of the list reads. Choose another results file."
            ).format(file=error.path.name)
        saved = self.list.saved
        return error_message(
            error,
            self._decimal_point(),
            unsure_file=row.unsure_file,
            public_materials=self.list.public_materials,
            profile=self.list.profile,
            holds_analyses=saved is not None and bool(saved.project.analyses),
        )

    def state_text(self, row: ListRow) -> str:
        """What is known of a row, with the reason of an error."""
        match row.state:
            case RowState.NEW:
                return self.tr("Not estimated")
            case RowState.ESTIMATING:
                return self.tr("Estimating...")
            case RowState.REFUSED:
                return self.tr("Cannot start. {reason}").format(reason=self._error_text(row))
            case RowState.MISSING:
                return self.tr("Cannot start: inputs are missing. They are listed below.")
            case RowState.READY:
                return self.tr("Ready to start")
            case RowState.WAITING:
                return self.tr("Waiting")
            case RowState.RUNNING:
                return self.tr("Running")
            case RowState.COMPLETE:
                return self.tr("Complete")
            case RowState.ENDED_EARLY:
                return self.tr("Ended early")
            case RowState.FAILED:
                return self.tr("Failed. {reason}").format(reason=self._error_text(row))
            case RowState.CANCELED:
                return self.tr("Canceled, no result")
            case RowState.NOT_STARTED:
                return self.tr("Not started")

    def row_texts(self, row: ListRow) -> tuple[str, ...]:
        """The cells of a row."""
        state = self.state_text(row)
        if _has_result(row) and (
            row.has_old_project or row.has_old_inputs or self.list.has_old_profile(row)
        ):
            state = self.tr("{state} (with older inputs)").format(state=state)
        duration = MISSING
        warnings = None if row.outcome is None else row.outcome.warnings
        if row.preview is not None:
            estimate = row.preview.estimate
            if estimate.estimate is not None and estimate.estimate.duration_s is not None:
                cell = duration_cell(estimate.estimate.duration_s, self._decimal_point())
                duration = time_text(cell)
                if estimate.stop_when_solid:
                    duration = self.tr("at most {duration}").format(duration=duration)
            if warnings is None:
                warnings = estimate.warnings
        return (
            self._name(row.inputs),
            self._name(row.written or row.results),
            duration,
            MISSING if warnings is None else str(len(_unique(w.message for w in warnings))),
            state,
        )

    def total_text(self) -> str:
        """The sum of the estimates; empty without one."""
        total = self.list.total_duration()
        if total is None:
            return ""
        if total.duration_s is None:
            return self.tr(
                "Simulations that can start: {count}. The duration of at least one is not known."
            ).format(count=total.count)
        if total.is_upper_bound:
            text = self.tr(
                "Simulations that can start: {count}. Estimate for all of them together, with the "
                "preparation of the models: at most about {duration}."
            )
        else:
            text = self.tr(
                "Simulations that can start: {count}. Estimate for all of them together, with the "
                "preparation of the models: about {duration}."
            )
        duration = time_text(duration_cell(total.duration_s, self._decimal_point()))
        return text.format(count=total.count, duration=duration)

    def message_text(self) -> str:
        """What the list does, or what comes next."""
        if self.is_busy:
            return self._busy_text()
        obstacle = self._obstacle_text()
        rows = self.list.unfinished
        if obstacle:
            return obstacle
        if not self.list.rows:
            return self.tr("Add the input files of the simulations, then estimate them.")
        if not rows:
            return self.tr(
                "Every simulation has its result. To run one again, remove it and add it again."
            )
        if self.list.can_start:
            return self.tr("Check the estimates and the warnings, then start the list.")
        if self.list.threads_changed:
            return self.tr(
                "The number of threads was changed after the estimate. Estimate again before you "
                "start."
            )
        return self.tr(
            "The list starts only when every simulation without a result has a valid estimate. "
            "Estimate them, and correct or remove those that cannot start."
        )

    def _busy_text(self) -> str:
        runs, row = self.list, self.list.row
        number, count = runs.place
        name = "" if row is None else self._name(row.inputs)
        if runs.is_running:
            text = self.tr("Simulation {number} of {count}: {file}")
        else:
            text = self.tr("Estimate {number} of {count}: {file}")
        # One pass, so that braces in the name of a file stay as they are.
        texts = [text.format(number=number, count=count, file=name)]
        if runs.is_canceling:
            texts.append(self.tr("Canceling..."))
        elif runs.was_too_late:
            texts.append(
                self.tr(
                    "Too late to cancel this simulation: its result is being saved or is ready. "
                    "No other one starts."
                )
            )
        else:
            if runs.is_ending:
                texts.append(self.tr("Stopping after the current time step. The result is kept."))
            if runs.stops_after_this:
                texts.append(self.tr("The list stops after this simulation."))
            if self._close_refused:
                texts.append(
                    self.tr("Stop or cancel the list before you close this window.")
                    if runs.is_running
                    else self.tr("Cancel the estimates before you close this window.")
                )
        return "\n".join(texts)

    def details(self) -> str:
        """The texts of the chosen rows."""
        rows = self.chosen
        parts = []
        for row in rows:
            lines = self._details_of(row)
            if len(rows) > 1:
                lines = [self._name(row.inputs), *lines]
            parts.append("\n".join(lines))
        return "\n\n".join(parts)

    def _details_of(self, row: ListRow) -> list[str]:
        parts: list[list[str]] = [[self.state_text(row), *self._result_notes(row)]]
        if row.error is not None:
            parts.append(error_detail(row.error))
        if row.outcome is not None:
            if isinstance(row.outcome.sheet, SheetFailure):
                parts.append(sheet_failure_lines(row.outcome.sheet))
            parts.append(outcome_lines(row.outcome))
        elif row.preview is not None:
            parts.append(preview_lines(row.preview, self._decimal_point()))
        return "\n\n".join("\n".join(lines) for lines in parts).split("\n")

    def _result_notes(self, row: ListRow) -> list[str]:
        """What has to be known about the files of a run."""
        notes = []
        outcome = row.outcome
        if (
            outcome is not None
            and outcome.results is not None
            and outcome.results.name != outcome.requested_results.name
        ):
            notes.append(
                self.tr(
                    "Another program made {file} during the run, and that file was kept."
                ).format(file=outcome.requested_results.name)
            )
        if _has_result(row):
            if row.has_old_project:
                notes.append(
                    self.tr(
                        "The project was changed after this simulation. The result is for the "
                        "project as it was before."
                    )
                )
            if row.has_old_inputs:
                notes.append(
                    self.tr(
                        "The input file, or a model that it names, was changed after this "
                        "simulation. The result is for the inputs as they were before."
                    )
                )
            if self.list.has_old_profile(row):
                notes.append(
                    self.tr(
                        "Another foundry profile, or another folder of the public materials, was "
                        "chosen after this simulation. The result is for the one before."
                    )
                )
        notes += self._source_notes(row)
        if row.sheet_file is not None:
            notes.append(self.tr("The sheet {file} was written.").format(file=row.sheet_file.name))
        elif _has_sheet(row):
            notes.append(
                self.tr(
                    "Save the sheet now if you need it: it goes with this row and cannot be made "
                    "later."
                )
            )
        return notes

    def _source_notes(self, row: ListRow) -> list[str]:
        """Which bodies of the input file are not those of the panels now.

        That is no error here: the rows can be variants with other risers.
        """
        roles = self.outdated_bodies(row.inputs)
        notes = []
        if BodyRole.RISER in roles:
            notes.append(
                self.tr(
                    "The riser bodies of the input file are not those of the present list of "
                    "risers. The simulation uses those of the file."
                )
            )
        if BodyRole.GATING in roles:
            notes.append(
                self.tr(
                    "The gating bodies of the input file are not those of the present gating "
                    "system. The simulation uses those of the file."
                )
            )
        if BodyRole.CHILL in roles:
            notes.append(
                self.tr(
                    "The chill bodies of the input file are not the present chills of the panel. "
                    "The simulation uses those of the file."
                )
            )
        return notes

    def sources_changed(self) -> None:
        """Take note that a panel has changed from which bodies were taken."""
        self._update_details()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        # The mnemonics must not repeat a letter within this window.
        self.setWindowTitle(self.tr("List of solidification simulations"))
        self.notes_label.setText(
            self.tr(
                "Simulations of the heat flow, not compared with measured castings. They run one "
                "after the other.\nThe list is not stored: it is gone when you close the program "
                "or open another project. The program does not keep the computer awake: make sure "
                "that it does not go to sleep while the list runs."
            )
        )
        for label, edit, text in (
            (self.project_label, self.project_edit, self.tr("Project:")),
            (self.profile_label, self.profile_edit, self.tr("Foundry profile:")),
            (self.public_label, self.public_edit, self.tr("Public materials:")),
        ):
            label.setText(text)
            edit.setAccessibleName(text.rstrip(":"))
        self.profile_button.setText(self.tr("Choose &profile..."))
        if not self._has_public_materials:  # else its row is hidden
            self.public_button.setText(self.tr("Choose public &materials..."))
        self.add_button.setText(self.tr("&Add input files..."))
        self.results_button.setText(self.tr("Choose &results file..."))
        self.remove_button.setText(self.tr("Remo&ve"))
        self.up_button.setText(self.tr("Move &up"))
        self.down_button.setText(self.tr("Move &down"))
        self.view_button.setText(self.tr("View resul&ts"))
        self.sheet_button.setText(self.tr("Save s&heet..."))
        self.compare_button.setText(self.tr("Compare t&wo simulations"))
        self.compare_button.setToolTip(
            self.tr("Select two simulations that have a result. The upper one is run A.")
        )
        self.estimate_button.setText(self.tr("&Estimate all"))
        self.start_button.setText(self.tr("&Start the list"))
        self.stop_button.setText(self.tr("Stop the &list after this simulation"))
        self.end_button.setText(self.tr("End this simulation now and &keep its result"))
        self.cancel_button.setText(self.tr("&Cancel without a result"))
        self.progress_bar.setAccessibleName(self.tr("Progress of this simulation"))
        self.table.setAccessibleName(self.tr("Simulations"))
        self.table.setHorizontalHeaderLabels(
            [
                self.tr("Input file"),
                self.tr("Results file"),
                self.tr("Estimated duration"),
                self.tr("Warnings"),
                self.tr("State"),
            ]
        )
        self.details_text.setAccessibleName(self.tr("Estimate, warnings and result"))
        self._update()

    # -- showing -----------------------------------------------------------------------

    def _on_selection_changed(self) -> None:
        if not self._is_filling:
            self._update_details()
            self._update_buttons()

    def _update(self) -> None:
        """Show the state: the paths, the rows, what can be pressed and the texts."""
        for edit, path in (
            (self.project_edit, self.list.project),
            (self.profile_edit, self.list.profile),
            (self.public_edit, self.list.public_materials),
        ):
            text = "" if path is None else str(path)
            edit.setPlaceholderText("" if text else self.tr("not chosen"))
            if edit.text() != text:
                edit.setText(text)
                edit.end(False)  # show the name of the file, not the first folder
        self._fill_table()
        total = self.total_text()
        self.total_label.setText(total)
        self.total_label.setVisible(bool(total) and not self.is_busy)
        message = self.message_text()
        if self.message_label.text() != message:  # else a selection in it is lost
            self.message_label.setText(message)
        self._update_buttons()
        self._update_progress()
        self._update_details()

    def _fill_table(self) -> None:
        rows = self.list.rows
        self._is_filling = True
        try:
            if rows != self._rows_shown:
                kept = self.chosen
                self.table.clearSelection()
                self._rows_shown = rows
                self.table.setRowCount(len(rows))
                model = self.table.model()
                for row in kept:
                    if row in rows:
                        self.table.selectionModel().select(
                            model.index(rows.index(row), 0),
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )
            for number, row in enumerate(rows):
                texts = self.row_texts(row)
                tips = (str(row.inputs), str(row.written or row.results), "", "", texts[-1])
                for column, (text, tip) in enumerate(zip(texts, tips, strict=True)):
                    item = self.table.item(number, column)
                    if item is None:
                        item = QTableWidgetItem()
                        self.table.setItem(number, column, item)
                    if item.text() != text:
                        item.setText(text)
                    item.setToolTip(plain_tool_tip(tip) if tip else "")
        finally:
            self._is_filling = False

    def _update_details(self) -> None:
        details = self.details()
        if self.details_text.toPlainText() != details:  # else the place in the text is lost
            self.details_text.setPlainText(details)

    def _update_buttons(self) -> None:
        busy, rows = self.is_busy, self.chosen
        place = self._rows_shown.index(rows[0]) if len(rows) == 1 else None
        saving = self.list.stage == STAGE_RESULTS_FILE
        enabled = {
            self.profile_button: not busy,
            self.public_button: not busy,
            self.add_button: not busy and self.list.project is not None,
            self.results_button: self._one_unfinished() is not None,
            self.remove_button: not busy and bool(rows),
            self.up_button: not busy and place is not None and place > 0,
            self.down_button: (
                not busy and place is not None and place < len(self._rows_shown) - 1
            ),
            self.view_button: self._can_view(rows),
            self.sheet_button: self._can_save_sheet(rows),
            self.compare_button: self._can_compare(rows),
            self.estimate_button: self.can_estimate,
            self.start_button: self.can_start,
            self.stop_button: (
                self.is_running and self.list.has_later_rows and not self.list.stops_after_this
            ),
            self.end_button: self.list.can_end_early and not saving,
            self.cancel_button: busy and not self.list.is_canceling,
        }
        # Before the button goes: Qt would give the focus to the next one, which can do the
        # opposite.
        focused = self.focusWidget()
        if isinstance(focused, QPushButton) and not enabled[focused]:
            self.message_label.setFocus(Qt.FocusReason.OtherFocusReason)
        for button, is_enabled in enabled.items():
            button.setEnabled(is_enabled)
        for button in (self.stop_button, self.end_button):
            button.setVisible(self.is_running)
        self.cancel_button.setVisible(busy)

    def _update_progress(self) -> None:
        busy, stage, progress = self.is_busy, self.list.stage, self.list.progress
        is_known = progress is not None and stage != STAGE_RESULTS_FILE
        self.progress_bar.setVisible(busy)
        self.progress_label.setVisible(busy)
        if progress is not None and is_known:
            text = progress_text(progress_row(progress, self._decimal_point()))
        elif stage is None:
            text = self.tr("Starting...")
        else:
            text = run_stage_text(stage)
            if self.is_running and stage != STAGE_RESULTS_FILE:
                text = self.tr("The model is prepared again for the run. {stage}").format(
                    stage=text
                )
        self.progress_label.setText(text)
        if progress is not None and is_known and not self.list.is_canceling:
            self.progress_bar.setRange(0, progress.max_step_count)
            self.progress_bar.setValue(progress.step_count)
        else:
            self.progress_bar.setRange(0, 0)  # a busy indicator
        can_end = self.list.can_end_early and is_known
        if self.end_button.isEnabled() != can_end:  # with the first progress, and at the save
            self._update_buttons()


def _button_row(*buttons: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    for button in buttons:
        row.addWidget(button)
    row.addStretch(1)
    return row


def _has_result(row: ListRow) -> bool:
    return row.outcome is not None or row.written is not None


def _has_sheet(row: ListRow) -> bool:
    return row.outcome is not None and not isinstance(row.outcome.sheet, SheetFailure)


def _bring_to_front(window: QWidget) -> None:
    from mrfoundry.app.main_window import bring_to_front  # it imports the owner of this window

    bring_to_front(window)
