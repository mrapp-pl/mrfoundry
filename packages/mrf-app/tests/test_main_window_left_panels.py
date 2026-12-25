"""Heights of the panels shown with a project: the Parting plane panel shows all its content."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QWidget

from mrfoundry.app import main_window_gating
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.main_window_left_panels import PANEL_HEIGHT_SETTINGS_PREFIX

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 10
"""Event-loop passes after which the dock layout has its final sizes."""
_DRAG_PX = 40
"""How far the tests drag a line between two panels."""
_PLANE_ABOVE_THE_BLOCK_M = 0.045
"""Parting plane outside the 30 mm high block of the tests."""


class _Sessions:
    """Runs of the app one after another on the same settings file; no 3D view is needed."""

    def __init__(
        self,
        qapp: QApplication,
        folder: Path,
        dispose_window: Callable[[QApplication, MainWindow], None],
    ) -> None:
        self._qapp = qapp
        self._dispose_window = dispose_window
        self._windows: list[MainWindow] = []
        self.settings_file = folder / "settings.ini"
        self.model = folder / "block.stl"
        trimesh.creation.box(extents=[60.0, 40.0, 30.0]).export(self.model, file_type="stl")
        self.project = folder / "block.mrcast"

    def start(self, language: str = "en") -> MainWindow:
        settings = QSettings(str(self.settings_file), QSettings.Format.IniFormat)
        window = create_main_window(self._qapp, settings, language=language, view_3d=False)
        self._windows.append(window)
        window.show()
        self.settle()
        return window

    def open_project(self, window: MainWindow) -> None:
        if self.project.exists():
            assert window.open_project(self.project)
        else:
            assert window.create_project(self.model, "mm", self.project)
        self.finish_job(window)

    def finish_job(self, window: MainWindow) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self._qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.settle()

    def settle(self) -> None:
        for _ in range(_SETTLE_PASSES):
            self._qapp.processEvents()

    def quit(self, window: MainWindow) -> None:
        assert window.close()
        self.settle()

    def dispose(self) -> None:
        for window in self._windows:
            # Translators are installed application-wide: leave the next test in English.
            window.set_language("en")
            self._dispose_window(self._qapp, window)


@pytest.fixture
def sessions(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Sessions]:
    runs = _Sessions(qapp, tmp_path, dispose_window)
    try:
        yield runs
    finally:
        runs.dispose()


def _drag_line_below(sessions: _Sessions, panel: QDockWidget, by_px: int) -> None:
    """Drag the line below ``panel`` with the mouse, as the user does."""
    window = panel.window()
    line = panel.geometry().bottomLeft() + QPoint(panel.width() // 2, 2)
    assert window.childAt(line) is None, "the mouse is not on the line between the panels"
    left = Qt.MouseButton.LeftButton
    QTest.mousePress(window, left, pos=line)
    QTest.mouseMove(window, line + QPoint(0, by_px))
    sessions.settle()
    QTest.mouseRelease(window, left, pos=line + QPoint(0, by_px))
    sessions.settle()


def _stored_height_keys(sessions: _Sessions) -> list[str]:
    settings = QSettings(str(sessions.settings_file), QSettings.Format.IniFormat)
    return [key for key in settings.allKeys() if key.startswith(PANEL_HEIGHT_SETTINGS_PREFIX)]


def _heights_px(window: MainWindow) -> tuple[int, int]:
    """The heights the window keeps; the Project panel gets the rest of the column."""
    return window.parting_plane_panel.height(), window.workflow_steps_panel.height()


def _assert_all_content_visible(window: MainWindow) -> None:
    panel = window.parting_plane_panel
    viewport = panel.scroll_area.viewport()
    assert panel.scroll_area.verticalScrollBar().maximum() == 0
    content: tuple[QWidget, ...] = (
        panel.enabled_check,
        panel.offset_slider,
        panel.offset_spin,
        panel.mid_height_button,
        panel.hint_label,
    )
    for widget in content:
        top_left = widget.mapTo(viewport, QPoint(0, 0))
        assert viewport.rect().contains(widget.rect().translated(top_left)), widget
    note = panel.hint_label
    assert note.text()
    assert note.height() >= note.heightForWidth(note.width())


@pytest.mark.parametrize("language", ["en", "pl"])
def test_all_of_the_parting_plane_panel_is_visible_with_a_project_open(
    sessions: _Sessions, language: str
) -> None:
    window = sessions.start(language)
    sessions.open_project(window)
    _assert_all_content_visible(window)

    assert window.set_mold_top("+z")
    window.parting_plane_panel.enabled_check.click()
    sessions.settle()
    assert window.parting_plane is not None
    _assert_all_content_visible(window)
    window._set_modified(False)


def test_the_panel_has_room_for_the_warning_about_the_opened_model(sessions: _Sessions) -> None:
    """The stored plane is outside the opened model, but inside the demo solid shown before."""
    window = sessions.start()
    sessions.open_project(window)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(_PLANE_ABOVE_THE_BLOCK_M)
    assert window.save_current_project()
    sessions.finish_job(window)
    sessions.quit(window)
    sessions.settings_file.unlink()

    window = sessions.start()
    shown_before = window.surface_mesh
    assert shown_before is not None
    low_m, high_m = shown_before.bounds_m[:, 2]
    assert low_m < _PLANE_ABOVE_THE_BLOCK_M < high_m
    sessions.open_project(window)
    assert window.parting_plane is not None
    assert "outside" in window.parting_plane_panel.hint_label.text()
    _assert_all_content_visible(window)


def test_the_heights_are_set_before_the_gating_panel_closes_the_workflow_steps(
    sessions: _Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The 3D view always counts as too narrow, whatever the fonts and the size of the screen.
    monkeypatch.setattr(main_window_gating, "_MIN_VIEW_WIDTH_PX", 10**6)
    window = sessions.start()
    sessions.open_project(window)
    assert window.load_model(sessions.model, "mm")
    sessions.finish_job(window)
    main_window_gating.show_gating_inputs(window)
    sessions.settle()
    sessions.open_project(window)
    assert window.workflow_steps_panel.isHidden()
    window.workflow_steps_panel.show()
    sessions.settle()
    _assert_all_content_visible(window)


def test_the_panel_is_still_high_enough_in_later_sessions(sessions: _Sessions) -> None:
    """Qt alone gives a restored panel less height at every start."""
    for _ in range(3):
        window = sessions.start()
        sessions.open_project(window)
        _assert_all_content_visible(window)
        sessions.quit(window)


def test_a_session_without_a_project_does_not_change_the_heights(sessions: _Sessions) -> None:
    sessions.quit(sessions.start())
    window = sessions.start()
    sessions.open_project(window)
    _assert_all_content_visible(window)


@pytest.mark.parametrize("by_px", [_DRAG_PX, -_DRAG_PX])
def test_the_heights_the_user_has_dragged_are_kept(sessions: _Sessions, by_px: int) -> None:
    """Also a height too low for the content: it is what the user chose."""
    window = sessions.start()
    sessions.open_project(window)
    before = _heights_px(window)
    _drag_line_below(sessions, window.parting_plane_panel, by_px)
    chosen = _heights_px(window)
    assert chosen == (before[0] + by_px, before[1] - by_px)

    # Another model without a project hides the panels; the project brings them back.
    assert window.load_model(sessions.model, "mm")
    sessions.finish_job(window)
    assert window.parting_plane_panel.isHidden()
    sessions.open_project(window)
    assert _heights_px(window) == chosen
    sessions.quit(window)

    for _ in range(2):
        window = sessions.start()
        sessions.open_project(window)
        assert _heights_px(window) == chosen
        sessions.quit(window)


def test_dragging_the_line_of_another_panel_is_no_choice(sessions: _Sessions) -> None:
    """The line above the Feeding zones panel squeezes the whole left column."""
    window = sessions.start()
    sessions.open_project(window)
    window.feeding_zone_panel.show()
    sessions.settle()
    before = window.parting_plane_panel.height()
    _drag_line_below(sessions, window.workflow_steps_panel, -_DRAG_PX)
    assert window.parting_plane_panel.height() < before
    assert not _stored_height_keys(sessions)
    sessions.quit(window)

    window = sessions.start()
    sessions.open_project(window)
    _assert_all_content_visible(window)


def test_a_low_height_chosen_in_a_squeezed_column_does_not_hide_the_content_later(
    sessions: _Sessions,
) -> None:
    window = sessions.start()
    sessions.open_project(window)
    window.feeding_zone_panel.show()
    sessions.settle()
    before = window.project_panel.height()
    _drag_line_below(sessions, window.project_panel, -_DRAG_PX // 2)
    assert window.project_panel.height() < before
    assert window.parting_plane_panel.scroll_area.verticalScrollBar().maximum() > 0
    sessions.quit(window)

    window = sessions.start()
    sessions.open_project(window)
    _assert_all_content_visible(window)


def test_heights_dragged_with_a_panel_closed_are_not_used_for_all_three(
    sessions: _Sessions,
) -> None:
    window = sessions.start()
    sessions.open_project(window)
    window.project_panel.hide()
    sessions.settle()
    before = window.parting_plane_panel.height()
    _drag_line_below(sessions, window.parting_plane_panel, _DRAG_PX)
    assert window.parting_plane_panel.height() == before + _DRAG_PX
    assert not _stored_height_keys(sessions)
    sessions.quit(window)
    window = sessions.start()
    sessions.open_project(window)
    _assert_all_content_visible(window)


def test_opening_another_project_does_not_touch_the_shown_panels(sessions: _Sessions) -> None:
    window = sessions.start()
    sessions.open_project(window)
    panels = [window.project_panel, window.parting_plane_panel, window.workflow_steps_panel]
    total = sum(panel.height() for panel in panels)
    low = window.parting_plane_panel.minimumSizeHint().height()
    window.resizeDocks(panels, [total - 2 * low, low, low], Qt.Orientation.Vertical)
    sessions.settle()
    heights = _heights_px(window)
    sessions.open_project(window)
    assert _heights_px(window) == heights


def test_a_click_that_moves_nothing_stores_no_height(sessions: _Sessions) -> None:
    window = sessions.start()
    sessions.open_project(window)
    _drag_line_below(sessions, window.parting_plane_panel, 0)
    sessions.quit(window)
    assert not _stored_height_keys(sessions)


@pytest.mark.parametrize("stored", ["high", "0", "-5", "", ["1", "2"]])
def test_an_unusable_stored_height_is_ignored(sessions: _Sessions, stored: object) -> None:
    """Also the usable heights of the other two panels: the three only make sense together."""
    window = sessions.start()
    sessions.open_project(window)
    without_choice = _heights_px(window)
    project = window.project_panel
    # There is room for the other height of the Workflow steps panel stored below.
    assert project.height() - project.minimumSizeHint().height() >= _DRAG_PX
    sessions.quit(window)
    sessions.settings_file.unlink()

    other_height_px = without_choice[1] + _DRAG_PX
    settings = QSettings(str(sessions.settings_file), QSettings.Format.IniFormat)
    for name in ("projectPanel", "workflowStepsPanel"):
        settings.setValue(f"{PANEL_HEIGHT_SETTINGS_PREFIX}{name}", other_height_px)
    settings.setValue(f"{PANEL_HEIGHT_SETTINGS_PREFIX}partingPlanePanel", stored)
    settings.sync()
    window = sessions.start()
    sessions.open_project(window)
    assert _heights_px(window) == without_choice
    _assert_all_content_visible(window)


def test_a_stored_height_larger_than_the_window_leaves_the_other_panels_visible(
    sessions: _Sessions,
) -> None:
    settings = QSettings(str(sessions.settings_file), QSettings.Format.IniFormat)
    for name in ("projectPanel", "partingPlanePanel", "workflowStepsPanel"):
        settings.setValue(f"{PANEL_HEIGHT_SETTINGS_PREFIX}{name}", 10**12)
    settings.sync()
    window = sessions.start()
    size = window.size()
    sessions.open_project(window)
    assert window.size() == size
    for panel in (window.project_panel, window.workflow_steps_panel):
        assert panel.height() >= panel.minimumSizeHint().height()


@pytest.mark.parametrize("moved", ["floating", "tabbed", "other side"])
def test_panels_the_user_has_moved_apart_are_left_alone(
    sessions: _Sessions, monkeypatch: pytest.MonkeyPatch, moved: str
) -> None:
    window = sessions.start()
    sessions.open_project(window)
    panel = window.parting_plane_panel
    if moved == "floating":
        panel.setFloating(True)
    elif moved == "tabbed":
        window.tabifyDockWidget(window.project_panel, panel)
    else:
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
    window.workflow_steps_panel.hide()
    sessions.settle()
    calls: list[object] = []
    monkeypatch.setattr(window, "resizeDocks", lambda *args: calls.append(args))
    sessions.open_project(window)
    assert not window.workflow_steps_panel.isHidden()
    assert calls == []
