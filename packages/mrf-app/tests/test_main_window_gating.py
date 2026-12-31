"""The gating calculation in the main window: panels, job, markers and unsaved inputs.

Every input is fictitious: round numbers that make the arithmetic easy to follow, not values of
a real alloy, foundry or filter, and source keys that name no real source. The expected results
come from ``calculate_gating`` itself, called here with the same inputs.
"""

import dataclasses
import math
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QStyle,
    QStyleOptionTab,
    QTabBar,
    QWidget,
)

from mrfoundry.app.alloy_choice import require_alloy
from mrfoundry.app.cli import main
from mrfoundry.app.gating_input_file import (
    GatingInputFile,
    read_gating_input_file,
    write_gating_input_file,
)
from mrfoundry.app.gating_rows import gating_rows
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.main_window_gating import JOB_GATING, gating_error_text
from mrfoundry.app.window_geometry import WINDOW_STATE_SETTINGS_KEY, WINDOW_STATE_VERSION
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow import (
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
    calculate_gating,
)

pytestmark = pytest.mark.gui

needs_3d = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 10
_USABLE_VIEW_PX = 400
_LOW_PANEL_HEIGHT_PX = 300
_DEFAULT_WINDOW_WIDTH_PX = 1280
_Z_UP = (0.0, 0.0, 1.0)
_PROFILE_A = Path(__file__).resolve().parents[3] / "tests/fixtures/profiles/fictitious_foundry_a"
"""A FICTITIOUS foundry."""

_INPUTS = GatingInputs(
    gate_level_m=0.0,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=ManualPourTime(pour_time_s=8.0),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.0))),
)
"""Fictitious inputs that fit the box of 200 x 100 x 100 mm with the mold top +Z."""


class _Dialogs:
    """Answers the dialogs and records what they said."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answers: list[QMessageBox.StandardButton] = []
        self.questions: list[str] = []
        self.errors: list[str] = []
        self.save_to = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self.errors.append(box.text()))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        return self.answers.pop(0)


class _Session:
    """One window on settings of its own, with files to open."""

    def __init__(self, app: QApplication, folder: Path) -> None:
        self.app = app
        self.folder = folder
        self.settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.model = folder / "box.stl"
        box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
        box.export(self.model, file_type="stl")
        self.window: MainWindow
        self.windows: list[MainWindow] = []

    def start(self, *, language: str = "en", view_3d: bool = False) -> MainWindow:
        self.window = create_main_window(
            self.app, self.settings, language=language, view_3d=view_3d
        )
        self.windows.append(self.window)
        self.window.show()
        self.settle()
        view = self.window.plotter
        if view is not None and not view.isValid():
            # Without an OpenGL context (offscreen) Qt does not pass the size of the view on.
            assert view.render_window is not None
            view.render_window.SetSize(view.width(), view.height())
        return self.window

    def new_project(self, name: str = "box", *, mold_top: bool = True) -> None:
        assert self.window.create_project(self.model, "mm", self.folder / f"{name}.mrcast")
        self.finish_job()
        if mold_top:
            assert self.window.set_mold_top("+z")
        self.settle()

    def write(self, inputs: GatingInputs = _INPUTS, **changes: Any) -> Path:
        path = self.folder / "inputs.toml"
        values = {field.name: getattr(inputs, field.name) for field in dataclasses.fields(inputs)}
        write_gating_input_file(GatingInputFile(path=path, **(values | changes)))
        return path

    def load(self, **changes: Any) -> None:
        assert self.window.gating_input_panel.load_file(self.write(**changes))

    def calculate(self) -> None:
        self.window.gating_input_panel.calculate_button.click()
        assert self.window.is_busy, self.window.gating_input_panel.calculate_label.text()
        self.finish_job()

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
def dialogs(monkeypatch: pytest.MonkeyPatch) -> _Dialogs:
    return _Dialogs(monkeypatch)


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    dialogs: _Dialogs,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path)
    yield started
    try:
        started.window.gating_input_panel.clear()
        started.window.riser_panel.clear()
        dialogs.answers = [QMessageBox.StandardButton.Discard]
        for window in reversed(started.windows):  # only the last one can have unsaved changes
            dispose_window(qapp, window)
    finally:
        # Translators are installed application-wide: leave the next test in English.
        for window in started.windows:
            window._switcher.set_language("en")


def _expected(session: _Session, inputs: GatingInputs, up: tuple[float, ...] = _Z_UP) -> object:
    mesh = session.window.surface_mesh
    assert mesh is not None
    return calculate_gating(mesh, up, inputs).value


def _shown(session: _Session) -> object:
    result = session.window.gating_result_panel.result
    return None if result is None else result.value


def _assert_same(shown: object, expected: object) -> None:
    # The volume profile holds arrays, so the numbers are compared through their full text.
    with np.printoptions(threshold=sys.maxsize, floatmode="unique"):
        assert repr(shown) == repr(expected)


def _pixel(window: MainWindow, point_m: tuple[float, float, float]) -> QPoint:
    """Return where the camera shows ``point_m``, in widget coordinates."""
    view = window.plotter
    assert view is not None
    camera = view.renderer.GetActiveCamera()
    position = np.array(camera.GetPosition())
    forward = np.array(camera.GetFocalPoint()) - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, camera.GetViewUp())
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    ray = np.array(point_m) - position
    half_height = math.tan(math.radians(camera.GetViewAngle()) / 2) * (ray @ forward)
    return QPoint(
        round(view.width() / 2 + (ray @ right) / half_height * view.height() / 2),
        round(view.height() / 2 - (ray @ up) / half_height * view.height() / 2),
    )


def _fit_view(session: _Session) -> None:
    """Fit the camera to the view at its present size, as the user does with Reset view."""
    view = session.window.plotter
    assert view is not None
    if not view.isValid():
        assert view.render_window is not None
        view.render_window.SetSize(view.width(), view.height())
    session.window.reset_view()


def _click(window: MainWindow, at: QPoint) -> None:
    assert window.plotter is not None
    QTest.mouseClick(window.plotter, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _press(window: MainWindow, at: QPoint) -> None:
    assert window.plotter is not None
    QTest.mousePress(window.plotter, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _move(window: MainWindow, to: QPoint) -> None:
    """Move the mouse with the left button held."""
    view = window.plotter
    assert view is not None
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(to),
        QPointF(view.mapToGlobal(to)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, move)


def _release(window: MainWindow, at: QPoint) -> None:
    view = window.plotter
    assert view is not None
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _drag(window: MainWindow, start: QPoint, end: QPoint) -> None:
    _press(window, start)
    _move(window, end)
    _release(window, end)


def _markers(window: MainWindow) -> dict[int, tuple[float, float, float]]:
    picker = window._gating.picker
    return {} if picker is None else dict(zip(picker.numbers, picker.points_m, strict=True))


def _assert_usable_view(window: MainWindow) -> None:
    """Check that the 3D view is wide enough in a window of the default size.

    A screen smaller than that (a Windows CI runner) makes the window narrower. The side panels
    keep their widths, so the view alone lacks what the window lacks.
    """
    view = window.centralWidget()
    assert view is not None
    missing_px = max(0, _DEFAULT_WINDOW_WIDTH_PX - window.width())
    widths = f"view {view.width()} px, window {window.width()} px"
    assert view.width() >= _USABLE_VIEW_PX - missing_px, widths


# -- the whole path --------------------------------------------------------------------


@needs_3d
@pytest.mark.parametrize("language", ["en", "pl"])
def test_from_the_inputs_to_the_result_and_closing(
    session: _Session, dialogs: _Dialogs, language: str
) -> None:
    window = session.start(language=language, view_3d=True)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.settle()
    panel, results = window.gating_input_panel, window.gating_result_panel
    assert panel.isVisible()
    session.load(ingates=_INPUTS.ingates[:1])
    assert _markers(window) == {1: _INPUTS.ingates[0].point_m}

    # Place the second ingate on the top of the box.
    _fit_view(session)
    panel.place_button.click()
    assert panel.place_button.isChecked()
    _click(window, _pixel(window, (0.12, 0.05, 0.1)))
    points = panel.ingate_points_m
    assert len(points) == 2
    placed = points[1]
    assert placed is not None
    assert placed == pytest.approx((0.12, 0.05, 0.1), abs=2e-3)
    assert _markers(window) == {1: _INPUTS.ingates[0].point_m, 2: placed}

    session.calculate()
    inputs = dataclasses.replace(_INPUTS, ingates=(_INPUTS.ingates[0], IngateInput(placed)))
    _assert_same(_shown(session), _expected(session, inputs))
    assert results.isVisible()
    assert results.ingate_table.rowCount() == 2
    done = {"en": "Gating system calculated.", "pl": "Układ wlewowy obliczony."}
    assert window.statusBar().currentMessage().startswith(done[language])

    window.set_mold_top("-z")
    assert results.result is None
    removed = {"en": "The result was removed", "pl": "Wynik został usunięty"}
    assert results.note_label.text().startswith(removed[language])

    # The project and the inputs have changed: both are asked about, the inputs last.
    buttons = QMessageBox.StandardButton
    dialogs.answers = [buttons.Discard, buttons.Cancel]
    assert not window.close()
    assert window.isVisible()
    assert len(dialogs.questions) == 2
    inputs_question = {"en": "The gating inputs", "pl": "Dane układu wlewowego"}
    assert dialogs.questions[1].startswith(inputs_question[language])
    assert panel.ingate_points_m == points
    dialogs.answers = [buttons.Discard, buttons.Discard]
    assert window.close()
    assert not dialogs.errors


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_panels_leave_a_usable_3d_view_at_the_default_size(
    session: _Session, language: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.settle()
    _assert_usable_view(window)
    closed = {"en": "The panel Workflow steps was closed", "pl": "Panel Kroki pracy został"}
    if window.workflow_steps_panel.isHidden():
        assert window.statusBar().currentMessage().startswith(closed[language])
    session.load()
    session.calculate()
    assert window.gating_result_panel.isVisible()
    _assert_usable_view(window)
    # A new project brings the Workflow steps panel back.
    session.new_project("second")
    _assert_usable_view(window)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_widest_ingate_table_leaves_a_usable_3d_view(session: _Session, language: str) -> None:
    """A velocity above its limit is written in bold, and a point in the wrong unit is far away."""
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    limit = SourcedValue(0.01, ("FakeLimit2000",))
    session.load(
        ingates=(IngateInput((-123.4, 0.05, 0.0)), _INPUTS.ingates[1]),
        velocity_limit=VelocityLimitInput(velocity_limit_m_per_s=limit, verified=True),
    )
    session.calculate()
    result = window.gating_result_panel.result
    assert result is not None
    assert [row.exceeds_limit for row in gating_rows(result.value).ingates] == [True, True]
    _assert_usable_view(window)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_result_alone_leaves_a_usable_3d_view(session: _Session, language: str) -> None:
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load()
    window.gating_input_panel.close()

    window.workflow_steps_panel.show()
    session.settle()
    window.calculate_gating_action.trigger()
    session.finish_job()
    assert window.gating_result_panel.isVisible()
    _assert_usable_view(window)

    window.gating_result_panel.close()
    window.workflow_steps_panel.show()
    session.settle()
    window.gating_result_panel.toggleViewAction().trigger()
    session.settle()
    _assert_usable_view(window)


def test_a_wide_window_keeps_the_workflow_steps(session: _Session) -> None:
    window = session.start()
    window.resize(3000, 1000)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.settle()
    assert window.workflow_steps_panel.isVisible()


def _tab_bar(window: MainWindow, panel: QDockWidget) -> QTabBar:
    """The tab bar below the dock area with ``panel``."""
    return next(
        bar
        for bar in window.findChildren(QTabBar)
        if panel.windowTitle() in [bar.tabText(index) for index in range(bar.count())]
    )


def _cut_off_tabs(bar: QTabBar) -> dict[str, tuple[int, int]]:
    """The titles that do not fit in their tab: the room for the text and what it needs, in px."""
    cut_off = {}
    for index in range(bar.count()):
        option = QStyleOptionTab()
        option.initFrom(bar)
        option.rect = bar.tabRect(index)
        option.shape = bar.shape()
        option.text = bar.tabText(index)
        element = QStyle.SubElement.SE_TabBarTabText
        room_px = bar.style().subElementRect(element, option, bar).width()
        needed_px = bar.fontMetrics().horizontalAdvance(option.text)
        # A bar narrower than its tabs would hide the last ones, or put arrows over them.
        if room_px < needed_px or bar.tabRect(index).right() >= bar.width():
            cut_off[option.text] = (room_px, needed_px)
    return cut_off


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_tabs_show_their_full_titles_at_the_default_size(
    session: _Session, language: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load()
    session.calculate()
    bar = _tab_bar(window, window.gating_result_panel)
    assert bar.count() == 3
    assert _cut_off_tabs(bar) == {}
    _assert_usable_view(window)

    # Also after a change to the other language and back, and when Qt makes the tabs anew.
    for other in ("pl", "en", language):
        window.set_language(other)
        session.settle()
        assert _cut_off_tabs(bar) == {}, other
    for panel in (window.gating_input_panel, window.gating_result_panel):
        panel.hide()
    session.settle()
    for panel in (window.gating_input_panel, window.gating_result_panel):
        panel.show()
    session.settle()
    bar = _tab_bar(window, window.gating_result_panel)
    assert bar.count() == 3
    assert _cut_off_tabs(bar) == {}


def test_the_width_for_the_tabs_is_there_as_soon_as_the_panel_is_shown(session: _Session) -> None:
    """Otherwise the window would decide on a too wide 3D view whether to close a panel."""
    window = session.start(language="pl")
    session.new_project()
    window.gating_result_panel.show()
    window.gating_inputs_action.trigger()
    assert _cut_off_tabs(_tab_bar(window, window.gating_input_panel)) == {}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_another_panel_among_the_tabs_does_not_widen_the_dock_area(
    session: _Session, language: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load()
    session.calculate()
    before_px = window.gating_result_panel.width()

    window.tabifyDockWidget(window.gating_result_panel, window.field_panel)
    for _ in range(2):
        window.field_panel.show()
        session.settle()
        assert _tab_bar(window, window.field_panel).count() == 4
        assert window.gating_result_panel.width() == before_px
        _assert_usable_view(window)
        window.field_panel.hide()
        session.settle()


def _tabs_with_the_model_panel(session: _Session) -> set[str]:
    window = session.window
    for panel in (window.model_panel, window.gating_input_panel, window.gating_result_panel):
        panel.show()  # Qt names the tabs of shown panels only
    session.settle()
    return {panel.objectName() for panel in window.tabifiedDockWidgets(window.model_panel)}


def test_a_dock_layout_from_before_the_panels_makes_them_tabs(session: _Session) -> None:
    window = session.start()
    names = {window.gating_input_panel.objectName(), window.gating_result_panel.objectName()}
    window.close()
    # The window as it was before it had the two panels.
    older = QMainWindow()
    for dock in window.panel_view_actions:
        if dock.objectName() not in names:
            same = QDockWidget(older)
            same.setObjectName(dock.objectName())
            older.addDockWidget(window.dockWidgetArea(dock), same)
    old = older.saveState(WINDOW_STATE_VERSION)
    session.settings.setValue(WINDOW_STATE_SETTINGS_KEY, old)

    session.start()
    assert _tabs_with_the_model_panel(session) == names


def test_a_dock_layout_of_the_user_stays(session: _Session) -> None:
    window = session.start()
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, window.gating_input_panel)
    window.gating_input_panel.show()
    session.settle()
    window.close()
    window = session.start()
    area = window.dockWidgetArea(window.gating_input_panel)
    assert area == Qt.DockWidgetArea.LeftDockWidgetArea


# -- what is missing -------------------------------------------------------------------


def test_what_is_missing_is_said_and_the_entry_is_disabled(session: _Session) -> None:
    window = session.start()
    panel = window.gating_input_panel
    assert not window.gating_inputs_action.isEnabled()
    assert not window.calculate_gating_action.isEnabled()

    def reason() -> str:
        assert not panel.calculate_button.isEnabled()
        assert not window.calculate_gating_action.isEnabled()
        assert window.calculate_gating_action.statusTip() == panel.calculate_label.text()
        assert not window.calculate_gating()
        return panel.calculate_label.text()

    assert window.load_model(session.model, "mm")
    session.finish_job()
    assert window.gating_inputs_action.isEnabled()
    session.load()
    assert "open a project" in reason()
    session.new_project(mold_top=False)
    session.load()
    assert "mold top in the Orientation menu" in reason()
    window.set_mold_top("+z")
    assert panel.calculate_button.isEnabled()
    assert window.calculate_gating_action.isEnabled()
    assert panel.calculate_label.isHidden()
    panel.metal_level.edit.setText("")
    assert "below each field" in reason()


def test_no_other_job_starts_while_the_calculation_runs(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    ended: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: ended.append((kind, succeeded)))
    window.calculate_gating_action.trigger()
    assert window.is_busy
    assert not window.gating_input_panel.calculate_button.isEnabled()
    assert not window.calculate_gating_action.isEnabled()
    assert not window.start_analysis()
    assert not window.calculate_gating()
    assert window.status_text().startswith("Calculating the gating system...")
    session.finish_job()
    assert ended == [(JOB_GATING, True)]
    assert window.calculate_gating_action.isEnabled()


# -- the gate level --------------------------------------------------------------------


def test_an_empty_gate_level_is_that_of_the_parting_plane(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load(gate_level_m=None)
    panel, results = window.gating_input_panel, window.gating_result_panel
    assert panel.inputs() is None
    assert panel.gate_level.problem
    assert panel.gate_level_note.isHidden()

    window.set_parting_plane(0.0125)
    assert "12.5 mm" in panel.gate_level_note.text()
    assert not panel.gate_level_note.isHidden()
    assert not panel.gate_level.problem
    assert panel.gate_level.edit.text() == ""
    session.calculate()
    _assert_same(
        _shown(session), _expected(session, dataclasses.replace(_INPUTS, gate_level_m=0.0125))
    )
    assert "height of the parting plane" in results.note_label.text()

    window.set_parting_plane(0.02)
    assert results.result is None
    window.set_parting_plane(None)
    assert panel.inputs() is None
    # The offered level is in no file.
    window.set_parting_plane(0.02)
    saved = session.folder / "saved.toml"
    assert panel.save_file(saved)
    assert read_gating_input_file(saved).gate_level_m is None


def test_an_entered_gate_level_does_not_follow_the_parting_plane(session: _Session) -> None:
    window = session.start()
    session.new_project()
    window.set_parting_plane(0.03)
    session.load()
    session.calculate()
    _assert_same(_shown(session), _expected(session, _INPUTS))
    assert "one entered in the panel" in window.gating_result_panel.note_label.text()
    window.set_parting_plane(0.04)
    assert window.gating_result_panel.result is not None


def test_a_parting_height_still_being_typed_is_used(session: _Session) -> None:
    window = session.start()
    session.new_project()
    window.set_parting_plane(0.01)
    session.load(gate_level_m=None)
    window.parting_plane_panel.offset_spin.lineEdit().setText("20.00")
    assert window.calculate_gating()
    session.finish_job()
    _assert_same(
        _shown(session), _expected(session, dataclasses.replace(_INPUTS, gate_level_m=0.02))
    )


def test_the_offered_level_is_checked_against_the_metal_level(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load(gate_level_m=None, metal_level_m=0.05)
    window.set_parting_plane(0.06)
    assert (
        window.gating_input_panel.metal_level.problem == "Must be above the reference gate level."
    )


# -- the mold top of the levels ---------------------------------------------------------

_ON_THE_TURNED_BOX = {"gate_level_m": -0.1, "metal_level_m": 0.1}
"""The gate and the basin of :data:`_INPUTS` for the mold top -Z."""
_Z_DOWN = (0.0, 0.0, -1.0)


def _assert_waits(window: MainWindow) -> None:
    """Check that the levels have to be checked, and that nothing calculates until then."""
    panel = window.gating_input_panel
    assert not panel.levels_check_label.isHidden()
    assert not panel.confirm_levels_button.isHidden()
    assert not panel.calculate_button.isEnabled()
    assert not window.calculate_gating_action.isEnabled()
    assert window.calculate_gating_action.statusTip() == panel.calculate_label.text()
    assert not panel.calculate_label.isHidden()
    assert not window.calculate_gating()
    assert not window.is_busy


def _assert_does_not_wait(window: MainWindow) -> None:
    panel = window.gating_input_panel
    assert panel.levels_check_label.isHidden()
    assert panel.confirm_levels_button.isHidden()
    assert panel.calculate_button.isEnabled()
    assert window.calculate_gating_action.isEnabled()
    assert panel.calculate_label.isHidden()


@pytest.mark.parametrize(
    ("language", "check", "reason", "status", "note"),
    [
        (
            "en",
            "The mold top was +Z when the levels were entered, and is \N{MINUS SIGN}Z now.",
            "To calculate, check the levels",
            "No value is missing, but the levels have to be checked.",
            "were entered for another mold top. Correct or confirm them there",
        ),
        (
            "pl",
            "Gdy wpisywano poziomy, górą formy był kierunek +Z, a teraz jest \N{MINUS SIGN}Z.",
            "Aby obliczyć, sprawdź poziomy",
            "Nie ma brakujących wartości, ale trzeba sprawdzić poziomy.",
            "wpisano dla innej góry formy. Popraw je tam albo potwierdź",
        ),
    ],
)
def test_levels_entered_for_another_mold_top_wait_for_a_check(
    session: _Session, language: str, check: str, reason: str, status: str, note: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    session.load()
    session.calculate()
    panel, results = window.gating_input_panel, window.gating_result_panel
    _assert_does_not_wait(window)

    window.set_mold_top("-z")
    _assert_waits(window)
    assert panel.levels_check_label.text().startswith(check)
    assert panel.calculate_label.text().startswith(reason)
    assert panel.status_label.text() == status
    assert results.result is None
    assert note in results.note_label.text()
    # The levels are as they were entered, and the inputs count as saved.
    assert (panel.gate_level.value, panel.metal_level.value) == (0.0, 0.2)
    assert not panel.is_modified

    panel.confirm_levels_button.click()
    _assert_does_not_wait(window)
    assert note not in results.note_label.text()
    session.calculate()
    _assert_same(_shown(session), _expected(session, _INPUTS, _Z_DOWN))


@pytest.mark.parametrize("level", ["gate_level", "metal_level"])
def test_an_edited_level_is_one_for_the_new_mold_top(session: _Session, level: str) -> None:
    window = session.start()
    session.new_project()
    session.load()
    window.set_mold_top("-z")
    panel = window.gating_input_panel
    panel.gating_mass.edit.setText("6")
    _assert_waits(window)
    getattr(panel, level).edit.setText("50")
    _assert_does_not_wait(window)
    window.set_mold_top("+z")
    _assert_waits(window)


def test_the_same_mold_top_again_asks_nothing(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    session.calculate()
    window.set_mold_top("+z")
    _assert_does_not_wait(window)
    assert window.gating_result_panel.result is not None
    # Back at the mold top that the levels were entered for, they are right again.
    window.set_mold_top("-z")
    window.set_mold_top("+z")
    _assert_does_not_wait(window)
    assert "Calculate again" in window.gating_result_panel.note_label.text()


def test_without_an_entered_level_nothing_is_asked(session: _Session, dialogs: _Dialogs) -> None:
    window = session.start()
    session.new_project()
    panel = window.gating_input_panel
    panel.gating_mass.edit.setText("5")
    window.set_mold_top("-z")
    assert panel.levels_check_label.isHidden()
    assert panel.confirm_levels_button.isHidden()
    assert "below each field" in panel.calculate_label.text()
    dialogs.answers = [QMessageBox.StandardButton.Discard]
    session.load(**_ON_THE_TURNED_BOX)
    _assert_does_not_wait(window)


def _start_with_levels_to_check(session: _Session, language: str = "en") -> MainWindow:
    window = session.start(language=language)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load()
    window.set_mold_top("-z")
    session.settle()
    _assert_waits(window)
    return window


def _press_levels_are_right(session: _Session, how: str) -> None:
    """Confirm the levels as the user does, with the focus where that puts it."""
    button = session.window.gating_input_panel.confirm_levels_button
    button.setFocus()  # as the click does, but not on macOS
    if how == "mouse":
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    else:
        QTest.keyClick(button, Qt.Key.Key_Space)
    session.settle()
    assert button.isHidden()


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_confirmed_levels_are_not_replaced_by_the_next_digit(
    session: _Session, how: str, language: str
) -> None:
    window = _start_with_levels_to_check(session, language)
    panel = window.gating_input_panel
    _press_levels_are_right(session, how)
    _assert_does_not_wait(window)
    assert _focused(window) is panel.calculate_button
    QTest.keyClicks(_focused(window), "7")
    assert panel.inputs() == _INPUTS
    assert not panel.is_modified


@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_confirmed_levels_with_a_missing_value_give_no_field_the_focus(
    session: _Session, how: str
) -> None:
    window = _start_with_levels_to_check(session)
    panel = window.gating_input_panel
    panel.gating_mass.edit.clear()
    _press_levels_are_right(session, how)
    assert not panel.calculate_button.isEnabled()
    assert _focused(window) is panel.scroll_area
    QTest.keyClicks(_focused(window), "7")
    assert (panel.gate_level.value, panel.metal_level.value) == (0.0, 0.2)
    assert panel.gating_mass.edit.text() == ""


@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_levels_confirmed_in_a_floating_panel_give_no_field_the_focus(
    session: _Session, how: str
) -> None:
    window = _start_with_levels_to_check(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    session.settle()
    _press_levels_are_right(session, how)
    assert _focused(panel) is panel.calculate_button
    QTest.keyClicks(_focused(panel), "7")
    assert panel.inputs() == _INPUTS


def test_the_button_that_gets_the_focus_of_the_confirmed_levels_is_in_view(
    session: _Session,
) -> None:
    window = _start_with_levels_to_check(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    panel.resize(panel.width(), _LOW_PANEL_HEIGHT_PX)
    session.settle()
    body = panel.scroll_area.widget()
    assert body is not None
    top = panel.confirm_levels_button.mapTo(body, QPoint(0, 0)).y()
    panel.scroll_area.verticalScrollBar().setValue(top)
    assert panel.calculate_button.visibleRegion().isEmpty()
    _press_levels_are_right(session, "keyboard")
    assert _focused(panel) is panel.calculate_button
    assert not panel.calculate_button.visibleRegion().isEmpty()


def test_levels_confirmed_without_the_focus_leave_it_where_it_is(session: _Session) -> None:
    window = _start_with_levels_to_check(session)
    panel = window.gating_input_panel
    panel.manual_time.edit.setFocus()
    panel.confirm_levels_button.click()  # as a click on macOS, which does not move the focus
    session.settle()
    _assert_does_not_wait(window)
    assert _focused(window) is panel.manual_time.edit


def test_the_former_mold_top_does_not_pass_the_focus_to_a_level(session: _Session) -> None:
    window = _start_with_levels_to_check(session)
    panel = window.gating_input_panel
    panel.confirm_levels_button.setFocus()
    window.set_mold_top("+z")
    session.settle()
    _assert_does_not_wait(window)
    assert _focused(window) is panel.scroll_area
    QTest.keyClicks(_focused(window), "7")
    assert panel.gate_level.value == 0.0


def test_an_entered_metal_level_alone_has_to_be_checked(session: _Session) -> None:
    window = session.start()
    session.new_project()
    window.set_parting_plane(0.02)
    session.load(gate_level_m=None)
    window.set_mold_top("-z")
    _assert_waits(window)
    panel = window.gating_input_panel
    assert panel.gate_level.problem, "there is no parting plane any more"
    window.set_parting_plane(-0.02)
    _assert_waits(window)
    panel.confirm_levels_button.click()
    session.calculate()
    inputs = dataclasses.replace(_INPUTS, gate_level_m=-0.02)
    _assert_same(_shown(session), _expected(session, inputs, _Z_DOWN))


def test_a_loaded_file_answers_only_with_other_levels(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    window.set_mold_top("-z")
    session.load()  # the same file again
    _assert_waits(window)
    session.load(**_ON_THE_TURNED_BOX)
    _assert_does_not_wait(window)


def test_levels_of_the_old_mold_top_loaded_after_an_edit_ask_again(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    session.load()
    window.set_mold_top("-z")
    panel = window.gating_input_panel
    panel.metal_level.edit.setText("210")
    _assert_does_not_wait(window)
    dialogs.answers = [QMessageBox.StandardButton.Discard]
    session.load()
    _assert_waits(window)
    panel.confirm_levels_button.click()
    session.load()  # confirmed for this mold top
    _assert_does_not_wait(window)


def test_the_same_level_written_in_another_way_is_no_answer(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    session.load()
    panel = window.gating_input_panel
    panel.metal_level.edit.setText("104.8")
    window.set_mold_top("-z")
    for text in ("104.8 ", "104,8", "104.80"):
        panel.metal_level.edit.setText(text)
        _assert_waits(window)
    assert panel.metal_level.value != 0.1048, "the conversion changes the last digit"
    dialogs.answers = [QMessageBox.StandardButton.Discard]
    session.load(metal_level_m=0.1048)
    _assert_waits(window)


_UP = MoldOrientation.from_axis("+z")
_DOWN = MoldOrientation.from_axis("-z")


def test_a_file_saved_for_another_mold_top_waits_in_a_new_session(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    saved = session.folder / "saved.toml"
    assert window.gating_input_panel.save_file(saved)
    assert read_gating_input_file(saved).mold_top == _UP
    window.gating_input_panel.clear()  # forgets every level, as a new session does

    window.set_mold_top("-z")
    panel = window.gating_input_panel
    assert panel.load_file(saved)
    _assert_waits(window)
    assert "was +Z when the levels were entered" in panel.levels_check_label.text()
    assert (panel.gate_level.value, panel.metal_level.value) == (0.0, 0.2)
    assert not panel.is_modified

    panel.confirm_levels_button.click()
    _assert_does_not_wait(window)
    assert panel.is_modified, "the file still names the other mold top"
    assert "Unsaved changes" in panel.file_label.full_text()
    assert panel.save_file(saved)
    assert not panel.is_modified
    assert read_gating_input_file(saved).mold_top == _DOWN
    assert panel.load_file(saved)
    _assert_does_not_wait(window)
    session.calculate()
    _assert_same(_shown(session), _expected(session, _INPUTS, _Z_DOWN))


def test_a_file_for_the_present_mold_top_asks_nothing(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load(mold_top=MoldOrientation(up=(6.1e-17, 0.0, 1.0)))
    _assert_does_not_wait(window)
    assert not window.gating_input_panel.is_modified
    # The file knows better than the panel, which has seen these levels for +Z.
    window.set_mold_top("-z")
    _assert_waits(window)
    session.load(mold_top=_DOWN)
    _assert_does_not_wait(window)


def test_unchecked_levels_are_saved_for_the_mold_top_they_were_entered_for(
    session: _Session,
) -> None:
    window = session.start()
    session.new_project()
    session.load()
    window.set_mold_top("-z")
    saved = session.folder / "saved.toml"
    assert window.gating_input_panel.save_file(saved)
    assert read_gating_input_file(saved).mold_top == _UP
    _assert_waits(window)


def test_a_file_loaded_before_the_mold_top_is_chosen_waits_for_another_one(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project(mold_top=False)
    session.load(mold_top=_UP)
    panel = window.gating_input_panel
    assert panel.levels_check_label.isHidden()
    panel.metal_level.edit.setText("210")  # says nothing about the gate level
    window.set_mold_top("-z")
    _assert_waits(window)
    window.set_mold_top("+z")
    _assert_does_not_wait(window)


def test_levels_typed_over_those_of_a_file_are_not_for_its_mold_top(session: _Session) -> None:
    window = session.start()
    session.new_project(mold_top=False)
    session.load(mold_top=_UP)
    panel = window.gating_input_panel
    panel.gate_level.edit.setText("50")
    panel.metal_level.edit.setText("90")
    saved = session.folder / "saved.toml"
    assert panel.save_file(saved)
    assert read_gating_input_file(saved).mold_top is None
    window.set_mold_top("-z")
    _assert_does_not_wait(window)


def test_a_file_without_a_mold_top_does_not_hide_the_one_of_the_same_levels(
    session: _Session,
) -> None:
    window = session.start()
    session.new_project()
    session.load(mold_top=_DOWN)
    _assert_waits(window)
    session.load()
    _assert_waits(window)


def test_a_file_saved_without_a_mold_top_names_none(session: _Session) -> None:
    window = session.start()
    session.new_project(mold_top=False)
    session.load()
    saved = session.folder / "saved.toml"
    assert window.gating_input_panel.save_file(saved)
    assert read_gating_input_file(saved).mold_top is None
    window.set_mold_top("-z")
    _assert_does_not_wait(window)
    assert not window.gating_input_panel.is_modified


def test_a_confirmed_mold_top_is_offered_for_saving(session: _Session, dialogs: _Dialogs) -> None:
    window = session.start()
    session.new_project()
    session.load(mold_top=_DOWN)
    _assert_waits(window)
    panel = window.gating_input_panel
    panel.confirm_levels_button.click()
    dialogs.answers = [QMessageBox.StandardButton.Cancel]
    assert not panel.maybe_save_changes()
    assert dialogs.questions[-1] == "The gating inputs have unsaved changes. Save them?"


def test_a_mold_top_changed_in_the_file_asks_for_the_levels(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    assert window.save_current_project()
    session.finish_job()
    session.load()
    path = window.project_path
    assert path is not None
    assert main(["set-mold", str(path), "--top=-z"]) == 0
    assert window.save_current_project()
    session.finish_job()
    _assert_waits(window)
    [message] = dialogs.errors
    assert "- now: mold top \N{MINUS SIGN}Z, no parting plane" in message


def test_a_mold_top_changed_after_a_failed_calculation_is_said_in_the_result_panel(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    session.load(flow_split=(0.25, 0.5))
    session.calculate()
    assert dialogs.errors
    window.set_mold_top("-z")
    note = window.gating_result_panel.note_label.text()
    assert note.startswith("The levels in the panel Gating inputs were entered for another")


def test_the_panel_says_where_the_casting_lies_along_the_mold_top(session: _Session) -> None:
    window = session.start()
    session.new_project(mold_top=False)
    note = window.gating_input_panel.levels_note
    assert "The mold top is not chosen yet." in note.text()
    window.set_mold_top("+z")
    assert "mold top, +Z, from the origin" in note.text()
    assert note.text().endswith("The bottom of the casting is at 0 mm, its top at 100 mm.")
    window.set_mold_top("-x")
    assert "mold top, \N{MINUS SIGN}X, from the origin" in note.text()
    assert note.text().endswith("The bottom of the casting is at -200 mm, its top at 0 mm.")
    window.set_language("pl")
    assert "w kierunku góry formy, \N{MINUS SIGN}X," in note.text()
    assert note.text().endswith("Spód odlewu jest na wysokości -200 mm, a wierzch na 0 mm.")


# -- results that are out of date ------------------------------------------------------


def test_an_edited_input_removes_the_result(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    session.calculate()
    results = window.gating_result_panel
    first = results.result
    assert first is not None
    window.gating_input_panel.gating_mass.edit.setText("5,0")  # the same number
    assert results.result is first
    window.gating_input_panel.gating_mass.edit.setText("5,01")
    assert results.result is None
    assert results.note_label.text().startswith("The result was removed")
    session.calculate()
    assert not results.note_label.text().startswith("The result was removed")


def test_another_project_empties_both_panels(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    session.calculate()
    session.new_project("second")
    assert window.gating_result_panel.result is None
    assert window.gating_result_panel.isHidden()
    assert window.gating_result_panel.note_label.text() == ""
    panel = window.gating_input_panel
    assert panel.path is None
    assert not panel.is_modified
    assert panel.ingate_points_m == (None,)
    assert panel.metal_level.is_blank


def test_the_inputs_never_replace_the_open_project_whatever_its_name(
    session: _Session, dialogs: _Dialogs
) -> None:
    """A project that was renamed, so that its name does not tell that it is one."""
    window = session.start()
    session.new_project()
    renamed = (session.folder / "box.mrcast").rename(session.folder / "box.zip")
    link = session.folder / "link.toml"
    try:
        link.symlink_to(renamed)
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")
    assert window.open_project(renamed)
    session.finish_job()
    assert window.project_path == renamed
    session.load()
    before = renamed.read_bytes()
    for output in (link, renamed):
        assert not window.gating_input_panel.save_file(output)
        assert "The output file must differ from the project file." in dialogs.errors.pop()
        assert renamed.read_bytes() == before
    assert (dialogs.errors, dialogs.questions) == ([], [])


def test_a_result_of_inputs_edited_meanwhile_is_not_shown(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    assert window.calculate_gating()
    window.gating_input_panel.gating_mass.edit.setText("6")
    session.finish_job()
    assert window.gating_result_panel.result is None
    assert window.gating_result_panel.isVisible()
    assert window.gating_result_panel.note_label.text().startswith("The result was removed")


def test_a_mold_top_changed_in_the_file_removes_the_result(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    assert window.save_current_project()
    session.finish_job()
    session.load()
    session.calculate()
    path = window.project_path
    assert path is not None
    # Another program changes the project that is open here.
    assert main(["set-mold", str(path), "--top=-z"]) == 0
    assert window.save_current_project()
    session.finish_job()
    orientation = window.mold_orientation
    assert orientation is not None
    assert orientation.axis == "-z"
    assert window.gating_result_panel.result is None
    [message] = dialogs.errors
    assert "- now: mold top \N{MINUS SIGN}Z, no parting plane" in message


# -- errors ----------------------------------------------------------------------------


def _ratio(ratio: tuple[float, float, float], system_type: str) -> GatingRatioInput:
    return GatingRatioInput(ratio=ratio, system_type=system_type, source_keys=())


_ERRORS: dict[str, tuple[dict[str, Any], str, str]] = {
    "flow split": (
        {"flow_split": (0.25, 0.5)},
        "add up to 0.75, not to 1",
        "wynosi 0,75, a nie 1",
    ),
    "ratio of a pressurized system": (
        {"gating_ratio": _ratio((1.0, 2.0, 2.0), "pressurized")},
        "its smallest area is the sprue bottom",
        "najmniejsze jest pole: dół wlewu głównego",
    ),
    "ratio with the choke at the runner": (
        {"gating_ratio": _ratio((3.0, 1.0, 2.0), "unpressurized")},
        "its smallest area is the runner",
        "najmniejsze jest pole: belka wlewowa",
    ),
    "ratio with the choke at the ingates": (
        {"gating_ratio": _ratio((3.0, 2.0, 1.0), "unpressurized")},
        "its smallest area is the ingates",
        "najmniejsze jest pole: wlewy doprowadzające",
    ),
    "ratio that does not grow": (
        {"gating_ratio": _ratio((1.0, 1.0, 2.0), "unpressurized")},
        "must both be larger",
        "muszą być większe",
    ),
    "metal below the casting": (
        {"gate_level_m": -0.3, "metal_level_m": -0.1},
        "The metal level does not reach the casting",
        "Poziom metalu nie sięga odlewu",
    ),
    "too many filters": (
        {"filters": FilterInput(count=1001, filter_to_choke_ratio=SourcedValue(4.0, ()))},
        "at most 1000 of each",
        "najwyżej 1000",
    ),
    "a number far too large": (
        {"pour_time": ManualPourTime(pour_time_s=1e307), "gating_mass_kg": 1e-300},
        "far too large or too small",
        "o wiele za duża albo za mała",
    ),
}


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", _ERRORS)
def test_an_error_of_the_calculation_is_shown_with_its_reason(
    session: _Session, dialogs: _Dialogs, case: str, language: str
) -> None:
    changes, english, polish = _ERRORS[case]
    window = session.start(language=language)
    session.new_project()
    session.load(**changes)
    session.calculate()
    [text] = dialogs.errors
    assert {"en": english, "pl": polish}[language] in text
    assert window.gating_result_panel.result is None
    assert window.gating_input_panel.calculate_button.isEnabled()


def test_too_many_ingates_are_named_as_the_reason(session: _Session) -> None:
    session.start()
    box = trimesh.creation.box(extents=[0.2, 0.1, 0.1])
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    many = dataclasses.replace(_INPUTS, ingates=(_INPUTS.ingates[0],) * 1001)
    with pytest.raises(ValueError, match="number of ingates") as raised:
        calculate_gating(mesh, _Z_UP, many)
    assert "at most 1000 of each" in gating_error_text(raised.value, ".")


def test_an_error_of_inputs_corrected_meanwhile_is_not_shown(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    session.load(flow_split=(0.25, 0.5))
    assert window.calculate_gating()
    window.gating_input_panel.ingates.rows[0].split.edit.setText("0.5")
    session.finish_job()
    assert not dialogs.errors
    assert window.gating_result_panel.isVisible()
    assert "Calculate again" in window.gating_result_panel.note_label.text()


def test_an_open_model_is_named_as_the_reason(session: _Session) -> None:
    session.start()
    box = trimesh.creation.box(extents=[0.2, 0.1, 0.1])
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces[:-1])
    with pytest.raises(ValueError, match="does not enclose") as raised:
        calculate_gating(mesh, _Z_UP, _INPUTS)
    assert "Repair the model in CAD" in gating_error_text(raised.value, ".")


def test_an_unknown_reason_is_never_left_out(session: _Session) -> None:
    session.start()
    text = gating_error_text(ValueError("a reason nobody expected"), ".")
    assert "a reason nobody expected" in text
    assert "Not enough memory" in gating_error_text(MemoryError(), ".")


# -- keyboard focus --------------------------------------------------------------------


def _focused(window: QWidget) -> QWidget:
    # Not QApplication.focusWidget(), which also needs the window to be active: not guaranteed on
    # Windows CI. The keys below go to the same widget as those of the user.
    focused = window.focusWidget()
    assert focused is not None
    return focused


def _is_in_front(panel: QDockWidget) -> bool:
    return not panel.visibleRegion().isEmpty()


def _press_calculate(session: _Session, how: str) -> None:
    """Start the calculation as the user does, with the focus where that puts it."""
    window = session.window
    panel = window.gating_input_panel
    if how == "mouse":
        panel.calculate_button.setFocus()  # as the click does, but not on macOS
        QTest.mouseClick(panel.calculate_button, Qt.MouseButton.LeftButton)
    elif how == "keyboard":
        panel.calculate_button.setFocus()
        QTest.keyClick(panel.calculate_button, Qt.Key.Key_Space)
    else:
        panel.gate_level.edit.setFocus()
        window.calculate_gating_action.trigger()
    assert window.is_busy


def _start_with_empty_gate_level(session: _Session) -> MainWindow:
    window = session.start()
    session.new_project()
    window.set_parting_plane(0.02)
    window.gating_inputs_action.trigger()
    session.load(gate_level_m=None)
    session.settle()
    return window


@pytest.mark.parametrize("how", ["mouse", "keyboard", "menu"])
def test_after_a_calculation_the_keys_go_to_the_result(session: _Session, how: str) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    _press_calculate(session, how)
    session.finish_job()
    assert _is_in_front(results)
    assert not _is_in_front(panel)

    QTest.keyClicks(_focused(window), "7")
    session.settle()
    assert panel.gate_level.edit.text() == ""
    assert results.result is not None

    bar = results.scroll_area.verticalScrollBar()
    assert bar.maximum() > 0
    QTest.keyClick(_focused(window), Qt.Key.Key_Down)
    assert bar.value() > 0
    QTest.keyClick(_focused(window), Qt.Key.Key_PageDown)
    assert bar.value() > bar.singleStep()

    reached = []
    for _ in range(10):
        QTest.keyClick(_focused(window), Qt.Key.Key_Tab)
        if not results.isAncestorOf(_focused(window)):
            break
        reached.append(_focused(window))
    assert reached[0] is results.validation_label
    assert results.value_table in reached
    assert reached[-1] in (results.ingate_table, results.warnings_label)


@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_the_disabled_button_does_not_pass_the_focus_to_a_field(
    session: _Session, how: str
) -> None:
    window = _start_with_empty_gate_level(session)
    panel = window.gating_input_panel
    _press_calculate(session, how)
    QTest.keyClicks(_focused(window), "7")
    assert panel.gate_level.edit.text() == ""
    session.finish_job()
    assert window.gating_result_panel.result is not None


def test_text_typed_during_the_calculation_goes_on_in_its_field(session: _Session) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    field = panel.manual_time.edit
    _press_calculate(session, "mouse")
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(_focused(window), "1")
    session.finish_job()
    assert _is_in_front(panel)
    assert results.result is None
    assert "Calculate again." in window.statusBar().currentMessage()
    QTest.keyClicks(_focused(window), "2")
    assert field.text() == "12"

    # The panel that stayed behind says the same, and the next result comes to the front.
    assert "Calculate again." in results.note_label.text()
    _press_calculate(session, "mouse")
    session.finish_job()
    assert _is_in_front(results)


def test_a_failed_calculation_of_changed_inputs_does_not_cover_the_field(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load(flow_split=(0.25, 0.5))
    session.settle()
    panel = window.gating_input_panel
    field = panel.ingates.rows[0].split.edit
    _press_calculate(session, "mouse")
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(_focused(window), "0.5")
    session.finish_job()
    assert not dialogs.errors
    assert _is_in_front(panel)
    assert _focused(window) is field
    assert "Calculate again." in window.statusBar().currentMessage()


def test_a_field_behind_another_tab_gets_no_keys_from_the_calculation_on(
    session: _Session,
) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    panel.gate_level.edit.setFocus()
    window.model_panel.raise_()
    session.settle()
    focused = window.focusWidget()
    assert focused is None or not panel.isAncestorOf(focused)
    window.calculate_gating_action.trigger()
    assert window.is_busy
    focused = window.focusWidget()
    assert focused is None or not panel.isAncestorOf(focused)
    session.finish_job()
    assert results.result is not None
    assert results.isAncestorOf(_focused(window))


def test_a_field_entered_during_the_calculation_is_not_covered(session: _Session) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    field = panel.manual_time.edit
    text = field.text()
    _press_calculate(session, "mouse")
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(_focused(window), text)  # the same value so far
    session.finish_job()
    assert results.result is not None
    assert not results.isHidden()
    assert _is_in_front(panel)
    assert window.statusBar().currentMessage().startswith("Gating system calculated.")
    QTest.keyClicks(_focused(window), "5")
    assert field.text() == f"{text}5"
    assert results.result is None


def test_shift_tab_brings_the_inputs_to_the_front(session: _Session) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    session.calculate()
    assert _is_in_front(results)
    # The main window follows QApplication.focusChanged, which Qt sends only for the active window.
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "a change of the focus needs an active window"
    results.scroll_area.setFocus()
    for _ in range(3):
        QTest.keyClick(_focused(window), Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyRelease(window, Qt.Key.Key_Shift)  # no modifier stays held
        assert panel.isAncestorOf(_focused(window))
        assert _is_in_front(panel)


def test_the_front_tab_takes_the_focus_of_the_covered_one(session: _Session) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    session.calculate()
    results.scroll_area.setFocus()
    panel.raise_()  # as a click on its tab does
    session.settle()
    assert _focused(window) is panel.scroll_area
    panel.gate_level.edit.setFocus()
    results.raise_()
    session.settle()
    QTest.keyClicks(_focused(window), "7")
    assert panel.gate_level.edit.text() == ""
    assert results.result is not None


@pytest.mark.parametrize("how", ["mouse", "keyboard"])
def test_a_floating_input_panel_keeps_the_focus_on_the_button(session: _Session, how: str) -> None:
    window = _start_with_empty_gate_level(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    session.settle()
    _press_calculate(session, how)
    session.finish_job()
    assert _is_in_front(window.gating_result_panel)
    assert _is_in_front(panel)
    assert _focused(panel) is panel.calculate_button
    QTest.keyClicks(_focused(panel), "7")
    assert panel.gate_level.edit.text() == ""


def test_a_floating_result_leaves_the_focus_in_the_visible_inputs(session: _Session) -> None:
    window = _start_with_empty_gate_level(session)
    panel, results = window.gating_input_panel, window.gating_result_panel
    results.setFloating(True)
    _press_calculate(session, "mouse")
    session.finish_job()
    assert _is_in_front(panel)
    assert _focused(window) is panel.calculate_button


@pytest.mark.parametrize("floating", [False, True])
@pytest.mark.parametrize("how", ["mouse", "menu"])
def test_after_an_error_the_focus_is_in_the_inputs(
    session: _Session, dialogs: _Dialogs, how: str, floating: bool
) -> None:
    window = session.start()
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load(flow_split=(0.25, 0.5))
    panel = window.gating_input_panel
    panel.setFloating(floating)
    session.settle()
    _press_calculate(session, how)
    session.finish_job()
    assert dialogs.errors
    assert _is_in_front(panel)
    expected = panel.calculate_button if how == "mouse" else panel.gate_level.edit
    assert _focused(panel.window()) is expected


def test_an_error_brings_the_inputs_back_to_the_front(session: _Session, dialogs: _Dialogs) -> None:
    window = session.start()
    session.new_project()
    session.load()
    session.calculate()
    panel, results = window.gating_input_panel, window.gating_result_panel
    session.load(flow_split=(0.25, 0.5))
    results.scroll_area.setFocus()
    assert _is_in_front(results)
    window.calculate_gating_action.trigger()
    session.finish_job()
    assert dialogs.errors
    assert _is_in_front(panel)
    assert _focused(window) is panel.calculate_button


def test_tab_goes_from_the_scroll_area_of_the_inputs_to_their_first_field(
    session: _Session,
) -> None:
    window = _start_with_empty_gate_level(session)
    panel = window.gating_input_panel
    panel.ingates.add_button.click()  # sets the Tab order of the panel again
    panel.scroll_area.setFocus()
    reached: list[QWidget] = []
    while _focused(window) is not panel.gate_level.edit:
        assert len(reached) < 10
        QTest.keyClick(_focused(window), Qt.Key.Key_Tab)
        reached.append(_focused(window))
        assert panel.isAncestorOf(reached[-1])
    assert panel.load_button in reached


# -- ingates in the 3D view ------------------------------------------------------------


@needs_3d
def test_the_rows_and_the_markers_stay_the_same(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load()
    session.settle()
    _fit_view(session)
    panel = window.gating_input_panel
    first, second = (ingate.point_m for ingate in _INPUTS.ingates)
    assert _markers(window) == {1: first, 2: second}

    panel.ingates.rows[0].area.edit.setText("3")
    panel.ingates.rows[1].area.edit.setText("4")
    panel.ingates.rows[0].point[2].edit.setText("50")
    assert _markers(window) == {1: (0.0, 0.05, 0.05), 2: second}

    # A row without a complete point keeps its number, and the next click fills it in.
    panel.ingates.rows[0].point[0].edit.setText("")
    assert _markers(window) == {2: second}
    panel.place_button.click()
    _click(window, _pixel(window, (0.08, 0.05, 0.1)))
    placed = panel.ingate_points_m[0]
    assert placed is not None
    assert placed == pytest.approx((0.08, 0.05, 0.1), abs=2e-3)
    assert _markers(window) == {1: placed, 2: second}
    assert panel.ingates.rows[0].area.edit.text() == "3"

    # Drag the marker of the first ingate.
    _drag(window, _pixel(window, placed), _pixel(window, (0.15, 0.05, 0.1)))
    moved = panel.ingate_points_m[0]
    assert moved is not None
    assert moved == pytest.approx((0.15, 0.05, 0.1), abs=2e-3)
    assert _markers(window) == {1: moved, 2: second}

    # Delete it: the second row moves up with its other inputs.
    view = window.plotter
    assert view is not None
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert panel.ingate_points_m == (second,)
    assert _markers(window) == {1: second}
    assert panel.ingates.rows[0].area.edit.text() == "4"
    assert panel.ingates.rows[0].heading.text() == "Ingate 1"


def _select_ingate(session: _Session, points_m: list[tuple[float, float, float]]) -> None:
    """Load ingates at ``points_m`` with the areas 1, 2, ... cm² and click on the third."""
    window = session.start(view_3d=True)
    session.new_project()
    window.gating_inputs_action.trigger()
    session.load(ingates=_ingates(points_m))
    session.settle()
    _fit_view(session)
    window.gating_input_panel.place_button.click()
    _click(window, _pixel(window, points_m[2]))


def _ingates(points_m: list[tuple[float, float, float]]) -> tuple[IngateInput, ...]:
    return tuple(IngateInput(point, area_m2=n * 1e-4) for n, point in enumerate(points_m, 1))


def _selected_point_m(window: MainWindow) -> tuple[float, float, float] | None:
    picker = window._gating.picker
    assert picker is not None
    index = picker.selected_index
    return None if index is None else picker.points_m[index]


def _press_delete(window: MainWindow) -> None:
    assert window.plotter is not None
    QTest.keyClick(window.plotter, Qt.Key.Key_Delete)


@needs_3d
def test_delete_removes_the_clicked_ingate_after_a_row_above_it_was_removed(
    session: _Session,
) -> None:
    left, right = (ingate.point_m for ingate in _INPUTS.ingates)
    clicked, other = (0.12, 0.05, 0.1), (0.05, 0.05, 0.1)
    _select_ingate(session, [left, right, clicked, other])
    window = session.window
    panel = window.gating_input_panel
    assert _selected_point_m(window) == clicked

    panel.ingates.rows[0].remove_button.click()
    assert _selected_point_m(window) == clicked
    _press_delete(window)
    assert panel.ingate_points_m == (right, other)
    assert [row.area.edit.text() for row in panel.ingates.rows] == ["2", "4"]


@needs_3d
def test_delete_removes_none_of_two_ingates_at_the_same_point_after_a_row_was_removed(
    session: _Session,
) -> None:
    left, right = (ingate.point_m for ingate in _INPUTS.ingates)
    clicked = (0.12, 0.05, 0.1)
    _select_ingate(session, [left, right, clicked, clicked])
    window = session.window
    panel = window.gating_input_panel
    assert _selected_point_m(window) == clicked

    panel.ingates.rows[0].remove_button.click()
    assert _selected_point_m(window) is None
    _press_delete(window)
    assert [row.area.edit.text() for row in panel.ingates.rows] == ["2", "3", "4"]


@needs_3d
def test_a_file_with_other_ingates_ends_the_selection(session: _Session) -> None:
    left, right = (ingate.point_m for ingate in _INPUTS.ingates)
    _select_ingate(session, [left, right, (0.12, 0.05, 0.1)])
    window = session.window
    assert _selected_point_m(window) == (0.12, 0.05, 0.1)

    others = [(0.02, 0.05, 0.1), (0.05, 0.05, 0.1), (0.08, 0.05, 0.1)]
    session.load(ingates=_ingates(others))
    assert _selected_point_m(window) is None
    _press_delete(window)
    assert window.gating_input_panel.ingate_points_m == tuple(others)


@needs_3d
@pytest.mark.parametrize("job", ["save", "analysis", "gating calculation"])
def test_a_drag_during_which_a_job_ends_puts_the_released_point_into_the_row(
    session: _Session, job: str
) -> None:
    left, right = (ingate.point_m for ingate in _INPUTS.ingates)
    start, half_way, target = (0.12, 0.05, 0.1), (0.09, 0.05, 0.1), (0.05, 0.05, 0.1)
    _select_ingate(session, [left, right, start])
    window = session.window
    panel = window.gating_input_panel
    jobs: dict[str, Callable[[], object]] = {
        "save": window.save_current_project,
        "analysis": window.start_analysis,
        "gating calculation": panel.calculate_button.click,
    }

    jobs[job]()
    assert window.is_busy
    _press(window, _pixel(window, start))
    _move(window, _pixel(window, half_way))
    dragged = _markers(window)
    assert dragged[3] == pytest.approx(half_way, abs=2e-3)
    assert window.is_busy, "the job must end during the drag"
    session.finish_job()
    assert _markers(window) == dragged
    assert panel.ingate_points_m == (left, right, start)

    _fit_view(session)  # the result panel of the calculation may have changed the size
    end = _pixel(window, target)
    _move(window, end)
    _release(window, end)
    moved = panel.ingate_points_m[2]
    assert moved is not None
    assert moved == pytest.approx(target, abs=2e-3)
    assert _markers(window) == {1: left, 2: right, 3: moved}


@needs_3d
@pytest.mark.parametrize("change", ["row removed", "file loaded", "another model"])
def test_a_change_of_the_rows_ends_a_drag_and_leaves_no_marker_without_a_row(
    session: _Session, dialogs: _Dialogs, change: str
) -> None:
    left, right = (ingate.point_m for ingate in _INPUTS.ingates)
    start = (0.12, 0.05, 0.1)
    _select_ingate(session, [left, right, start])
    window = session.window
    panel = window.gating_input_panel
    _press(window, _pixel(window, start))
    _move(window, _pixel(window, (0.09, 0.05, 0.1)))
    assert _markers(window)[3] != start

    if change == "row removed":
        panel.ingates.rows[0].remove_button.click()
        expected: tuple[object, ...] = (right, start)
    elif change == "file loaded":
        dialogs.answers = [QMessageBox.StandardButton.Discard]
        session.load(ingates=_INPUTS.ingates)
        expected = (left, right)
    else:
        dialogs.answers = [QMessageBox.StandardButton.Discard]
        session.new_project("other")
        expected = (None,)
    end = _pixel(window, (0.05, 0.05, 0.1))
    _move(window, end)
    _release(window, end)
    assert panel.ingate_points_m == expected
    points = enumerate(expected, start=1)
    assert _markers(window) == {number: point for number, point in points if point is not None}


@needs_3d
def test_deleting_the_only_marker_leaves_an_empty_row(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project()
    session.load(ingates=_INPUTS.ingates[:1])
    picker = window._gating.picker
    assert picker is not None
    picker.delete_point(0)
    assert window.gating_input_panel.ingate_points_m == (None,)
    assert _markers(window) == {}


@needs_3d
def test_placing_ends_with_the_panel_and_with_the_model(session: _Session) -> None:
    window = session.start(view_3d=True)
    panel = window.gating_input_panel
    assert panel.place_button.isHidden(), "the demo solid is no casting"
    session.new_project()
    window.gating_inputs_action.trigger()
    panel.place_button.click()
    assert panel.place_button.isChecked()
    panel.close()
    session.settle()
    assert not panel.place_button.isChecked()
    picker = window._gating.picker
    assert picker is not None
    assert not picker.is_active

    window.gating_inputs_action.trigger()
    panel.place_button.click()
    session.new_project("second")
    assert picker.is_removed
    assert not panel.place_button.isChecked()
    assert _markers(window) == {}
    panel.place_button.click()
    assert panel.place_button.isChecked()


@needs_3d
def test_placing_goes_on_in_an_undocked_panel(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project()
    window.gating_inputs_action.trigger()
    panel = window.gating_input_panel
    panel.place_button.click()
    panel.setFloating(True)
    session.settle()
    assert panel.isFloating()
    assert panel.place_button.isChecked()
    picker = window._gating.picker
    assert picker is not None
    assert picker.is_active


def _start_placing(session: _Session, language: str = "en") -> MainWindow:
    """Start placing with the keyboard in a project with two ingates."""
    window = session.start(language=language, view_3d=True)
    session.new_project()
    session.load(ingates=_ingates([(0.0, 0.05, 0.05), (0.2, 0.05, 0.05)]))
    window.gating_inputs_action.trigger()
    session.settle()
    button = window.gating_input_panel.place_button
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert button.isChecked()
    assert _focused(window) is window.plotter
    return window


def _press_escape(session: _Session) -> None:
    QTest.keyClick(_focused(session.window), Qt.Key.Key_Escape)
    session.settle()
    assert not session.window.gating_input_panel.place_button.isChecked()


@needs_3d
@pytest.mark.parametrize("language", ["en", "pl"])
def test_esc_gives_the_focus_back_to_the_button_that_started_the_placing(
    session: _Session, language: str
) -> None:
    window = _start_placing(session, language)
    panel = window.gating_input_panel
    _press_escape(session)
    assert _focused(window) is panel.place_button
    assert not panel.place_button.visibleRegion().isEmpty()
    QTest.keyClick(_focused(window), Qt.Key.Key_Space)
    assert panel.place_button.isChecked(), "the next Space starts the placing again"


@needs_3d
def test_esc_brings_the_button_back_into_view(session: _Session) -> None:
    window = _start_placing(session)
    panel = window.gating_input_panel
    bar = panel.scroll_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert panel.place_button.visibleRegion().isEmpty()
    _press_escape(session)
    assert _focused(window) is panel.place_button
    assert not panel.place_button.visibleRegion().isEmpty()


@needs_3d
def test_esc_leaves_the_focus_in_the_3d_view_when_the_panel_is_behind_another_tab(
    session: _Session,
) -> None:
    window = _start_placing(session)
    window.model_panel.raise_()
    session.settle()
    assert not _is_in_front(window.gating_input_panel)
    assert window.gating_input_panel.place_button.isChecked()
    _press_escape(session)
    assert _focused(window) is window.plotter
    assert not _is_in_front(window.gating_input_panel)


@needs_3d
def test_esc_leaves_the_focus_in_a_field_entered_during_the_placing(session: _Session) -> None:
    window = _start_placing(session)
    field = window.gating_input_panel.manual_time.edit
    field.setFocus()
    _press_escape(session)
    assert _focused(window) is field


@needs_3d
def test_esc_leaves_the_focus_in_a_field_of_a_floating_panel(session: _Session) -> None:
    window = _start_placing(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    session.settle()
    panel.activateWindow()
    field = panel.manual_time.edit
    field.setFocus()
    session.settle()
    if not panel.isActiveWindow():
        pytest.skip("the platform did not activate the floating panel")
    QTest.keyClick(field, Qt.Key.Key_Escape)
    session.settle()
    assert not panel.place_button.isChecked()
    assert _focused(panel) is field


@needs_3d
def test_esc_in_the_3d_view_goes_back_to_a_floating_panel(session: _Session) -> None:
    window = _start_placing(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    session.settle()
    window.activateWindow()
    session.settle()
    if not window.isActiveWindow():
        pytest.skip("the platform did not activate the main window")
    _press_escape(session)
    assert _focused(panel) is panel.place_button
    assert panel.isActiveWindow()


@needs_3d
def test_esc_in_another_floating_panel_does_not_activate_the_inputs(session: _Session) -> None:
    window = _start_placing(session)
    panel, other = window.gating_input_panel, window.model_panel
    panel.setFloating(True)
    other.setFloating(True)
    session.settle()
    other.activateWindow()
    session.settle()
    if not other.isActiveWindow():
        pytest.skip("the platform did not activate the floating panel")
    QTest.keyClick(other, Qt.Key.Key_Escape)
    session.settle()
    assert not panel.place_button.isChecked()
    assert other.isActiveWindow()
    assert _focused(window) is window.plotter


@needs_3d
def test_another_model_does_not_activate_a_floating_input_panel(session: _Session) -> None:
    window = _start_placing(session)
    panel = window.gating_input_panel
    panel.setFloating(True)
    session.settle()
    window.activateWindow()
    session.settle()
    if not window.isActiveWindow():
        pytest.skip("the platform did not activate the main window")
    session.new_project("second")
    assert not panel.place_button.isChecked()
    assert window.isActiveWindow()
    assert _focused(window) is window.plotter


@needs_3d
@pytest.mark.parametrize("end", ["button", "panel", "model"])
def test_placing_that_ends_without_esc_moves_no_focus(session: _Session, end: str) -> None:
    window = _start_placing(session)
    panel = window.gating_input_panel
    if end == "button":
        panel.place_button.click()  # leaves the focus in the view, as a click does on macOS
    elif end == "panel":
        panel.close()
    else:
        session.new_project("second")
    session.settle()
    assert not panel.place_button.isChecked()
    assert _focused(window) is window.plotter


@needs_3d
def test_no_input_can_be_entered_while_another_casting_loads(session: _Session) -> None:
    window = session.start(view_3d=True)
    session.new_project("second")
    session.new_project("first")
    assert window.save_current_project()
    session.finish_job()
    window.gating_inputs_action.trigger()
    panel = window.gating_input_panel
    panel.place_button.click()
    assert window.open_recent_project(session.folder / "second.mrcast")
    assert not panel.metal_level.edit.isEnabled()
    assert not panel.load_button.isEnabled()
    picker = window._gating.picker
    assert picker is not None
    assert not picker.is_active
    assert panel.place_button.isHidden()
    session.finish_job()
    assert panel.metal_level.edit.isEnabled()
    assert not panel.place_button.isHidden()

    assert window.save_current_project()
    assert panel.metal_level.edit.isEnabled(), "a save keeps the casting"
    session.finish_job()


@needs_3d
def test_closing_the_window_removes_the_markers(session: _Session) -> None:
    window = session.start(view_3d=True)
    assert window.load_model(session.model, "mm")
    session.finish_job()
    session.load()
    picker = window._gating.picker
    assert picker is not None
    assert window.close()
    assert picker.is_removed
    assert window._gating.picker is None


def test_without_a_3d_view_no_ingate_can_be_placed_in_it(session: _Session) -> None:
    window = session.start()
    session.new_project()
    window.gating_inputs_action.trigger()
    assert window.gating_input_panel.place_button.isHidden()
    session.load()
    session.calculate()
    _assert_same(_shown(session), _expected(session, _INPUTS))


@needs_3d
def test_save_as_keeps_the_inputs_and_the_markers_of_the_same_model(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start(view_3d=True)
    assert window.load_model(session.model, "mm")
    session.finish_job()
    session.load()
    window.gating_input_panel.gating_mass.edit.setText("6")
    assert window.save_project_as(session.folder / "saved.mrcast")
    session.finish_job()
    assert window.loaded_project is not None
    assert window.gating_input_panel.gating_mass.edit.text() == "6"
    assert _markers(window) == {
        number: ingate.point_m for number, ingate in enumerate(_INPUTS.ingates, start=1)
    }
    assert not dialogs.questions


@pytest.mark.parametrize(
    ("language", "distances"),
    [
        ("en", "Distances: ingate 1: 250 mm; ingate 2: 0.5 mm; ingate 3: 5000 mm."),
        (
            "pl",
            "Odległości: wlew doprowadzający 1: 250 mm; wlew doprowadzający 2: 0,5 mm; "
            "wlew doprowadzający 3: 5000 mm.",
        ),
    ],
)
def test_the_distance_to_the_casting_is_shown(
    session: _Session, language: str, distances: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    # Points 0.25 m, 0.5 mm and 5 m beside the casting.
    points = ((-0.25, 0.05, 0.0), (0.2005, 0.05, 0.0), (5.2, 0.05, 0.0))
    session.load(ingates=tuple(IngateInput(point) for point in points))
    session.calculate()
    assert distances in window.gating_result_panel.note_label.text()


# -- volumes of the risers -------------------------------------------------------------

_BODY_M3 = math.pi * 128e-6
"""The body of the test risers by hand: pi/4 * 8 cm * 8 cm * 8 cm = 128 pi cm3."""
_NECK_M3 = math.pi * 8e-6
"""Their neck: pi/4 * 4 cm * 4 cm * 2 cm = 8 pi cm3."""
_FILL_TEXTS = {
    "en": {
        "button": "Fill in from the panel Risers",
        "empty": "There is no riser in the panel Risers.",
        "incomplete": "The list in the panel Risers is not complete. Risers: 3. Risers with a "
        "missing or wrong value: 3.",
        "unchanged": "No volume was filled in, and the inputs here did not change.",
        "question": "The section Risers has volumes already. Do you want to replace them with "
        "those of the panel Risers?",
        "note": "The volumes were taken from an earlier list: the panel Risers has changed since. "
        "They stay as they are until you fill them in again.",
    },
    "pl": {
        "button": "Wypełnij z panelu Nadlewy",
        "empty": "W panelu Nadlewy nie ma żadnego nadlewu.",
        "incomplete": "Lista w panelu Nadlewy nie jest kompletna. Liczba nadlewów: 3. Nadlewy z "
        "brakującą lub błędną wartością: 3.",
        "unchanged": "Nie wypełniono żadnej objętości, a dane w tym panelu się nie zmieniły.",
        "question": "Sekcja Nadlewy zawiera już objętości. Czy zastąpić je objętościami z panelu "
        "Nadlewy?",
        "note": "Objętości pochodzą z wcześniejszej listy: panel Nadlewy zmienił się od tego "
        "czasu. Pozostaną bez zmian, dopóki nie wypełnisz ich ponownie.",
    },
}


def _add_riser(window: MainWindow, *, neck: bool) -> None:
    panel = window.riser_panel
    panel.add_button.click()
    form = panel.forms[-1]
    form.kind.set_choice("open")
    texts = {form.body_d: "80", form.body_h: "80"}
    texts |= dict(zip(form.base, ("100", "50", "100"), strict=True))
    if neck:
        texts |= {form.neck_d: "40", form.neck_h: "20"}
    for entry, text in texts.items():
        entry.edit.setText(text)
    assert panel.is_complete


def _riser_volumes(window: MainWindow) -> list[float | None]:
    return [row.volume.value for row in window.gating_input_panel.risers.rows]


def test_the_risers_of_the_list_change_the_yield_as_typed_volumes_do(session: _Session) -> None:
    window = session.start()
    session.new_project()
    session.load()
    panel = window.gating_input_panel
    session.calculate()
    without = window.gating_result_panel.result
    assert without is not None

    _add_riser(window, neck=False)
    _add_riser(window, neck=True)
    session.settle()
    assert _riser_volumes(window) == []  # nothing without the click
    assert window.gating_result_panel.result is without
    panel.fill_risers_button.click()
    volumes_m3 = _riser_volumes(window)
    assert volumes_m3 == pytest.approx([_BODY_M3, _BODY_M3 + _NECK_M3], rel=1e-12)
    assert window.gating_result_panel.result is None  # it was for other inputs
    session.calculate()
    filled = window.gating_result_panel.result
    assert filled is not None
    # Solid masses by hand: the casting is 0.002 m3 * 8000 kg/m3, the gating system 5 kg.
    poured_kg = 16.0 + 5.0 + 8000.0 * (2 * _BODY_M3 + _NECK_M3)
    assert filled.value.masses.yield_fraction == pytest.approx(16.0 / poured_kg, rel=1e-9)
    assert without.value.masses.yield_fraction == pytest.approx(16.0 / 21.0, rel=1e-9)

    texts = [row.volume.edit.text() for row in panel.risers.rows]
    panel.clear()  # no question about the volumes that are in no file
    session.load()
    for row_text in texts:
        panel.risers.add_button.click()
        QTest.keyClicks(panel.risers.rows[-1].volume.edit, row_text)
    session.calculate()
    typed = window.gating_result_panel.result
    assert typed is not None
    assert typed.value.masses.yield_fraction == pytest.approx(
        filled.value.masses.yield_fraction, rel=1e-12
    )


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_volumes_are_filled_in_only_from_a_complete_list_and_after_a_question(
    session: _Session, dialogs: _Dialogs, language: str
) -> None:
    window = session.start(language=language)
    session.new_project()
    texts = _FILL_TEXTS[language]
    panel, risers = window.gating_input_panel, window.riser_panel
    button = panel.fill_risers_button
    assert button.text() == texts["button"]
    panel.risers.add_button.click()
    panel.risers.rows[0].volume.edit.setText("300")

    button.click()
    assert dialogs.errors.pop() == f"{texts['empty']}\n\n{texts['unchanged']}"
    _add_riser(window, neck=False)
    _add_riser(window, neck=True)
    risers.add_button.click()
    button.click()
    assert dialogs.errors.pop() == f"{texts['incomplete']}\n\n{texts['unchanged']}"
    risers.delete_riser(2)
    assert dialogs.questions == []
    dialogs.answers = [QMessageBox.StandardButton.No]
    button.click()
    assert dialogs.questions == [texts["question"]]
    assert _riser_volumes(window) == pytest.approx([0.0003])

    dialogs.answers = [QMessageBox.StandardButton.Yes]
    button.click()
    volumes_m3 = _riser_volumes(window)
    assert volumes_m3 == pytest.approx([_BODY_M3, _BODY_M3 + _NECK_M3], rel=1e-12)
    assert panel.riser_list_label.isHidden()
    risers.forms[0].body_h.edit.setText("160")
    assert panel.riser_list_label.text() == texts["note"]
    assert not panel.riser_list_label.isHidden()
    assert _riser_volumes(window) == volumes_m3

    dialogs.answers = [QMessageBox.StandardButton.Yes]
    button.click()
    assert _riser_volumes(window) == pytest.approx([2 * _BODY_M3, _BODY_M3 + _NECK_M3], rel=1e-12)
    assert panel.riser_list_label.isHidden()
    button.click()  # the same volumes: nothing to ask
    assert len(dialogs.questions) == 3
    assert not dialogs.errors


def test_a_list_that_goes_while_the_question_is_open_fills_nothing(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = session.start()
    session.new_project()
    panel = window.gating_input_panel
    panel.risers.add_button.click()
    panel.risers.rows[0].volume.edit.setText("300")
    _add_riser(window, neck=False)

    def another_casting(*_args: Any) -> QMessageBox.StandardButton:
        window.riser_panel.clear()
        panel.clear()
        return QMessageBox.StandardButton.Yes

    with monkeypatch.context() as patched:
        patched.setattr(QMessageBox, "question", another_casting)
        panel.fill_risers_button.click()
    assert _riser_volumes(window) == []


# -- unsaved inputs --------------------------------------------------------------------


def test_opening_another_project_asks_about_the_inputs_first(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project("second")
    session.new_project("first")
    assert window.save_current_project()
    session.finish_job()
    panel = window.gating_input_panel
    panel.metal_level.edit.setText("200")
    second = session.folder / "second.mrcast"

    dialogs.answers = [QMessageBox.StandardButton.Cancel]
    assert not window.open_recent_project(second)
    assert not window.is_busy
    assert panel.metal_level.edit.text() == "200"

    dialogs.answers = [QMessageBox.StandardButton.Discard]
    assert window.open_recent_project(second)
    assert panel.metal_level.edit.text() == "200", "the project is not open yet"
    session.finish_job()
    assert window.project_path == second
    assert panel.metal_level.is_blank
    assert all(question.startswith("The gating inputs") for question in dialogs.questions)
    assert len(dialogs.questions) == 2


def test_inputs_can_be_saved_on_the_way_out(session: _Session, dialogs: _Dialogs) -> None:
    window = session.start()
    session.new_project()
    assert window.save_current_project()
    session.finish_job()
    session.load()
    window.gating_input_panel.gating_mass.edit.setText("6")
    saved = session.folder / "saved.toml"
    dialogs.save_to = str(saved)
    dialogs.answers = [QMessageBox.StandardButton.Save]
    window.quit_action.trigger()
    assert not window.isVisible()
    assert read_gating_input_file(saved).gating_mass_kg == 6.0


def test_closing_after_saving_the_project_asks_about_the_inputs_once(
    session: _Session, dialogs: _Dialogs
) -> None:
    window = session.start()
    session.new_project()  # its mold top is not saved
    window.gating_input_panel.metal_level.edit.setText("200")
    dialogs.answers = [QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Discard]
    assert not window.close()
    session.finish_job()
    assert not window.isVisible()
    assert len(dialogs.questions) == 2


def test_inputs_and_result_are_not_stored_in_the_project(session: _Session) -> None:
    window = session.start()
    session.new_project()
    assert window.save_current_project()
    session.finish_job()
    session.load()
    session.calculate()
    assert not window.is_modified
    assert "Not stored in the project" in window.gating_input_panel.stored_label.text()
    assert "Not stored in the project" in window.gating_result_panel.stored_label.text()


# -- language --------------------------------------------------------------------------


def test_the_language_changes_while_both_panels_show_data(session: _Session) -> None:
    window = session.start()
    session.new_project()
    window.set_parting_plane(0.0125)
    session.load(
        gate_level_m=None, filters=FilterInput(count=1, filter_to_choke_ratio=SourcedValue(4.5, ()))
    )
    session.calculate()
    panel, results = window.gating_input_panel, window.gating_result_panel
    before = results.result
    assert before is not None
    english = (results.note_label.text(), results.warnings_label.full_text())

    window.set_language("pl")
    session.settle()
    assert results.result is before, "the inputs did not change"
    assert panel.windowTitle() == "Dane układu wlewowego"
    assert panel.calculate_button.text() == "Oblicz"
    assert window.gating_inputs_action.text() == "&Dane układu wlewowego"
    assert "12,5 mm" in panel.gate_level_note.text()
    assert panel.filter_ratio.number.edit.text() == "4,5"
    assert results.note_label.text().startswith("Poziom odniesienia wlewów doprowadzających")
    assert "Podano bez źródła" in results.warnings_label.full_text()

    window.set_language("en")
    session.settle()
    assert results.result is before
    assert (results.note_label.text(), results.warnings_label.full_text()) == english


# -- foundry profile -------------------------------------------------------------------


def test_the_values_of_the_foundry_profile_are_offered_and_calculated(session: _Session) -> None:
    window = session.start()
    session.new_project()
    panel = window.gating_input_panel
    session.load()
    assert panel.profile_label.full_text().startswith("No foundry profile is loaded")

    # The profile alone, then the alloy of the project: both reach the panel at once.
    window.set_profile_dir(_PROFILE_A)
    assert "Alloy: not chosen" in panel.profile_label.full_text()
    assert not panel.loss_offer.offer.candidates
    check = window._profile_check
    assert check is not None
    assert check.profile is not None
    assert window.set_alloy(require_alloy(check.profile.materials, "fictitious_steel_a"))
    # The box has 0.002 m3: 16 kg of the solid metal, and 5 kg are in the gating system.
    assert "Casting mass: 16 kg\nGross poured mass: 21 kg" in panel.profile_label.full_text()
    assert panel.inputs() == _INPUTS

    session.calculate()
    assert _shown(session) is not None
    (loss,) = panel.loss_offer.offer.candidates
    panel.loss_offer.choose(loss.id)
    assert _shown(session) is not None
    panel.loss_offer.button.click()
    assert _shown(session) is None  # the result of the other loss coefficient is gone
    inputs = panel.inputs()
    assert isinstance(loss.value, LossCoefficientInput)
    assert inputs == dataclasses.replace(_INPUTS, loss_coefficient=loss.value)
    session.calculate()
    assert inputs is not None
    _assert_same(_shown(session), _expected(session, inputs))

    window.forget_profile_dir()
    assert panel.profile_label.full_text().startswith("No foundry profile is loaded")
    assert panel.inputs() == inputs
    assert _shown(session) is not None


def _write_revision_3(profile: Path) -> None:
    """Make a draft revision 3 of the FICTITIOUS profile, with another loss coefficient."""
    for name, old, new in (
        ("profile.toml", 'revision = 2\nstatus = "released"', 'revision = 3\nstatus = "draft"'),
        ("process/loss_coefficient.toml", "value = 0.111", "value = 0.177"),
    ):
        path = profile / name
        text = path.read_text("utf-8")
        assert text.count(old) == 1
        path.write_text(text.replace(old, new), "utf-8")


@pytest.mark.parametrize("menu", ["Analysis", "View"])
@pytest.mark.parametrize("was_open", [False, True])
def test_the_menu_offers_the_values_of_a_profile_changed_meanwhile(
    session: _Session, menu: str, was_open: bool
) -> None:
    profile = shutil.copytree(_PROFILE_A, session.folder / "profile")
    window = session.start()
    session.new_project()
    panel = window.gating_input_panel
    session.load()
    window.set_profile_dir(profile)
    check = window._profile_check
    assert check is not None
    assert check.profile is not None
    assert window.set_alloy(require_alloy(check.profile.materials, "fictitious_steel_a"))
    if was_open and menu == "Analysis":
        window.gating_inputs_action.trigger()

    def offered() -> LossCoefficientInput:
        (loss,) = panel.loss_offer.offer.candidates
        assert isinstance(loss.value, LossCoefficientInput)
        return loss.value

    (loss,) = panel.loss_offer.offer.candidates
    panel.loss_offer.choose(loss.id)
    panel.loss_offer.button.click()
    inputs = panel.inputs()
    assert inputs is not None
    assert inputs.loss_coefficient.value == 0.111
    session.calculate()
    _write_revision_3(profile)

    def open_panel() -> None:
        if menu == "Analysis":
            window.gating_inputs_action.trigger()
            return
        if not panel.isHidden():
            panel.toggleViewAction().trigger()
        panel.toggleViewAction().trigger()

    open_panel()

    assert not panel.isHidden()
    assert "(r3), not released" in window.profile_label.accessibleDescription()
    assert offered().value == 0.177
    assert all("@r3#" in key for key in offered().source_keys)
    assert panel.inputs() == inputs  # what is in the fields stays, with the key of its revision
    assert any("@r2#" in key for key in inputs.loss_coefficient.source_keys)
    assert _shown(session) is not None

    (profile / "profile.toml").write_text("damaged", "utf-8")
    open_panel()
    assert "cannot be loaded" in window.profile_label.accessibleDescription()
    assert panel.inputs() == inputs

    shutil.rmtree(profile)
    open_panel()
    assert "directory not found" in window.profile_label.accessibleDescription()
    assert panel.inputs() == inputs
    assert _shown(session) is not None


def test_the_mass_of_an_unreliable_volume_is_not_known(session: _Session) -> None:
    overlapping = trimesh.util.concatenate(
        trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]]),
        trimesh.creation.box(bounds=[[50.0, 20.0, 20.0], [250.0, 80.0, 80.0]]),
    )
    assert isinstance(overlapping, trimesh.Trimesh)
    overlapping.export(session.model, file_type="stl")
    window = session.start()
    session.new_project()
    session.load()
    window.set_profile_dir(_PROFILE_A)
    text = window.gating_input_panel.profile_label.full_text()
    assert "Casting mass: not known yet" in text
