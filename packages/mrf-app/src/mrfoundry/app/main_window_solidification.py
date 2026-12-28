"""Analysis > Solidification simulation of the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as`: module-level functions that take the window as their
first argument, ``MainWindow`` imported only for type checking, and translated texts in the
``MainWindow`` context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The estimate and the run happen in the window of :mod:`mrfoundry.app.solidification_dialog`, with a
worker of its own, and a results file is played in that of
:mod:`mrfoundry.app.solidification_results_window`. This module makes them and keeps the rules that
need both sides:

- **One heavy job at a time.** ``MainWindow.is_busy`` is true while the dialog calculates, and the
  dialog starts nothing while a job of the main window runs (:func:`update_state`).
- **No window is deleted under a job.** They are children of the main window, which refuses to close
  while the dialog calculates or a results file is read (:func:`close_refused_text`).

Both classes are imported when they are first needed: they load the solver, and the program should
not start later for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction

from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.profile_setting import load_profile_dir

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

__all__ = [
    "SolidificationWindows",
    "add_action",
    "calculating_text",
    "close_refused_text",
    "close_windows",
    "is_calculating",
    "open_results",
    "retranslate_action",
    "show_dialog",
    "update_state",
]


@dataclass
class SolidificationWindows:
    """The windows of the simulation that the main window has made."""

    dialog: SolidificationDialog | None = None
    results: list[SolidificationResultsWindow] = field(default_factory=list)


def add_action(window: MainWindow) -> None:
    """Create the menu entry; :mod:`mrfoundry.app.main_window_menus` puts it into its menu."""
    window.solidification_action = QAction(window)


def retranslate_action(window: MainWindow) -> None:
    """Set the texts of the menu entry in the current language."""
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


def is_calculating(window: MainWindow) -> bool:
    """Whether a simulation is estimated or run."""
    dialog = window._solidification.dialog
    return dialog is not None and dialog.is_busy


def calculating_text() -> str:
    """The status bar message while a simulation is estimated or run."""
    return QCoreApplication.translate(
        "MainWindow", "The solidification simulation is calculating in its own window."
    )


def update_state(window: MainWindow) -> None:
    """Enable the menu entry, and tell the dialog which project is open and what else runs."""
    dialog = window._solidification.dialog
    # Not disabled while the dialog calculates: the entry brings it back to the front.
    window.solidification_action.setEnabled(
        window._project_path is not None or is_calculating(window)
    )
    if dialog is not None:
        dialog.set_state(
            window._project_path,
            modified=window.is_modified,
            blocked=window._worker is not None,
            profile=load_profile_dir(window._settings),
        )


def show_dialog(window: MainWindow) -> None:
    """Show the dialog, with what was chosen and calculated in it before."""
    from mrfoundry.app.main_window import bring_to_front  # it imports this module

    windows = window._solidification
    if windows.dialog is None:
        from mrfoundry.app.solidification_dialog import SolidificationDialog

        dialog = SolidificationDialog(
            window,
            decimal_point=window.decimal_point,
            has_public_materials=_has_public_materials(),
        )
        dialog.busy_changed.connect(lambda: _on_busy_changed(window))
        dialog.results_requested.connect(lambda path: open_results(window, path))
        windows.dialog = dialog
    window.parting_plane_panel.commit_pending_input()  # it can change the project
    update_state(window)
    bring_to_front(windows.dialog)


def _has_public_materials() -> bool:
    try:
        return public_layer() is not None
    except OSError:  # cannot be read; MainWindow.check_profile has logged the reason
        return False


def _on_busy_changed(window: MainWindow) -> None:
    window._update_actions()
    window.statusBar().showMessage(window.status_text())


def open_results(window: MainWindow, path: Path) -> SolidificationResultsWindow:
    """Play the results file ``path`` in a new window, so that two runs can be compared."""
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
    player.open_file(path)
    bring_to_front(player)
    return player


def close_refused_text(window: MainWindow) -> str:
    """Why the main window cannot close because of these windows; empty if it can."""
    if is_calculating(window):
        return QCoreApplication.translate(
            "MainWindow",
            "A solidification simulation is running. Stop or cancel it in its window, then close.",
        )
    if any(player.is_busy for player in window._solidification.results):
        return window.close_refused_text()
    return ""


def close_windows(window: MainWindow) -> None:
    """Close the windows before the main window does; each results window frees its 3D view."""
    windows = window._solidification
    for player in windows.results:
        player.close()
    if windows.dialog is not None:
        windows.dialog.close()
