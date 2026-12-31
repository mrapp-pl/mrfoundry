"""The parts of the gating system in the main window: the panel, its action and the drawing.

A block of :mod:`mrfoundry.app.main_window` in its own module, on the pattern of
:mod:`mrfoundry.app.main_window_risers`: functions that take the window as their first argument.
The panel "Gating system" is one more tab beside the gating panels, whose module looks after the
focus and the width of all these tabs.

The window tells the panel what it needs from elsewhere (:func:`update_gating_parts`): the mold top
for the direction of a new part, the ingate points of the panel "Gating inputs", which the user can
take over with a button, and the gating calculation, but only while it is current. The complete
parts are drawn by :class:`~mrfoundry.app.gating_part_view.GatingPartsView` at every change. They
stay in the 3D view when the panel is closed, as the parts stay in the panel.

The parts belong to a casting: when the window shows another one, the panel is emptied. The user
was asked about unsaved parts before, as about the risers.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction

from mrfoundry.app import main_window_gating
from mrfoundry.app.gating_part_view import GatingPartsView
from mrfoundry.app.gating_parts_panel import CalculationState, GatingPartsPanel

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import ImportResult

__all__ = [
    "add_gating_parts_panel",
    "model_replaced",
    "retranslate_gating_parts_action",
    "show_gating_parts",
    "unless_parts_changed",
    "update_gating_parts",
]


def add_gating_parts_panel(window: MainWindow) -> None:
    """Create the panel and its action; ``add_gating_panels`` then puts the panel in its place."""
    panel = GatingPartsPanel(window)
    panel.project_path = lambda: window._project_path
    panel.decimal_point = window.decimal_point
    window.gating_parts_panel = panel
    window._gating_parts_view = None
    window.gating_parts_action = QAction(window)
    window.gating_parts_action.triggered.connect(lambda _checked=False: show_gating_parts(window))
    panel.toggleViewAction().triggered.connect(lambda shown: _on_toggled(window, shown))
    panel.parts_changed.connect(lambda: _draw(window))


def _on_toggled(window: MainWindow, shown: bool) -> None:
    if shown:
        show_gating_parts(window)


def retranslate_gating_parts_action(window: MainWindow) -> None:
    """Set the menu text of the action in the current language."""
    window.gating_parts_action.setText(QCoreApplication.translate("MainWindow", "Ga&ting system"))
    window.gating_parts_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Enter the sprue, the runner, the ingates and the filter and see them on the casting; "
            "they are not saved in the project",
        )
    )


def show_gating_parts(window: MainWindow) -> None:
    """Show the panel in front of the panels it shares its place with, with room for the view."""
    main_window_gating.show_tab(window, window.gating_parts_panel)


def update_gating_parts(window: MainWindow) -> None:
    """Bring the panel, its action and the drawing in line with the state of the window."""
    if window._closed:
        return
    panel, surface = window.gating_parts_panel, window._surface_mesh
    panel.set_mold_top(window.mold_orientation)
    if surface is None:
        panel.set_casting(None)
    else:
        x_m, y_m, z_m = (float(value) for value in surface.bounds_m.mean(axis=0))
        panel.set_casting(((x_m, y_m, z_m), float(surface.diagonal_m)))
    panel.set_ingate_points(window.gating_input_panel.ingate_points_m)
    panel.set_calculation(_calculation(window))
    panel.set_editable(not main_window_gating.is_loading(window))
    window.gating_parts_action.setEnabled(window._import_result is not None)
    _draw(window)  # a model that was drawn anew has removed the parts


def _calculation(window: MainWindow) -> CalculationState:
    """The gating calculation, if it belongs to the inputs, the model and the mold top of now."""
    state, result = window._gating, window.gating_result_panel.result
    if state.shown is None or result is None:
        return CalculationState(outdated=state.outdated)
    entered = any(ingate.area_m2 is not None for ingate in state.shown.inputs.ingates)
    return CalculationState(current=result.value, areas_entered=entered)


def _draw(window: MainWindow) -> None:
    """Draw the complete parts of the panel beside the shown casting."""
    if window._closed or window.plotter is None:
        return
    if window._gating_parts_view is None:
        window._gating_parts_view = GatingPartsView(window.plotter)
    shapes = window.gating_parts_panel.shapes() if window.has_shown_model else {}
    window._gating_parts_view.show(shapes)


def unless_parts_changed(window: MainWindow, then: Callable[[], object]) -> Callable[[], object]:
    """Return ``then`` for after a save: it first asks about parts that were changed meanwhile.

    The panel stays editable during the save, after the question about it.
    """
    panel = window.gating_parts_panel
    entered = panel.entered()

    def go_on() -> None:
        if panel.entered() == entered or panel.maybe_save_changes():
            then()

    return go_on


def model_replaced(window: MainWindow, result: ImportResult) -> None:
    """Empty the panel, because the window is about to show the casting model ``result``.

    Not when it is the model shown already, which File > Save as has stored in a new project.
    """
    if result is not window._import_result:
        window.gating_parts_panel.clear()
