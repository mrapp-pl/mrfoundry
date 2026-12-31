"""Placing the parts of the gating system with the mouse (needs Qt).

The clicks and drags are real Qt mouse events on a shown 3D view, so most of these tests need a VTK
OpenGL context and are skipped on the Windows CI runners, as test_ingate_picking.py. The expected
places come from the camera math of this file, not from VTK's picker. Every size is a test value
that is easy to follow, not an engineering value.
"""

import math
import os
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app import main_window_mold
from mrfoundry.app.gating_part_form import PartForm
from mrfoundry.app.gating_part_picking import GatingPartPicker
from mrfoundry.app.gating_part_record import PartKind
from mrfoundry.app.gating_parts_file import read_gating_parts_file
from mrfoundry.app.gating_parts_panel import PartMark
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.thermocouple_picking import ThermocouplePicker
from mrfoundry.project import MoldOrientation

pytestmark = pytest.mark.gui

needs_3d = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)

_BUTTONS = QMessageBox.StandardButton
_JOB_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 20
_NEAR_M = 4e-3
"""What two to three pixels cover: one is 0.92 mm across the line of sight, and up to twice that on
a surface that these views show at an angle."""
_EXACT_M = 1e-7
"""The points of a surface or a plane lie on it but for rounding."""

type Point = tuple[float, float, float]

_UP: Point = (0.0, 0.0, 1.0)
_TILTED: Point = (0.36, 0.48, 0.8)
_UPS = pytest.mark.parametrize("up", [_UP, _TILTED], ids=["along an axis", "tilted"])

# Places on the top face of the box of 200 x 100 x 100 mm, which the isometric view shows.
_LEFT: Point = (0.05, 0.05, 0.1)
_MIDDLE: Point = (0.1, 0.05, 0.1)
_START: Point = (0.03, 0.18, 0.05)
"""Where the runner of these tests starts: beside the box, on the side that the view shows."""
_LENGTH_M = 0.16
_HEIGHT_M = 0.02
_WIDTH_M = 0.03
_BESIDE = QPoint(3, 3)
"""Neither the casting nor a part is there."""


class _Session:
    """One window on settings of its own, with a box to open and dialogs that answer."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.answers: list[QMessageBox.StandardButton] = []
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: self.answers.pop(0))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: ("", ""))
        self.settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.model = folder / "box.stl"
        box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
        box.export(self.model, file_type="stl")
        self.window: MainWindow

    def start(
        self, *kinds: PartKind, up: Point = _UP, runner: bool = False, view_3d: bool = True
    ) -> MainWindow:
        """Show a window with a project of the box and new parts of ``kinds`` in the panel.

        With ``runner`` a complete runner is drawn. The view shows it and the box.
        """
        self.window = create_main_window(self.app, self.settings, language="en", view_3d=view_3d)
        self.window.show()
        self.window.activateWindow()
        self.new_project("first", up)
        self.window.gating_parts_action.trigger()
        if runner:
            self.window.gating_parts_panel.add_part(PartKind.RUNNER)
            _complete_runner(self.window, up)
        self.settle()
        if view_3d:
            self.fit_view()
        for kind in kinds:
            self.window.gating_parts_panel.add_part(kind)
        self.settle()
        return self.window

    def new_project(self, name: str, up: Point = _UP) -> None:
        assert self.window.create_project(self.model, "mm", self.folder / f"{name}.mrcast")
        self.finish_job()
        assert self.window.set_mold_top("+z")
        if up != _UP:
            # As in a project of `mrf set-mold`: the window itself offers the six axes only.
            tilted = MoldOrientation(up=up)
            main_window_mold._store_casting_model(self.window, mold_orientation=tilted)
            self.window._update_actions()
        self.settle()

    def fit_view(self) -> None:
        view = self.window.plotter
        assert view is not None
        if not view.isValid():
            # Without an OpenGL context (offscreen) Qt does not pass the size of the view on.
            assert view.render_window is not None
            view.render_window.SetSize(view.width(), view.height())
        self.window.reset_view()
        # Room around the box for the parts that are not there yet.
        view.renderer.GetActiveCamera().Zoom(0.6)
        view.renderer.ResetCameraClippingRange()
        view.render()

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
    started.window.gating_parts_panel.clear()
    started.window.riser_panel.clear()
    started.answers = [_BUTTONS.Discard]
    dispose_window(qapp, started.window)


def _view(window: MainWindow) -> Any:
    assert window.plotter is not None
    return window.plotter


def _pixel(window: MainWindow, point_m: Point) -> QPoint:
    """Return where the camera shows ``point_m``, in widget coordinates."""
    view = _view(window)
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


def _click(window: MainWindow, at: QPoint) -> None:
    QTest.mouseClick(_view(window), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _press(window: MainWindow, at: QPoint) -> None:
    QTest.mousePress(_view(window), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _move(window: MainWindow, to: QPoint) -> None:
    """Move the mouse with the left button held."""
    view = _view(window)
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(to),
        QPointF(view.mapToGlobal(to)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, event)


def _release(window: MainWindow, at: QPoint) -> None:
    QTest.mouseRelease(_view(window), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _drag(window: MainWindow, start: QPoint, end: QPoint) -> None:
    _press(window, start)
    _move(window, end)
    _release(window, end)


def _escape(window: MainWindow) -> None:
    # Shortcuts work only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(window)
    QTest.keyClick(_view(window), Qt.Key.Key_Escape)


def _camera(window: MainWindow) -> list[tuple[float, ...]]:
    camera = _view(window).renderer.GetActiveCamera()
    return [camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()]


def _line_point(up: Point, along_m: float, *, side_m: float = 0.0, up_m: float = 0.0) -> Point:
    """A point of the runner of these tests, from the start of its line."""
    normal = np.array(up)
    along = np.cross((0.0, 1.0, 0.0), normal)
    along /= np.linalg.norm(along)
    side = np.cross(normal, along)
    x, y, z = (np.array(_START) + along_m * along + side_m * side + up_m * normal).tolist()
    return x, y, z


def _along(point_m: Sequence[float], up: Point) -> float:
    return float(np.dot(point_m, up))


def _type(form: PartForm, name: str, *values: float) -> None:
    """Type numbers as the user does: in mm and degrees."""
    for entry, value in zip(form.fields[name], values, strict=True):
        entry.edit.setText(f"{value:.12g}")


def _type_point(form: PartForm, name: str, point_m: Point) -> None:
    _type(form, name, *(1000 * value_m for value_m in point_m))


def _complete_runner(window: MainWindow, up: Point) -> None:
    form = _form(window, PartKind.RUNNER)
    _type(form, "width_m", 1000 * _WIDTH_M)
    _type(form, "height_m", 1000 * _HEIGHT_M)
    _type(form, "draft_angle_rad", 0)
    for name, along_m in (("points_m[0]", 0.0), ("points_m[1]", _LENGTH_M)):
        form.set_vector(name, _line_point(up, along_m), ".")
    assert window.gating_parts_panel.is_complete


def _form(window: MainWindow, kind: PartKind, number: int = 1) -> PartForm:
    return window.gating_parts_panel.forms_of(kind)[number - 1]


def _point(window: MainWindow, kind: PartKind, name: str) -> Point:
    point_m = _form(window, kind).point_m(name)
    assert point_m is not None
    return point_m


def _place(window: MainWindow, kind: PartKind) -> PartForm:
    form = _form(window, kind)
    form.place_button.click()
    assert _is_placing(window) == form.place_button.isChecked()
    return form


def _is_placing(window: MainWindow) -> bool:
    picker = window._gating_part_picker
    return picker is not None and picker.is_active


def _picker(window: MainWindow) -> GatingPartPicker:
    picker = window._gating_part_picker
    assert picker is not None
    return picker


def _marks(window: MainWindow) -> list[PartMark]:
    """The marks that the 3D view shows, each at its point."""
    picker = window._gating_part_picker
    if picker is None:
        return []
    present = _view(window).renderer.GetViewProps()
    for mark, actor in picker.marks.items():
        assert present.IsItemPresent(actor)
        assert actor.GetPosition() == mark.point_m
    return [mark for mark, actor in picker.marks.items() if actor.GetVisibility()]


# -- clicks and drags --------------------------------------------------------------------


@needs_3d
@_UPS
def test_an_ingate_gets_a_point_on_the_casting_and_one_on_the_runner(
    session: _Session, up: Point
) -> None:
    window = session.start(PartKind.INGATE, up=up, runner=True)
    before = _camera(window)
    form = _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    on_casting = _point(window, PartKind.INGATE, "casting_point_m")
    assert on_casting == pytest.approx(_MIDDLE, abs=_NEAR_M)
    assert on_casting[2] == pytest.approx(0.1, abs=_EXACT_M)
    assert form.point_m("runner_point_m") is None

    top = _line_point(up, 0.05, up_m=_HEIGHT_M)
    _click(window, _pixel(window, top))
    on_runner = _point(window, PartKind.INGATE, "runner_point_m")
    assert on_runner == pytest.approx(top, abs=_NEAR_M)
    assert _along(on_runner, up) == pytest.approx(_along(top, up), abs=_EXACT_M)
    assert _point(window, PartKind.INGATE, "casting_point_m") == on_casting

    _drag(window, _pixel(window, on_casting), _pixel(window, _LEFT))
    dragged = _point(window, PartKind.INGATE, "casting_point_m")
    assert dragged == pytest.approx(_LEFT, abs=_NEAR_M)
    assert _point(window, PartKind.INGATE, "runner_point_m") == on_runner
    further = _line_point(up, 0.12, up_m=_HEIGHT_M)
    _drag(window, _pixel(window, on_runner), _pixel(window, further))
    assert _point(window, PartKind.INGATE, "runner_point_m") == pytest.approx(further, abs=_NEAR_M)
    assert _point(window, PartKind.INGATE, "casting_point_m") == dragged
    assert _camera(window) == before
    sizes = ("width_m", "height_m", "draft_angle_rad", "runner_overlap_m", "casting_overlap_m")
    assert all(form.fields[name][0].is_blank for name in sizes), "a click fills in no size"


@needs_3d
@_UPS
def test_the_clicks_set_the_line_of_the_runner_in_its_plane(session: _Session, up: Point) -> None:
    window = session.start(PartKind.RUNNER, up=up)
    before = _camera(window)
    form = _place(window, PartKind.RUNNER)
    level_m = _along(_START, up)
    form.level.edit.setText(f"{1000 * level_m:.12g}")
    corners = [
        _line_point(up, 0.0),
        _line_point(up, 0.1),
        _line_point(up, 0.1, side_m=0.05),
    ]
    for count, corner in enumerate(corners, start=1):
        _click(window, _pixel(window, corner))
        set_points = [form.point_m(name) for name in form.point_fields]
        assert len([point for point in set_points if point]) == count
    assert form.point_fields == ("points_m[0]", "points_m[1]", "points_m[2]")
    for name, corner in zip(form.point_fields, corners, strict=True):
        point_m = _point(window, PartKind.RUNNER, name)
        assert point_m == pytest.approx(corner, abs=_NEAR_M)
        assert _along(point_m, up) == pytest.approx(level_m, abs=_EXACT_M)
    first = _point(window, PartKind.RUNNER, "points_m[0]")

    moved = _line_point(up, 0.12, side_m=0.03)
    _drag(window, _pixel(window, corners[2]), _pixel(window, moved))
    last = _point(window, PartKind.RUNNER, "points_m[2]")
    assert last == pytest.approx(moved, abs=_NEAR_M)
    assert _along(last, up) == pytest.approx(level_m, abs=_EXACT_M)
    assert _point(window, PartKind.RUNNER, "points_m[0]") == first
    assert len(form.point_fields) == 3

    for name, value in (("width_m", 10), ("height_m", 10), ("draft_angle_rad", 0)):
        assert form.fields[name][0].is_blank
        _type(form, name, value)
    assert window.gating_parts_panel.is_complete, "the points lie in one plane"
    # Its points lie inside the drawn runner, and can be dragged all the same.
    _drag(window, _pixel(window, last), _pixel(window, corners[2]))
    assert _point(window, PartKind.RUNNER, "points_m[2]") == pytest.approx(corners[2], abs=_NEAR_M)
    assert _camera(window) == before


@needs_3d
@_UPS
def test_a_sprue_stands_on_the_runner_or_in_a_plane(session: _Session, up: Point) -> None:
    window = session.start(PartKind.SPRUE, up=up, runner=True)
    form = _place(window, PartKind.SPRUE)
    top = _line_point(up, 0.05, up_m=_HEIGHT_M)
    _click(window, _pixel(window, top))
    bottom = _point(window, PartKind.SPRUE, "bottom_m")
    assert bottom == pytest.approx(top, abs=_NEAR_M)
    assert _along(bottom, up) == pytest.approx(_along(top, up), abs=_EXACT_M)
    beside = _line_point(up, 0.05, side_m=-0.06)
    _click(window, _pixel(window, beside))
    assert _point(window, PartKind.SPRUE, "bottom_m") == bottom, "there is no plane yet"

    # With a level that is not the one of the runner, a drag stays on the runner.
    level_m = _along(beside, up)
    form.level.edit.setText(f"{1000 * level_m:.12g}")
    further = _line_point(up, 0.12, up_m=_HEIGHT_M)
    _drag(window, _pixel(window, bottom), _pixel(window, further))
    bottom = _point(window, PartKind.SPRUE, "bottom_m")
    assert bottom == pytest.approx(further, abs=_NEAR_M)
    assert _along(bottom, up) == pytest.approx(_along(top, up), abs=_EXACT_M)

    _click(window, _pixel(window, beside))
    in_plane = _point(window, PartKind.SPRUE, "bottom_m")
    assert in_plane == pytest.approx(beside, abs=_NEAR_M)
    assert _along(in_plane, up) == pytest.approx(level_m, abs=_EXACT_M)
    moved = _line_point(up, 0.09, side_m=-0.05)
    _drag(window, _pixel(window, in_plane), _pixel(window, moved))
    in_plane = _point(window, PartKind.SPRUE, "bottom_m")
    assert in_plane == pytest.approx(moved, abs=_NEAR_M)
    assert _along(in_plane, up) == pytest.approx(level_m, abs=_EXACT_M)


@needs_3d
@_UPS
def test_a_filter_gets_its_center_in_the_middle_of_the_runner(session: _Session, up: Point) -> None:
    window = session.start(PartKind.FILTER, up=up, runner=True)
    _place(window, PartKind.FILTER)
    # Off the middle of the top face: the center is in the middle all the same.
    _click(window, _pixel(window, _line_point(up, 0.05, side_m=0.008, up_m=_HEIGHT_M)))
    center = _point(window, PartKind.FILTER, "center_m")
    expected = _line_point(up, 0.05, up_m=_HEIGHT_M / 2)
    assert center == pytest.approx(expected, abs=_NEAR_M)
    along = np.subtract(_line_point(up, 1.0), _START)
    off_m = np.subtract(center, expected) - np.dot(np.subtract(center, expected), along) * along
    assert np.linalg.norm(off_m) == pytest.approx(0.0, abs=_EXACT_M)

    way = _pixel(window, _line_point(up, 0.1)) - _pixel(window, _line_point(up, 0.05))
    start = _pixel(window, center)
    _press(window, start)
    _move(window, start + way / 2)
    halfway = _point(window, PartKind.FILTER, "center_m")
    assert halfway == pytest.approx(_line_point(up, 0.075, up_m=_HEIGHT_M / 2), abs=2 * _NEAR_M)
    _move(window, start + way)
    _release(window, start + way)
    dragged = _point(window, PartKind.FILTER, "center_m")
    assert dragged == pytest.approx(_line_point(up, 0.1, up_m=_HEIGHT_M / 2), abs=_NEAR_M)


@needs_3d
@pytest.mark.parametrize("from_below", [False, True])
def test_a_drag_that_starts_does_not_let_the_filter_jump(
    session: _Session, from_below: bool
) -> None:
    window = session.start(PartKind.FILTER, runner=True)
    form = _form(window, PartKind.FILTER)
    center = _line_point(_UP, 0.05, up_m=_HEIGHT_M / 2)
    _type_point(form, "center_m", center)
    if from_below:
        view = _view(window)
        view.camera_position = [(0.5, 0.7, -0.4), (0.1, 0.1, 0.05), (0.0, 0.0, 1.0)]
        view.renderer.ResetCameraClippingRange()
    _place(window, PartKind.FILTER)
    at = _pixel(window, center)
    _press(window, at)
    _move(window, at + QPoint(40, 0))
    _move(window, at)
    _release(window, at)
    assert _point(window, PartKind.FILTER, "center_m") == pytest.approx(center, abs=1.5e-3)


# -- the level of the plane --------------------------------------------------------------


@needs_3d
@_UPS
def test_a_click_on_the_casting_gives_the_level(session: _Session, up: Point) -> None:
    window = session.start(PartKind.RUNNER, up=up)
    panel = window.gating_parts_panel
    form = _place(window, PartKind.RUNNER)
    assert "the level of the plane is missing" in form.place_note.text()
    assert "Drag" not in form.place_note.text()
    _click(window, _pixel(window, _line_point(up, 0.05)))
    assert _marks(window) == [], "without a level there is no click for the runner"
    on_side = (0.1, 0.1, 0.04)
    _click(window, _pixel(window, on_side))
    assert form.level.value == pytest.approx(_along(on_side, up), abs=_NEAR_M)
    assert _marks(window) == [], "this click sets no point"
    assert "Each click sets the next point" in form.place_note.text()
    assert "Drag" in form.place_note.text()
    _click(window, _pixel(window, _START))
    [mark] = _marks(window)
    assert _along(mark.point_m, up) == pytest.approx(form.level.value, abs=_EXACT_M)
    assert not any("Level" in text for text in panel.status_label.text().split("."))


@needs_3d
def test_a_typed_runner_gives_the_level_when_its_placing_starts(session: _Session) -> None:
    window = session.start(runner=True)
    form = _form(window, PartKind.RUNNER)
    assert form.level.is_blank
    _place(window, PartKind.RUNNER)
    assert form.level.value == pytest.approx(_START[2])
    _click(window, _pixel(window, _line_point(_UP, 0.1, side_m=0.05)))
    assert len(form.point_fields) == 3
    assert window.gating_parts_panel.is_complete, "the new point is in the plane of the others"


@needs_3d
def test_a_place_too_far_from_the_casting_takes_no_click(session: _Session) -> None:
    window = session.start(PartKind.RUNNER)
    form = _place(window, PartKind.RUNNER)
    form.level.edit.setText("50")
    view = _view(window)
    view.camera_position = [(0.1, 1.5, 0.5), (0.1, -5.0, -0.2), (0.0, 0.0, 1.0)]
    view.renderer.ResetCameraClippingRange()
    form.level.edit.setText("-2000")  # seen about 20 m away, beyond 20 diagonals of 0.245 m
    _click(window, QPoint(view.width() // 2, view.height() // 2))
    assert form.point_m("points_m[0]") is None
    form.level.edit.setText("300")
    _click(window, QPoint(view.width() // 2, view.height() // 2))
    assert form.point_m("points_m[0]") is not None


@needs_3d
def test_without_a_direction_there_is_no_plane(session: _Session) -> None:
    window = session.start(PartKind.RUNNER, PartKind.SPRUE)
    for kind, name in ((PartKind.RUNNER, "up"), (PartKind.SPRUE, "axis")):
        form = _form(window, kind)
        for entry in form.fields[name]:
            entry.edit.setText("0")
        _place(window, kind)
        assert "missing or wrong" in form.place_note.text()
        _click(window, _pixel(window, _MIDDLE))
        assert form.level.is_blank
        form.level.edit.setText("50")
        _click(window, _pixel(window, _START))
    assert _marks(window) == []


@needs_3d
def test_a_file_gives_the_level_and_does_not_hold_it(session: _Session) -> None:
    window = session.start(runner=True)
    panel = window.gating_parts_panel
    path = session.folder / "parts.json"
    assert panel.save_file(path)
    form = _form(window, PartKind.RUNNER)
    form.level.edit.setText("12")
    assert not panel.is_modified, "the level is no part of the gating system"
    form.level.edit.setText("a")
    assert form.level_line.problem_label.text().startswith("Not a number.")
    assert panel.is_complete
    assert panel.open_file(path)
    assert _form(window, PartKind.RUNNER).level.value == pytest.approx(_START[2])


@needs_3d
def test_a_plane_seen_from_the_side_takes_no_click(session: _Session) -> None:
    window = session.start(PartKind.RUNNER)
    form = _place(window, PartKind.RUNNER)
    form.level.edit.setText("50")
    view = _view(window)
    view.camera_position = [(0.1, 1.5, 0.08), (0.1, 0.05, 0.05), (0.0, 0.0, 1.0)]
    view.renderer.ResetCameraClippingRange()
    _click(window, _pixel(window, (0.3, 0.2, 0.05)))
    assert form.point_m("points_m[0]") is None


# -- clicks and drags that change nothing ------------------------------------------------


@needs_3d
def test_a_click_beside_everything_changes_nothing(session: _Session) -> None:
    kinds = (PartKind.INGATE, PartKind.FILTER, PartKind.SPRUE)
    window = session.start(*kinds, runner=True)
    before = window.gating_parts_panel.entered()
    for kind in kinds:
        _place(window, kind)
        _click(window, _BESIDE)
        assert _is_placing(window)
    _place(window, PartKind.FILTER)
    _click(window, _pixel(window, _MIDDLE))
    assert window.gating_parts_panel.entered() == before, "a filter has no point on the casting"


@needs_3d
def test_the_casting_hides_the_plane_behind_it(session: _Session) -> None:
    window = session.start(PartKind.RUNNER)
    form = _place(window, PartKind.RUNNER)
    form.level.edit.setText("50")
    _click(window, _pixel(window, (0.1, 0.02, 0.05)))  # inside the box
    assert _marks(window) == []
    _click(window, _pixel(window, _START))
    _press(window, _pixel(window, _START))
    _move(window, _pixel(window, _line_point(_UP, 0.03)))
    placed = _point(window, PartKind.RUNNER, "points_m[0]")
    _move(window, _pixel(window, (0.1, 0.02, 0.05)))
    _release(window, _pixel(window, (0.1, 0.02, 0.05)))
    assert _point(window, PartKind.RUNNER, "points_m[0]") == placed


@needs_3d
def test_beside_the_surface_a_dragged_point_stays(session: _Session) -> None:
    window = session.start(PartKind.INGATE, runner=True)
    form = _form(window, PartKind.INGATE)
    _type_point(form, "casting_point_m", _MIDDLE)
    _type_point(form, "runner_point_m", _line_point(_UP, 0.05, up_m=_HEIGHT_M))
    _place(window, PartKind.INGATE)
    for name in ("casting_point_m", "runner_point_m"):
        start = _pixel(window, _point(window, PartKind.INGATE, name))
        _press(window, start)
        _move(window, start + QPoint(15, 0))
        moved = _point(window, PartKind.INGATE, name)
        _move(window, _BESIDE)
        _release(window, _BESIDE)
        assert _point(window, PartKind.INGATE, name) == moved


@needs_3d
def test_any_other_drag_turns_the_camera(session: _Session) -> None:
    window = session.start(PartKind.RUNNER)
    form = _form(window, PartKind.RUNNER)
    _type_point(form, "points_m[0]", _START)
    _place(window, PartKind.RUNNER)
    form.level.edit.setText("")
    entered = window.gating_parts_panel.entered()
    for start in (_MIDDLE, _START):  # the second: a mark, but there is no level
        before = _camera(window)
        at = _pixel(window, start)
        _drag(window, at, at + QPoint(60, 0))
        assert _camera(window) != before
    assert window.gating_parts_panel.entered() == entered


@needs_3d
def test_the_delete_key_deletes_no_point(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    entered = window.gating_parts_panel.entered()
    QTest.keyClick(_view(window), Qt.Key.Key_Delete)
    QTest.keyClick(_view(window), Qt.Key.Key_Backspace)
    assert window.gating_parts_panel.entered() == entered


# -- marks and drawn parts ---------------------------------------------------------------


@needs_3d
def test_a_part_without_its_sizes_has_a_mark_at_each_point(session: _Session) -> None:
    window = session.start(PartKind.INGATE, PartKind.INGATE, PartKind.FILTER)
    for number, point_m in ((1, _LEFT), (2, _MIDDLE)):
        _type_point(_form(window, PartKind.INGATE, number), "casting_point_m", point_m)
    _type_point(_form(window, PartKind.INGATE, 2), "runner_point_m", _START)
    assert [(mark.label, mark.point_m) for mark in _marks(window)] == [
        ("1", _LEFT),
        ("2", _START),
        ("2", _MIDDLE),
    ]
    form = _form(window, PartKind.INGATE, 2)
    for name in ("width_m", "height_m", "runner_overlap_m", "casting_overlap_m"):
        _type(form, name, 5)
    _type(form, "draft_angle_rad", 0)
    assert [mark.label for mark in _marks(window)] == ["1"], "the complete one is drawn"
    form.place_button.click()
    assert [mark.label for mark in _marks(window)] == ["1", "2", "2"], "its points can be dragged"
    form.place_button.click()
    assert [mark.label for mark in _marks(window)] == ["1"]
    _type_point(_form(window, PartKind.INGATE), "casting_point_m", (100.0, 0.0, 0.0))
    assert _marks(window) == [], "a typing error does not empty the view"


@needs_3d
def test_the_parts_can_be_picked_only_while_one_is_placed(session: _Session) -> None:
    window = session.start(PartKind.INGATE, runner=True)
    view = window._gating_parts_view
    assert view is not None

    def runner() -> tuple[bool, float]:
        actor = view.actors["runner"]
        return bool(actor.GetPickable()), actor.prop.opacity

    assert runner() == (False, 1.0)
    _place(window, PartKind.INGATE)
    assert runner() == (True, 0.5)
    _type(_form(window, PartKind.RUNNER), "height_m", 25)  # draws it anew
    assert runner() == (True, 0.5)
    _escape(window)
    assert runner() == (False, 1.0)


@needs_3d
def test_other_points_are_placed_through_the_parts(session: _Session) -> None:
    window = session.start(PartKind.SPRUE)
    form = _form(window, PartKind.SPRUE)
    for name in ("top_d_m", "bottom_d_m", "height_m"):
        _type(form, name, 40)
    _type_point(form, "bottom_m", _MIDDLE)
    assert window.gating_parts_panel.is_complete
    _place(window, PartKind.SPRUE)
    window.gating_input_panel.place_button.click()
    assert not _is_placing(window)
    assert not form.place_button.isChecked()
    _click(window, _pixel(window, _MIDDLE))
    [point_m] = window.gating_input_panel.ingate_points_m
    assert point_m == pytest.approx(_MIDDLE, abs=_NEAR_M)
    assert form.point_m("bottom_m") == _MIDDLE


# -- the ends of the placing -------------------------------------------------------------


@needs_3d
def test_esc_and_the_button_end_the_placing(session: _Session) -> None:
    window = session.start(PartKind.INGATE, PartKind.FILTER)
    button = _form(window, PartKind.INGATE).place_button
    button.click()
    _click(window, _pixel(window, _MIDDLE))
    entered = window.gating_parts_panel.entered()
    assert window.focusWidget() is window.plotter
    _escape(window)
    assert not _is_placing(window)
    assert not button.isChecked()
    assert window.focusWidget() is button
    _click(window, _pixel(window, _LEFT))
    assert window.gating_parts_panel.entered() == entered
    button.click()
    other = _form(window, PartKind.FILTER)
    other.place_button.click()
    assert (button.isChecked(), other.place_button.isChecked()) == (False, True)
    assert other.heading.autoFillBackground()
    other.place_button.click()
    assert not _is_placing(window)


@needs_3d
def test_only_one_picker_is_in_the_mode(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    window.riser_panel.add_button.click()
    [riser] = window.riser_panel.forms
    assert window._model_actor is not None
    assert window.surface_mesh is not None
    thermocouples = ThermocouplePicker(_view(window), window._model_actor, window.surface_mesh)
    button = _form(window, PartKind.INGATE).place_button
    for start, is_on in (
        (riser.place_button.click, riser.place_button.isChecked),
        (thermocouples.start, lambda: thermocouples.is_active),
        (
            window.gating_input_panel.place_button.click,
            window.gating_input_panel.place_button.isChecked,
        ),
    ):
        button.click()
        assert _is_placing(window)
        start()
        assert is_on()
        assert not _is_placing(window)
        assert not button.isChecked()
        button.click()
        assert not is_on()
        button.click()


@needs_3d
def test_a_deleted_part_and_another_file_end_the_placing(session: _Session) -> None:
    window = session.start(PartKind.INGATE, PartKind.INGATE, runner=True)
    panel = window.gating_parts_panel
    path = session.folder / "parts.json"
    _form(window, PartKind.INGATE, 2).place_button.click()
    panel.delete_part(1)
    assert _is_placing(window), "the other ingate is still there, with another number"
    _click(window, _pixel(window, _MIDDLE))
    assert _point(window, PartKind.INGATE, "casting_point_m") == pytest.approx(_MIDDLE, abs=_NEAR_M)
    panel.delete_part(1)
    assert not _is_placing(window)
    assert panel.save_file(path)
    _place(window, PartKind.RUNNER)
    assert panel.open_file(path)
    assert not _is_placing(window)


@needs_3d
def test_a_closed_panel_ends_the_placing(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    window.gating_parts_panel.close()
    session.settle()
    assert not _is_placing(window)
    assert len(_marks(window)) == 1


@needs_3d
def test_another_project_ends_the_placing(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    old = _picker(window)
    session.answers = [_BUTTONS.Discard, _BUTTONS.Discard]
    assert window.create_project(session.model, "mm", session.folder / "second.mrcast")
    assert not old.is_active, "a point set while it loads would be lost"
    session.finish_job()
    assert old.is_removed
    assert _marks(window) == []
    window.gating_parts_panel.add_part(PartKind.INGATE)
    session.fit_view()
    _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _LEFT))
    assert _point(window, PartKind.INGATE, "casting_point_m") == pytest.approx(_LEFT, abs=_NEAR_M)


@needs_3d
def test_another_model_ends_the_placing(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    _place(window, PartKind.INGATE)
    old = _picker(window)
    session.answers = [_BUTTONS.Discard, _BUTTONS.Discard]
    assert window.load_model(session.model, "mm")
    session.finish_job()
    assert old.is_removed
    assert not _is_placing(window)
    assert window.gating_parts_panel.forms == []


@needs_3d
def test_a_model_that_is_drawn_anew_ends_the_placing_and_keeps_the_marks(
    session: _Session,
) -> None:
    window = session.start(PartKind.INGATE)
    form = _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    marks, old = _marks(window), _picker(window)
    assert window._surface_mesh is not None
    window.show_surface(window._surface_mesh)
    assert old.is_removed
    assert not form.place_button.isChecked()
    window._update_actions()
    assert [mark.point_m for mark in _marks(window)] == [mark.point_m for mark in marks]
    assert len(_view(window).findChildren(GatingPartPicker)) == 1


@needs_3d
def test_closing_the_window_removes_the_picker(session: _Session) -> None:
    window = session.start(PartKind.INGATE)
    _place(window, PartKind.INGATE)
    _click(window, _pixel(window, _MIDDLE))
    picker = _picker(window)
    session.answers = [_BUTTONS.Discard, _BUTTONS.Discard]
    assert window.close()
    assert picker.is_removed
    assert window._gating_part_picker is None


def test_without_a_3d_view_there_is_no_button(session: _Session) -> None:
    window = session.start(PartKind.RUNNER, view_3d=False)
    form = _form(window, PartKind.RUNNER)
    assert form.place_button.isHidden()
    assert form.level_line.isHidden()


# -- the file ----------------------------------------------------------------------------


@needs_3d
def test_points_of_the_mouse_are_saved_and_opened_like_typed_ones(session: _Session) -> None:
    window = session.start(PartKind.INGATE, runner=True)
    panel = window.gating_parts_panel
    form = _place(window, PartKind.INGATE)
    for name in ("width_m", "height_m", "runner_overlap_m", "casting_overlap_m"):
        _type(form, name, 5)
    _type(form, "draft_angle_rad", 0)
    _click(window, _pixel(window, _MIDDLE))
    _click(window, _pixel(window, _line_point(_UP, 0.05, up_m=_HEIGHT_M)))
    path = session.folder / "parts.json"
    assert panel.save_file(path)
    assert not panel.is_modified
    _click(window, _pixel(window, _LEFT))
    assert panel.is_modified
    placed = panel.parts()
    assert placed.ingates[0].casting_point_m == _point(window, PartKind.INGATE, "casting_point_m")
    assert panel.save_file(path)
    assert read_gating_parts_file(path) == placed
    assert panel.open_file(path)
    assert panel.parts() == placed
    assert not panel.is_modified
