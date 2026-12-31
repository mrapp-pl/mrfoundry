"""Hot spots and feeding zones of the main window.

The fourth block of :mod:`mrfoundry.app.main_window` moved to its own module, following the
pattern set by :mod:`mrfoundry.app.main_window_report`, :mod:`mrfoundry.app.main_window_step`
and :mod:`mrfoundry.app.main_window_mold`:

- Module-level functions that take the window as their first argument (``window: MainWindow``),
  not mixin classes. ``MainWindow`` is imported only for type checking, so there is no import
  cycle at run time, and mypy still checks every window attribute the functions use.
- ``MainWindow`` keeps its public members (``zone_markers``, ``find_hot_spots``,
  ``check_hot_spot_convergence``, ``find_feeding_routes``) and the private ones that the rest
  of the window calls or connects as slots (``_update_hot_spot_action``,
  ``_clear_feeding_zones``, ``_on_zone_selected``, ``_on_markers_visible``) as one-line members
  that call the functions here. The job result handlers live only here.
- Inside the functions the window's own methods are still called through the window
  (``window._start_job(...)``). The background job handling, which every job uses, is in
  :mod:`mrfoundry.app.main_window_jobs`; ``MainWindow`` keeps a method for each of its names,
  ``_start_job`` among them.
- Each of the three functions that start a job first commits a parting height that is typed but
  not confirmed yet, also when no job starts then. A shortcut or a button's mnemonic calls them
  without taking the focus from the field, and a height committed once the job runs is refused.
- The feeding routes at h and h/2 are compared by the job that makes the second of the two results
  the comparison needs: it finds the routes at h/2 in the whole grid, which can take seconds.
- Translated texts keep the ``MainWindow`` translation context: every text is a literal
  ``QCoreApplication.translate("MainWindow", "...")`` call, which ``pyside6-lupdate`` reads, so
  the ``.ts`` files do not change.
- Constants of the block move with it and are re-exported from ``main_window``.
"""

import logging
from functools import partial
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from mrfoundry.analysis.feeding import FeedingAnalysis
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence
from mrfoundry.app.analysis_version_text import (
    analyzed_in_another_size,
    grid_checks_warnings,
    listed_warnings,
    newer_distance_analysis_warnings,
    old_distance_analysis_warnings,
    other_size_warnings,
    surface_turned_since_stored,
    without_other_size_results,
)
from mrfoundry.app.error_texts import describe_error, log_error, show_error_dialog
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_FEEDING_ROUTES,
    STAGE_HOT_SPOT_CONVERGENCE,
    convergence_cell_limit_error,
    run_compared_feeding_routes,
    run_feeding_routes,
)
from mrfoundry.app.feeding_zone_job import (
    compared_convergence_job,
    hot_spot_convergence_job,
    shown_feeding_zones_job,
)
from mrfoundry.app.feeding_zone_panel import NO_ZONE
from mrfoundry.app.feeding_zone_view import ZoneMarkerView
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.hot_spot_cost import convergence_check_cost, hot_spot_step_cost
from mrfoundry.app.hot_spot_markers import hot_spot_markers
from mrfoundry.app.main_window_analysis import chosen_threads
from mrfoundry.app.main_window_riser_proposals import update_riser_proposals, zones_changed
from mrfoundry.mesh import CellLimitError
from mrfoundry.workflow import STAGE_HOT_SPOTS, FeedingZoneAnalysis

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)

JOB_HOT_SPOTS: Final = "hot_spots"
"""Analysis > Find hot spots: hot spots and feeding zones of the shown analysis."""
JOB_HOT_SPOT_CONVERGENCE: Final = "hot_spot_convergence"
"""Feeding zones panel > Check convergence (h/2): the hot spots at h and h/2 compared."""
JOB_FEEDING_ROUTES: Final = "feeding_routes"
"""Feeding zones panel > Feeding routes: routes for the selected riser zones."""


def zone_markers(window: "MainWindow") -> ZoneMarkerView | None:
    """The hot spot markers in the 3D view, or ``None`` when there are none."""
    return window._zone_markers


def update_hot_spot_action(window: "MainWindow") -> None:
    shown = window._shown is not None and window._surface_mesh is not None
    window.find_hot_spots_action.setEnabled(shown and not window.is_busy)
    window.feeding_zone_panel.set_busy(window.is_busy)
    update_riser_proposals(window)


def find_hot_spots(window: "MainWindow") -> bool:
    """Find the hot spots and feeding zones of the shown analysis, in the background.

    Asks first when the indicative cost of the step is large
    (:func:`~mrfoundry.app.hot_spot_cost.hot_spot_step_cost`). Nothing is stored.
    Returns ``False`` when there is nothing to do, a job runs or the user declines.
    """
    window.parting_plane_panel.commit_pending_input()
    shown, mesh = window._shown, window._surface_mesh
    if window.is_busy or shown is None or mesh is None:
        return False
    cost = hot_spot_step_cost(
        shown.inside_count, cells=shown.field.grid.cell_count, in_child_process=True
    )
    if cost.warn:
        panel = window.feeding_zone_panel
        answer = QMessageBox.question(
            window,
            panel.cost_warning_title(),
            panel.cost_warning_text(cost),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
    return window._start_job(
        JOB_HOT_SPOTS,
        shown_feeding_zones_job(shown, mesh, None),
        on_success=partial(_on_hot_spots_succeeded, window, shown),
        on_failure=partial(_on_hot_spots_failed, window),
        first_stage=STAGE_HOT_SPOTS,
    )


def _on_hot_spots_succeeded(window: "MainWindow", shown: ShownAnalysis, result: object) -> None:
    if shown is not window._shown or not isinstance(result, FeedingZoneAnalysis):
        return
    # The hot spots come from the analysis shown, not from a later one that failed: the
    # status bar, updated when the job finishes, must not start with that failure any more.
    window._analysis_failure = None
    record = shown.record
    old_version = old_distance_analysis_warnings(record) or grid_checks_warnings(record)
    imported = window._import_result
    size = analyzed_in_another_size(shown.record, imported)
    stored = listed_warnings(
        shown.warnings, shown.record, () if imported is None else imported.warnings, size
    )
    if size is not None:
        old_version = other_size_warnings(size, shown.record)
        result = without_other_size_results(result)
    window.feeding_zone_panel.set_analysis(
        result,
        (*old_version, *newer_distance_analysis_warnings(record), *stored),
        shown.record,
        surface_turned=surface_turned_since_stored(shown.record, imported),
    )
    window.feeding_zone_panel.show()
    if window._zone_markers is not None:
        window._zone_markers.clear()
        window._zone_markers = None
    if window.plotter is not None:
        window._zone_markers = ZoneMarkerView(window.plotter)
        window._zone_markers.show(
            hot_spot_markers(result), visible=window.feeding_zone_panel.markers_visible
        )
    zones_changed(window)


def _other_size_reason(window: "MainWindow") -> str:
    """The notice when the analysis shown is of the model in another size, or ``""``.

    Its voxel grid can lie outside the model, and then no hot spots can be found.
    """
    panel = window.field_panel
    if panel.other_size is None:
        return ""
    return " ".join(filter(None, (panel.other_size_text(), panel.current_analysis_text())))


def _on_hot_spots_failed(window: "MainWindow", error: BaseException) -> None:
    log_error(_log, "finding hot spots", error)
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Hot spots failed"),
        QCoreApplication.translate(
            "MainWindow", "The hot spots could not be found:\n{reason}"
        ).format(reason=_other_size_reason(window) or describe_error(error)),
        error,
    )


def check_hot_spot_convergence(window: "MainWindow") -> bool:
    """Compare the hot spots of the zones shown with those at h/2, in the background.

    Asks first when the indicative cost of the whole check is large
    (:func:`~mrfoundry.app.hot_spot_cost.convergence_check_cost`, measured for the check
    itself from the counts at h). When the panel holds feeding routes, they are compared with
    those at h/2 as well. Nothing is stored. Returns ``False`` when there are no
    zones, a job runs or the user declines, and with a message instead of the question when the
    analysis was calculated with the model in another size, or the grid at h/2 is over the cell
    limit.
    """
    window.parting_plane_panel.commit_pending_input()
    shown, mesh = window._shown, window._surface_mesh
    analysis = window.feeding_zone_panel.analysis
    if window.is_busy or shown is None or mesh is None or analysis is None:
        return False
    if window.field_panel.other_size is not None:  # the check would build a grid of the model
        QMessageBox.warning(
            window,
            QCoreApplication.translate("MainWindow", "Convergence check failed"),
            _other_size_reason(window),
        )
        return False
    limit_error = convergence_cell_limit_error(mesh, shown.spacing_m)
    if limit_error is not None:
        _on_convergence_failed(window, limit_error)
        return False
    panel = window.feeding_zone_panel
    cost = convergence_check_cost(
        shown.inside_count, cells_at_h=shown.field.grid.cell_count, in_child_process=True
    )
    if cost.warn:
        answer = QMessageBox.question(
            window,
            panel.convergence_cost_title(),
            panel.convergence_cost_text(cost),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
    routes = panel.routes
    prominence_m, threads = analysis.requested_min_prominence_m, chosen_threads(window)
    return window._start_job(
        JOB_HOT_SPOT_CONVERGENCE,
        hot_spot_convergence_job(shown, mesh, prominence_m, threads=threads)
        if routes is None
        else compared_convergence_job(shown, mesh, prominence_m, routes, threads=threads),
        on_success=partial(_on_convergence_succeeded, window, shown, analysis, routes),
        on_failure=partial(_on_convergence_failed, window),
        first_stage=STAGE_HOT_SPOT_CONVERGENCE,
    )


def _extras_are_current(
    window: "MainWindow", shown: ShownAnalysis, analysis: FeedingZoneAnalysis
) -> bool:
    """Whether a result computed for ``shown`` and ``analysis`` still fits the panel."""
    return shown is window._shown and analysis is window.feeding_zone_panel.analysis


def _with_comparison(result: object) -> tuple[object, FeedingRouteComparison | None]:
    """The result of a check and, when its job made one, the comparison of the routes."""
    match result:
        case (own, FeedingRouteComparison() as comparison):
            return own, comparison
    return result, None


def _on_convergence_succeeded(
    window: "MainWindow",
    shown: ShownAnalysis,
    analysis: FeedingZoneAnalysis,
    routes: FeedingAnalysis | None,
    result: object,
) -> None:
    if not _extras_are_current(window, shown, analysis):
        return
    convergence, comparison = _with_comparison(result)
    if isinstance(convergence, HotSpotConvergence):
        window._analysis_failure = None  # as in _on_hot_spots_succeeded
        panel = window.feeding_zone_panel
        # Another choice of riser zones during the check removed the routes.
        panel.set_convergence(convergence, comparison if panel.routes is routes else None)


def _on_convergence_failed(window: "MainWindow", error: BaseException) -> None:
    log_error(_log, "checking the convergence of the hot spots", error)
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Convergence check failed"),
        QCoreApplication.translate(
            "MainWindow", "The convergence of the hot spots could not be checked:\n{reason}"
        ).format(reason=_convergence_failure_reason(error)),
        error,
    )


def _convergence_failure_reason(error: BaseException) -> str:
    """The translated reason why the convergence check failed.

    The analysis at h is already shown, so a :class:`CellLimitError` comes from the check's own
    finer grid at h/2. The general text of :func:`describe_error` would ask for a coarser voxel
    spacing, which the check has no field for, so this case gets its own text.
    """
    if isinstance(error, CellLimitError):
        return QCoreApplication.translate(
            "MainWindow",
            "The finer voxel grid of the check (half the voxel spacing of the shown analysis) "
            "would exceed the cell limit. Run the analysis with a coarser resolution first, "
            "then check the convergence again.",
        )
    return describe_error(error)


def find_feeding_routes(window: "MainWindow") -> bool:
    """Find the feeding routes for the riser zones selected in the panel, in the background.

    When the panel holds a convergence check, the routes are compared with those at h/2 as
    well. There is no default riser zone. Nothing is stored. Returns ``False`` when no zone is
    selected or a job runs.
    """
    window.parting_plane_panel.commit_pending_input()
    shown = window._shown
    analysis = window.feeding_zone_panel.analysis
    risers = window.feeding_zone_panel.selected_zones
    if window.is_busy or shown is None or analysis is None or not risers:
        return False
    convergence = window.feeding_zone_panel.convergence
    return window._start_job(
        JOB_FEEDING_ROUTES,
        partial(run_feeding_routes, analysis.hot_spots, risers)
        if convergence is None
        else partial(run_compared_feeding_routes, analysis.hot_spots, risers, convergence),
        on_success=partial(_on_routes_succeeded, window, shown, analysis),
        on_failure=partial(_on_routes_failed, window),
        first_stage=STAGE_FEEDING_ROUTES,
    )


def _on_routes_succeeded(
    window: "MainWindow", shown: ShownAnalysis, analysis: FeedingZoneAnalysis, result: object
) -> None:
    if not _extras_are_current(window, shown, analysis):
        return
    routes, comparison = _with_comparison(result)
    panel = window.feeding_zone_panel
    # The panel shows only routes for the riser zones that are chosen now.
    if isinstance(routes, FeedingAnalysis) and routes.riser_zones == panel.selected_zones:
        window._analysis_failure = None  # as in _on_hot_spots_succeeded
        panel.set_routes(routes, comparison)


def _on_routes_failed(window: "MainWindow", error: BaseException) -> None:
    log_error(_log, "finding the feeding routes", error)
    show_error_dialog(
        window,
        QCoreApplication.translate("MainWindow", "Feeding routes failed"),
        QCoreApplication.translate(
            "MainWindow", "The feeding routes could not be found:\n{reason}"
        ).format(reason=describe_error(error)),
        error,
    )


def clear_feeding_zones(window: "MainWindow") -> None:
    """Forget the zones and remove their markers (the analysis changes)."""
    if window._zone_markers is not None:
        window._zone_markers.clear()
        window._zone_markers = None
    window.feeding_zone_panel.set_analysis(None)
    window.feeding_zone_panel.hide()
    zones_changed(window)


def on_zone_selected(window: "MainWindow", zone: int) -> None:
    if window._zone_markers is not None:
        window._zone_markers.highlight(zone if zone != NO_ZONE else None)


def on_markers_visible(window: "MainWindow", visible: bool) -> None:
    if window._zone_markers is not None:
        window._zone_markers.set_visible(visible)
