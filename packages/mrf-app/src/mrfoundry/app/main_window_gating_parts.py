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

Placing a part with the mouse is the pick mode of a
:class:`~mrfoundry.app.gating_part_picking.GatingPartPicker`, on the pattern of the risers. It hands
back points, which go into the panel, and everything that it marks comes from the panel
(:func:`_show_marks`). A picker belongs to one drawn model: a new one is made when the model is
drawn anew. Esc gives the focus back to the button that started the placing.

The parts belong to a casting: when the window shows another one, the panel is emptied. The user
was asked about unsaved parts before, as about the risers.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from mrfoundry.app import main_window_gating
from mrfoundry.app.gating_part_picking import GatingPartPicker
from mrfoundry.app.gating_part_record import PartKind
from mrfoundry.app.gating_part_view import GatingPartsView
from mrfoundry.app.gating_parts_panel import CalculationState, GatingPartsPanel
from mrfoundry.app.ingate_picking import Point

if TYPE_CHECKING:
    import pyvista as pv

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import ImportResult

__all__ = [
    "add_gating_parts_panel",
    "close_gating_parts",
    "model_replaced",
    "retranslate_gating_parts_action",
    "show_gating_parts",
    "stop_placing_without_panel",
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
    window._gating_part_picker = None
    window.gating_parts_action = QAction(window)
    window.gating_parts_action.triggered.connect(lambda _checked=False: show_gating_parts(window))
    panel.toggleViewAction().triggered.connect(lambda shown: _on_toggled(window, shown))
    panel.parts_changed.connect(lambda: _draw(window))
    panel.marks_changed.connect(lambda: _show_marks(window))
    panel.placing_requested.connect(lambda index, on: _place(window, index, on))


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
    panel.set_casting(surface)
    panel.set_ingate_points(window.gating_input_panel.ingate_points_m)
    panel.set_calculation(_calculation(window))
    panel.set_editable(not main_window_gating.is_loading(window))
    window.gating_parts_action.setEnabled(window._import_result is not None)
    _draw(window)  # a model that was drawn anew has removed the parts
    _show_marks(window)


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


# -- placing with the mouse --------------------------------------------------------------


def _can_place(window: MainWindow) -> bool:
    shows_casting = window.has_shown_model and window._import_result is not None
    if not shows_casting or main_window_gating.is_loading(window):
        return False
    # A model that is drawn anew leaves the view first, and that ends the placing.
    assert window.plotter is not None
    return bool(window.plotter.renderer.GetViewProps().IsItemPresent(window._model_actor))


def _runner_actor(window: MainWindow) -> pv.Actor | None:
    view = window._gating_parts_view
    return None if view is None else view.actors.get(PartKind.RUNNER)


def _current_picker(window: MainWindow, *, create: bool) -> GatingPartPicker | None:
    """The picker of the model that is drawn now; with ``create``, made when there is none."""
    picker = window._gating_part_picker
    if picker is not None and picker.is_removed:
        picker = None
    if picker is None and create and _can_place(window):
        assert window.plotter is not None  # _can_place
        assert window._model_actor is not None
        panel = window.gating_parts_panel
        picker = GatingPartPicker(
            window.plotter, window._model_actor, lambda: _runner_actor(window)
        )
        picker.point_set.connect(lambda name, point_m: panel.set_point(name, cast(Point, point_m)))
        picker.level_clicked.connect(lambda point_m: panel.set_level_of(cast(Point, point_m)))
        picker.active_changed.connect(lambda _active: _show_placing(window))
        picker.escaped.connect(lambda: _return_to_place_button(window))
    window._gating_part_picker = picker
    return picker


def _show_marks(window: MainWindow) -> None:
    """Mark the points of the panel, and end a placing that has no part or no casting left."""
    if window._closed:
        return
    panel = window.gating_parts_panel
    picker = _current_picker(window, create=bool(panel.marks))
    if picker is not None:
        if panel.selected_index is None or not _can_place(window):
            picker.stop()
        picker.show(panel.marks, panel.placed_part)
    _show_placing(window)


def _place(window: MainWindow, index: int, on: bool) -> None:
    """Start or stop placing the part at ``index`` in the 3D view."""
    picker = _current_picker(window, create=on)
    if picker is not None and on:
        window.gating_parts_panel.select_part(index)
        picker.start()
        _show_marks(window)  # a new picker does not know the part, if it was selected already
    elif picker is not None:
        picker.stop()
    _show_placing(window)


def _show_placing(window: MainWindow) -> None:
    """Show in the panel and in the drawing whether a part is being placed."""
    if window._closed:
        return
    picker = window._gating_part_picker
    active = picker is not None and picker.is_active
    if window._gating_parts_view is not None:
        window._gating_parts_view.set_placing(active)
    window.gating_parts_panel.set_placing_state(available=_can_place(window), active=active)


def _return_to_place_button(window: MainWindow) -> None:
    """After Esc, give the focus of the 3D view back to the button of the part that was placed.

    Not when the user has gone to another widget meanwhile, or cannot see the panel.
    """
    panel, index = window.gating_parts_panel, window.gating_parts_panel.selected_index
    if index is None or window.focusWidget() is not window.plotter:
        return
    # Esc also ends the placing from a floating panel, a window with a focus of its own.
    if panel.visibleRegion().isEmpty() or QApplication.activeWindow() not in (None, window):
        return
    if panel.isFloating():
        panel.activateWindow()
    button = panel.forms[index].place_button
    button.setFocus()
    panel.scroll_area.ensureWidgetVisible(button)


def stop_placing_without_panel(window: MainWindow) -> None:
    """End the placing when the panel was closed.

    Call it after the events of the change: Qt hides a panel for a moment when it is undocked.
    """
    picker = window._gating_part_picker
    if picker is not None and window.gating_parts_panel.isHidden():
        picker.stop()


def close_gating_parts(window: MainWindow) -> None:
    """Remove the marks before the 3D view closes."""
    picker = window._gating_part_picker
    if picker is not None:
        picker.stop()  # first: the panel then shows other marks, which needs the picker
        window._gating_part_picker = None
        picker.remove()
