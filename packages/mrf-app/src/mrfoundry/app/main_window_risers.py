"""The list of the risers in the main window: its panel, its action and what the panel is told.

A block of :mod:`mrfoundry.app.main_window` in its own module, on the pattern of
:mod:`mrfoundry.app.main_window_gating`: functions that take the window as their first argument.
The panel is one more tab beside the gating panels, whose module looks after the focus and the
width of all these tabs, and makes room for the 3D view when one of them is shown.

The risers belong to a casting: when the window shows another one, the list is emptied. The user
was asked about unsaved risers before (``MainWindow.maybe_save_changes``). They cannot enter new
ones while the other casting is loaded, and are asked again about those entered while the project
was saved before that (:func:`unless_inputs_changed`, which does the same for the gating inputs).

The other parts of the window take the risers from
:meth:`~mrfoundry.app.riser_panel.RiserPanel.riser_specs` of ``window.riser_panel`` and follow its
signal ``risers_changed``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction

from mrfoundry.app import main_window_gating
from mrfoundry.app.riser_panel import RiserPanel

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import ImportResult

__all__ = [
    "add_riser_panel",
    "model_replaced",
    "retranslate_riser_action",
    "show_risers",
    "unless_inputs_changed",
    "update_risers",
]


def add_riser_panel(window: MainWindow) -> None:
    """Create the panel and its action; ``add_gating_panels`` then puts the panel in its place."""
    panel = RiserPanel(window)
    panel.project_path = lambda: window._project_path
    panel.decimal_point = window.decimal_point
    window.riser_panel = panel
    window.risers_action = QAction(window)
    window.risers_action.triggered.connect(lambda _checked=False: show_risers(window))
    panel.toggleViewAction().triggered.connect(lambda shown: _on_toggled(window, shown))


def _on_toggled(window: MainWindow, shown: bool) -> None:
    if shown:
        show_risers(window)


def retranslate_riser_action(window: MainWindow) -> None:
    """Set the menu text of the action in the current language."""
    window.risers_action.setText(QCoreApplication.translate("MainWindow", "R&isers"))
    window.risers_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow", "Enter the risers of the casting; the list is not saved in the project"
        )
    )


def show_risers(window: MainWindow) -> None:
    """Show the panel in front of the panels it shares its place with, with room for the view."""
    main_window_gating.show_tab(window, window.riser_panel)


def update_risers(window: MainWindow) -> None:
    """Bring the panel and its action in line with the project, the model and the running job."""
    if window._closed:
        return
    window.riser_panel.set_mold_top(window.mold_orientation)
    window.riser_panel.set_editable(not main_window_gating.is_loading(window))
    window.risers_action.setEnabled(window._import_result is not None)


def unless_inputs_changed(window: MainWindow, then: Callable[[], object]) -> Callable[[], object]:
    """Return ``then`` for after a save: it first asks about inputs that were changed meanwhile.

    They are the gating inputs and the risers, which are in no project. Their panels stay editable
    during the save, after the questions about them.
    """
    asked_about = tuple(
        (panel, panel.entered()) for panel in (window.gating_input_panel, window.riser_panel)
    )

    def go_on() -> None:
        if all(
            panel.entered() == entered or panel.maybe_save_changes()
            for panel, entered in asked_about
        ):
            then()

    return go_on


def model_replaced(window: MainWindow, result: ImportResult) -> None:
    """Empty the list, because the window is about to show the casting model ``result``.

    Not when it is the model shown already, which File > Save as has stored in a new project.
    """
    if result is not window._import_result:
        window.riser_panel.clear()
