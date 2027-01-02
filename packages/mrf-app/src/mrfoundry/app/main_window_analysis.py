"""Distance-field analysis, its results and their view, in the main window.

The last block of :mod:`mrfoundry.app.main_window` moved to its own module, following the
pattern set by :mod:`mrfoundry.app.main_window_report`, :mod:`mrfoundry.app.main_window_step`,
:mod:`mrfoundry.app.main_window_mold` and :mod:`mrfoundry.app.main_window_zones`:

- Module-level functions that take the window as their first argument (``window: MainWindow``),
  not mixin classes. ``MainWindow`` is imported only for type checking, so there is no import
  cycle at run time, and mypy still checks every window attribute the functions use.
- ``MainWindow`` keeps its public members and the private ones that the rest of the window calls,
  connects as slots or that tests replace, as one-line members that call the functions here.
  ``eventFilter`` stays a method of the class (it is a Qt virtual) and calls
  :func:`schedule_legend_refit`.
- Inside the functions the window's own methods are still called through the window
  (``window._start_job(...)``). The background job handling, which every job uses, is in
  :mod:`mrfoundry.app.main_window_jobs`; ``MainWindow`` keeps a method for each of its names,
  ``_start_job`` among them.
- Translated texts keep the ``MainWindow`` translation context: every text is a literal
  ``QCoreApplication.translate("MainWindow", "...")`` call, which ``pyside6-lupdate`` reads, so
  the ``.ts`` files do not change.
- The display constants of the block move with it.
"""

import logging
from collections.abc import Collection
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final
from zipfile import BadZipFile

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import QDockWidget, QMessageBox

from mrfoundry.app import main_window_camera, main_window_mold
from mrfoundry.app.analysis_resolution import (
    AUTOMATIC,
    AnalysisResolution,
    AnalysisResolutionDialog,
    last_resolution,
)
from mrfoundry.app.analysis_version_text import (
    analyzed_in_another_size,
    predates_grid_checks,
    surface_turned_since_stored,
)
from mrfoundry.app.analysis_worker import (
    ModelAnalysis,
    ProjectAnalysis,
    model_analysis_job,
    project_analysis_job,
)
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.compute_settings import load_compute_settings, threads_to_use
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.field_analysis import DISTANCE_MM_ARRAY, ShownAnalysis, distance_slice
from mrfoundry.app.field_panel import format_spacing_range_mm
from mrfoundry.app.legend_labels import (
    LEGEND_LABEL_COUNT,
    LEGEND_POSITION,
    LEGEND_SIZE,
    legend_label_format,
    legend_tick_actors,
    legend_tick_actors_fitted,
    legend_tick_texts,
    legend_title_fitted,
)
from mrfoundry.app.main_window_settings import (
    SettingChange,
    changed_settings,
    settings_changed_text,
    tell_settings_changed,
)
from mrfoundry.app.main_window_unsaved import holds_earlier_analyses, note_file_error
from mrfoundry.app.number_text import localize_number
from mrfoundry.app.project_panel import DATE_FORMAT, format_analysis_time
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.solver_process import SolverProcessError
from mrfoundry.app.workflow_status import current_field_analysis
from mrfoundry.core.units import m_to_mm
from mrfoundry.project import AnalysisRecord
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_MODEL_IMPORT,
    STAGE_RESULTS_FILE,
    AnalysisTooLargeToStoreError,
    format_megabytes,
    load_distance_field,
)

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)

JOB_ANALYSIS: Final = "analysis"
"""Analysis > Analyze: the distance-field analysis."""


class AnalysisFailure(Enum):
    """What happened to an analysis that ended with an error (one per dialog title)."""

    NOT_FINISHED = auto()
    """The calculation did not finish."""
    NOT_STORED = auto()
    """The calculation finished; its result did not get into the project file and is lost."""
    MAYBE_STORED = auto()
    """The calculation finished; whether its result is in the project file is not known."""
    STORED_NOT_SHOWN = auto()
    """The result is in the project file, but the project could not be read back."""
    PROJECT_REPLACED = auto()
    """The project file holds another casting model, found before or after the calculation."""


FAILURES_ABOUT_THE_FILE: Final = (
    AnalysisFailure.MAYBE_STORED,
    AnalysisFailure.STORED_NOT_SHOWN,
    AnalysisFailure.PROJECT_REPLACED,
)
"""The failures that say what the project file holds, which can change with the next save."""


_FAILURES_WITHOUT_READING_BACK: Final = (
    AnalysisFailure.MAYBE_STORED,
    AnalysisFailure.STORED_NOT_SHOWN,
)
"""The failures after which it is not known whether the file still holds the earlier analyses."""


# Distance-field display.
_MM_PER_M = m_to_mm(1.0)
_MODEL_OPACITY_WITH_FIELD = 0.25
_FIELD_COLORMAP: Final = "viridis"


def ask_analysis_resolution(window: "MainWindow") -> AnalysisResolution | None:
    """Ask for the analysis resolution; ``None`` when the user cancels."""
    loaded = window._loaded_project
    initial = AUTOMATIC if loaded is None else last_resolution(loaded.provenance)
    dialog = AnalysisResolutionDialog(window, initial, window.decimal_point())
    if dialog.exec() != AnalysisResolutionDialog.DialogCode.Accepted:
        return None
    return dialog.resolution


def analyze_with_chosen_resolution(window: "MainWindow") -> None:
    resolution = window._ask_analysis_resolution()
    if resolution is not None:
        window.start_analysis(resolution)


def chosen_threads(window: "MainWindow") -> int:
    """Return the threads of an analysis or a convergence check that starts now.

    This is the stored choice, at most the available threads. The exact distance to the surface
    and the checks of narrow gaps in a model of several bodies run on them; the distance
    transforms do not (:data:`mrfoundry.mesh.resolution.EDT_THREADS`). The solidification
    simulation reads the choice with
    :func:`mrfoundry.app.main_window_solidification.threads_of_run`.

    A stored number above the available count (a settings file from another computer) is
    reduced with a warning in the log; the settings dialog shows the same warning.
    """
    choice = threads_to_use(
        load_compute_settings(window._settings), available_threads=analysis_threads()
    )
    if choice.warning is not None:
        _log.warning("analysis: %s", choice.warning)
    return choice.threads


def start_analysis(window: "MainWindow", resolution: AnalysisResolution = AUTOMATIC) -> bool:
    """Start the distance-field analysis of the shown model in a child process.

    The job can be canceled (``MainWindow.cancel_job``) until it stores its result.

    ``resolution`` is the technologist's choice (the Analyze action asks for it): the
    default is automatic spacing; a given thinnest wall or an explicit spacing is passed
    to the same workflow call as ``mrf analyze --thinnest-wall-mm`` / ``--spacing-mm``.

    With a project open, ``mrfoundry.workflow.run_distance_analysis`` (as ``mrf
    analyze``) analyzes the project's casting model and stores the entry and the
    distance field in the project. Without a project,
    ``mrfoundry.workflow.analyze_casting_model`` analyzes the shown surface mesh and
    nothing is stored. :attr:`analysis_finished` is
    emitted at the end. Returns ``False`` when a background job is already running.

    The project analysis reads and writes the project file, so unsaved changes of the
    project are saved first (:meth:`save_current_project`), and the analysis starts when
    the save has succeeded; when it fails, no analysis starts.

    The number of threads (Analysis > Computation settings) is read here, so a later change
    of the setting does not affect a running analysis.
    """
    window.parting_plane_panel.commit_pending_input()
    if window.is_busy or window._surface_mesh is None:
        return False
    if window._modified:
        return window.save_current_project(then=partial(window.start_analysis, resolution))
    threads = chosen_threads(window)
    job: ChildJob[ProjectAnalysis] | ChildJob[ModelAnalysis]
    if window._project_path is not None and window._loaded_project is not None:
        job = project_analysis_job(
            window._project_path, window._loaded_project, resolution, threads=threads
        )
        first_stage = STAGE_MODEL_IMPORT
    else:
        job = model_analysis_job(window._surface_mesh, resolution, threads=threads)
        first_stage = STAGE_GRID_GENERATION
    window._analysis_failure = None
    return window._start_job(
        JOB_ANALYSIS,
        job,
        on_success=window._on_analysis_succeeded,
        on_failure=partial(
            window._on_analysis_failed, automatic_spacing=resolution.spacing_mm is None
        ),
        first_stage=first_stage,
    )


def on_analysis_succeeded(window: "MainWindow", result: object) -> None:
    if isinstance(result, ProjectAnalysis):
        _on_project_analyzed(window, result)
        return
    if isinstance(result, ModelAnalysis):
        shown = ShownAnalysis.from_model_analysis(result.result)
        shown = replace(
            shown, flat_walls=result.flat_walls, flat_walls_failed=result.flat_walls is None
        )
        window._show_analysis(shown, stored=False)
    main_window_camera.refit_untouched_view(window)


def _on_project_analyzed(window: "MainWindow", result: ProjectAnalysis) -> None:
    analyses = result.loaded.project.analyses
    record = result.run.record
    # There is no file lock: a program that read the file before this analysis was saved
    # and wrote it afterwards has dropped the analysis.
    overwritten = record not in analyses
    shown = replace(
        ShownAnalysis.from_record(record, result.run.analysis.field),
        overwritten=overwritten,
        flat_walls=result.flat_walls,
        flat_walls_failed=result.flat_walls is None,
    )
    window._show_analysis(shown, stored=False)
    shown_mold = (window.mold_orientation, window.parting_plane)
    # The project was read back from the file, where another program (`mrf set-mold`) may
    # have changed the settings since the window read or saved it.
    changes = changed_settings(window._loaded_project, result.loaded)
    window._refresh_project(result.loaded)
    main_window_mold.show_refreshed_mold(window, shown_mold)
    window.project_panel.set_shown(None if overwritten else analyses.index(record))
    if result.put_back_error is not None:
        # Only the window holds these analyses: File > Save writes them, and closing asks.
        window._file_may_lack_analyses = True
        window._set_modified(True)
    elif result.put_back:
        put_back = QCoreApplication.translate(
            "MainWindow",
            "Earlier analyses stored in the project file again: {count}.",
        ).format(count=len(result.put_back))
        window._job_done_message = f"{window.status_text()} {put_back}"
    # Last, so that the view is fitted to the mold settings of the file as well.
    main_window_camera.refit_untouched_view(window)
    if overwritten or result.put_back_error is not None:
        _tell_analyses_not_stored(window, result, changes, overwritten=overwritten)
    elif changes:
        assert window._project_path is not None  # only a project has settings
        tell_settings_changed(window, window._project_path, changes)


def _tell_analyses_not_stored(
    window: "MainWindow",
    result: ProjectAnalysis,
    changes: Collection[SettingChange],
    *,
    overwritten: bool,
) -> None:
    """Say in one message which analyses are not in the project file, replaced by another program.

    That is the new one (``overwritten``), earlier ones that could not be written again, or both.
    The same message names ``changes``, the settings the window took over from that file.
    """
    path = window._project_path
    assert path is not None  # only an analysis of a project is stored
    parts: list[str] = []
    if overwritten:
        _log.warning(
            "analysis: another program replaced %s, the new analysis is not in it", path.name
        )
        title = QCoreApplication.translate("MainWindow", "Analysis not stored")
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "The analysis finished, but another program replaced the project file {name} while "
                "the result was being stored. The analysis shown is not stored in the project.\n"
                "Run the analysis again to store it.",
            ).format(name=path.name)
        )
    else:
        title = QCoreApplication.translate("MainWindow", "Earlier analyses not stored")
    error = result.put_back_error
    if error is not None:
        log_error(_log, "storing earlier analyses again", error)
        parts.append(_not_put_back_text(window, path, result.put_back, error))
    if changes:
        parts.append(settings_changed_text(window, path, changes))
        if overwritten:
            parts.append(
                QCoreApplication.translate(
                    "MainWindow",
                    "Running the analysis again does not restore the earlier settings.",
                )
            )
    text = "\n\n".join(parts)
    if error is not None:
        show_error_dialog(window, title, text, error)
        return
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, window)
    box.setTextFormat(Qt.TextFormat.PlainText)  # a file name may look like markup
    box.exec()
    box.deleteLater()


def named_analyses(window: "MainWindow", records: Collection[AnalysisRecord]) -> str:
    """Name ``records`` in a dialog, each on a line with its date and voxel spacing."""
    decimal_point = window.decimal_point()
    return "\n".join(
        QCoreApplication.translate("MainWindow", "- {date}, voxel spacing {spacing} mm").format(
            date=format_analysis_time(record.created_at, DATE_FORMAT),
            spacing=format_spacing_range_mm(record.spacing_m, decimal_point=decimal_point),
        )
        for record in records
    )


def _not_put_back_text(
    window: "MainWindow", path: Path, records: Collection[AnalysisRecord], error: Exception
) -> str:
    """Name ``records``, which the file ``path`` has lost and which only the window holds."""
    return QCoreApplication.translate(
        "MainWindow",
        "Another program replaced the project file {name}, and these earlier analyses are no "
        "longer in it:\n{analyses}\nThey could not be stored again:\n{reason}\n"
        "Only this window still holds them. To store them, save the project. To go on without "
        "them, open the project again without saving.",
    ).format(name=path.name, analyses=named_analyses(window, records), reason=describe_error(error))


def show_stored_analysis(window: "MainWindow", index: int) -> bool:
    """Show the stored analysis ``index`` of the open project, read from its results file.

    Nothing is recomputed: the numbers come from the stored entry and the field from
    ``mrfoundry.workflow.load_distance_field``. Returns ``False`` (after a dialog) when
    the entry has no readable distance field (also when the field does not fit in memory),
    and while a background job is running.
    """
    loaded = window._loaded_project
    if loaded is None:
        return False
    if window.is_busy or not 0 <= index < len(loaded.project.analyses):
        restore_analysis_selection(window)
        return False
    record = loaded.project.analyses[index]
    if record.results_file is None:
        restore_analysis_selection(window)
        QMessageBox.information(
            window,
            QCoreApplication.translate("MainWindow", "No distance field"),
            QCoreApplication.translate(
                "MainWindow", "This analysis was stored without its distance field."
            ),
        )
        return False
    try:
        field = load_distance_field(loaded, record)
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, MemoryError) as error:
        log_error(_log, "reading the stored distance field", error)
        restore_analysis_selection(window)
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "Cannot show analysis"),
            QCoreApplication.translate(
                "MainWindow", "The stored distance field could not be read:\n{reason}"
            ).format(reason=describe_error(error)),
            error,
        )
        return False
    window._show_analysis(ShownAnalysis.from_record(record, field), stored=True)
    window.project_panel.set_shown(index)
    main_window_camera.refit_untouched_view(window)
    return True


def restore_analysis_selection(window: "MainWindow") -> None:
    """Make the analyses list select the analysis the window shows (none when it shows none).

    A click on a row that cannot be shown leaves the list on that row; this puts it back
    without showing anything.
    """
    loaded = window._loaded_project
    shown = window._shown
    index: int | None = None
    if loaded is not None and shown is not None:
        for number, record in enumerate(loaded.project.analyses):
            if record == shown.record:
                index = number
                break
    window.project_panel.set_shown(index)


def show_analysis(window: "MainWindow", shown: ShownAnalysis, *, stored: bool) -> None:
    window._analysis_failure = None
    window._clear_feeding_zones()
    window._shown = shown
    window._shown_is_stored = stored
    newly_shown = window.field_panel.isHidden()
    imported = window._import_result
    update_current_analysis(window)
    window.field_panel.set_result(
        shown,
        () if imported is None else imported.warnings,
        surface_turned=surface_turned_since_stored(shown.record, imported),
        other_size=analyzed_in_another_size(shown.record, imported),
    )
    window.field_panel.show()
    if newly_shown:
        window._fit_field_panel_height()
    window._show_slice()
    window._update_hot_spot_action()
    window.statusBar().showMessage(window.status_text())


def update_current_analysis(window: "MainWindow") -> None:
    """Tell the panels which stored analysis to name in the notices about an older one.

    The Project panel also gets the model as it is read now, to compare its size.

    The Project panel lists the analyses in the order of the project, so the index is the row.
    """
    loaded = window._loaded_project
    imported = window._import_result
    index = None if loaded is None else current_field_analysis(loaded, imported)
    window.project_panel.set_current_analysis(index, imported)
    if loaded is None or index is None:
        changed = window.field_panel.set_current_analysis(None)
    else:
        current = loaded.project.analyses[index]
        date = format_analysis_time(current.created_at, DATE_FORMAT)
        changed = window.field_panel.set_current_analysis(
            index + 1, date, checked=not predates_grid_checks(current)
        )
    if changed:
        window.feeding_zone_panel.retranslate_ui()


def fit_field_panel_height(window: "MainWindow") -> None:
    """Give the field panel the height of its lines; the other panel of the column gives way.

    Both panels are resized together: the dock layout keeps their sum and splits it as
    asked (a scroll bar still reaches what does not fit in a low window). Qt prints a warning
    about a size of 0, so the other panel is asked for at least 1 px.
    """
    field_height = window.field_panel.sizeHint().height()
    other = _panel_sharing_the_column(window)
    if other is None:
        window.resizeDocks([window.field_panel], [field_height], Qt.Orientation.Vertical)
        return
    total = other.height() + window.field_panel.height()
    window.resizeDocks(
        [other, window.field_panel],
        [max(total - field_height, 1), field_height],
        Qt.Orientation.Vertical,
    )


def _panel_sharing_the_column(window: "MainWindow") -> QDockWidget | None:
    """Return the Casting model panel, or the tab beside it, that is visible above the field panel.

    Qt does not hide a panel behind another tab: it moves the panel out of the window, where
    it keeps the height it last had. Only the panel in front has the height of the column.
    """
    area = window.dockWidgetArea(window.field_panel)
    for panel in (
        window.model_panel,
        window.gating_input_panel,
        window.gating_result_panel,
        window.riser_panel,
        window.gating_parts_panel,
        window.chill_panel,
    ):
        if (
            not panel.isHidden()
            and not panel.isFloating()
            and window.dockWidgetArea(panel) == area
            and panel.geometry().intersects(window.rect())
        ):
            return panel
    return None


def _analysis_failure(window: "MainWindow", error: BaseException) -> AnalysisFailure:
    """Return what ``error``, raised by the analysis job that just ended, means for its result."""
    if isinstance(error, AnalysisTooLargeToStoreError):
        return AnalysisFailure.NOT_STORED
    if isinstance(error, ProjectReplacedError):
        return AnalysisFailure.PROJECT_REPLACED
    if window._project_path is None:
        return AnalysisFailure.NOT_FINISHED
    # Whether the analysis is in the project file: the job reads the project back after it.
    if window._worker is not None and window._worker.stored is True:
        return AnalysisFailure.STORED_NOT_SHOWN
    # At this stage the distance field is already computed.
    if window._job_stage != STAGE_RESULTS_FILE:
        return AnalysisFailure.NOT_FINISHED
    if isinstance(error, (SolverProcessError, MemoryError)):
        # The process ended or ran out of memory while it saved, perhaps after the save.
        return AnalysisFailure.MAYBE_STORED
    return AnalysisFailure.NOT_STORED


def _stored_not_shown_text(window: "MainWindow") -> str:
    """Return the text of ``STORED_NOT_SHOWN``, with ``{name}`` and ``{reason}`` to fill in.

    Call it after ``note_file_error``, which finds out whether File > Save would be refused.
    """
    if window._file_is_no_project:
        return QCoreApplication.translate(
            "MainWindow",
            "The analysis finished and was stored in the project {name}, but the project "
            "could not be read back:\n{reason}\n"
            "File > Save would be refused now, so save the project under another name "
            "(File > Save as). The new file holds all that this window lists, but not the new "
            "analysis: run the analysis again there.",
        )
    if holds_earlier_analyses(window):
        return QCoreApplication.translate(
            "MainWindow",
            "The analysis finished and was stored in the project {name}, but the project "
            "could not be read back:\n{reason}\n"
            "Save the project first, then open it again to see the result. Saving also keeps the "
            "earlier analyses listed in this window, should the file no longer hold them.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "The analysis finished and was stored in the project {name}, but the project "
        "could not be read back:\n{reason}\n"
        "Open the project again to see the result.",
    )


def _maybe_stored_text(window: "MainWindow") -> str:
    """Return the text of ``MAYBE_STORED``, with ``{name}`` and ``{reason}`` to fill in."""
    if holds_earlier_analyses(window):
        return QCoreApplication.translate(
            "MainWindow",
            "The analysis finished, but the program failed while it stored the result in "
            "the project {name}:\n{reason}\n"
            "Save the project first, then open it again to see whether the result was stored. "
            "Saving also keeps the earlier analyses listed in this window, should the file no "
            "longer hold them.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "The analysis finished, but the program failed while it stored the result in "
        "the project {name}:\n{reason}\n"
        "Open the project again to see whether the result was stored.",
    )


def _project_replaced_text(window: "MainWindow") -> str:
    """Return the text of ``PROJECT_REPLACED``."""
    if holds_earlier_analyses(window):
        return QCoreApplication.translate(
            "MainWindow",
            "The project file now holds another casting model than the one shown, so there "
            "is no new analysis. To keep the analyses listed in this window, first save the "
            "project under another name (File > Save as), then analyze again. Opening the project "
            "again without that drops them.",
        )
    return QCoreApplication.translate(
        "MainWindow",
        "The project file now holds another casting model than the one shown, so there "
        "is no new analysis. Reopen the project, then analyze again.",
    )


def on_analysis_failed(
    window: "MainWindow", error: BaseException, *, automatic_spacing: bool
) -> None:
    log_error(_log, "analysis", error)
    failure = _analysis_failure(window, error)
    window._analysis_failure = failure
    if failure in _FAILURES_WITHOUT_READING_BACK:
        # The job has read the file before it stored the result: what was found earlier is over.
        window._file_holds_another_model = window._file_is_no_project = False
        if holds_earlier_analyses(window):
            window._file_may_lack_analyses = True
    note_file_error(window, error)
    window.statusBar().showMessage(window.status_text())
    if isinstance(error, AnalysisTooLargeToStoreError):
        size_text, limit_text = (
            localize_number(text, window.decimal_point())
            for text in format_megabytes(error.size_bytes, error.limit_bytes)
        )
        QMessageBox.warning(
            window,
            QCoreApplication.translate("MainWindow", "Analysis could not be stored"),
            QCoreApplication.translate(
                "MainWindow",
                "The analysis finished, but its result is too large to store in the "
                "project file: the project would hold {size} MB, over the limit of "
                "{limit} MB. The project file is unchanged and the result is lost.\n"
                "Run the analysis again with a coarser analysis resolution (a larger "
                "voxel spacing).",
            ).format(size=size_text, limit=limit_text),
        )
        return
    if failure is AnalysisFailure.PROJECT_REPLACED:
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "No new analysis"),
            _project_replaced_text(window),
            error,
        )
        return
    if failure is not AnalysisFailure.NOT_FINISHED:
        assert window._project_path is not None  # only an analysis of a project is stored
        name = window._project_path.name
        reason = describe_error(error)
        if failure is AnalysisFailure.STORED_NOT_SHOWN:
            show_error_dialog(
                window,
                QCoreApplication.translate("MainWindow", "Cannot show analysis"),
                _stored_not_shown_text(window).format(name=name, reason=reason),
                error,
            )
            return
        if failure is AnalysisFailure.MAYBE_STORED:
            show_error_dialog(
                window,
                QCoreApplication.translate("MainWindow", "Analysis may not be stored"),
                _maybe_stored_text(window).format(name=name, reason=reason),
                error,
            )
            return
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "Analysis could not be stored"),
            QCoreApplication.translate(
                "MainWindow",
                "The analysis finished, but it could not be stored in the project {name}:\n"
                "{reason}\n"
                "The result is lost.",
            ).format(name=name, reason=reason),
            error,
        )
        return
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Analysis failed"),
        QCoreApplication.translate(
            "MainWindow", "The distance field could not be computed:\n{reason}"
        ).format(reason=describe_error(error, automatic_spacing=automatic_spacing)),
        error,
    )


def on_slice_changed(window: "MainWindow", _axis: int, _index: int) -> None:
    window._show_slice()


def clear_field(window: "MainWindow") -> None:
    window._analysis_failure = None
    window._clear_feeding_zones()
    window._shown = None
    window._shown_is_stored = False
    window.project_panel.set_shown(None)
    window._remove_slice()
    window.field_panel.set_result(None)
    window.field_panel.hide()
    window._update_hot_spot_action()


def remove_slice(window: "MainWindow") -> None:
    if window.plotter is None:
        return
    if window._slice_actor is not None:
        window.plotter.remove_actor(window._slice_actor, render=False)
        window._slice_actor = None
    for label in window._legend_label_actors:
        window.plotter.renderer.remove_actor(label, render=False)
    window._legend_label_actors = []
    for title in list(window.plotter.scalar_bars.keys()):
        window.plotter.remove_scalar_bar(title, render=False)


def show_slice(window: "MainWindow") -> None:
    """Draw the slice chosen in the field panel, with a color legend in millimeters."""
    result = window._shown
    if result is None or window.plotter is None:
        return
    window._remove_slice()
    image = distance_slice(result.field, window.field_panel.axis, window.field_panel.index)
    # The slice shows the values at the voxel centers, so the colors end at the largest of them.
    sampled_m = result.sampled_max_distance_m
    max_mm = (result.max_distance_m if sampled_m is None else sampled_m) * _MM_PER_M
    window._slice_actor = window.plotter.add_mesh(
        image,
        scalars=DISTANCE_MM_ARRAY,
        cmap=_FIELD_COLORMAP,
        clim=(0.0, max_mm) if max_mm > 0.0 else None,
        nan_opacity=0.0,
        lighting=False,
        render=False,
        reset_camera=False,
        scalar_bar_args={
            "title": window.legend_title(),
            "n_labels": LEGEND_LABEL_COUNT,
            # VTK's own labels are hidden, but keep its format the one of the labels.
            "fmt": legend_label_format(0.0, max_mm),
            "vertical": False,
            "position_x": LEGEND_POSITION[0],
            "position_y": LEGEND_POSITION[1],
            "width": LEGEND_SIZE[0],
            "height": LEGEND_SIZE[1],
        },
    )
    window._add_legend_labels()
    if window._model_actor is not None:
        window._model_actor.prop.opacity = _MODEL_OPACITY_WITH_FIELD
    window.plotter.render()


def add_legend_labels(window: "MainWindow") -> None:
    """Fit the legend's title to the view and label its ticks in the UI language.

    VTK would print them with a dot (its label format is printf-style), so its own
    tick labels are replaced by text actors with the same values and rounding.
    """
    if window.plotter is None:
        return
    for label in window._legend_label_actors:
        window.plotter.renderer.remove_actor(label, render=False)
    window._legend_label_actors = []
    # The text sizes are measured in the render window, which only learns the size
    # of the widget at its first render or resize: give it the current one. A view
    # that is not shown has no size yet; it gets the whole title and all labels and is
    # refitted when it is shown (a resize event).
    fitted = False
    render_window = window.plotter.render_window
    if render_window is not None and window.plotter.isVisible() and not window._closed:
        fitted = True
        ratio = window.plotter.devicePixelRatioF()
        size = (round(window.plotter.width() * ratio), round(window.plotter.height() * ratio))
        if tuple(render_window.GetSize()) != size:
            render_window.SetSize(*size)
    for bar in window.plotter.scalar_bars.values():
        low, high = bar.GetLookupTable().GetRange()
        # Enough decimals that neighboring ticks never read the same, for every count.
        number_format = legend_label_format(low, high)
        bar.SetLabelFormat(number_format)
        title = window.legend_title()
        if fitted:
            # In a narrow view the title is wrapped or shortened, so its unit is always
            # shown, and fewer ticks or none are labeled, so the labels never touch.
            title = legend_title_fitted(
                bar, title, LEGEND_POSITION, LEGEND_SIZE, window.plotter.renderer
            )
            labels = legend_tick_actors_fitted(
                bar,
                low,
                high,
                number_format,
                window.decimal_point(),
                LEGEND_POSITION,
                LEGEND_SIZE,
                window.plotter.renderer,
            )
        else:
            texts = legend_tick_texts(
                low, high, LEGEND_LABEL_COUNT, number_format, window.decimal_point()
            )
            labels = legend_tick_actors(bar, texts, LEGEND_POSITION, LEGEND_SIZE)
        bar.SetTitle(title)
        for label in labels:
            window.plotter.renderer.add_actor(
                label, reset_camera=False, pickable=False, render=False
            )
            window._legend_label_actors.append(label)


def refit_legend_labels(window: "MainWindow") -> None:
    window._legend_refit_pending = False
    if window._closed or window.plotter is None or window._slice_actor is None:
        return
    window._add_legend_labels()
    window.plotter.render()


def shown_legend_labels(window: "MainWindow") -> list[str]:
    """Return the tick labels drawn on the color legend.

    The list is empty without a legend, and when the view is too narrow for two labels.
    """
    return [str(label.GetInput()) for label in window._legend_label_actors]


def shown_legend_title(window: "MainWindow") -> str | None:
    """Return the title drawn on the color legend, or ``None`` without a legend.

    In a narrow view it has line breaks or is shortened (:func:`legend_title_fitted`).
    """
    if window.plotter is None:
        return None
    bars = list(window.plotter.scalar_bars.values())
    return str(bars[0].GetTitle()) if bars else None


def schedule_legend_refit(window: "MainWindow", watched: object, event: QEvent) -> None:
    """Refit the legend title and labels once the 3D view has been resized (``eventFilter``)."""
    if (
        watched is window.plotter
        and event.type() == QEvent.Type.Resize
        # Not the labels: a very narrow view has none, and must get them back when widened.
        and window._slice_actor is not None
        and not window._legend_refit_pending
    ):
        window._legend_refit_pending = True
        # After the view has handled the resize itself, so the render window has its
        # new size; several resize events in a row cost one refit.
        QTimer.singleShot(0, window._refit_legend_labels)
