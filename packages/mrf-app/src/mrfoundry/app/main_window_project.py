"""Loading a model, and creating, opening and saving a project in the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as` and :mod:`mrfoundry.app.main_window_step`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, one-line members in ``MainWindow`` that call the functions here, and
translated texts in the ``MainWindow`` context as literal
``QCoreApplication.translate("MainWindow", "...")`` calls.

Each operation is a function that starts a background job and the handler of its result. The
functions reach each other through the ``MainWindow`` members, as the other modules do. The
file dialogs, the question about unsaved changes and the error dialogs of a failed job stay in
``MainWindow``. The job handling itself is in :mod:`mrfoundry.app.main_window_jobs`;
``MainWindow`` keeps a method for each of its names (``_start_job`` and the others). File > Save
as is in :mod:`mrfoundry.app.main_window_save_as`.
"""

from collections.abc import Callable, Collection
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app import background_jobs, main_window_analysis, main_window_mold
from mrfoundry.app.error_texts import describe_error, show_error_dialog
from mrfoundry.app.main_window_analysis import FAILURES_ABOUT_THE_FILE
from mrfoundry.app.main_window_settings import (
    changed_settings,
    conflict_text,
    tell_settings_changed,
)
from mrfoundry.app.main_window_unsaved import (
    is_open_project,
    note_file_error,
    note_open_error,
    reopening_drops_analyses,
    save_is_refused,
)
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import (
    ImportResult,
    SettingConflict,
    SettingConflictError,
)

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

JOB_IMPORT: Final = "import"
"""File > Open model: import a casting model without a project."""
JOB_CREATE_PROJECT: Final = "create_project"
"""File > New project from model: import a casting model and create a project."""
JOB_OPEN_PROJECT: Final = "open_project"
"""File > Open project."""
JOB_SAVE_PROJECT: Final = "save_project"
"""File > Save."""


def load_model(window: "MainWindow", path: Path, source_unit: str | None = None) -> bool:
    """Import the casting model at ``path`` and show it without a project.

    The file goes through ``mrfoundry.workflow.import_casting_model``, the same import as
    the ``mrf`` CLI: STL needs ``source_unit``, STEP declares its own unit. Import
    warnings are listed in the Casting model panel and counted in the status bar. An
    open project is closed; analysis results of the model are not saved, as the status
    bar says.

    The import runs as a background job; the model is shown when it ends, and
    ``MainWindow.job_finished`` is emitted. When the file cannot be imported, a warning
    dialog tells the user and the view keeps its current content. Returns whether the job
    started: ``False`` while another job runs.
    """
    if window.is_busy:
        return False
    return window._start_job(
        JOB_IMPORT,
        partial(background_jobs.import_model, path, source_unit, window._reader_registry),
        on_success=window._on_model_imported,
        on_failure=partial(window._show_import_error, path),
    )


def on_model_imported(window: "MainWindow", result: object) -> None:
    """Show the imported casting model without a project."""
    assert isinstance(result, ImportResult)
    window._set_project(None, None)
    window._show_import(result)


def create_project(
    window: "MainWindow",
    model: Path,
    source_unit: str | None,
    project: Path,
    *,
    overwrite: bool = False,
) -> bool:
    """Import the casting model ``model`` and create the project ``project`` from it.

    The model is imported as by :func:`load_model` and stored in a new ``.mrcast`` file
    by ``mrfoundry.workflow.create_project_from_import``. The suffix ``.mrcast`` is added
    when missing. An existing file is replaced only when ``overwrite`` is true, which the
    caller may set only for a path the user confirmed (the save dialog's own overwrite
    question). Adding the suffix drops that confirmation, as it was given for another
    name, so then an existing file is never replaced. The new project is then open.

    Both steps run as one background job. A warning dialog tells when the model cannot
    be imported or the project cannot be written (also when the file exists and is not
    to be replaced). Returns whether the job started: ``False`` while another job runs.
    """
    if window.is_busy:
        return False
    target = project_output_path(project)
    if target != project:
        project, overwrite = target, False
    return window._start_job(
        JOB_CREATE_PROJECT,
        partial(
            background_jobs.create_project,
            model,
            source_unit,
            project,
            window._reader_registry,
            overwrite=overwrite,
        ),
        on_success=window._on_project_created,
        on_failure=partial(window._on_create_project_failed, model, project),
    )


def on_project_created(window: "MainWindow", opened: object) -> None:
    """Show the new project, and tell the user when its solid could not be stored."""
    assert isinstance(opened, background_jobs.OpenedProject)
    window._on_project_opened(opened)
    not_stored = opened.solid_not_stored
    if not_stored is not None:
        # The project is usable; only STEP export is missing. Tell the user, as
        # ``mrf import`` prints a warning. The technical detail of the error goes under
        # "Show Details...", as in the other error dialogs (``error_texts``).
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "Solid not stored"),
            QCoreApplication.translate(
                "MainWindow",
                "The project {name} was created, but the solid of the STEP model could "
                "not be stored in it, so the project cannot be exported to a STEP "
                "file:\n{reason}",
            ).format(name=opened.path.name, reason=describe_error(not_stored.error)),
            not_stored.error,
        )


def on_create_project_failed(
    window: "MainWindow", model: Path, project: Path, error: BaseException
) -> None:
    """Show the error of the step that failed: the model import or writing the project."""
    # The last stage the job reported tells which step failed: writing the new project
    # is a save (for example the file exists and was not to be replaced).
    if window._job_stage == background_jobs.STAGE_PROJECT_FILE:
        window._show_project_error(project, error, saving=True)
    else:
        window._show_import_error(model, error)


def open_project(window: "MainWindow", path: Path) -> bool:
    """Open the project ``path``: show its casting model and list its analyses.

    The stored model is imported again through
    ``mrfoundry.workflow.import_casting_model_from_project``, as ``mrf info`` does, in a
    background job. A warning dialog tells when the project cannot be opened. Returns
    whether the job started: ``False`` while another job runs.

    When ``path`` is the file of the open project and turns out to lack analyses that the window
    lists, the user is asked before they are dropped (:func:`on_open_project_read`). Not when the
    window knew before that the file may lack them: ``MainWindow.maybe_save_changes`` has then
    asked already.
    """
    if window.is_busy:
        return False
    ask = not window._file_may_lack_analyses
    return window._start_job(
        JOB_OPEN_PROJECT,
        partial(background_jobs.open_project, path, window._reader_registry),
        on_success=partial(window._on_open_project_read, ask),
        on_failure=partial(window._on_open_project_failed, path),
    )


def on_open_project_read(window: "MainWindow", ask: bool, opened: object) -> None:
    """Show the opened project; with ``ask``, first ask about analyses that this would drop.

    Discard shows the project as it was read. Save, or Save as when the file holds another casting
    model, runs once this job has ended, and then opens the project again. After Cancel, or when
    the save does not work, the window keeps its project.
    """
    assert isinstance(opened, background_jobs.OpenedProject)
    held = window._project_path
    if ask and held is not None and reopening_drops_analyses(window, opened.path, opened.loaded):
        answer = window._ask_save_changes(held)
        if answer != QMessageBox.StandardButton.Discard:
            window._job_handler_failed = True  # the project was not opened
            if answer == QMessageBox.StandardButton.Save:
                go_on = partial(_open_after_save, window, held, opened.path)
                window._retry_job = partial(window._save_to_go_on, go_on)
            return
    window._on_project_opened(opened)


def _open_after_save(window: "MainWindow", held: Path, path: Path) -> bool:
    """Open the project ``path``, another name of the file ``held``, after the chosen save.

    Saving replaces the file ``held``, so a hard link ``path`` keeps the state without the analyses;
    ``held`` is then opened. Save as leaves the file as it is, and the window holds the new one.
    """
    if window._project_path == held and not is_open_project(window, path):
        path = held
    return window.open_project(path)


def on_open_project_failed(window: "MainWindow", path: Path, error: BaseException) -> None:
    """Show why the project ``path`` was not opened; the window keeps the open project."""
    note_open_error(window, path, error)
    window._show_project_error(path, error)


def on_project_opened(window: "MainWindow", opened: object) -> None:
    """Hold the opened project, show its casting model and add it to Open recent."""
    assert isinstance(opened, background_jobs.OpenedProject)
    window._set_project(opened.path, opened.loaded)
    window._show_import(opened.result)
    window._remember_project(opened.path)


def save_current_project(window: "MainWindow", then: Callable[[], object] | None = None) -> bool:
    """Write the open project to its file in a background job; return whether it started.

    Analyses are stored when they finish, so the file is normally up to date already.
    Another program (for example ``mrf analyze`` or ``mrf set-mold``) may have changed the
    file since the window read it, so saving reads the file again and merges with
    ``mrfoundry.workflow.merge_stored_analyses``: every analysis in the file is kept,
    one the window holds but the file lacks is added back, and a setting (mold top with
    parting plane, alloy, name) changed only in the file is kept. When the window and the
    file changed the same setting to different values, the user is asked before anything is
    written (:func:`ask_setting_conflicts`). When the file is gone
    (for example moved away), the state the window holds is written. The window then
    shows the project as saved. A warning dialog tells when the file cannot be read,
    holds another casting model, or cannot be written. Returns ``False`` without a
    project or while another job runs.

    ``then``, if given, is called on the GUI thread once the save has succeeded and the
    job has ended (so it may start another job); not when the save fails or is cancelled.
    """
    window.parting_plane_panel.commit_pending_input()
    return _start_save(window, then)


def _start_save(
    window: "MainWindow",
    then: Callable[[], object] | None,
    accepted: Collection[SettingConflict] = (),
) -> bool:
    """Start the save job; ``accepted`` are the conflicts decided for the window's values."""
    loaded, path = window._loaded_project, window._project_path
    if loaded is None or path is None or window.is_busy:
        return False
    started = window._start_job(
        JOB_SAVE_PROJECT,
        partial(
            background_jobs.save_project,
            path,
            loaded,
            base=window._saved_project,
            accepted=accepted,
        ),
        on_success=partial(window._on_project_saved, path),
        on_failure=partial(_on_save_failed, window, path, then),
    )
    if started:
        window._after_save = then
    return started


def _on_save_failed(
    window: "MainWindow", path: Path, then: Callable[[], object] | None, error: BaseException
) -> None:
    """Ask about settings changed on both sides, or show why the project was not saved."""
    note_file_error(window, error)  # first: mark_analyses_unsaved depends on what it finds
    if not isinstance(error, SettingConflictError):
        mark_analyses_unsaved(window)
        window._show_project_error(path, error, saving=True)
        return
    if ask_setting_conflicts(window, path, error.conflicts):
        window._retry_job = partial(_start_save, window, then, error.conflicts)


def mark_analyses_unsaved(window: "MainWindow") -> None:
    """Count the earlier analyses as an unsaved change when the file may lack them.

    Call it when a save has failed. After an analysis whose project was not read back, perhaps
    only the window holds them, and its dialog advised to save the project to keep them. Not when
    the file is known to hold another casting model or no readable project: an unsaved change is
    saved before the next analysis, and that save would be refused each time.
    """
    if window._file_may_lack_analyses and not save_is_refused(window):
        window._set_modified(True)


def ask_setting_conflicts(
    window: "MainWindow",
    path: Path,
    conflicts: Collection[SettingConflict],
    new_file: Path | None = None,
) -> bool:
    """Ask whether to save the window's values of settings that ``path`` holds differently.

    ``new_file`` is the file File > Save as writes; the open file ``path`` then keeps its
    values. Returns ``False`` (the default) to write nothing.
    """
    settings = "\n\n".join(conflict_text(window, conflict) for conflict in conflicts)
    if new_file is None:
        consequence = QCoreApplication.translate(
            "MainWindow",
            "Saving this window's version replaces the values in the file. Cancel writes "
            "nothing and keeps your changes in the window; File > Save as can write them to "
            "another file.",
        )
    else:
        consequence = QCoreApplication.translate(
            "MainWindow",
            "Saving this window's version writes its values to {new}; {old} keeps its own. "
            "Cancel writes nothing and keeps your changes in the window.",
        ).format(new=new_file.name, old=path.name)
    question = QCoreApplication.translate(
        "MainWindow",
        "Another program changed the project file {name} while it was open here. These "
        "settings were changed both in this window and in the file:",
    ).format(name=path.name)
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Warning)
    # A project name, alloy id or file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setWindowTitle(QCoreApplication.translate("MainWindow", "Project file changed"))
    box.setText(f"{question}\n\n{settings}\n\n{consequence}")
    save_button = box.addButton(
        QCoreApplication.translate("MainWindow", "Save this window's version"),
        QMessageBox.ButtonRole.AcceptRole,
    )
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setEscapeButton(cancel_button)
    box.setDefaultButton(cancel_button)
    box.exec()
    return box.clickedButton() is save_button


def on_project_saved(window: "MainWindow", path: Path, loaded: object) -> None:
    """Hold and show the project as it was saved to ``path``; tell so in the status bar.

    A message names the settings that the save took over from the file, where another program had
    changed them.
    """
    assert isinstance(loaded, LoadedProject)
    changes = changed_settings(window._loaded_project, loaded)
    shown_mold = (window.mold_orientation, window.parting_plane)
    window._refresh_project(loaded)
    main_window_mold.show_refreshed_mold(window, shown_mold)
    window._set_modified(False)
    window._remember_project(path)
    window._job_done_message = QCoreApplication.translate(
        "MainWindow", "Project saved: {file}"
    ).format(file=path.name)
    if changes:
        tell_settings_changed(window, path, changes)


def refresh_project(window: "MainWindow", loaded: LoadedProject) -> None:
    """Hold ``loaded``, just read from the file or written to it, as the open project.

    Its analyses are listed, keeping the selection. The model is the same, but the file may hold
    a newer import step of it, for example after ``mrf import --unit`` in another program. When the
    file holds the shown analysis again after another program had overwritten it, the window no
    longer says that it is not stored. What the status bar said about the file after an analysis
    that ended with an error is not repeated either: ``loaded`` is newer. The
    file then also holds every listed analysis; if not, the caller marks the project as changed.
    """
    window._file_may_lack_analyses = False
    window._file_holds_another_model = False
    window._file_is_no_project = False
    if window._analysis_failure in FAILURES_ABOUT_THE_FILE:
        window._analysis_failure = None
    window._loaded_project = loaded
    window._saved_project = loaded
    window.project_panel.set_project(loaded.project, window._project_path)
    window.workflow_steps_panel.set_project(loaded)
    window.model_panel.set_project(loaded)
    main_window_analysis.update_current_analysis(window)
    shown = window._shown
    record = shown.record if shown is not None else None
    analyses = loaded.project.analyses
    index = analyses.index(record) if record is not None and record in analyses else None
    if shown is not None and shown.overwritten and index is not None:
        window._shown = replace(shown, overwritten=False)
        window.field_panel.update_result(window._shown)
    window.project_panel.select(index, notify=False)
