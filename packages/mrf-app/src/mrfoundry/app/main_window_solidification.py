"""The simulation, its results and their comparison in the Analysis menu.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as`: module-level functions that take the window as their
first argument, ``MainWindow`` imported only for type checking, and translated texts in the
``MainWindow`` context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The estimate and the run happen in the window of :mod:`mrfoundry.app.solidification_dialog`, with a
worker of its own, several of them one after the other in that of
:mod:`mrfoundry.app.solidification_list_window`, and a results file is played in that of
:mod:`mrfoundry.app.solidification_results_window`. Two results files are compared in that of
:mod:`mrfoundry.app.solidification_comparison_window`. This module makes them and keeps the rules
that need both sides:

- **One heavy job at a time.** ``MainWindow.is_busy`` is true while the dialog calculates and while
  a results file is read, which takes memory for all its fields. The dialog starts nothing while
  another job runs (:func:`update_state`), and no results file is opened then
  (:func:`open_results`).
- **No window is deleted under a job.** They are children of the main window, which refuses to close
  while the dialog calculates or a results file is read (:func:`close_refused_text`).
- **No unsaved input is lost.** The form of the input file is a child of the dialog, which Qt does
  not ask either, so the main window closes it first (:func:`close_input_form`).
- **The user is asked about a sheet** that is all that is left of a run, because the results file
  was not written, or was changed, moved or deleted since. The main window asks before it closes
  (:func:`close_input_form`), before it takes another project (:func:`may_drop_result`) or foundry
  profile (:func:`may_take_profile`). File > Save as keeps the result (:func:`project_saved_as`).
- **No analysis is lost** when the dialog finds that the project file is gone or holds another
  casting model: the main window notes it as after its own jobs
  (:mod:`mrfoundry.app.main_window_unsaved`), and asks before it drops analyses that only it holds.
- **The status bar shows the profile that the dialog used**, when both have the same folder: the
  main window reads it again after a job that found another content or failed
  (:func:`~mrfoundry.app.main_window_profile.check_profile_used`).

- **A thermocouple is placed only on its own casting.** The form of the input file asks for a place
  in the 3D view (:func:`place_thermocouple`), and its points have markers there
  (:class:`~mrfoundry.app.thermocouple_picking.ThermocouplePicker`). Both need the casting model
  for which the inputs were opened, and it has to be that of the project file, which the simulation
  reads (:func:`_other_model_text`).

- **The risers of the list, the parts of the gating system and the chills can be bodies** of the
  input file: :mod:`mrfoundry.app.main_window_riser_bodies`,
  :mod:`mrfoundry.app.main_window_gating_bodies` and
  :mod:`mrfoundry.app.main_window_chill_bodies`.

The dialog calculates with the number of threads of Analysis > Computation settings
(:func:`threads_of_run`), which it asks for when a job starts.

The classes are imported when they are first needed: they load the solver, and the program should
not start later for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog

from mrfoundry.app.cli_analysis import analysis_threads
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.compute_settings import ThreadChoice, load_compute_settings, threads_to_use
from mrfoundry.app.input_file_replacement import is_same_file
from mrfoundry.app.main_window_chill_bodies import CHILL_SOURCE
from mrfoundry.app.main_window_gating_bodies import GATING_SOURCE
from mrfoundry.app.main_window_riser_bodies import (
    RISER_SOURCE,
    BodySource,
    TakenBodies,
    check_models_read,
    inputs_opened,
    inputs_saved,
    sources_of_inputs,
    take_bodies,
    update_taken_bodies,
)
from mrfoundry.app.main_window_unsaved import note_file_error, note_file_read
from mrfoundry.app.profile_setting import load_profile_dir
from mrfoundry.workflow import BodyRole

if TYPE_CHECKING:
    from mrfoundry.app.ingate_picking import Point
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_comparison_window import SolidificationComparisonWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog
    from mrfoundry.app.solidification_input_form import ThermocoupleRow
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel
    from mrfoundry.app.solidification_list_window import SolidificationListWindow
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow
    from mrfoundry.app.thermocouple_picking import ThermocouplePicker
    from mrfoundry.app.thermocouple_place import SurfacePlace
    from mrfoundry.project import LoadedProject

__all__ = [
    "SolidificationWindows",
    "add_actions",
    "busy_text",
    "close_input_form",
    "close_refused_text",
    "close_windows",
    "is_busy",
    "is_calculating",
    "is_reading",
    "may_drop_result",
    "may_take_profile",
    "open_results",
    "open_results_dialog",
    "place_thermocouple",
    "project_saved_as",
    "retranslate_actions",
    "show_comparison",
    "show_dialog",
    "show_list",
    "shown_model",
    "threads_of_run",
    "update_state",
]

_BODY_SOURCES: Final[dict[BodyRole, BodySource]] = {
    source.role: source for source in (RISER_SOURCE, GATING_SOURCE, CHILL_SOURCE)
}
"""The panels that bodies of a simulation can be taken from, by the role of these bodies."""


@dataclass
class SolidificationWindows:
    """The windows of the simulation that the main window has made."""

    dialog: SolidificationDialog | None = None
    list_window: SolidificationListWindow | None = None
    comparison: SolidificationComparisonWindow | None = None
    results: list[SolidificationResultsWindow] = field(default_factory=list)
    form: SolidificationInputPanel | None = None
    """The form of the input file, once it was opened."""
    form_is_open: bool = False
    form_model: tuple[str, float] | None = None
    """The :func:`shown_model` for which the inputs in the form were opened."""
    picker: ThermocouplePicker | None = None
    placed_row: ThermocoupleRow | None = None
    """The thermocouple that the next click in the 3D view places."""
    row_to_return_to: ThermocoupleRow | None = None
    """The thermocouple whose placing ended last."""
    body_sources: dict[BodyRole, BodySource] = field(default_factory=_BODY_SOURCES.copy)
    form_bodies: dict[BodyRole, TakenBodies] = field(default_factory=dict)
    """What bodies in the form were taken from, where that is known."""
    saved_bodies: dict[BodyRole, dict[str, TakenBodies]] = field(
        default_factory=lambda: {role: {} for role in _BODY_SOURCES}
    )
    """The same for the saved input files, by their resolved paths."""


def add_actions(window: MainWindow) -> None:
    """Create the menu entries; :mod:`mrfoundry.app.main_window_menus` puts them into its menu."""
    window.solidification_action = QAction(window)
    window.solidification_list_action = QAction(window)
    window.open_solidification_results_action = QAction(window)
    window.compare_solidification_results_action = QAction(window)


def retranslate_actions(window: MainWindow) -> None:
    """Set the texts of the menu entries in the current language."""
    window.solidification_action.setText(
        QCoreApplication.translate("MainWindow", "Solidi&fication simulation...")
    )
    window.solidification_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Simulate how the casting of the open project freezes, with the inputs of a file; "
            "nothing is stored in the project",
        )
    )
    window.solidification_list_action.setText(
        QCoreApplication.translate("MainWindow", "List of solidification sim&ulations...")
    )
    window.solidification_list_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Run several simulations of the open project one after the other, each with an input "
            "file of its own, and compare two of them",
        )
    )
    window.open_solidification_results_action.setText(
        QCoreApplication.translate("MainWindow", "&Open solidification results...")
    )
    window.open_solidification_results_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Play the results file of a solidification simulation in a window of its own; "
            "no project is needed",
        )
    )
    window.compare_solidification_results_action.setText(
        QCoreApplication.translate("MainWindow", "Co&mpare solidification results...")
    )
    window.compare_solidification_results_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Show the times of two results files of the simulation side by side, and the inputs "
            "that differ; no project is needed",
        )
    )
    _update_open_buttons(window)
    _update_placing(window)
    update_taken_bodies(window)


def is_calculating(window: MainWindow) -> bool:
    """Whether a simulation is estimated or run, also one of the list."""
    windows = window._solidification
    return any(
        shown is not None and shown.is_busy for shown in (windows.dialog, windows.list_window)
    )


def is_reading(window: MainWindow) -> bool:
    """Whether a results window or the comparison reads a file."""
    windows = window._solidification
    if windows.comparison is not None and windows.comparison.is_busy:
        return True
    return any(player.is_busy for player in windows.results)


def is_busy(window: MainWindow) -> bool:
    """Whether one of these windows has a job, which counts as one of the main window."""
    return is_calculating(window) or is_reading(window)


def busy_text(window: MainWindow) -> str:
    """The status bar message while one of these windows has a job; empty if none has."""
    if is_calculating(window):
        return QCoreApplication.translate(
            "MainWindow", "The solidification simulation is calculating in its own window."
        )
    if is_reading(window):
        return QCoreApplication.translate(
            "MainWindow", "Reading a results file of a solidification simulation..."
        )
    return ""


def _wait_text() -> str:
    return QCoreApplication.translate(
        "MainWindow", "Please wait until the current operation has finished."
    )


def update_state(window: MainWindow) -> None:
    """Enable what can be started, and tell the dialog which project is open and what else runs."""
    dialog = window._solidification.dialog
    listed = window._solidification.list_window
    # Not disabled while the window calculates: the entry brings it back to the front.
    for action in (window.solidification_action, window.solidification_list_action):
        action.setEnabled(window._project_path is not None or is_calculating(window))
    window.open_solidification_results_action.setEnabled(not window.is_busy)
    _update_open_buttons(window)
    if dialog is not None:
        dialog.set_state(
            window._project_path,
            saved=window._saved_project,
            modified=window.is_modified,
            blocked=(
                window._worker is not None
                or is_reading(window)
                or (listed is not None and listed.is_busy)
            ),
            profile=load_profile_dir(window._settings),
        )
        if window.is_busy:  # when that ends, set_state enables the button again
            dialog.show_results_button.setEnabled(False)
    if listed is not None:
        listed.set_state(
            window._project_path,
            saved=window._saved_project,
            modified=window.is_modified,
            blocked=(
                window._worker is not None
                or is_reading(window)
                or (dialog is not None and dialog.is_busy)
            ),
            profile=load_profile_dir(window._settings),
        )
    _update_placing(window)
    update_taken_bodies(window)


def _update_open_buttons(window: MainWindow) -> None:
    """Let the results windows open another file only while no job runs."""
    busy = window.is_busy
    for player in window._solidification.results:
        # A window that reads a file has disabled its button itself.
        player.open_button.setEnabled(not busy)
        player.open_button.setToolTip(_wait_text() if busy else "")
    if window._solidification.comparison is not None:
        window._solidification.comparison.set_blocked(_wait_text() if busy else "")


def show_dialog(window: MainWindow) -> None:
    """Show the dialog, with what was chosen and calculated in it before."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module

    windows = window._solidification
    if windows.dialog is None:
        from mrfoundry.app.main_window_profile import check_profile_used  # it imports this module
        from mrfoundry.app.solidification_dialog import SolidificationDialog

        dialog = SolidificationDialog(
            window,
            decimal_point=window.decimal_point,
            has_public_materials=_has_public_materials(),
            threads=lambda: threads_of_run(window),
        )
        dialog.busy_changed.connect(lambda: _on_busy_changed(window))
        dialog.results_requested.connect(lambda path: open_results(window, path))
        dialog.project_read.connect(lambda on_disk: note_file_read(window, on_disk))
        dialog.project_refused.connect(lambda error: note_file_error(window, error))
        dialog.profile_used.connect(
            lambda folder, content: check_profile_used(window, folder, content)
        )
        dialog.form_opened.connect(lambda form: _on_form_opened(window, form))
        dialog.job_ended.connect(lambda _has_result: check_models_read(window))
        dialog.sources_of = lambda inputs: sources_of_inputs(window, inputs)
        dialog.present_sources = lambda: {
            role: source.present(window) for role, source in windows.body_sources.items()
        }
        window.riser_panel.risers_changed.connect(lambda: _on_sources_changed(window))
        window.gating_parts_panel.parts_changed.connect(lambda: _on_sources_changed(window))
        window.chill_panel.chills_changed.connect(lambda: _on_sources_changed(window))
        windows.dialog = dialog
    window.parting_plane_panel.commit_pending_input()  # it can change the project
    update_state(window)
    bring_to_front(windows.dialog)


def show_list(window: MainWindow) -> None:
    """Show the window for several simulations, with the rows that it had before."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module

    windows = window._solidification
    if windows.list_window is None:
        from mrfoundry.app.main_window_profile import check_profile_used  # it imports this module
        from mrfoundry.app.solidification_list_window import SolidificationListWindow

        listed = SolidificationListWindow(
            window,
            decimal_point=window.decimal_point,
            has_public_materials=_has_public_materials(),
            threads=lambda: threads_of_run(window),
        )
        listed.has_unsaved_inputs = lambda inputs: _has_unsaved_inputs(window, inputs)
        listed.outdated_bodies = lambda inputs: _outdated_bodies(window, inputs)
        window.riser_panel.risers_changed.connect(listed.sources_changed)
        window.gating_parts_panel.parts_changed.connect(listed.sources_changed)
        window.chill_panel.chills_changed.connect(listed.sources_changed)
        listed.list.busy_changed.connect(lambda: _on_busy_changed(window))
        listed.list.project_read.connect(lambda on_disk: note_file_read(window, on_disk))
        listed.list.project_refused.connect(lambda error: note_file_error(window, error))
        listed.list.profile_used.connect(
            lambda folder, content: check_profile_used(window, folder, content)
        )
        listed.results_requested.connect(lambda path: open_results(window, path))
        listed.comparison_requested.connect(
            lambda first, second: show_comparison(window).open_files(first, second)
        )
        windows.list_window = listed
    window.parting_plane_panel.commit_pending_input()  # it can change the project
    update_state(window)
    bring_to_front(windows.list_window)


def _outdated_bodies(window: MainWindow, inputs: Path) -> frozenset[BodyRole]:
    """The roles of the bodies of ``inputs`` that are known not to be those of their panel now."""
    return frozenset(
        role
        for role, source in sources_of_inputs(window, inputs).items()
        if source != window._solidification.body_sources[role].present(window)
    )


def _has_unsaved_inputs(window: MainWindow, inputs: Path) -> bool:
    """Whether the form has changes of the file ``inputs`` that a job would miss."""
    form = window._solidification.form
    return (
        form is not None
        and form.is_modified
        and form.path is not None
        and is_same_file(form.path, inputs)
    )


def threads_of_run(window: MainWindow) -> ThreadChoice:
    """The threads of a simulation that starts now: the stored choice, at most those available."""
    return threads_to_use(
        load_compute_settings(window._settings), available_threads=analysis_threads()
    )


def _has_public_materials() -> bool:
    try:
        return public_layer() is not None
    except OSError:  # cannot be read; MainWindow.check_profile has logged the reason
        return False


def _on_sources_changed(window: MainWindow) -> None:
    update_taken_bodies(window)
    if window._solidification.dialog is not None:
        window._solidification.dialog.follow_sources()


def _on_inputs_saved(window: MainWindow, form: SolidificationInputPanel, path: Path) -> None:
    inputs_saved(window, form, path)
    _on_sources_changed(window)
    if window._solidification.list_window is not None:
        window._solidification.list_window.inputs_saved()


def _on_busy_changed(window: MainWindow) -> None:
    window._update_actions()
    window.statusBar().showMessage(window.status_text())


def open_results_dialog(window: MainWindow) -> SolidificationResultsWindow | None:
    """Ask for a results file and play it (:func:`open_results`); ``None`` when canceled."""
    # The folder of the file in the newest window that shows one, else that of the project.
    shown = [player.path for player in window._solidification.results if player.path is not None]
    near = shown[-1] if shown else window._project_path
    name, _filter = QFileDialog.getOpenFileName(
        window,
        QCoreApplication.translate("MainWindow", "Open solidification results"),
        "" if near is None else str(near.parent),
        QCoreApplication.translate("MainWindow", "Results files (*.h5);;All files (*)"),
    )
    return open_results(window, Path(name)) if name else None


def open_results(window: MainWindow, path: Path) -> SolidificationResultsWindow | None:
    """Play the results file ``path`` in a new window, so that two runs can be compared.

    While any job runs, nothing is opened and the status bar says to wait; returns ``None`` then.
    """
    if window.is_busy:
        window.statusBar().showMessage(_wait_text())
        return None
    window.parting_plane_panel.commit_pending_input()  # its fields are disabled during the job
    from mrfoundry.app.main_window import bring_to_front  # it imports this module
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

    windows = window._solidification
    for closed in [shown for shown in windows.results if shown.isHidden()]:
        # A window that reads a file refuses to close, so no job runs in this one.
        windows.results.remove(closed)
        closed.deleteLater()
    player = SolidificationResultsWindow(
        window, view_3d=window.plotter is not None, decimal_point=window.decimal_point
    )
    windows.results.append(player)
    player.reading_finished.connect(lambda _shown: _on_busy_changed(window))
    player.measured_busy_changed.connect(lambda: _on_busy_changed(window))
    # After the slot of the window itself, which has begun to read the chosen file by then.
    player.open_button.clicked.connect(
        lambda: _on_busy_changed(window) if player.is_busy else None  # not when canceled
    )
    player.open_file(path)
    _on_busy_changed(window)
    bring_to_front(player)
    return player


def show_comparison(window: MainWindow) -> SolidificationComparisonWindow:
    """Show the window that compares two results files, with the files opened in it before."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module
    from mrfoundry.app.solidification_comparison_window import SolidificationComparisonWindow

    window.parting_plane_panel.commit_pending_input()  # its fields are disabled during a job
    windows = window._solidification
    if windows.comparison is None:

        def near() -> Path | None:
            shown = [player.path for player in windows.results if player.path is not None]
            return shown[-1] if shown else window._project_path

        comparison = SolidificationComparisonWindow(
            window, decimal_point=window.decimal_point, near=near
        )
        comparison.busy_changed.connect(lambda: _on_busy_changed(window))
        windows.comparison = comparison
        _update_open_buttons(window)
    bring_to_front(windows.comparison)
    return windows.comparison


def close_refused_text(window: MainWindow) -> str:
    """Why the main window cannot close because of these windows; empty if it can."""
    dialog = window._solidification.dialog
    if dialog is not None and dialog.is_busy:
        if not dialog.is_running:  # an estimate cannot be stopped, only canceled
            return QCoreApplication.translate(
                "MainWindow",
                "An estimate of the solidification simulation is running. Cancel it in its window, "
                "then close.",
            )
        return QCoreApplication.translate(
            "MainWindow",
            "A solidification simulation is running. Stop or cancel it in its window, then close.",
        )
    listed = window._solidification.list_window
    if listed is not None and listed.is_busy:
        if not listed.is_running:
            return QCoreApplication.translate(
                "MainWindow",
                "The simulations of the list are being estimated. Cancel that in the window of the "
                "list, then close.",
            )
        return QCoreApplication.translate(
            "MainWindow",
            "The list of solidification simulations is running. Stop or cancel it in its window, "
            "then close.",
        )
    if is_reading(window):
        return window.close_refused_text()
    return ""


def close_input_form(window: MainWindow) -> bool:
    """Close the form of the input file before the main window closes; whether that can go on.

    The dialog asks about a sheet that is all that is left of a run, then about unsaved inputs of
    the form. The list asks about its sheets before that.
    """
    dialog, listed = window._solidification.dialog, window._solidification.list_window
    return (listed is None or listed.may_drop_results()) and (
        dialog is None or dialog.close_input_form()
    )


def may_drop_result(window: MainWindow) -> bool:
    """Whether another project can open; asks when a sheet is all that is left of a run."""
    dialog, listed = window._solidification.dialog, window._solidification.list_window
    return (dialog is None or dialog.may_drop_result()) and (
        listed is None or listed.may_drop_results()
    )


def may_take_profile(window: MainWindow, profile: Path | None) -> bool:
    """Whether ``profile`` can be stored; asks as :func:`may_drop_result` if that drops a result."""
    dialog = window._solidification.dialog  # the list keeps its results
    return dialog is None or dialog.may_take_profile(profile)


def project_saved_as(window: MainWindow, project: Path, saved: LoadedProject) -> None:
    """Let the dialog keep its result: File > Save as has written the project to ``project``.

    Call it before :func:`update_state` tells the dialog about the new file.
    """
    dialog = window._solidification.dialog
    if dialog is not None:
        dialog.project_saved_as(project, saved)
    if window._solidification.list_window is not None:
        window._solidification.list_window.project_saved_as(project, saved)


def close_windows(window: MainWindow) -> None:
    """Close the windows before the main window does; each results window frees its 3D view."""
    windows = window._solidification
    _on_form_closed(window)
    for player in windows.results:
        player.close()
    if windows.comparison is not None:
        windows.comparison.close()
    for shown in (windows.dialog, windows.list_window):
        if shown is not None:
            shown.close()


# -- thermocouples in the 3D view --------------------------------------------------------


def shown_model(window: MainWindow) -> tuple[str, float] | None:
    """What tells the casting model of the main window from others: its file and its scale."""
    result = window._import_result
    return None if result is None else (result.sha256, result.scale_to_m)


def _on_form_opened(window: MainWindow, form: SolidificationInputPanel) -> None:
    """Follow the thermocouples of the form, which has inputs for the open project now."""
    windows = window._solidification
    if windows.form is None:
        windows.form = form
        form.form.placing_requested.connect(lambda row: place_thermocouple(window, row))
        form.form.thermocouples_changed.connect(lambda: _update_placing(window))
        form.opened.connect(lambda: _on_form_opened(window, form))
        form.closed.connect(lambda: _on_form_closed(window))
        form.form.bodies_requested.connect(
            lambda role: take_bodies(window, windows.body_sources[role])
        )
        form.form.changed.connect(lambda: update_taken_bodies(window))
        form.saved.connect(lambda path: _on_inputs_saved(window, form, path))
    windows.form_is_open = True
    model = shown_model(window)
    if model != windows.form_model:  # inputs with unsaved changes stay in the form
        form.form.forget_places()
    windows.form_model = model
    inputs_opened(window, form)
    _update_placing(window)
    update_taken_bodies(window)


def _on_form_closed(window: MainWindow) -> None:
    """Remove the markers until the form opens again."""
    windows = window._solidification
    windows.form_is_open = False
    _remove_picker(window)
    if windows.form is not None:
        windows.form.form.set_placing_state("", None)


def _remove_picker(window: MainWindow) -> None:
    windows = window._solidification
    picker, windows.picker = windows.picker, None
    windows.placed_row = None
    if picker is not None:
        picker.remove()


def _other_model_text(window: MainWindow) -> str:
    """Why the points of the form do not belong to what the 3D view shows; empty if they do."""
    if window.plotter is None:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window has no 3D view on this computer, so type the coordinates.",
        )
    if window._project_path is None or not window.has_shown_model:
        return QCoreApplication.translate(
            "MainWindow",
            "To place a thermocouple in the 3D view, open the project of the simulation in the "
            "main window.",
        )
    if window._file_holds_another_model:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the project file that the simulation "
            "reads, so no thermocouple can be placed in the 3D view.",
        )
    if shown_model(window) != window._solidification.form_model:
        return QCoreApplication.translate(
            "MainWindow",
            "The main window shows another casting model than the one for which these inputs were "
            "opened, so no thermocouple can be placed in the 3D view.",
        )
    return ""


def _must_wait(window: MainWindow) -> bool:
    """Whether the form is locked by a simulation, or a job runs that ends with another casting."""
    from mrfoundry.app.main_window_gating import is_loading  # it loads the gating calculation

    return is_calculating(window) or is_loading(window)


def _update_placing(window: MainWindow) -> None:
    """Show the thermocouples of the form as markers, and in the form whether they can be placed."""
    windows = window._solidification
    if windows.form is None or not windows.form_is_open or window._closed:
        return
    form = windows.form.form
    obstacle = _other_model_text(window)
    if obstacle:
        _remove_picker(window)
    else:
        _show_thermocouples(window, form.thermocouple_points())
        if _must_wait(window):
            obstacle = _wait_text()
            _stop_placing(window)
    form.set_placing_state(obstacle, windows.placed_row)


def _show_thermocouples(
    window: MainWindow, thermocouples: tuple[tuple[str, Point | None], ...]
) -> None:
    windows = window._solidification
    if windows.picker is not None and windows.picker.is_removed:
        windows.picker = windows.placed_row = None
    if windows.picker is None and any(point_m is not None for _name, point_m in thermocouples):
        _make_picker(window)
    if windows.picker is not None:
        windows.picker.show_thermocouples(thermocouples)


def _make_picker(window: MainWindow) -> ThermocouplePicker:
    from mrfoundry.app.thermocouple_picking import ThermocouplePicker

    assert window.plotter is not None  # _other_model_text
    assert window._model_actor is not None
    assert window._import_result is not None
    picker = ThermocouplePicker(window.plotter, window._model_actor, window._import_result.mesh)
    picker.place_clicked.connect(lambda place: _on_place_clicked(window, place))
    picker.active_changed.connect(lambda active: None if active else _on_placing_ended(window))
    picker.escaped.connect(lambda: _return_to_form(window))
    window._solidification.picker = picker
    return picker


def place_thermocouple(window: MainWindow, row: ThermocoupleRow | None) -> None:
    """Let the next click in the 3D view place ``row`` of the form; ``None`` ends the placing."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module

    windows = window._solidification
    if row is None:
        _stop_placing(window)
    elif not _other_model_text(window) and not _must_wait(window):
        picker = windows.picker
        if picker is None or picker.is_removed:
            picker = _make_picker(window)
        windows.placed_row = row
        bring_to_front(window)
        picker.start()
    _update_placing(window)


def _stop_placing(window: MainWindow) -> None:
    windows = window._solidification
    windows.placed_row = None  # first: the picker tells that it has stopped
    if windows.picker is not None:
        windows.picker.stop()


def _on_placing_ended(window: MainWindow) -> None:
    """Follow the pick mode, which Esc, the placing of ingates or another model can end."""
    windows = window._solidification
    windows.row_to_return_to, windows.placed_row = windows.placed_row, None
    _update_placing(window)


def _on_place_clicked(window: MainWindow, place: SurfacePlace) -> None:
    windows = window._solidification
    if windows.form is not None and windows.placed_row is not None:
        windows.form.form.set_place(windows.placed_row, place)


def _return_to_form(window: MainWindow) -> None:
    """After Esc, bring the form back, to the depth of the thermocouple that was placed."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module

    windows = window._solidification
    row, windows.row_to_return_to = windows.row_to_return_to, None
    if windows.form is None or not windows.form_is_open:
        return
    bring_to_front(windows.form)
    if row is not None and row in windows.form.form.thermocouples.rows:
        row.depth_below.editor.setFocus()
