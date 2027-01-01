"""The list of the risers in the main window (needs Qt).

Every size is a test value that is easy to follow, not an engineering value.
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import trimesh
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QFileDialog, QMainWindow, QMessageBox

from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.riser_file import read_riser_file
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY, WINDOW_STATE_VERSION

pytestmark = pytest.mark.gui

_BUTTONS = QMessageBox.StandardButton
_JOB_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 20
_USABLE_VIEW_PX = 400
_DEFAULT_WINDOW_WIDTH_PX = 1280


class _Session:
    """One window on settings of its own, with a box to open and dialogs that answer."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.answers: list[QMessageBox.StandardButton] = []
        self.questions: list[str] = []
        self.save_to = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))
        self.settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.model = folder / "box.stl"
        box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
        box.export(self.model, file_type="stl")
        self.window: MainWindow
        self.windows: list[MainWindow] = []

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        return self.answers.pop(0)

    def start(self, *, language: str = "en") -> MainWindow:
        self.window = create_main_window(self.app, self.settings, language=language, view_3d=False)
        self.windows.append(self.window)
        self.window.show()
        self.settle()
        return self.window

    def new_project(self, name: str) -> Path:
        path = self.folder / f"{name}.mrcast"
        assert self.window.create_project(self.model, "mm", path)
        self.finish_job()
        assert self.window.set_mold_top("+z")
        assert self.window.save_current_project()
        self.finish_job()
        return path

    def add_riser(self) -> None:
        panel = self.window.riser_panel
        panel.add_button.click()
        form = panel.forms[-1]
        form.kind.set_choice("open")
        for entry, text in zip(
            (form.body_d, form.body_h, *form.base), ("80", "120", "100", "50", "100"), strict=True
        ):
            entry.edit.setText(text)
        assert panel.is_complete

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.settle()

    def settle(self) -> None:
        for _ in range(_SETTLE_PASSES):
            self.app.processEvents()


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path, monkeypatch)
    yield started
    try:
        for window in reversed(started.windows):
            window.riser_panel.clear()
            started.answers = [_BUTTONS.Discard]
            dispose_window(qapp, window)
    finally:
        # Translators are installed application-wide: leave the next test in English.
        for window in started.windows:
            window._switcher.set_language("en")


def _view_width_px(window: MainWindow) -> int:
    """The width of the 3D view, with what a smaller screen takes from the window added."""
    view = window.centralWidget()
    assert view is not None
    return view.width() + max(0, _DEFAULT_WINDOW_WIDTH_PX - window.width())


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_panel_leaves_a_usable_3d_view_at_the_default_size(
    session: _Session, language: str
) -> None:
    window = session.start(language=language)
    session.new_project("first")
    window.risers_action.trigger()
    session.add_riser()
    session.settle()
    assert window.riser_panel.isVisible()
    assert _view_width_px(window) >= _USABLE_VIEW_PX
    for entry in window.riser_panel.forms[0].axis:
        entry.edit.setText("0.577350269189626")
    session.settle()
    assert _view_width_px(window) >= _USABLE_VIEW_PX
    body = window.riser_panel.scroll_area.widget()
    assert body is not None
    assert body.width() <= window.riser_panel.scroll_area.viewport().width(), "nothing is cut"
    window.gating_input_panel.show()
    window.gating_result_panel.show()
    window.risers_action.trigger()
    session.settle()
    assert _view_width_px(window) >= _USABLE_VIEW_PX
    # A new project brings the Workflow steps panel back.
    session.answers = [_BUTTONS.Discard]
    window.riser_panel.clear()
    session.new_project("second")
    assert _view_width_px(window) >= _USABLE_VIEW_PX


def test_the_action_needs_a_model_and_the_axis_is_the_mold_top(session: _Session) -> None:
    window = session.start()
    assert not window.risers_action.isEnabled()
    assert window.load_model(session.model, "mm")
    session.finish_job()
    assert window.risers_action.isEnabled()
    window.riser_panel.add_button.click()
    assert all(entry.is_blank for entry in window.riser_panel.forms[0].axis)
    window.riser_panel.clear()
    session.new_project("first")
    session.add_riser()
    [spec] = window.riser_panel.riser_specs()
    assert spec.placement.axis == (0.0, 0.0, 1.0)


def test_another_project_asks_about_the_risers_and_empties_the_list(session: _Session) -> None:
    window = session.start()
    second = session.new_project("second")
    session.new_project("first")
    session.add_riser()
    panel = window.riser_panel
    session.answers = [_BUTTONS.Cancel]
    assert not window.open_recent_project(second)
    assert not window.is_busy
    assert len(panel.forms) == 1
    session.answers = [_BUTTONS.Discard]
    assert window.open_recent_project(second)
    assert not panel.add_button.isEnabled(), "a riser added now would be lost without a question"
    session.finish_job()
    assert window.project_path == second
    assert panel.forms == []
    assert panel.add_button.isEnabled()
    assert session.questions == ["The risers have unsaved changes. Save them?"] * 2


def test_another_project_can_not_be_opened_past_a_failed_save(session: _Session) -> None:
    window = session.start()
    second = session.new_project("second")
    session.new_project("first")
    session.add_riser()
    session.answers = [_BUTTONS.Save]
    session.save_to = ""  # the file dialog is cancelled
    assert not window.open_recent_project(second)
    assert len(window.riser_panel.forms) == 1


def test_risers_typed_while_the_project_is_saved_are_asked_about(session: _Session) -> None:
    window = session.start()
    second = session.new_project("second")
    first = session.new_project("first")
    assert window.set_mold_top("-z")
    session.answers = [_BUTTONS.Save, _BUTTONS.Cancel]
    assert window.open_recent_project(second)
    assert window.is_busy
    session.add_riser()
    session.finish_job()
    assert window.project_path == first
    assert len(window.riser_panel.forms) == 1
    assert session.questions[-1] == "The risers have unsaved changes. Save them?"


def test_gating_inputs_typed_while_the_project_is_saved_are_asked_about(
    session: _Session,
) -> None:
    window = session.start()
    second = session.new_project("second")
    first = session.new_project("first")
    assert window.set_mold_top("-z")
    session.answers = [_BUTTONS.Save, _BUTTONS.Cancel]
    assert window.open_recent_project(second)
    assert window.is_busy
    window.gating_input_panel.gate_level.edit.setText("12")
    session.finish_job()
    assert window.project_path == first
    assert window.gating_input_panel.gate_level.edit.text() == "12"
    assert session.questions[-1].startswith("The gating inputs have unsaved changes.")
    # Discard lets the other project open: no second question about what was not typed since.
    assert window.set_mold_top("+z")
    session.answers = [_BUTTONS.Discard, _BUTTONS.Save]
    asked = len(session.questions)
    assert window.open_recent_project(second)
    session.finish_job()
    assert window.project_path == second
    assert len(session.questions) == asked + 2  # one about the inputs, one about the project


@pytest.mark.parametrize("panel_name", ["riser_panel", "gating_input_panel"])
def test_the_view_menu_shows_the_panel_in_front_with_room_for_the_view(
    session: _Session, panel_name: str
) -> None:
    window = session.start(language="pl")
    session.new_project("first")
    panel = getattr(window, panel_name)
    panel.toggleViewAction().trigger()
    session.settle()
    assert not panel.visibleRegion().isEmpty()
    assert _view_width_px(window) >= _USABLE_VIEW_PX
    panel.toggleViewAction().trigger()
    assert panel.isHidden()


def test_the_window_gives_the_panel_the_decimal_separator_of_the_language(
    session: _Session,
) -> None:
    window = session.start()
    session.new_project("first")
    session.add_riser()
    window.riser_panel.forms[0].body_d.edit.setText("80.5")
    window.set_language("pl")
    session.settle()
    assert window.riser_panel.forms[0].body_d.edit.text() == "80,5"


def test_closing_the_window_offers_to_save_the_risers(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.add_riser()
    typed = window.riser_panel.riser_specs()
    session.answers = [_BUTTONS.Cancel]
    assert not window.close()
    assert window.isVisible()
    path = session.folder / "risers.json"
    session.save_to = str(path)
    session.answers = [_BUTTONS.Save]
    assert window.close()
    assert read_riser_file(path) == typed


def test_save_as_keeps_the_risers_of_the_same_model(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    session.add_riser()
    assert window.save_project_as(session.folder / "other.mrcast")
    session.finish_job()
    assert len(window.riser_panel.forms) == 1
    assert session.questions == []


def test_the_risers_never_replace_the_open_project(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = session.start()
    path = session.new_project("first")
    session.add_riser()
    before = path.read_bytes()
    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    assert not window.riser_panel.save_file(path)
    window._project_path = other = session.folder / "project.json"  # whatever its name
    other.write_bytes(before)
    assert not window.riser_panel.save_file(other)
    window._project_path = path
    assert path.read_bytes() == other.read_bytes() == before
    assert len(errors) == 2


def test_a_covered_riser_field_gets_no_keys(session: _Session) -> None:
    window = session.start()
    session.new_project("first")
    window.gating_inputs_action.trigger()
    window.risers_action.trigger()
    session.add_riser()
    session.settle()
    field = window.riser_panel.forms[0].body_d.edit
    field.setFocus()
    window.gating_input_panel.raise_()  # as a click on its tab does
    session.settle()
    focused = window.focusWidget()
    assert focused is not None
    QTest.keyClicks(focused, "7")
    assert field.text() == "80"


def test_a_dock_layout_from_before_the_panel_makes_it_a_tab(session: _Session) -> None:
    window = session.start()
    name = window.riser_panel.objectName()
    window.close()
    older = QMainWindow()  # the window as it was before it had the panel
    for dock in window.panel_view_actions:
        if dock.objectName() != name:
            same = QDockWidget(older)
            same.setObjectName(dock.objectName())
            older.addDockWidget(window.dockWidgetArea(dock), same)
    session.settings.setValue(WINDOW_STATE_SETTINGS_KEY, older.saveState(WINDOW_STATE_VERSION))
    window = session.start()
    window.gating_result_panel.show()
    window.riser_panel.show()
    session.settle()
    assert window.riser_panel in window.tabifiedDockWidgets(window.gating_result_panel)
