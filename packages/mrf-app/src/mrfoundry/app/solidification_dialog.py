"""The window that estimates and starts a solidification simulation of the open project.

:class:`SolidificationDialog` asks for the input file of ``mrf solidify``, the foundry profile and
the results file. It has no field and no default for a physical value: they stay in the input file,
which :class:`~mrfoundry.app.solidification_input_panel.SolidificationInputPanel` makes and changes.
A run starts only after an estimate, which shows what the run takes, the inputs, the material
values, every warning and every missing input. After the run come its summary and all warnings; the
fields are in the results file, which :attr:`SolidificationDialog.results_requested` asks to show.

**The public materials**, on which every foundry profile builds, come with a source checkout and not
with an installed program. Without them the window has a row for their folder, like the option
``--public-materials`` of ``mrf solidify``, and calculates only once one is chosen. No folder is
guessed.

**The form of the input file** is a window of its own that stays open beside this one. A file saved
there becomes the input file here and drops the estimate, unless another project was opened since
the form was: no project is calculated with the inputs of another one by accident. While the form
has unsaved changes of the input file, also when a link leads to it, nothing starts: a job reads the
file and would miss them. An estimate that is already shown stays. While a job runs, the form is
blocked: it shows its inputs, but nothing can be changed or saved. When a job starts and when it has
ended, a form of the input file without unsaved changes takes the inputs that the job uses, because
another program can have changed the file since it was opened. It closes with this window, after
a question about unsaved inputs. The owner calls :meth:`SolidificationDialog.close_input_form`
before it closes itself, because Qt asks no child window then. That also asks about the sheet.

**The jobs** are those of :mod:`mrfoundry.app.solidification_preview` and
:mod:`mrfoundry.app.solidification_job`, each in a child process that a
:class:`~mrfoundry.app.background_jobs.JobWorker` waits for. The run prepares the model again, which
the window says. "Stop and keep the result" and "Cancel without a result" are two buttons, and the
second one asks first once the simulation has begun, because that can be hours of work.

**The owner** (:mod:`mrfoundry.app.main_window_solidification`) tells the window which project is
open with :meth:`SolidificationDialog.set_state`, and must not delete it while
:attr:`SolidificationDialog.is_busy`: Qt ends the process when the thread of a job is destroyed. The
window refuses to close then, but Qt does not ask it when its parent closes.

**The keyboard** reaches the line under the buttons, which says what the window does and what comes
next. When the window disables or hides the button with the focus, the focus goes to that line and
not to the next button, which can do the opposite. The outcome of a job then comes to that line; a
focus that the user has put elsewhere stays there.

**A saved change of the project** drops the estimate when the file is not the one that was
estimated, because the run would refuse it. The result stays, as it can be hours of work, and the
window says when the project would not give the same one any more. Both are compared with what the
job read and not with what the main window held then: another program can have changed the file.

**A change of the input file by another program** is looked for when the user presses "Edit
file...", "Estimate" or "Start simulation", before any question, and not in between: the file can be
on a slow network drive. As after a save in the form, the estimate goes when the content is another
one, and the result stays with a note. A new comment counts as a change, too.

**The risers of the list** in the panel "Risers", **the parts of the gating system** and **the
chills** can be bodies of the input file. For the role of each, the owner knows what they were made
from (:attr:`SolidificationDialog.sources_of`) and what the panel has now
(:attr:`SolidificationDialog.present_sources`), and calls
:meth:`SolidificationDialog.follow_sources` when that has changed and
:meth:`SolidificationDialog.follow_models` when model files were written anew. The window says as
long as it is so that the bodies are not those of the panel. A change in the panel since the
estimate drops the estimate, and a result stays with a note.

**The sheet of a run** can only be made right after it, because a results file does not hold all
that the sheet shows. So the outcome has it, and it can be saved as long as the window shows the
result; the message says that it cannot be made later. The window asks about an unsaved sheet only
when the results file of its run was not written, or is gone or changed since: the sheet is then all
that is left of the run. The file is looked at only when something would drop the sheet. The window
asks before the result goes for something that the user does here, but not when only this window
closes, which keeps the result. :meth:`SolidificationDialog.set_state` cannot ask: the other project
or profile is there by then. So the owner calls :meth:`SolidificationDialog.may_drop_result`
or :meth:`SolidificationDialog.may_take_profile` before it goes on, and
:meth:`SolidificationDialog.close_input_form` before it closes. File > Save as needs no question:
the result stays (:meth:`SolidificationDialog.project_saved_as`).

**The number of threads** comes from the owner and is read when a job starts. The estimated duration
is measured with it, so another number since the estimate drops the estimate, too: the run always
uses the number of the estimate that is shown. The result does not depend on it and stays.

The warnings, the missing inputs and the reasons of errors are in English, as the command prints
them. Everything else is translated.
"""

from __future__ import annotations

import errno
import logging
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.compute_settings import ThreadChoice
from mrfoundry.app.error_texts import log_error, plain_box_text, show_error_dialog
from mrfoundry.app.file_suffix import file_stem, file_suffix
from mrfoundry.app.input_file_replacement import is_same_file
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.app.path_checks import path_exists, path_is_dir, path_is_file
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.side_panel import SelectableLabel
from mrfoundry.app.solidification_dialog_texts import (
    error_detail,
    error_message,
    is_about_old_place,
    outcome_lines,
    preview_lines,
    run_stage_text,
    sheet_error_reason,
    sheet_failure_lines,
)
from mrfoundry.app.solidification_input_file import (
    SolidificationInputFileError,
    read_solidification_input_file,
)
from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
from mrfoundry.app.solidification_job import (
    FileMark,
    InputsChangedError,
    ProjectMissingError,
    ResultsNotSavedError,
    SolidificationEstimate,
    SolidificationOutcome,
    SolidificationRequest,
    SolidificationRunJob,
    _file_hash,
    file_mark,
    solidification_run_job,
)
from mrfoundry.app.solidification_preview import (
    SimulatedCasting,
    SolidificationPreview,
    simulated_casting,
    solidification_preview_job,
)
from mrfoundry.app.solidification_rows import progress_row
from mrfoundry.app.solidification_sheet import SheetFailure, write_solidification_sheet
from mrfoundry.app.solidification_texts import progress_text
from mrfoundry.app.window_placement import fit_to_screen
from mrfoundry.core.materials import material_files
from mrfoundry.project import LoadedProject, ProjectFileError
from mrfoundry.workflow import STAGE_RESULTS_FILE, BodyRole, RunProgress

__all__ = ["SolidificationDialog"]

_log = logging.getLogger(__name__)

type _Sources = Mapping[BodyRole, object]

_DEFAULT_SIZE_PX: Final = (760, 640)
_FORM_SIZE_PX: Final = (680, 720)
RESULTS_SUFFIX: Final = ".h5"
_SHEET_NAME_END: Final = "-sheet"
"""Added to the name of the results file, so that the sheet does not get the name of the report."""
_HTML_SUFFIX: Final = ".html"
_PDF_SUFFIX: Final = ".pdf"
_SHEET_SUFFIXES: Final = (_HTML_SUFFIX, ".htm", _PDF_SUFFIX)
_READING_TIME_S: Final = 5.0
"""How long the progress leaves the message line as it is while the line has the focus."""


class SolidificationDialog(QWidget):
    """Estimates and runs one simulation at a time, in a window of its own.

    ``decimal_point`` gives the decimal separator of the language. ``has_public_materials`` tells
    whether this installation has the public materials, on which every foundry profile builds; an
    installed program has none, and the window then asks for their folder. ``threads`` gives the
    threads that a job started now uses (one thread by default); its warning goes to the log when a
    job starts.
    """

    busy_changed = Signal()
    """A job has begun or ended (:attr:`is_busy`)."""
    job_ended = Signal(bool)
    """An estimate or a run has ended, after :attr:`busy_changed`; whether it gave a result."""
    results_requested = Signal(object)
    """The user wants to see the results file with this :class:`~pathlib.Path`."""
    project_read = Signal(object)
    """An estimate has read the project file, which holds the casting model of the open project.

    Sent before :attr:`busy_changed` with the :class:`~mrfoundry.project.LoadedProject` that was
    read, without its files."""
    project_refused = Signal(object)
    """A job found that the project file is gone, holds another casting model than the open one or
    cannot be read as a project.

    Sent before :attr:`busy_changed` with the error."""
    profile_used = Signal(object, object)
    """A job with a foundry profile ended, and was not canceled: the folder of the profile and the
    hash of the content that was read, or ``None`` for the hash when the job failed."""
    form_opened = Signal(object)
    """The :class:`~mrfoundry.app.solidification_input_panel.SolidificationInputPanel` has inputs
    to work on, for the project that is open now."""
    _progress_reported = Signal(object)
    """The progress of the run, sent from the thread of the worker."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT,
        has_public_materials: bool = True,
        threads: Callable[[], ThreadChoice] = lambda: ThreadChoice(1),
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("solidificationDialog")
        self._decimal_point = decimal_point
        self._has_public_materials = has_public_materials
        self._threads = threads

        self._project: Path | None = None
        self._files_project: tuple[Path, object] | None = None
        self._saved: LoadedProject | None = None
        self._is_modified = False
        self._is_blocked = False
        self._inputs: Path | None = None
        self._profile: Path | None = None
        self._profile_chosen = False
        self._public_materials: Path | None = None
        self._results: Path | None = None
        self._input_form: SolidificationInputPanel | None = None
        """Made when it is first needed; hidden, not deleted, when it closes."""
        self._form_project: tuple[Path, object] | None = None
        """The project for which the form was opened, as in ``_files_project``."""
        self._is_opening_inputs = False
        self._is_closing_form = False

        self._preview: SolidificationPreview | None = None
        self._estimate_is_old = False
        self._threads_changed = False
        self._inputs_changed = False
        """The form has saved the input file since the estimate."""
        self._inputs_changed_outside = False
        """Another program has changed the input file since the estimate."""
        self._public_is_empty = False
        self._outcome: SolidificationOutcome | None = None
        self._calculated: SimulatedCasting | None = None
        self._calculated_inputs: str | None = None
        """The hash of the input file of the last run."""
        self._run_estimate: SolidificationEstimate | None = None
        """The estimate of the last run, also when the window has dropped it since."""
        self._sheet_file: Path | None = None
        """The file that the sheet of the shown result was last saved to."""
        self._result_is_old = False
        self._result_has_old_inputs = False
        self._written: Path | None = None
        self._error: BaseException | None = None
        self._unsure_file: Path | None = None
        self._was_canceled = False
        self._run_was_canceled = False

        self._worker: JobWorker | None = None
        self._job: ChildJob[SolidificationPreview] | SolidificationRunJob | None = None
        self._received: object = None
        self._stage: str | None = None
        self._progress: RunProgress | None = None
        self._is_canceling = False
        self._is_ending = False
        self._was_refused = False
        self._close_refused = False
        self._message_time_s = 0.0

        self.sources_of: Callable[[Path], _Sources] = lambda _inputs: {}
        """Gives what the bodies of an input file were made from in the panels, by their role; a
        role is left out when that is not known."""
        self.present_sources: Callable[[], _Sources] = lambda: {}
        """Gives what the panels have now, to be compared with that of the bodies."""
        self._estimated_with: tuple[_Sources, _Sources] = ({}, {})
        """The two of them, when the last estimate started."""
        self._calculated_sources: _Sources = {}
        """What the bodies of the last run were made from."""
        self._changed_sources: frozenset[BodyRole] = frozenset()
        """The roles whose panel has changed since the estimate."""
        self._models_changed = False
        """The program has written models of bodies anew since the estimate."""
        self._result_has_old_models = False

        self._build()
        self._progress_reported.connect(self._on_progress)
        fit_to_screen(self, _DEFAULT_SIZE_PX)
        self.retranslate_ui()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.notes_label = self._text_label()
        layout.addWidget(self.notes_label)

        files = QGridLayout()
        self.project_label, self.project_edit, _ = self._file_row(files, 0, None)
        self.inputs_label, self.inputs_edit, self.inputs_button = self._file_row(
            files, 1, self.choose_inputs
        )
        self.new_inputs_button = self._button(self.new_inputs)
        files.addWidget(self.new_inputs_button, 1, 3)
        self.edit_inputs_button = self._button(self.edit_inputs)
        files.addWidget(self.edit_inputs_button, 1, 4)
        self.profile_label, self.profile_edit, self.profile_button = self._file_row(
            files, 2, self.choose_profile
        )
        self.public_label, self.public_edit, self.public_button = self._file_row(
            files, 3, self.choose_public_materials
        )
        for widget in (self.public_label, self.public_edit, self.public_button):
            widget.setVisible(not self._has_public_materials)
        self.results_label, self.results_edit, self.results_button = self._file_row(
            files, 4, self.choose_results
        )
        layout.addLayout(files)

        starts = QHBoxLayout()
        self.estimate_button = self._button(self.estimate)
        self.start_button = self._button(self.start)
        self.show_results_button = self._button(self._request_results)
        self.save_sheet_button = self._button(self.save_sheet)
        for button in (
            self.estimate_button,
            self.start_button,
            self.show_results_button,
            self.save_sheet_button,
        ):
            starts.addWidget(button)
        starts.addStretch(1)
        layout.addLayout(starts)

        self.message_label = self._text_label()
        layout.addWidget(self.message_label)
        self.progress_bar = QProgressBar(self)
        layout.addWidget(self.progress_bar)
        # At the two ends of the row, so that nobody takes one for the other.
        stops = QHBoxLayout()
        self.end_button = self._button(self.end_early)
        self.cancel_button = self._button(self.cancel)
        stops.addWidget(self.end_button)
        stops.addStretch(1)
        stops.addWidget(self.cancel_button)
        layout.addLayout(stops)

        self.details_text = QPlainTextEdit(self)
        self.details_text.setReadOnly(True)
        self.details_text.setTabChangesFocus(True)
        layout.addWidget(self.details_text, 1)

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

    def _file_row(
        self, grid: QGridLayout, row: int, choose: Callable[[], object] | None
    ) -> tuple[QLabel, QLineEdit, QPushButton]:
        """A label, the path and, with ``choose``, a button that asks for another one."""
        label, edit = QLabel(self), QLineEdit(self)
        edit.setReadOnly(True)
        button = self._button(choose or (lambda: None))
        button.setVisible(choose is not None)
        grid.addWidget(label, row, 0)
        grid.addWidget(edit, row, 1)
        grid.addWidget(button, row, 2)
        return label, edit, button

    # -- state -------------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether an estimate or a run is in progress."""
        return self._worker is not None

    @property
    def is_running(self) -> bool:
        """Whether a run, not only an estimate, is in progress."""
        return isinstance(self._job, SolidificationRunJob)

    @property
    def can_estimate(self) -> bool:
        """Whether an estimate can start now."""
        return self._inputs is not None and not self.is_busy and self._obstacle_text() == ""

    @property
    def can_start(self) -> bool:
        """Whether a run can start now: after an estimate that names nothing as missing."""
        preview = self._preview
        return preview is not None and preview.estimate.estimate is not None and self.can_estimate

    def set_state(
        self,
        project: Path | None,
        *,
        saved: LoadedProject | None,
        modified: bool,
        blocked: bool,
        profile: Path | None,
    ) -> None:
        """Take over the state of the main window; ignored while a job of this window runs.

        Another project drops the input file and the results file: they belong to the one before.
        The new file of File > Save as counts as another project too, but keeps the result when the
        owner has called :meth:`project_saved_as` before. A new project that was written over the
        file of the one before is another project as well.

        A result that belongs to another project or profile goes without a question. The owner asks
        before what the user does there (:meth:`may_drop_result`, :meth:`may_take_profile`), but not
        when another program has made the project file anew or stored another profile.

        Args:
            project: the file of the open project.
            saved: its content as last read or written, without the changes of ``modified``.
            modified: whether it has changes that are not in the file, which the job would miss.
            blocked: whether another job runs.
            profile: the foundry profile of the program, used until the user chooses another here.
        """
        if self.is_busy:
            return
        is_other = project != self._project
        if project is not None:  # without a project nothing starts, and the same can return
            opened = (project, None if saved is None else saved.project.created_at)
            if self._files_project is not None and opened != self._files_project:
                self._inputs = self._results = None
                is_other = True
            self._files_project = opened
        if is_other:
            self._project, self._saved = project, saved
            self._forget_results()
        elif saved is not self._saved:
            self._take_saved_project(saved)
        if not self._profile_chosen and profile != self._profile:
            self._profile = profile
            self._forget_results()
        self._is_modified = modified
        self._is_blocked = blocked
        self._drop_estimate_of_other_threads(self._threads().threads)
        self._update()

    def project_saved_as(self, project: Path, saved: LoadedProject) -> None:
        """Keep the result when File > Save as has written the open project to ``project``.

        The casting model is the same, so the result still belongs to it. Everything else goes as
        with another project (:meth:`set_state`, which the owner calls next). When the save took
        over another mold top or alloy from the old file, the window says that the result is older.

        Args:
            project: the new file, which is now the open project.
            saved: its content.
        """
        if self.is_busy or not self._has_result:
            return
        self._project = project
        self._files_project = (project, saved.project.created_at)
        self._inputs = self._results = None
        self._forget_estimate()  # it read the old file
        self._take_saved_project(saved)

    @property
    def _has_result(self) -> bool:
        """Whether the last run left something, if only a file that may be there."""
        return (
            self._outcome is not None or self._written is not None or self._unsure_file is not None
        )

    def _take_saved_project(self, saved: LoadedProject | None) -> None:
        """Drop what does not hold for the project as just read or written; a result stays."""
        before, self._saved = self._saved, saved
        if self._preview is not None:
            # The whole file, as in the check of the run: a stored analysis changes it too, and so
            # can a save without a change when another version of the program wrote the file.
            (path, content_hash), *_others = self._preview.estimate.hashes
            if _file_hash(path) != content_hash:
                self._preview = None
                self._estimate_is_old = True
        casting = None if saved is None else simulated_casting(saved)
        if self._has_result:
            self._result_is_old = casting != self._calculated
        elif (
            before is None
            or casting != simulated_casting(before)
            # The main window has just read or written the file, with its own casting model.
            or self._is_about_project(self._error)
        ):
            self._clear_result()  # an error can be about what was changed

    def _drop_estimate_of_other_threads(self, threads: int) -> None:
        """Drop the estimate when its duration was not measured with ``threads``."""
        estimate = None if self._preview is None else self._preview.estimate
        if (
            estimate is not None
            and estimate.estimate is not None  # else it has no duration
            and estimate.request.threads != threads
        ):
            self._preview = None
            self._threads_changed = True

    def _forget_results(self) -> None:
        """Drop the estimate and the result: they belong to other files."""
        self._forget_estimate()
        self._clear_result()

    def _forget_estimate(self) -> None:
        self._preview = None
        self._estimate_is_old = False
        self._threads_changed = False
        self._inputs_changed = False
        self._inputs_changed_outside = False
        self._changed_sources = frozenset()
        self._models_changed = False

    def _clear_result(self) -> None:
        self._outcome = None
        self._calculated = None
        self._calculated_inputs = None
        self._run_estimate = None
        self._sheet_file = None
        self._result_is_old = False
        self._result_has_old_inputs = False
        self._calculated_sources = {}
        self._result_has_old_models = False
        self._written = None
        self._error = None
        self._unsure_file = None
        self._was_canceled = False
        self._was_refused = False

    # -- files -------------------------------------------------------------------------

    def choose_inputs(self) -> None:
        """Ask for the input file."""
        project = self._project
        near = self._inputs or project
        name, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Choose the input file"),
            "" if near is None else str(near.parent),
            self.tr("Input files (*.toml);;All files (*)"),
        )
        # Another project can open while the question is shown; the answer was about this one.
        # The question about the sheet comes first, because another project can open during it, too.
        if name and self._may_drop_sheet() and not self.is_busy and project == self._project:
            self.set_inputs(Path(name))

    def set_inputs(self, path: Path) -> None:
        """Take ``path`` as the input file; what belongs to another one is dropped."""
        if self._inputs is not None and path != self._inputs:
            self._results = None  # else the run would replace the result of the file before
        self._inputs = path
        self._forget_results()
        self._update()

    def new_inputs(self) -> None:
        """Open the form with empty fields for a new input file."""
        if not self.is_busy:
            form = self._form()
            if self._open_in_form(form.new_file):
                self._show_form(form)

    def edit_inputs(self) -> None:
        """Open the input file in the form, or say why it cannot be read."""
        path = self._inputs
        if path is None or self.is_busy:
            return
        self._look_for_changed_inputs()
        form = self._form()
        if self._form_has_newer_inputs():
            self._form_project = self._files_project
            self.form_opened.emit(form)
            _bring_to_front(form)  # the inputs that are being edited
            return
        # Before the form asks about its changes or is shown: it has nothing to show then.
        try:
            read_solidification_input_file(path)
        except SolidificationInputFileError as error:
            log_error(_log, "cannot open the input file in the form", error)
            self._show_unreadable(path, error)
            return
        is_open = self._open_in_form(lambda: form.open_file(path))
        # Again: the form has read the file after its question.
        self._look_for_changed_inputs()
        if is_open:
            self._show_form(form)

    def _open_in_form(self, open_inputs: Callable[[], bool]) -> bool:
        """Call ``open_inputs``, which can save the inputs that the form has shown before."""
        self._is_opening_inputs = True
        try:
            is_open = open_inputs()
        finally:
            self._is_opening_inputs = False
        if is_open:
            self._form_project = self._files_project
            self.form_opened.emit(self._form())
        return is_open

    def _show_unreadable(self, path: Path, error: SolidificationInputFileError) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)  # a file name may contain "<"
        box.setWindowTitle(self.tr("Cannot edit the input file"))
        box.setText(
            self.tr(
                "{name} cannot be read, so the form does not show it. Correct the file in a text "
                "editor, or choose another one.\n\nThe reason, in English: {reason}"
            ).format(name=path.name, reason=error.message)
        )
        box.exec()

    def _form(self) -> SolidificationInputPanel:
        """The form of the input file, which is made at the first call."""
        if self._input_form is None:
            form = SolidificationInputPanel(self)
            form.setWindowFlag(Qt.WindowType.Window)
            form.project_path = lambda: self._project
            form.decimal_point = self._decimal_point
            form.saved.connect(self._on_inputs_saved)
            form.unsaved_changed.connect(self._update)
            form.installEventFilter(self)
            fit_to_screen(form, _FORM_SIZE_PX)
            self._input_form = form
        return self._input_form

    def _show_form(self, form: SolidificationInputPanel) -> None:
        _bring_to_front(form)
        form.focus_first_field()

    def _on_inputs_saved(self, path: Path) -> None:
        """Take the file that the form has saved as the input file."""
        if path != self._inputs:
            # The inputs that the form has shown before do not replace a file chosen since.
            is_of_before = self._is_opening_inputs and self._inputs is not None
            # Nor do those saved while the form closes drop a sheet: whoever closes has been asked
            # about it, or keeps the result.
            is_kept = self._is_closing_form and self._sheet_is_all_that_is_left()
            if (
                not is_of_before
                and not is_kept
                and self._form_project == self._files_project  # else there is nothing to ask
                and self._may_drop_sheet()
                and self._form_project == self._files_project  # after the question, as above
            ):
                self.set_inputs(path)
            return
        # As after a saved change of the project: the estimate goes and a result stays.
        if self._preview is not None:
            self._preview = None
            self._inputs_changed = True
        if self._has_result:
            self._result_has_old_inputs = _file_hash(path) != self._calculated_inputs
        else:
            self._clear_result()  # an error can be about what was changed
        self._update()

    def _look_for_changed_inputs(self, *, for_run: bool = False) -> None:
        """Find out whether another program has changed the input file, and show it.

        A file that cannot be read now tells nothing about its inputs, so the note about the result
        stays as it is. The estimate goes then only with ``for_run``, when a run would start and
        refuse the file; else the file can come back. An open form shows the inputs of the file.
        """
        if self._inputs is None or self.is_busy:
            return
        now = _file_hash(self._inputs)
        if now is not None and self._has_result:
            self._result_has_old_inputs = now != self._calculated_inputs
        if (
            self._preview is not None
            and now != self._estimated_inputs_hash(self._preview)
            and (now is not None or for_run)
        ):
            self._preview = None
            self._inputs_changed_outside = True
            if not self._has_result:
                self._clear_result()  # an error can say to start this estimate again
            self._update_open_form()
        self._update()  # a question can come next

    def follow_sources(self) -> None:
        """Take note of a change in a panel that bodies come from, or of what bodies are from."""
        if self.is_busy:
            return  # _on_finished looks at it
        self._drop_estimate_of_other_sources()
        self._update()

    def _drop_estimate_of_other_sources(self) -> None:
        taken, present = self._estimated_with
        now = self.present_sources()
        changed = frozenset(role for role in taken if present.get(role) != now.get(role))
        if self._preview is not None and changed:
            self._preview = None
            self._changed_sources = changed

    def follow_models(self) -> None:
        """Take note that the program has written models of bodies; reads those of the last jobs."""
        if self.is_busy:
            return
        if self._preview is not None and _has_other_models(self._preview.estimate):
            self._preview = None
            self._models_changed = True
        if self._has_result and self._run_estimate is not None:
            self._result_has_old_models = _has_other_models(self._run_estimate)
        self._update()

    @property
    def files_read(self) -> tuple[tuple[Path, str | None], ...]:
        """The files that the shown estimate has read, each with the hash of its content."""
        return () if self._preview is None else self._preview.estimate.hashes

    def _sources_of_inputs(self) -> _Sources:
        return {} if self._inputs is None else self.sources_of(self._inputs)

    def _old_sources(self, taken: _Sources) -> frozenset[BodyRole]:
        """The roles of the bodies that were made from something else than their panel has now."""
        present = self.present_sources()
        return frozenset(role for role, source in taken.items() if source != present.get(role))

    def close_input_form(self) -> bool:
        """Get ready for the end of the owner; return whether nothing is left to be saved.

        Closes the form, after a question about unsaved inputs. Before that comes the one about the
        sheet: a user who goes back to save it must not have discarded the inputs already.
        """
        return self._may_drop_sheet(in_front=True) and self._close_form()

    def _close_form(self) -> bool:
        """Close the form, after a question about unsaved inputs; return whether it is closed."""
        form = self._input_form
        if form is None:
            return True
        if form.is_modified:
            _bring_to_front(form)  # so that the user sees what the question is about
        # During a question of the form, a second close() returns True and closes nothing.
        self._is_closing_form = True
        try:
            return form.close() and form.isHidden()
        finally:
            self._is_closing_form = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Take the focus back when the form closes (not when it is minimized)."""
        if (
            watched is self._input_form
            and event.type() == QEvent.Type.Hide
            and not event.spontaneous()
            and self.isVisible()
        ):
            _bring_to_front(self)
        return super().eventFilter(watched, event)

    def choose_profile(self) -> None:
        """Ask for the folder of a foundry profile, for this window only."""
        name = QFileDialog.getExistingDirectory(
            self,
            self.tr("Choose the foundry profile"),
            "" if self._profile is None else str(self._profile),
        )
        if name and self._may_drop_sheet() and not self.is_busy:
            self._profile = Path(name)
            self._profile_chosen = True
            self._forget_results()
            self._update()

    def choose_public_materials(self) -> None:
        """Ask for the folder of the public materials, for this window only."""
        name = QFileDialog.getExistingDirectory(
            self,
            self.tr("Choose the folder of the public materials"),
            "" if self._public_materials is None else str(self._public_materials),
        )
        if name and self._may_drop_sheet() and not self.is_busy:
            self._public_materials = Path(name)
            self._forget_results()
            self._update()

    def choose_results(self) -> bool:
        """Ask for the results file; return whether one was chosen.

        The system dialog does not ask about a file that exists: :meth:`start` does, when it is
        known what is there and with the suffix that is added here. Another file drops an error
        about the place of the one before, unless it is in the same folder and that is the reason.
        """
        project = self._project
        suggested = self._results
        if suggested is None and self._inputs is not None:
            suggested = self._inputs.with_suffix(RESULTS_SUFFIX)
        name, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Choose the results file"),
            "" if suggested is None else str(suggested),
            self.tr("Results files (*.h5);;All files (*)"),
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not name or self.is_busy or project != self._project:  # as in choose_inputs
            return False
        path, before = Path(name), self._results
        self._results = path if file_suffix(path) else path.with_name(path.name + RESULTS_SUFFIX)
        if (
            self._error is not None
            and self._run_estimate is not None  # else it is the error of an estimate
            and before is not None
            and is_about_old_place(self._error, before, self._results)
        ):
            self._clear_result()
        self._update()
        return True

    # -- jobs --------------------------------------------------------------------------

    def estimate(self) -> bool:
        """Start the estimate; :attr:`job_ended` tells when it is shown."""
        if self._start_estimate():
            return True
        self._update()  # what refuses can be new, such as a file that has come back
        return False

    def _start_estimate(self) -> bool:
        self._look_for_changed_inputs()  # the result stays when a question is answered with No
        if not self.can_estimate or not self._may_drop_sheet():
            return False
        if not self.can_estimate:  # the main window went on while the question was open
            return False
        assert self._project is not None  # else there is an obstacle
        assert self._inputs is not None  # can_estimate
        self._forget_results()
        self._estimated_with = (self._sources_of_inputs(), self.present_sources())
        request = SolidificationRequest(
            self._project,
            self._inputs,
            self._profile,
            self._public_materials,
            threads=self._threads_of_job(),
            held=self._saved,
        )
        self._begin(solidification_preview_job(request))
        return True

    def start(self) -> bool:
        """Start the run of the shown estimate, after the questions about the results file."""
        if self._start_run():
            return True
        self._update()  # as in estimate()
        return False

    def _start_run(self) -> bool:
        # First: an estimate that is too old costs neither an answer nor the result.
        self._look_for_changed_inputs(for_run=self.can_start)
        # Another copy of the program can have stored a number without a call of set_state().
        self._drop_estimate_of_other_threads(self._threads().threads)
        if not self.can_start:
            return False
        if not self._may_drop_sheet():
            return False
        if self._results is None and not self.choose_results():
            return False
        results = self._results
        assert results is not None  # chosen just now
        overwrite = False
        # The job refuses to replace a file that it reads, so there is nothing to ask.
        if _is_file(results) and results not in self._files_read():
            overwrite = self._may_replace(results)
            if not overwrite:
                return False
        if not self.can_start:  # the main window went on while a question was open
            return False
        # Again: the file and the number can have changed while a question was open.
        self._look_for_changed_inputs(for_run=True)
        self._drop_estimate_of_other_threads(self._threads_of_job())
        if not self.can_start:
            return False
        assert self._preview is not None  # can_start
        self._clear_result()
        self._run_estimate = self._preview.estimate
        self._calculated = self._preview.casting  # the run refuses a file with another one
        self._calculated_inputs = self._estimated_inputs_hash(self._preview)
        self._calculated_sources = self._sources_of_inputs()
        self._begin(
            solidification_run_job(
                self._preview.estimate,
                results,
                overwrite=overwrite,
                decimal_point=self._decimal_point(),
                on_progress=self._progress_reported.emit,
            )
        )
        return True

    def _estimated_inputs_hash(self, preview: SolidificationPreview) -> str | None:
        """The hash of the input file that ``preview`` was made from."""
        estimate = preview.estimate
        inputs = estimate.request.inputs
        return next((content for path, content in estimate.hashes if path == inputs), None)

    def _update_open_form(self) -> None:
        """Let an open form of the input file show the inputs of the estimate, else of the file.

        Another program can have changed the file since the form read it. Not while the form is
        blocked: it could then lose the field that gets the focus back.
        """
        form, inputs = self._input_form, self._inputs
        if form is None or form.isHidden() or form.path is None or inputs is None:
            return
        if not _is_same_place(form.path, inputs):
            return
        used = None if self._preview is None else self._estimated_inputs_hash(self._preview)
        if self._preview is None or used is None:
            form.follow_file()
        else:
            form.show_used(self._preview.given, used)

    def _threads_of_job(self) -> int:
        """The threads of a job that starts now, with a warning in the log for a reduced number."""
        choice = self._threads()
        if choice.warning is not None:
            _log.warning("solidification simulation: %s", choice.warning)
        return choice.threads

    def _files_read(self) -> tuple[Path | None, ...]:
        assert self._preview is not None  # called before a run, which needs one
        bodies = self._preview.given.bodies
        return (self._project, self._inputs, *(body.path for body in bodies))

    def _may_replace(self, results: Path) -> bool:
        answer = QMessageBox.question(
            self,
            self.tr("Replace file"),
            plain_box_text(
                self.tr(
                    "{name} already exists in the folder {folder}. Do you want to replace it?"
                ).format(name=results.name, folder=results.parent)
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _begin(self, job: ChildJob[SolidificationPreview] | SolidificationRunJob) -> None:
        self._update_open_form()
        worker = JobWorker(job)
        # Bound methods of the window: the signals come from the worker thread and are queued.
        worker.stage_changed.connect(self._on_stage)
        worker.succeeded.connect(self._keep_received)
        worker.failed.connect(self._keep_received)
        worker.finished.connect(self._on_finished)
        self._worker, self._job = worker, job
        self._received = None
        self._stage = None
        self._progress = None
        self._is_canceling = self._is_ending = self._close_refused = False
        self._update()
        worker.start()
        self.busy_changed.emit()

    def end_early(self) -> None:
        """End the simulation after its current time step and keep the result."""
        if (
            isinstance(self._job, SolidificationRunJob)
            and self._progress is not None
            and not self._is_canceling
            and self._job.end_early()
        ):
            self._is_ending = True
            self._update()

    def cancel(self) -> None:
        """Cancel the job without a result; ask first when a simulation would be lost."""
        worker = self._worker
        if worker is None or self._is_canceling:
            return
        if self._progress is not None and not self._may_cancel():
            return
        if worker is not self._worker:  # it ended while the question was open
            return
        if worker.cancel():
            self._is_canceling = True
        else:
            self._was_refused = True
        self._update()

    def _may_cancel(self) -> bool:
        answer = QMessageBox.question(
            self,
            self.tr("Cancel the simulation"),
            self.tr(
                "The simulation ends without a result, and no results file is written. Cancel it?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_stage(self, stage: str) -> None:
        self._stage = stage
        self._update()

    def _on_progress(self, progress: object) -> None:
        if self.is_running and isinstance(progress, RunProgress):
            is_first = self._progress is None
            self._progress = progress
            if is_first or not self._message_is_being_read():
                self._update()
            else:
                self._update_progress_bar()

    def _message_is_being_read(self) -> bool:
        """Whether a new progress has to wait: a new text drops the selection and the cursor."""
        # Not hasFocus(): a selection also has to last while the user is in another window.
        return self.focusWidget() is self.message_label and (
            self.message_label.hasSelectedText()
            or time.monotonic() - self._message_time_s < _READING_TIME_S
        )

    def _keep_received(self, received: object) -> None:
        """Keep what the job returned or raised until its thread has ended."""
        self._received = received

    def _on_finished(self) -> None:
        worker, job = self._worker, self._job
        received, self._received = self._received, None
        if worker is None or job is None:
            return
        self._worker = self._job = None
        self._close_refused = False
        worker.deleteLater()
        if isinstance(received, SolidificationPreview):
            self._preview = received
            self._public_is_empty = bool(received.estimate.missing) and _has_no_material(
                self._public_materials
            )
        elif isinstance(received, SolidificationOutcome):
            self._outcome = received
            self._written = received.results
        elif isinstance(received, BaseException):
            self._keep_error(received, job)
        else:
            self._was_canceled = True
            self._run_was_canceled = isinstance(job, SolidificationRunJob)
        self._drop_estimate_of_other_sources()
        if not self.isActiveWindow():
            QApplication.alert(self, 0)
        self._update()
        self._update_open_form()
        if isinstance(received, SolidificationPreview):
            self.project_read.emit(received.project)
        elif self._is_about_project(received):
            self.project_refused.emit(received)
        if self._profile is not None and not self._was_canceled:
            self.profile_used.emit(self._profile, self._used_profile_hash(received))
        self.busy_changed.emit()
        self.job_ended.emit(isinstance(received, (SolidificationPreview, SolidificationOutcome)))

    def _used_profile_hash(self, received: object) -> str | None:
        """The hash of the profile that the job read, ``None`` when it failed."""
        estimate = None
        if isinstance(received, SolidificationPreview):
            estimate = received.estimate
        elif isinstance(received, SolidificationOutcome):
            estimate = self._run_estimate  # the run refuses another content than that of it
        if estimate is None:
            return None
        folder = estimate.request.profile
        return next((content for path, content in estimate.hashes if path == folder), None)

    def _keep_error(self, error: BaseException, job: ChildJob[object]) -> None:
        log_error(_log, "solidification simulation failed", error)
        self._error = error
        if isinstance(error, ResultsNotSavedError):
            self._outcome = error.outcome
        elif job.save_allowed:  # the child ended during the save; the file can be there
            self._unsure_file = self._results
            if self._results is not None and _is_file(self._results):
                self._written = self._results  # so that the user can look at it
        if isinstance(error, InputsChangedError) or self._is_about_project(error):
            self._preview = None

    def _is_about_project(self, error: object) -> bool:
        """Whether ``error`` tells that the project file is not the open project any more."""
        return isinstance(error, (ProjectMissingError, ProjectReplacedError, ProjectFileError)) or (
            # The error of a folder in place of the file; an input file can be a folder, too.
            isinstance(error, IsADirectoryError) and error.filename == str(self._project)
        )

    def _request_results(self) -> None:
        """Ask to show the results file; first say so when it is not as the run wrote it."""
        written, outcome = self._written, self._outcome
        if written is None:
            return
        if outcome is not None and _was_changed(written, outcome.mark):
            if not self._may_open_changed(written):
                return
            if outcome is not self._outcome:  # another project was opened during the question
                return
        self.results_requested.emit(written)

    def _may_open_changed(self, results: Path) -> bool:
        answer = QMessageBox.question(
            self,
            self.tr("Results file changed"),
            plain_box_text(
                self.tr(
                    "The results file {name} was changed after this simulation. It may hold "
                    "another simulation than the one that this window shows. Open it anyway?"
                ).format(name=results.name)
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,  # it only opens a file
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- the sheet ---------------------------------------------------------------------

    def save_sheet(self) -> bool:
        """Ask for an HTML or PDF file and write the sheet of the shown run to it.

        Returns whether the file was written; an error is shown. The window asks before a file is
        replaced, once it is known that it may be: the files of the run never are.
        """
        outcome, estimate = self._outcome, self._run_estimate
        if outcome is None or estimate is None or self._no_sheet_text():
            return False
        output = self._ask_sheet_path(outcome)
        if output is None:
            return False
        try:
            try:
                write_solidification_sheet(outcome, estimate, output)
            except FileExistsError:
                if path_is_dir(output):
                    reason = os.strerror(errno.EISDIR)
                    raise IsADirectoryError(errno.EISDIR, reason, str(output)) from None
                if not self._may_replace(output):
                    return False
                write_solidification_sheet(outcome, estimate, output, overwrite=True)
        except Exception as error:
            self._show_sheet_error(output, error)
            return False
        if outcome is self._outcome:  # else another project was opened during a question
            self._sheet_file = output
            self._update()
        return True

    def _ask_sheet_path(self, outcome: SolidificationOutcome) -> Path | None:
        """The file to write, with a suffix that tells its format; ``None`` when canceled.

        The system dialog does not ask about a file that exists, as in :meth:`choose_results`.
        """
        results = outcome.results or outcome.requested_results
        suggested = results.with_name(file_stem(results) + _SHEET_NAME_END + _HTML_SUFFIX)
        filters = (self.tr("HTML files (*.html)"), self.tr("PDF files (*.pdf)"))
        name, selected = QFileDialog.getSaveFileName(
            self,
            self.tr("Save the sheet of the simulation"),
            str(suggested),
            ";;".join(filters),
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not name:
            return None
        path, is_pdf = Path(name), selected == filters[1]
        if file_suffix(path).lower() not in _SHEET_SUFFIXES:
            return path.with_name(path.name + (_PDF_SUFFIX if is_pdf else _HTML_SUFFIX))
        if is_pdf and path.name == suggested.name:  # only the type was changed
            return path.with_name(file_stem(path) + _PDF_SUFFIX)
        return path

    def _show_sheet_error(self, output: Path, error: Exception) -> None:
        log_error(_log, f"sheet of the solidification simulation {output.name}", error)
        text = self.tr("The sheet {name} could not be written:\n{reason}").format(
            name=output.name, reason=sheet_error_reason(error)
        )
        show_error_dialog(self, self.tr("Cannot save the sheet"), text, error)

    def _no_sheet_text(self) -> str:
        """Why no sheet can be saved now; empty if one can."""
        if self.is_busy or self._is_blocked:
            return self.tr("Please wait until the current operation has finished.")
        if self._outcome is None:
            return self.tr("There is no result of a simulation in this window.")
        if isinstance(self._outcome.sheet, SheetFailure):
            return self.tr("No sheet of this simulation could be made.")
        return ""

    def _sheet_is_all_that_is_left(self) -> bool:
        """Whether the last run has an unsaved sheet and no results file, or not its own any more.

        Looks at the results file, so it is only for a moment when the sheet would go.
        """
        outcome = self._outcome
        return (
            outcome is not None
            and self._has_sheet()
            and self._sheet_file is None
            and (outcome.results is None or _is_lost(outcome.results, outcome.mark))
        )

    def _may_drop_sheet(self, *, in_front: bool = False) -> bool:
        """Whether the result can go; asks only when the run would then leave nothing behind.

        ``in_front`` brings this window to the front before the question, so that the user sees
        what it is about.
        """
        if not self._sheet_is_all_that_is_left():
            return True
        assert self._outcome is not None  # it has the sheet
        results = self._outcome.results
        if in_front:
            _bring_to_front(self)
        if results is None:
            text = self.tr(
                "The results file of the last simulation was not written, and its sheet is not "
                "saved. The sheet cannot be made later. Go on without it?"
            )
        else:
            text = self.tr(
                "The results file {name} was changed, moved or deleted after the last simulation, "
                "and its sheet is not saved. The sheet cannot be made later. Go on without it?"
            ).format(name=results.name)
        answer = QMessageBox.question(
            self,
            self.tr("Sheet not saved"),
            plain_box_text(text),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def may_drop_result(self) -> bool:
        """Whether the owner can go on with what drops the result, as another project does.

        Asks when the sheet is all that is left of the run, with this window in front, so that the
        user sees what the question is about and can save the sheet after No. After Yes a window
        that was closed or minimized is so again. The result itself stays until :meth:`set_state`.
        """
        was_closed, was_minimized = self.isHidden(), self.isMinimized()
        if not self._may_drop_sheet(in_front=True):
            return False
        if was_closed:
            self.hide()
        elif was_minimized:
            self.showMinimized()
        return True

    def may_take_profile(self, profile: Path | None) -> bool:
        """Whether ``profile`` can become that of the program; asks as :meth:`may_drop_result`.

        There is nothing to ask when this window keeps its profile, and so its result.
        """
        return self._profile_chosen or profile == self._profile or self.may_drop_result()

    # -- closing -----------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Hide the window, which keeps its files and result; refuse while a job runs.

        The form of the input file closes first. When the user cancels that, both stay open.
        """
        if self.is_busy:
            event.ignore()
            self._close_refused = True
            self._update()
            return
        if not self._close_form():
            event.ignore()
            return
        super().closeEvent(event)

    # -- texts -------------------------------------------------------------------------

    def _obstacle_text(self) -> str:
        """Why nothing can start in this window now, apart from its own job; empty if it can."""
        if not self._has_public_materials and self._public_materials is None:
            return self.tr(
                "This installation has no public materials, on which a foundry profile builds. "
                "Choose their folder first. An empty folder is enough when the profile has every "
                "material of the run."
            )
        if self._project is None:
            return self.tr("Open or create a project first.")
        if self._is_blocked:  # first: it can be the save of the changes
            return self.tr("Please wait until the current operation has finished.")
        if self._is_modified:
            return self.tr(
                "The project has unsaved changes. The simulation reads the file, so save the "
                "project first."
            )
        if self._form_has_newer_inputs():
            return self.tr(
                "The inputs in the form have unsaved changes. The simulation reads the file, so "
                "save or discard them first."
            )
        return ""

    def _form_has_newer_inputs(self) -> bool:
        """Whether the form has unsaved changes of the input file, which a job would miss."""
        form = self._input_form
        return (
            form is not None
            and form.is_modified
            and form.path is not None
            and self._inputs is not None
            and _is_same_place(form.path, self._inputs)
        )

    def message_text(self) -> str:
        """What the window does, or what came out of the last job and what comes next."""
        if self.is_busy:
            return self._busy_text()
        texts = []
        if self._error is not None:
            texts.append(
                error_message(
                    self._error,
                    self._decimal_point(),
                    unsure_file=self._unsure_file,
                    public_materials=self._public_materials,
                    profile=self._profile,
                    holds_analyses=self._saved is not None and bool(self._saved.project.analyses),
                )
            )
        elif self._was_canceled:
            texts.append(
                self.tr("Canceled. No results file was written.")
                if self._run_was_canceled
                else self.tr("The estimate was canceled.")
            )
        elif self._outcome is not None:
            texts.append(self._saved_text())
        if self._outcome is not None:
            texts.append(self._sheet_text(self._outcome))
        if self._result_is_old and (self._outcome is not None or self._written is not None):
            texts.append(
                self.tr(
                    "The project was changed after this simulation. The result is for the project "
                    "as it was before."
                )
            )
        if self._result_has_old_inputs and (self._outcome is not None or self._written is not None):
            texts.append(
                self.tr(
                    "The input file was changed after this simulation. The result is for the "
                    "inputs as they were before."
                )
            )
        old_sources = self._old_sources(self._calculated_sources)
        if self._outcome is not None or self._written is not None:
            if BodyRole.RISER in old_sources:
                texts.append(
                    self.tr(
                        "The list of risers is not the one of this simulation any more. The result "
                        "is for the risers as they were before."
                    )
                )
            if BodyRole.GATING in old_sources:
                texts.append(
                    self.tr(
                        "The gating system is not the one of this simulation any more. The result "
                        "is for the gating system as it was before."
                    )
                )
            if BodyRole.CHILL in old_sources:
                texts.append(
                    self.tr(
                        "The chills of the panel are not the ones of this simulation any more. The "
                        "result is for the chills as they were before."
                    )
                )
            if self._result_has_old_models and not old_sources:
                texts.append(
                    self.tr(
                        "The model file of a body was changed after this simulation. The result is "
                        "for the body as it was before."
                    )
                )
        if (
            self._result_is_old
            or self._result_has_old_inputs
            or old_sources
            or self._result_has_old_models
        ) and self._has_sheet():
            texts.append(self.tr("The sheet of this simulation does not show the change either."))
        old_in_inputs = self._old_sources(self._sources_of_inputs())
        if BodyRole.RISER in old_in_inputs:
            texts.append(
                self.tr(
                    "The riser bodies of the input file are not those of the present list of "
                    "risers. To simulate it, take its risers again in the form of the input file."
                )
            )
        if BodyRole.GATING in old_in_inputs:
            texts.append(
                self.tr(
                    "The gating bodies of the input file are not those of the present gating "
                    "system. To simulate it, take it again in the form of the input file."
                )
            )
        if BodyRole.CHILL in old_in_inputs:
            texts.append(
                self.tr(
                    "The chill bodies of the input file are not the present chills of the panel. "
                    "To simulate those, take them again in the form of the input file."
                )
            )
        obstacle = self._obstacle_text()
        if obstacle:
            texts.append(obstacle)
        elif self._inputs is None:
            texts.append(self.tr("Choose the input file, then estimate the run."))
        elif self._preview is None:
            if self._estimate_is_old:
                texts.append(
                    self.tr(
                        "The project was changed after the estimate. Estimate again before you "
                        "start."
                    )
                )
            elif self._inputs_changed:
                texts.append(
                    self.tr(
                        "The input file was saved after the estimate. Estimate again before you "
                        "start."
                    )
                )
            elif self._inputs_changed_outside:
                assert self._inputs is not None  # checked above
                texts.append(
                    self.tr(
                        "{file} was changed after the estimate. Estimate again before you start."
                    ).format(file=self._inputs.name)
                )
            elif self._threads_changed:
                texts.append(
                    self.tr(
                        "The number of threads was changed after the estimate. Estimate again "
                        "before you start."
                    )
                )
            elif BodyRole.RISER in self._changed_sources:
                texts.append(
                    self.tr(
                        "The list of risers was changed after the estimate. Estimate again before "
                        "you start."
                    )
                )
            elif BodyRole.GATING in self._changed_sources:
                texts.append(
                    self.tr(
                        "The gating system was changed after the estimate. Estimate again before "
                        "you start."
                    )
                )
            elif self._changed_sources:
                texts.append(
                    self.tr(
                        "The chills were changed after the estimate. Estimate again before you "
                        "start."
                    )
                )
            elif self._models_changed:
                texts.append(
                    self.tr(
                        "The model file of a body was changed after the estimate. Estimate again "
                        "before you start."
                    )
                )
            elif self._error is None:
                texts.append(self.tr("Estimate the run first. Nothing is simulated yet."))
        elif self._preview.estimate.estimate is None:
            texts.append(self.tr("The run cannot start, because inputs are missing."))
        elif not texts:
            texts.append(self.tr("Check the estimate, the warnings and the values, then start."))
        return "\n".join(texts)

    def _busy_text(self) -> str:
        if self._is_canceling:
            text = self.tr("Canceling...")
        elif self._stage == STAGE_RESULTS_FILE:
            text = run_stage_text(STAGE_RESULTS_FILE)
        elif self._is_ending:
            text = self.tr("Stopping after the current time step. The result is kept.")
        elif self._progress is not None:
            text = progress_text(progress_row(self._progress, self._decimal_point()))
        else:
            text = self.tr("Starting...") if self._stage is None else run_stage_text(self._stage)
            if self.is_running:
                text = self.tr("The model is prepared again for the run. {stage}").format(
                    stage=text
                )
        texts = [text]
        if self._was_refused:
            texts.append(self.tr("Too late to cancel: the result is being saved or is ready."))
        elif self._close_refused and not self._is_canceling:  # else that is done already
            texts.append(
                self.tr("Stop or cancel the calculation before you close this window.")
                if self.is_running
                else self.tr("Cancel the estimate before you close this window.")
            )
        return "\n".join(texts)

    def _has_sheet(self) -> bool:
        return self._outcome is not None and not isinstance(self._outcome.sheet, SheetFailure)

    def _sheet_text(self, outcome: SolidificationOutcome) -> str:
        """What became of the sheet, or that it can only be saved now."""
        if isinstance(outcome.sheet, SheetFailure):
            return self.tr("No sheet of this simulation could be made. The reason is below.")
        if self._sheet_file is not None:
            return self.tr("The sheet {file} was written.").format(file=self._sheet_file.name)
        if outcome.results is None:
            return self.tr(
                "The sheet is all that you can still save of this simulation. Save it now if you "
                "need it: it cannot be made later."
            )
        return self.tr(
            "Save the sheet now if you need it: it cannot be made later from the results file."
        )

    def _saved_text(self) -> str:
        assert self._outcome is not None  # called for the result of a run
        written, requested = self._written, self._outcome.requested_results
        assert written is not None  # an outcome without a file comes with an error
        text = self.tr("The results file {file} was written.").format(file=written.name)
        if written.name != requested.name:
            text = " ".join(
                (
                    text,
                    self.tr(
                        "Another program made {file} during the run, and that file was kept."
                    ).format(file=requested.name),
                )
            )
        return text

    def details(self) -> str:
        """The estimate with its warnings and values, or the result, or the reason of an error."""
        parts: list[list[str]] = []
        if self._error is not None:
            parts.append(error_detail(self._error))
        if self._outcome is not None and isinstance(self._outcome.sheet, SheetFailure):
            parts.append(sheet_failure_lines(self._outcome.sheet))
        if self._outcome is not None:
            parts.append(outcome_lines(self._outcome))
        elif self._preview is not None:
            parts.append(
                preview_lines(
                    self._preview, self._decimal_point(), public_is_empty=self._public_is_empty
                )
            )
        return "\n\n".join("\n".join(lines) for lines in parts)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        # The mnemonics must not repeat a letter within this window.
        self.setWindowTitle(self.tr("Solidification simulation"))
        self.notes_label.setText(
            self.tr(
                "Simulation of the heat flow, not compared with measured castings. Nothing is "
                "stored in the project: save the results file or the sheet to keep the result."
            )
        )
        for label, edit, text in (
            (self.project_label, self.project_edit, self.tr("Project:")),
            (self.inputs_label, self.inputs_edit, self.tr("Input file:")),
            (self.profile_label, self.profile_edit, self.tr("Foundry profile:")),
            (self.public_label, self.public_edit, self.tr("Public materials:")),
            (self.results_label, self.results_edit, self.tr("Results file:")),
        ):
            label.setText(text)
            edit.setAccessibleName(text.rstrip(":"))
        self.inputs_button.setText(self.tr("Choose &input file..."))
        self.new_inputs_button.setText(self.tr("&New file..."))
        self.edit_inputs_button.setText(self.tr("E&dit file..."))
        self.profile_button.setText(self.tr("Choose &profile..."))
        if not self._has_public_materials:  # else its row is hidden
            self.public_button.setText(self.tr("Choose public &materials..."))
        self.results_button.setText(self.tr("Choose &results file..."))
        self.estimate_button.setText(self.tr("&Estimate"))
        self.start_button.setText(self.tr("&Start simulation"))
        self.show_results_button.setText(self.tr("&View results"))
        self.save_sheet_button.setText(self.tr("Save s&heet..."))
        self.end_button.setText(self.tr("Stop and &keep the result so far"))
        self.cancel_button.setText(self.tr("&Cancel without a result"))
        self.progress_bar.setAccessibleName(self.tr("Progress of the simulation"))
        self.details_text.setAccessibleName(self.tr("Estimate, warnings and result"))
        self._update()

    def _update(self) -> None:
        """Show the state: the paths, what can be pressed, the message, the bar and the details."""
        for edit, path in (
            (self.project_edit, self._project),
            (self.inputs_edit, self._inputs),
            (self.profile_edit, self._profile),
            (self.public_edit, self._public_materials),
            (self.results_edit, self._results),
        ):
            text = "" if path is None else str(path)
            # Qt gives the placeholder to a screen reader as the description of the field, also
            # when the field has a text. It goes first: the new text tells the reader to look.
            edit.setPlaceholderText("" if text else self.tr("not chosen"))
            if edit.text() != text:
                edit.setText(text)
                edit.end(False)  # show the name of the file, not the first folder
        message = self.message_text()
        if self.message_label.text() != message:
            self.message_label.setText(message)
            self._message_time_s = time.monotonic()
        self._update_buttons()
        self._update_progress_bar()
        details = self.details()
        if self.details_text.toPlainText() != details:  # else the place in the text is lost
            self.details_text.setPlainText(details)

    def _update_buttons(self) -> None:
        """Show what can be pressed; the message has its new text already."""
        busy = self.is_busy
        saving = self._stage == STAGE_RESULTS_FILE
        no_sheet = self._no_sheet_text()
        can_end = self._progress is not None and not (
            self._is_ending or self._is_canceling or saving
        )
        enabled = {
            self.inputs_button: not busy,
            self.new_inputs_button: not busy,
            self.edit_inputs_button: not busy and self._inputs is not None,
            self.profile_button: not busy,
            self.public_button: not busy,
            self.results_button: not busy,
            self.estimate_button: self.can_estimate,
            self.start_button: self.can_start,
            self.show_results_button: not busy and self._written is not None,
            self.save_sheet_button: not no_sheet,
            self.end_button: self.is_running and can_end,
            self.cancel_button: busy and not self._is_canceling,
        }
        # Before the button goes: Qt would give the focus to the next one.
        focused = self.focusWidget()
        if isinstance(focused, QPushButton) and not enabled[focused]:
            self.message_label.setFocus(Qt.FocusReason.OtherFocusReason)
        for button, is_enabled in enabled.items():
            button.setEnabled(is_enabled)
        # A screen reader reads the tooltip as the description of the button.
        self.save_sheet_button.setToolTip(
            no_sheet
            or self.tr(
                "Save the inputs and the result of this simulation as an HTML page or a draft PDF, "
                "in English."
            )
        )
        self.end_button.setVisible(self.is_running)
        self.cancel_button.setVisible(busy)
        if self._input_form is not None:
            self._input_form.set_blocked(busy)

    def _update_progress_bar(self) -> None:
        self.progress_bar.setVisible(self.is_busy)
        progress = self._progress
        saving = self._stage == STAGE_RESULTS_FILE
        if progress is None or saving or self._is_canceling:
            self.progress_bar.setRange(0, 0)  # a busy indicator
            return
        self.progress_bar.setRange(0, progress.max_step_count)
        self.progress_bar.setValue(progress.step_count)


def _is_same_place(first: Path, second: Path) -> bool:
    """Whether two paths lead to the same file, also through a symbolic link to one that is gone."""
    return is_same_file(first, second) or os.path.realpath(first) == os.path.realpath(second)


def _has_other_models(estimate: SolidificationEstimate) -> bool:
    """Whether the model file of a body has another content than ``estimate`` has read.

    A file that cannot be read now tells nothing: a run refuses it.
    """
    # The files that were read: the project, the input file, the bodies and the profile.
    request = estimate.request
    others = (request.project, request.inputs, request.profile)
    models = [(path, content) for path, content in estimate.hashes if path not in others]
    now = [_file_hash(path) for path, _ in models]
    return any(
        content is not None and content != before
        for content, (_, before) in zip(now, models, strict=True)
    )


def _was_changed(path: Path, mark: FileMark | None) -> bool:
    """Whether ``path`` has another mark than ``mark``; ``False`` when one cannot be read."""
    now = file_mark(path)
    return mark is not None and now is not None and now != mark


def _is_lost(results: Path, mark: FileMark | None) -> bool:
    """Whether the file that a run wrote is gone or has another mark than ``mark``.

    ``False`` when that is not known, as without access to the file. Windows also says "not found"
    for a network share that does not answer; then the root of the path is not found either. A
    volume that was mounted in a folder and is no longer there cannot be told from a deleted file.
    """
    try:
        if path_exists(results):
            return _was_changed(results, mark)
        root = Path(os.path.realpath(results)).anchor  # of the target, when ``results`` is a link
        return path_exists(Path(root))
    except OSError:
        return False


def _bring_to_front(window: QWidget) -> None:
    from mrfoundry.app.main_window import bring_to_front  # it imports the owner of this window

    bring_to_front(window)


def _has_no_material(folder: Path | None) -> bool:
    """Whether ``folder`` was chosen and has no material file; ``False`` when not known."""
    try:
        return folder is not None and not material_files(folder)
    except OSError:
        return False


def _is_file(path: Path) -> bool:
    """Whether ``path`` is a file; when that is not known, the job finds out and says why."""
    try:
        return path_is_file(path)
    except OSError:
        return False
