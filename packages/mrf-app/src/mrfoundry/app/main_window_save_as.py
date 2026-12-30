"""File > Save as of the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_report` and :mod:`mrfoundry.app.main_window_step`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, one-line public members in ``MainWindow`` that call the functions
here, and translated texts in the ``MainWindow`` context as literal
``QCoreApplication.translate("MainWindow", "...")`` calls.

Save as has two cases:

- With a project open, the project the window holds (unsaved changes included) is written
  to a new ``.mrcast`` file, and the window then holds that file. The old file is only read.
- With a casting model opened without a project (File > Open model), a new project is
  created from that model, as File > New project from model would create it from the same
  file and unit. An analysis computed without a project is not stored: the workflow stores
  an analysis only while it runs on a project (``mrfoundry.workflow.run_distance_analysis``).
  :func:`save_as_dialog` asks before the results shown in the window are lost that way.
"""

from collections.abc import Callable, Collection
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication

from mrfoundry.app import (
    background_jobs,
    main_window_mold,
    main_window_project,
    main_window_solidification,
)
from mrfoundry.app.error_texts import describe_error, show_error_dialog
from mrfoundry.app.file_suffix import file_stem
from mrfoundry.app.main_window_report import ask_to_go_on
from mrfoundry.app.main_window_settings import changed_settings, tell_settings_changed
from mrfoundry.app.main_window_unsaved import note_file_error
from mrfoundry.app.project_file_name import PROJECT_SUFFIX
from mrfoundry.workflow import ProjectMismatchError, SettingConflict, SettingConflictError

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

JOB_SAVE_PROJECT_AS: Final = "save_project_as"
"""File > Save as (a kind of background job, see ``MainWindow.job_finished``)."""


def can_save_as(window: "MainWindow") -> bool:
    """Whether there is something to save as a project: an open project or an opened model."""
    return window._loaded_project is not None or window._import_result is not None


def save_as_dialog(window: "MainWindow", then: Callable[[], object] | None = None) -> bool:
    """Ask for a new project file and save the project or the opened model to it.

    The dialog starts at the open project's file, or at the model's name with ``.mrcast``.
    ``.mrcast`` is added to a name without it, and the user is asked before an existing file
    is replaced (``MainWindow._ask_save_path``). When an analysis of a model opened without a
    project is shown, the user is asked first whether to go on without its results
    (:func:`_ask_save_without_results`); the same when another program overwrote the shown
    analysis in the open project (:func:`_ask_save_without_shown_analysis`). Returns whether the
    save started: ``False`` when there is nothing to save, the user cancels, the dialog gives no
    file to write or another job runs.

    ``then``, if given, is called once the project is saved, as for
    ``MainWindow.save_current_project``; not when the user cancels or the save fails.
    """
    window.parting_plane_panel.commit_pending_input()
    if window.is_busy or not can_save_as(window):
        return False
    project, result = window._project_path, window._import_result
    if project is not None:
        if (
            window._shown is not None
            and window._shown.overwritten
            and not _ask_save_without_shown_analysis(window, project)
        ):
            return False
        start = project
    else:
        assert result is not None  # can_save_as
        if window._shown is not None and not _ask_save_without_results(window, result.source_path):
            return False
        # As for New project (``MainWindow.ask_project_target``): the model's suffix replaced
        # by ``.mrcast``, so a model named ``..stl`` gives ``..mrcast``.
        start = result.source_path.with_name(file_stem(result.source_path) + PROJECT_SUFFIX)
    target = window._ask_save_path(
        QCoreApplication.translate("MainWindow", "Save project as"),
        start,
        window.project_file_filters(),
        lambda chosen, _selected_filter: window.project_output_path(chosen),
        partial(window._show_project_error, saving=True),
    )
    if target is None:
        return False
    if then is None:
        return window.save_project_as(target)
    return save_project_as(window, target, then)


def _ask_save_without_results(window: "MainWindow", model: Path) -> bool:
    """Ask whether to create a project from ``model`` although the shown analysis is lost.

    Returns ``True`` to go on.
    """
    return ask_to_go_on(
        window,
        QCoreApplication.translate("MainWindow", "Analysis results will be lost"),
        QCoreApplication.translate(
            "MainWindow",
            "The analysis of {name} was run without a project. Its results are not stored in "
            "the new project and are cleared from the window: you have to run the analysis "
            "again in the new project.",
        ).format(name=model.name),
        QCoreApplication.translate("MainWindow", "Save without results"),
    )


def _ask_save_without_shown_analysis(window: "MainWindow", project: Path) -> bool:
    """Ask whether to save ``project`` to a new file although it lacks the analysis shown."""
    return ask_to_go_on(
        window,
        QCoreApplication.translate("MainWindow", "Analysis not in the new project"),
        QCoreApplication.translate(
            "MainWindow",
            "The analysis shown in the window is not stored in the project {name}, so the new "
            "project will not contain it either. It stays in the window until you show another "
            "one or close the project.\n"
            "To store it, run the analysis again.",
        ).format(name=project.name),
        QCoreApplication.translate("MainWindow", "Save without this analysis"),
    )


def save_project_as(
    window: "MainWindow", target: Path, then: Callable[[], object] | None = None
) -> bool:
    """Save the open project, or the model opened without a project, to the file ``target``.

    The suffix ``.mrcast`` is added when missing. An existing ``target`` is replaced: the
    caller asked first (:func:`save_as_dialog`), and also about the results of an analysis run
    without a project, which are lost. With a project open, ``target`` the same file
    as the open one is a plain Save. Runs as a background job; returns whether it started.
    ``then``, if given, is called once the save has succeeded.
    """
    window.parting_plane_panel.commit_pending_input()
    if window.is_busy:
        return False
    target = window.project_output_path(target)
    source, held = window._project_path, window._loaded_project
    if source is not None and held is not None:
        if _same_file(source, target):
            return window.save_current_project(then)
        return _start_save_as(window, source, target, then)
    result = window._import_result
    if result is None:
        return False
    started = window._start_job(
        JOB_SAVE_PROJECT_AS,
        partial(background_jobs.save_shown_model_as_project, result, target),
        on_success=partial(_on_model_saved_as_project, window),
        on_failure=partial(window._show_project_error, target, saving=True),
    )
    if started:
        window._after_save = then
    return started


def _start_save_as(
    window: "MainWindow",
    source: Path,
    target: Path,
    then: Callable[[], object] | None,
    accepted: Collection[SettingConflict] = (),
) -> bool:
    """Start the job that writes the open project to ``target``.

    ``accepted`` are the conflicts decided for the window's values.
    """
    held = window._loaded_project
    if held is None:
        return False
    started = window._start_job(
        JOB_SAVE_PROJECT_AS,
        partial(
            background_jobs.save_project_as,
            source,
            target,
            held,
            base=window._saved_project,
            accepted=accepted,
        ),
        on_success=partial(_on_project_saved_as, window, source, target),
        on_failure=partial(_on_save_as_failed, window, source, target, then),
    )
    if started:
        window._after_save = then
    return started


def _on_save_as_failed(
    window: "MainWindow",
    source: Path,
    target: Path,
    then: Callable[[], object] | None,
    error: BaseException,
) -> None:
    """Ask about settings changed on both sides, or show why ``target`` was not written."""
    if not isinstance(error, SettingConflictError):
        main_window_project.mark_analyses_unsaved(window)
        window._show_project_error(target, error, saving=True)
        return
    note_file_error(window, error)
    if main_window_project.ask_setting_conflicts(window, source, error.conflicts, target):
        window._retry_job = partial(_start_save_as, window, source, target, then, error.conflicts)


def _same_file(first: Path, second: Path) -> bool:
    """Whether ``first`` and ``second`` name the same file (also when it does not exist)."""
    try:
        return first.samefile(second)
    except OSError:
        return first.resolve() == second.resolve()


def _on_project_saved_as(window: "MainWindow", source: Path, target: Path, saved: object) -> None:
    """Hold and show the project as it was saved to ``target``; tell so in the status bar.

    A message names the settings that the save took over from the open file ``source``, where
    another program had changed them.
    """
    assert isinstance(saved, background_jobs.SavedAs)
    changes = changed_settings(window._loaded_project, saved.loaded)
    window._project_path = target
    main_window_solidification.project_saved_as(window, target, saved.loaded)
    shown_mold = (window.mold_orientation, window.parting_plane)
    window._refresh_project(saved.loaded)
    main_window_mold.show_refreshed_mold(window, shown_mold)
    window._set_modified(False)  # also sets the window title with the new file name
    window._remember_project(target)
    window._job_done_message = _saved_message(target)
    if saved.not_merged is not None:
        # The technical detail of the error goes under "Show Details...", as in the other
        # error dialogs (``error_texts``).
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "Analyses not merged"),
            _not_merged_text(source, target, saved.not_merged),
            saved.not_merged,
        )
    elif changes:
        tell_settings_changed(window, source, changes)


def _not_merged_text(source: Path, target: Path, error: BaseException) -> str:
    """The text of "Analyses not merged" after Save as wrote ``target`` without merging.

    A replaced open file was read: it holds another casting model. Its reason text from
    :func:`describe_error` is written for File > Save ("...so it was not overwritten."), which
    does not fit here, where the new file was written and the open file is never written.
    """
    if isinstance(error, ProjectMismatchError):
        return QCoreApplication.translate(
            "MainWindow",
            "The project was saved as {new}, but the open file {old} now holds another casting "
            "model, so its analyses are not in {new}.",
        ).format(new=target.name, old=source.name)
    return QCoreApplication.translate(
        "MainWindow",
        "The project was saved as {new}, but the open file {old} could not be read, "
        "so analyses and settings another program may have changed in it are not in {new}:\n"
        "{reason}",
    ).format(new=target.name, old=source.name, reason=describe_error(error))


def _on_model_saved_as_project(window: "MainWindow", opened: object) -> None:
    assert isinstance(opened, background_jobs.OpenedProject)
    window._on_project_created(opened)
    window._job_done_message = _saved_message(opened.path)


def _saved_message(path: Path) -> str:
    return QCoreApplication.translate("MainWindow", "Project saved: {file}").format(file=path.name)
