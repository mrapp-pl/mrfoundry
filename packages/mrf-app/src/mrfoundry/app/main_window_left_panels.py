"""Heights of the three panels shown with a project: Project, Parting plane, Workflow steps.

Left to itself, Qt gives most of the left column to the table of the Project panel and the
Parting plane panel less than its content needs, so its note and the "Mid-height" button are
hidden behind a scroll bar. Qt also does not bring the heights back when panels that were
hidden during ``restoreState`` are shown later: they change at every start.

:class:`LeftPanelHeights` therefore sets the heights itself each time a project brings the
panels back. The heights the user chose last, by dragging a line between the panels, are used
again, also in a later session (they are stored in ``QSettings``). Until the user has chosen
any, the Parting plane panel gets at least the height of its content. The other two panels
give way, first the Project panel and then the Workflow steps panel. Widths are not changed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer
from PySide6.QtWidgets import QDockWidget

from mrfoundry.app.recent_projects import read_setting

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

__all__ = ["PANEL_HEIGHT_SETTINGS_PREFIX", "LeftPanelHeights"]

PANEL_HEIGHT_SETTINGS_PREFIX: Final = "window/panel_height_"
"""Prefix of the QSettings key of a panel's height in pixels; the panel's object name follows."""


class LeftPanelHeights(QObject):
    """Gives the panels of an open project their heights and remembers the ones the user sets.

    Create it once the panels exist, and call :meth:`panels_shown` after the window has shown
    them for a project.
    """

    def __init__(self, window: MainWindow, settings: QSettings) -> None:
        super().__init__(window)
        self._window = window
        self._settings = settings
        self._panels: tuple[QDockWidget, ...] = (
            window.project_panel,
            window.parting_plane_panel,
            window.workflow_steps_panel,
        )
        self._chosen_px: dict[QDockWidget, int] = {}
        for panel in self._panels:
            height_px = _stored_height_px(settings, _key(panel))
            if height_px is not None:
                self._chosen_px[panel] = height_px
        if len(self._chosen_px) < len(self._panels):  # they only make sense together
            self._chosen_px.clear()
        self._pressed_px: dict[QDockWidget, int] | None = None
        window.installEventFilter(self)

    def any_hidden(self) -> bool:
        """Whether showing the panels would bring one back, so that Qt splits the column anew."""
        return any(panel.isHidden() for panel in self._panels)

    def panels_shown(self) -> None:
        """Set the heights of the panels, which the window has just shown.

        Panels the user has moved out of one column (floating, in tabs or on different sides)
        are left as they are.
        """
        window = self._window
        if not window.isVisible() or not self._in_one_column():
            return
        layout = window.layout()
        if layout is not None:
            layout.activate()  # the heights and widths are those from before the show until then
        project, parting, steps = self._panels
        total = sum(panel.height() for panel in self._panels)
        scroll_area = window.parting_plane_panel.scroll_area
        title_px = parting.height() - scroll_area.height()
        content_px = title_px + scroll_area.sizeHint().height()
        parting_px = self._chosen_px.get(parting, max(parting.height(), content_px))
        if total > sum(self._chosen_px.values()):
            # A low height chosen in a lower column (a smaller window, or another panel below)
            # is no choice to hide the content where there is more room.
            parting_px = max(parting_px, content_px)
        project_min, parting_min, steps_min = (
            panel.minimumSizeHint().height() for panel in self._panels
        )
        parting_px = max(min(parting_px, total - project_min - steps_min), parting_min)
        steps_px = self._chosen_px.get(steps, steps.height())
        steps_px = max(min(steps_px, total - project_min - parting_px), steps_min)
        window.resizeDocks(
            [project, parting, steps],
            [max(total - parting_px - steps_px, project_min), parting_px, steps_px],
            Qt.Orientation.Vertical,
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Notice when the user drags a line between two of the panels.

        The window itself gets the mouse button events only there: everywhere else they go to
        a child widget. The panels have their new heights once Qt has handled the release.
        """
        if event.type() == QEvent.Type.MouseButtonPress:
            self._pressed_px = self._shown_heights_px()
        elif event.type() == QEvent.Type.MouseButtonRelease and self._pressed_px is not None:
            QTimer.singleShot(0, self, self._remember_dragged_heights)
        return super().eventFilter(watched, event)

    def _remember_dragged_heights(self) -> None:
        before, self._pressed_px = self._pressed_px, None
        now = self._shown_heights_px()
        if before is None or now == before or not self._in_one_column():
            return
        # Another line, such as the one above the Feeding zones panel, changes the height of
        # the whole column, and with a panel closed the heights do not suit all three.
        if len(now) < len(self._panels) or sum(now.values()) != sum(before.values()):
            return
        self._chosen_px = now
        for panel, height_px in now.items():
            self._settings.setValue(_key(panel), height_px)

    def _shown_heights_px(self) -> dict[QDockWidget, int]:
        return {panel: panel.height() for panel in self._panels if panel.isVisible()}

    def _in_one_column(self) -> bool:
        """Whether the shown panels are docked on one side, none of them in a tab."""
        window = self._window
        shown = [panel for panel in self._panels if panel.isVisible()]
        return len({window.dockWidgetArea(panel) for panel in shown}) == 1 and not any(
            panel.isFloating() or window.tabifiedDockWidgets(panel) for panel in shown
        )


def _key(panel: QDockWidget) -> str:
    return f"{PANEL_HEIGHT_SETTINGS_PREFIX}{panel.objectName()}"


def _stored_height_px(settings: QSettings, key: str) -> int | None:
    """Return the height stored under ``key``, or ``None`` when there is no usable one."""
    value = read_setting(settings, key)
    if not isinstance(value, int | str):  # an INI file gives the number back as text
        return None
    try:
        height_px = int(value)
    except ValueError:
        return None
    return height_px if height_px > 0 else None
