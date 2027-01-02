"""The chills in the main window: the panel, its action, the drawing and the placing.

A block of :mod:`mrfoundry.app.main_window` in its own module, on the pattern of
:mod:`mrfoundry.app.main_window_risers`: functions that take the window as their first argument.
The panel "Chills" is one more tab beside the gating panels, whose module looks after the focus and
the width of all these tabs.

A :class:`~mrfoundry.app.chill_picking.ChillPicker` draws the chills of the panel and hands back the
places and the choices that the user makes with the mouse. The panel is the one list of them, so
everything the picker shows comes from :func:`_show_in_view`. A picker belongs to one drawn model: a
new one is made when the model is drawn anew. The drawn chills stay when the panel is closed; only
the placing ends. Esc gives the focus back to the button that started the placing.

The chills belong to a casting: when the window shows another one, the panel is emptied. The user
was asked about unsaved chills before, as about the risers. The simulation can take them as bodies
(:mod:`mrfoundry.app.main_window_chill_bodies`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from mrfoundry.app import main_window_gating
from mrfoundry.app.chill_geometry import ContactPlace
from mrfoundry.app.chill_panel import ChillPanel
from mrfoundry.app.chill_picking import ChillPicker

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.workflow import ImportResult

__all__ = [
    "add_chill_panel",
    "close_chills",
    "model_replaced",
    "retranslate_chill_action",
    "show_chills",
    "stop_placing_without_panel",
    "unless_chills_changed",
    "update_chills",
]


def add_chill_panel(window: MainWindow) -> None:
    """Create the panel and its action; ``add_gating_panels`` then puts the panel in its place."""
    panel = ChillPanel(window)
    panel.project_path = lambda: window._project_path
    panel.decimal_point = window.decimal_point
    panel.drawing_changed.connect(lambda: _show_in_view(window))
    panel.placing_requested.connect(lambda index, on: _place(window, index, on))
    window.chill_panel = panel
    window._chill_picker = None
    window.chills_action = QAction(window)
    window.chills_action.triggered.connect(lambda _checked=False: show_chills(window))
    panel.toggleViewAction().triggered.connect(lambda shown: _on_toggled(window, shown))


def _on_toggled(window: MainWindow, shown: bool) -> None:
    if shown:
        show_chills(window)


def retranslate_chill_action(window: MainWindow) -> None:
    """Set the menu text of the action in the current language."""
    window.chills_action.setText(QCoreApplication.translate("MainWindow", "Chi&lls"))
    window.chills_action.setStatusTip(
        QCoreApplication.translate(
            "MainWindow",
            "Enter chills as blocks and cylinders and place them on the casting; they are not "
            "saved in the project",
        )
    )


def show_chills(window: MainWindow) -> None:
    """Show the panel in front of the panels it shares its place with, with room for the view."""
    main_window_gating.show_tab(window, window.chill_panel)


def update_chills(window: MainWindow) -> None:
    """Bring the panel, its action and the drawing in line with the state of the window."""
    if window._closed:
        return
    window.chill_panel.set_casting(window._surface_mesh)
    window.chill_panel.set_editable(not main_window_gating.is_loading(window))
    window.chills_action.setEnabled(window._import_result is not None)
    _show_in_view(window)


def unless_chills_changed(window: MainWindow, then: Callable[[], object]) -> Callable[[], object]:
    """Return ``then`` for after a save: it first asks about chills that were changed meanwhile.

    The panel stays editable during the save, after the question about it.
    """
    panel = window.chill_panel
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
        window.chill_panel.clear()


# -- the chills in the 3D view -----------------------------------------------------------


def _can_place(window: MainWindow) -> bool:
    shows_casting = window.has_shown_model and window._import_result is not None
    if not shows_casting or main_window_gating.is_loading(window):
        return False
    # A model that is drawn anew leaves the view first, and that ends the placing.
    assert window.plotter is not None
    return bool(window.plotter.renderer.GetViewProps().IsItemPresent(window._model_actor))


def _current_picker(window: MainWindow, *, create: bool) -> ChillPicker | None:
    """The picker of the model that is drawn now; with ``create``, made when there is none."""
    picker = window._chill_picker
    if picker is not None and picker.is_removed:
        picker = None
    if picker is None and create and _can_place(window):
        assert window.plotter is not None  # _can_place
        assert window._model_actor is not None
        assert window._surface_mesh is not None
        panel = window.chill_panel
        picker = ChillPicker(window.plotter, window._model_actor, window._surface_mesh)
        picker.placed.connect(
            lambda number, place: panel.set_place(number - 1, cast(ContactPlace, place))
        )
        picker.chill_selected.connect(lambda number: panel.select_chill(number - 1))
        picker.active_changed.connect(lambda _active: _show_in_view(window))
        picker.escaped.connect(lambda: _return_to_place_button(window))
    window._chill_picker = picker
    return picker


def _show_in_view(window: MainWindow) -> None:
    """Draw the chills of the panel, and end a placing that has no chill or no casting left."""
    if window._closed:
        return
    panel = window.chill_panel
    contacts_m = panel.contacts_m
    picker = _current_picker(window, create=any(contact is not None for contact in contacts_m))
    if picker is not None:
        selected = panel.selected_index
        if selected is None or not _can_place(window):
            picker.stop()
        picker.show_chills(contacts_m, panel.shapes, None if selected is None else selected + 1)
    panel.set_placing_state(
        available=_can_place(window), active=picker is not None and picker.is_active
    )


def _place(window: MainWindow, index: int, on: bool) -> None:
    """Start or stop placing the chill at ``index`` in the 3D view."""
    picker = _current_picker(window, create=on)
    if picker is not None and on:
        window.chill_panel.select_chill(index)
        picker.start()
    elif picker is not None:
        picker.stop()
    _show_in_view(window)  # also when nothing started: the button must not stay down


def _return_to_place_button(window: MainWindow) -> None:
    """After Esc, give the focus of the 3D view back to the button of the chill that was placed.

    Not when the user has gone to another widget meanwhile, or cannot see the panel.
    """
    panel, index = window.chill_panel, window.chill_panel.selected_index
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
    picker = window._chill_picker
    if picker is not None and window.chill_panel.isHidden():
        picker.stop()


def close_chills(window: MainWindow) -> None:
    """Remove the drawn chills before the 3D view closes."""
    picker = window._chill_picker
    if picker is not None:
        picker.stop()  # first: the panel is then told, which needs the picker
        window._chill_picker = None
        picker.remove()
