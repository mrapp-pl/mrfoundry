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

The risers in the 3D view
-------------------------

A :class:`~mrfoundry.app.riser_picking.RiserPicker` draws the risers of the panel and hands back the
points and the choices that the user makes with the mouse. The panel is the one list of them, so
everything the picker shows comes from :func:`_show_in_view`. A picker belongs to one drawn model: a
new one is made when the model is drawn anew. The drawn risers stay when the panel is closed; only
the placing ends.

Placing a riser moves the focus to the 3D view. Esc gives it back to the button that started the
placing, as for the ingates (:mod:`mrfoundry.app.main_window_gating`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from mrfoundry.app import main_window_gating
from mrfoundry.app.ingate_picking import Point
from mrfoundry.app.riser_panel import RiserPanel
from mrfoundry.app.riser_picking import RiserPicker

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import ImportResult

__all__ = [
    "RiserView",
    "add_riser_panel",
    "close_risers",
    "model_replaced",
    "retranslate_riser_action",
    "show_risers",
    "stop_placing_without_panel",
    "unless_inputs_changed",
    "update_risers",
]


@dataclass
class RiserView:
    """What the window remembers about the risers in its 3D view."""

    picker: RiserPicker | None = None


def add_riser_panel(window: MainWindow) -> None:
    """Create the panel and its action; ``add_gating_panels`` then puts the panel in its place."""
    panel = RiserPanel(window)
    panel.project_path = lambda: window._project_path
    panel.decimal_point = window.decimal_point
    panel.drawing_changed.connect(lambda: _show_in_view(window))
    panel.placing_requested.connect(lambda index, on: _place(window, index, on))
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
    _show_in_view(window)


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


# -- the risers in the 3D view -----------------------------------------------------------


def _can_place(window: MainWindow) -> bool:
    shows_casting = window.has_shown_model and window._import_result is not None
    return shows_casting and not main_window_gating.is_loading(window)


def _current_picker(window: MainWindow, *, create: bool) -> RiserPicker | None:
    """The picker of the model that is drawn now; with ``create``, made when there is none."""
    view = window._riser_view
    if view.picker is not None and view.picker.is_removed:
        view.picker = None
    if view.picker is None and create and _can_place(window):
        assert window.plotter is not None  # _can_place
        assert window._model_actor is not None
        picker = RiserPicker(window.plotter, window._model_actor)
        picker.base_placed.connect(
            lambda number, point_m: window.riser_panel.set_base_point(
                number - 1, cast(Point, point_m)
            )
        )
        picker.riser_selected.connect(lambda number: window.riser_panel.select_riser(number - 1))
        picker.active_changed.connect(lambda _active: _show_placing(window))
        picker.escaped.connect(lambda: _return_to_place_button(window))
        view.picker = picker
    return view.picker


def _show_in_view(window: MainWindow) -> None:
    """Draw the risers of the panel, and end a placing that has no riser or no casting left."""
    if window._closed:
        return
    panel = window.riser_panel
    bases_m = panel.base_points_m
    picker = _current_picker(window, create=any(base is not None for base in bases_m))
    if picker is not None:
        selected = panel.selected_index
        if selected is None or not _can_place(window):
            picker.stop()
        picker.show_risers(
            bases_m, panel.specs_by_riser, None if selected is None else selected + 1
        )
    _show_placing(window)


def _place(window: MainWindow, index: int, on: bool) -> None:
    """Start or stop placing the riser at ``index`` in the 3D view."""
    picker = _current_picker(window, create=on)
    if picker is not None and on:
        window.riser_panel.select_riser(index)
        _show_in_view(window)  # a new picker does not know the riser, if it was selected already
        picker.start()
    elif picker is not None:
        picker.stop()
    _show_placing(window)


def _show_placing(window: MainWindow) -> None:
    """Show in the panel whether risers can be placed and whether one is being placed."""
    if window._closed:
        return
    picker = window._riser_view.picker
    window.riser_panel.set_placing_state(
        available=_can_place(window), active=picker is not None and picker.is_active
    )


def _return_to_place_button(window: MainWindow) -> None:
    """After Esc, give the focus of the 3D view back to the button of the riser that was placed.

    Not when the user has gone to another widget meanwhile, or cannot see the panel.
    """
    panel, index = window.riser_panel, window.riser_panel.selected_index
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
    picker = window._riser_view.picker
    if picker is not None and window.riser_panel.isHidden():
        picker.stop()


def close_risers(window: MainWindow) -> None:
    """Remove the drawn risers before the 3D view closes."""
    picker, window._riser_view.picker = window._riser_view.picker, None
    if picker is not None:
        picker.remove()
