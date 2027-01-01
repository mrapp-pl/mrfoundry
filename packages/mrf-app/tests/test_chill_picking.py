"""The chills in the main window: placing them with the mouse, and keeping them (needs Qt).

The clicks and drags are real Qt mouse events on a shown 3D view, so those tests need a VTK OpenGL
context and are skipped on the Windows CI runners, as test_ingate_picking.py. The expected places
come from the camera math of this file, not from VTK's picker. Every size is an invented test value.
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

from mrfoundry.app.chill_file import read_chill_file
from mrfoundry.app.chill_form import ChillForm
from mrfoundry.app.chill_picking import ChillPicker
from mrfoundry.app.chill_record import ChillShapeName
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow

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
"""What a few pixels cover."""
_EXACT_M = 1e-7
"""The places lie on the surface but for the single precision of the STL file."""

type Point = tuple[float, float, float]

# A block of 200 x 100 mm whose top rises from z = 60 mm at x = 200 mm to z = 120 mm at x = 120 mm
# and is flat from there on. The isometric view shows both faces.
_PROFILE_MM = ((0, 0), (200, 0), (200, 60), (120, 120), (0, 120))
_FLAT: Point = (0.06, 0.05, 0.12)
_FLAT_2: Point = (0.05, 0.085, 0.12)
_INCLINED: Point = (0.16, 0.05, 0.09)
_INCLINED_NORMAL: Point = (0.6, 0.0, 0.8)
_BESIDE = QPoint(3, 3)


class _Session:
    """One window on settings of its own, with a model to open and dialogs that answer."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.answers: list[QMessageBox.StandardButton] = []
        self.questions: list[str] = []
        self.save_to = ""
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (self.save_to, ""))
        self.settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        corners = [(x, y, z) for x, z in _PROFILE_MM for y in (0, 100)]
        self.model = self.export("wedge", trimesh.convex.convex_hull(np.array(corners, float)))
        self.window: MainWindow

    def _question(self, *args: object) -> QMessageBox.StandardButton:
        self.questions.append(str(args[2]))
        return self.answers.pop(0)

    def export(self, name: str, mesh: trimesh.Trimesh) -> Path:
        path = self.folder / f"{name}.stl"
        mesh.export(path, file_type="stl")
        return path

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.settle()

    def start(self, model: Path | None = None, *, view_3d: bool = True) -> MainWindow:
        self.window = create_main_window(self.app, self.settings, language="en", view_3d=view_3d)
        self.window.show()
        self.window.activateWindow()
        self.open(model or self.model)
        self.window.chills_action.trigger()
        self.settle()
        if view_3d:
            self.fit_view()
        return self.window

    def open(self, model: Path) -> None:
        assert self.window.create_project(model, "mm", self.folder / f"{model.stem}.mrcast")
        self.finish_job()

    def fit_view(self) -> None:
        view = _view(self.window)
        if not view.isValid():
            # Without an OpenGL context (offscreen) Qt does not pass the size of the view on.
            view.render_window.SetSize(view.width(), view.height())
        self.window.reset_view()
        view.renderer.GetActiveCamera().Zoom(0.7)
        view.renderer.ResetCameraClippingRange()
        view.render()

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
    started.window.chill_panel.clear()
    started.answers = [_BUTTONS.Discard]
    dispose_window(qapp, started.window)


def _view(window: MainWindow) -> Any:
    assert window.plotter is not None
    return window.plotter


def _pixel(window: MainWindow, point_m: Sequence[float] | np.ndarray) -> QPoint:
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


def _drag(window: MainWindow, start: QPoint, end: QPoint) -> None:
    view, left = _view(window), Qt.MouseButton.LeftButton
    QTest.mousePress(view, left, Qt.KeyboardModifier.NoModifier, start)
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(end),
        QPointF(view.mapToGlobal(end)),
        Qt.MouseButton.NoButton,
        left,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, move)
    QTest.mouseRelease(view, left, Qt.KeyboardModifier.NoModifier, end)


def _escape(window: MainWindow) -> None:
    # Shortcuts work only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(window)
    QTest.keyClick(_view(window), Qt.Key.Key_Escape)


def _add(window: MainWindow, kind: ChillShapeName, **sizes_mm: float) -> ChillForm:
    window.chill_panel.add_chill(kind)
    form = window.chill_panel.forms[-1]
    form.material.edit.setText("fake_iron")
    for name, size in sizes_mm.items():
        form.numbers[name][0].edit.setText(f"{size:g}")
    return form


def _add_block(window: MainWindow) -> ChillForm:
    return _add(window, "block", length_m=40, width_m=20, thickness_m=15)


def _vector(form: ChillForm, name: str) -> Point:
    x, y, z = (entry.value for entry in form.numbers[name])
    assert x is not None
    assert y is not None
    assert z is not None
    return x, y, z


def _picker(window: MainWindow) -> ChillPicker:
    assert window._chill_picker is not None
    return window._chill_picker


def _drawn_m(window: MainWindow, number: int = 1) -> Any:
    """The corners of a chill as the 3D view has them, in the coordinates of the model."""
    actor, shape = _picker(window).chills[number]
    assert shape is not None
    assert _view(window).renderer.GetViewProps().IsItemPresent(actor)
    assert actor.GetVisibility()
    return np.array(actor.GetMapper().GetInput().points) + np.array(actor.GetPosition())


# -- placing with the mouse --------------------------------------------------------------


@needs_3d
@pytest.mark.parametrize(
    ("point_m", "normal"),
    [(_FLAT, (0.0, 0.0, 1.0)), (_INCLINED, _INCLINED_NORMAL)],
    ids=["flat", "inclined"],
)
@pytest.mark.parametrize("kind", ["block", "cylinder"])
def test_a_click_puts_the_contact_face_on_the_surface(
    session: _Session, kind: ChillShapeName, point_m: Point, normal: Point
) -> None:
    window = session.start()
    if kind == "block":
        form, height_m = _add_block(window), 0.015
    else:
        form, height_m = _add(window, "cylinder", diameter_m=20, length_m=30), 0.03
    assert not window.chill_panel.is_complete
    form.place_button.click()
    assert _picker(window).is_active
    _click(window, _BESIDE)
    assert form.contact_point_m() is None
    _click(window, _pixel(window, point_m))

    contact_m = form.contact_point_m()
    assert contact_m == pytest.approx(point_m, abs=_NEAR_M)
    assert _vector(form, "out") == pytest.approx(normal, abs=1e-6)
    assert contact_m is not None
    assert np.dot(np.subtract(contact_m, point_m), normal) == pytest.approx(0.0, abs=_EXACT_M)
    assert window.chill_panel.is_complete
    # The chill lies between the surface and its height above it: nothing of it is in the metal.
    heights_m = (_drawn_m(window) - np.array(point_m)) @ np.array(normal)
    assert heights_m.min() == pytest.approx(0.0, abs=1e-6)
    assert heights_m.max() == pytest.approx(height_m, abs=1e-6)
    assert form.surface_note.text() == "", "the face is flat there"


@needs_3d
def test_a_chill_can_be_placed_before_its_sizes_are_known(session: _Session) -> None:
    window = session.start()
    form = _add(window, "block")
    form.place_button.click()
    _click(window, _pixel(window, _FLAT))
    actor, shape = _picker(window).chills[1]
    assert shape is None
    assert actor.GetPosition() == form.contact_point_m()
    sizes = ("length_m", "width_m", "thickness_m")
    assert all(form.numbers[name][0].is_blank for name in sizes), "a click fills in no size"
    for name in sizes:
        form.numbers[name][0].edit.setText("20")
    assert np.ptp(_drawn_m(window), axis=0) == pytest.approx((0.02, 0.02, 0.02), abs=1e-6)


@needs_3d
def test_a_drag_moves_a_chill_from_one_face_to_the_other(session: _Session) -> None:
    window = session.start()
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, _FLAT))
    camera = _view(window).renderer.GetActiveCamera()
    before = camera.GetPosition(), camera.GetFocalPoint()
    # Grabbed in the middle of its outer face, 15 mm above the contact face.
    start = _pixel(window, np.add(_FLAT, (0.0, 0.0, 0.015)))
    way = _pixel(window, _INCLINED) - _pixel(window, _FLAT)
    _drag(window, start, start + way)
    assert form.contact_point_m() == pytest.approx(_INCLINED, abs=_NEAR_M)
    assert _vector(form, "out") == pytest.approx(_INCLINED_NORMAL, abs=1e-6)
    assert (camera.GetPosition(), camera.GetFocalPoint()) == before
    assert form.numbers["length_m"][0].value == 0.04


@needs_3d
def test_the_turn_turns_the_drawn_block_about_the_normal(session: _Session) -> None:
    window = session.start()
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, _INCLINED))
    across = np.array((0.0, 1.0, 0.0))
    assert np.ptp(_drawn_m(window) @ across) == pytest.approx(0.02, abs=1e-6)
    form.numbers["turn_rad"][0].edit.setText("90")
    assert np.ptp(_drawn_m(window) @ across) == pytest.approx(0.04, abs=1e-6)
    heights_m = (_drawn_m(window) - np.array(_INCLINED)) @ np.array(_INCLINED_NORMAL)
    assert (heights_m.min(), heights_m.max()) == pytest.approx((0.0, 0.015), abs=1e-6)
    # Another place keeps the turn.
    _click(window, _pixel(window, _FLAT))
    assert form.numbers["turn_rad"][0].edit.text() == "90"
    assert np.ptp(_drawn_m(window), axis=0) == pytest.approx((0.02, 0.04, 0.015), abs=1e-6)


@needs_3d
def test_a_click_on_another_chill_chooses_it(session: _Session) -> None:
    window = session.start()
    first, second = _add_block(window), _add_block(window)
    first.place_button.click()
    _click(window, _pixel(window, _FLAT))
    second.place_button.click()
    _click(window, _pixel(window, _INCLINED))
    assert window.chill_panel.selected_index == 1
    first_m, second_m = first.contact_point_m(), second.contact_point_m()
    _click(window, _pixel(window, np.add(_FLAT, (0.0, 0.0, 0.015))))
    assert window.chill_panel.selected_index == 0
    assert (first.contact_point_m(), second.contact_point_m()) == (first_m, second_m)
    assert first.place_button.isChecked()
    assert not second.place_button.isChecked()
    _click(window, _pixel(window, _FLAT_2))
    assert first.contact_point_m() == pytest.approx(_FLAT_2, abs=_NEAR_M)
    assert second.contact_point_m() == second_m


@needs_3d
def test_the_panel_says_that_a_round_casting_is_not_flat(session: _Session) -> None:
    bar = trimesh.creation.cylinder(radius=50.0, height=200.0, sections=64)
    bar.vertices = bar.vertices[:, [2, 0, 1]]  # along x
    window = session.start(session.export("bar", bar))
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, (0.0, 0.0, 0.05)))
    assert form.contact_point_m() == pytest.approx((0.0, 0.0, 0.05), abs=_NEAR_M)
    assert "not flat" in form.surface_note.text()
    assert window.chill_panel.is_complete, "the place is not refused"
    _click(window, _pixel(window, (0.1, 0.0, 0.0)))  # the flat end
    assert _vector(form, "out") == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert form.surface_note.text() == ""


@needs_3d
def test_a_chill_stands_outside_a_model_that_is_inside_out(session: _Session) -> None:
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    box.faces = box.faces[:, ::-1]
    window = session.start(session.export("inverted", box))
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, (0.05, 0.05, 0.1)))
    assert _vector(form, "out") == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    assert _drawn_m(window)[:, 2].min() == pytest.approx(0.1, abs=1e-6)


@needs_3d
def test_a_chill_stands_outside_also_when_the_camera_is_inside(session: _Session) -> None:
    window = session.start()
    form = _add_block(window)
    form.place_button.click()
    camera = _view(window).renderer.GetActiveCamera()
    camera.SetPosition(0.06, 0.05, 0.06)
    camera.SetFocalPoint(0.06, 0.0, 0.06)
    _view(window).renderer.ResetCameraClippingRange()
    _click(window, _pixel(window, (0.06, 0.0, 0.06)))
    assert form.contact_point_m() == pytest.approx((0.06, 0.0, 0.06), abs=_NEAR_M)
    assert _vector(form, "out") == pytest.approx((0.0, -1.0, 0.0), abs=1e-6)
    assert _drawn_m(window)[:, 1].max() == pytest.approx(0.0, abs=1e-6)


@needs_3d
def test_the_ways_to_end_the_placing(session: _Session) -> None:
    window = session.start()
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, _FLAT))
    _escape(window)
    session.settle()
    assert not _picker(window).is_active
    assert not form.place_button.isChecked()
    placed_m = form.contact_point_m()
    _click(window, _pixel(window, _FLAT_2))
    assert form.contact_point_m() == placed_m

    form.place_button.click()
    window.chill_panel.close()
    session.settle()
    assert not _picker(window).is_active
    assert len(_drawn_m(window)), "the chills stay in the view"

    window.chills_action.trigger()
    form.place_button.click()
    window.gating_parts_panel.add_part(next(iter(window.gating_parts_panel.add_buttons)))
    window.gating_parts_panel.forms[0].place_button.click()
    assert not _picker(window).is_active, "only one kind is placed at a time"
    window.gating_parts_panel.clear()

    form.place_button.click()
    assert _picker(window).is_active
    window.chill_panel.delete_chill(0)
    assert not _picker(window).is_active
    assert _picker(window).chills == {}


@needs_3d
def test_chills_have_a_color_of_their_own(session: _Session) -> None:
    from mrfoundry.app import gating_part_view, ingate_picking, riser_picking

    window = session.start()
    form = _add_block(window)
    form.place_button.click()
    _click(window, _pixel(window, _FLAT))
    placed = _picker(window).chills[1][0].prop.color.name
    form.place_button.click()
    rest = _picker(window).chills[1][0].prop.color.name
    others = {riser_picking._COLOR, riser_picking._COLOR_SELECTED, ingate_picking._COLOR}
    others |= set(gating_part_view._COLORS.values())
    assert placed != rest
    assert not {placed, rest} & others


# -- keeping the chills ------------------------------------------------------------------


def _complete(window: MainWindow) -> ChillForm:
    form = _add_block(window)
    for name, texts in (("contact_m", ("60", "50", "120")), ("out", ("0", "0", "1"))):
        for entry, text in zip(form.numbers[name], texts, strict=True):
            entry.edit.setText(text)
    assert window.chill_panel.is_complete
    return form


def test_another_casting_empties_the_panel_after_a_question(session: _Session) -> None:
    window = session.start(view_3d=False)
    _complete(window)
    box = session.export("box", trimesh.creation.box(extents=(50.0, 50.0, 50.0)))
    session.answers = [_BUTTONS.Cancel]
    went_on: list[bool] = []
    assert not window.maybe_save_changes(lambda: went_on.append(True))
    assert session.questions == ["The chills have unsaved changes. Save them?"]
    assert not went_on
    assert len(window.chill_panel.forms) == 1

    session.answers = [_BUTTONS.Save]
    session.save_to = str(session.folder / "chills.json")
    assert window.maybe_save_changes(lambda: went_on.append(True))
    assert went_on
    session.open(box)
    assert window.chill_panel.forms == []
    assert window.chill_panel.path is None
    assert not window.chill_panel.is_modified
    assert len(read_chill_file(session.folder / "chills.json").chills) == 1


@needs_3d
def test_another_casting_has_no_chill_in_its_view(session: _Session) -> None:
    window = session.start()
    form = _complete(window)
    actor, _shape = _picker(window).chills[1]
    form.place_button.click()
    window.chill_panel._saved_state = window.chill_panel._state()  # as after a save
    session.open(session.export("box", trimesh.creation.box(extents=(50.0, 50.0, 50.0))))
    assert window._chill_picker is None or not window._chill_picker.chills
    assert not _view(window).renderer.GetViewProps().IsItemPresent(actor)
    form = _complete(window)
    assert len(_drawn_m(window)) == 8


@needs_3d
def test_the_chills_are_drawn_again_with_the_same_casting(session: _Session) -> None:
    window = session.start()
    form = _complete(window)
    form.place_button.click()
    before = _picker(window)
    assert window._surface_mesh is not None
    window.show_surface(window._surface_mesh)
    assert before.is_removed
    assert not form.place_button.isChecked()
    window._update_actions()
    assert _picker(window) is not before
    assert len(_drawn_m(window)) == 8


@needs_3d
def test_a_model_that_leaves_the_view_ends_the_placing(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[object] = []  # an error in a slot of Qt fails no test by itself
    monkeypatch.setattr(sys, "excepthook", lambda *error: raised.append(error))
    window = session.start()
    form = _complete(window)
    form.place_button.click()
    _view(window).remove_actor(window._model_actor)
    assert raised == []
    assert window._chill_picker is None
    assert not form.place_button.isChecked()


def test_chills_typed_while_the_project_is_saved_are_asked_about(session: _Session) -> None:
    window = session.start(view_3d=False)
    first = session.folder / "wedge.mrcast"
    second = session.export("box", trimesh.creation.box(extents=(50.0, 50.0, 50.0)))
    session.open(second)
    window.chills_action.trigger()
    assert window.set_mold_top("-z")
    session.answers = [_BUTTONS.Save, _BUTTONS.Cancel]
    assert window.open_recent_project(first)
    assert window.is_busy
    _complete(window)
    session.finish_job()
    assert window.project_path == second.with_suffix(".mrcast")
    assert len(window.chill_panel.forms) == 1
    assert session.questions[-1] == "The chills have unsaved changes. Save them?"


def test_saving_a_model_as_a_project_keeps_its_chills(session: _Session) -> None:
    window = session.start(view_3d=False)
    assert window.load_model(session.model, "mm")
    body = window.chill_panel.scroll_area.widget()
    assert body is not None
    assert not body.isEnabled(), "nothing can be typed that the other casting would remove"
    session.finish_job()
    assert body.isEnabled()
    _complete(window)
    typed = window.chill_panel.chills()
    assert window.save_project_as(session.folder / "new.mrcast")
    session.finish_job()
    assert window.chill_panel.chills() == typed


def test_the_chills_never_replace_the_open_project(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = session.start(view_3d=False)
    _complete(window)
    path = window._project_path
    assert path is not None
    window._project_path = other = session.folder / "project.json"  # whatever its name
    other.write_bytes(path.read_bytes())
    errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: errors.append(box.text()))
    assert not window.chill_panel.save_file(other)
    window._project_path = path
    assert other.read_bytes() == path.read_bytes()
    assert len(errors) == 1


def test_the_numbers_follow_the_language(session: _Session) -> None:
    window = session.start(view_3d=False)
    form = _complete(window)
    form.numbers["width_m"][0].edit.setText("20.5")
    typed = window.chill_panel.chills()
    window.set_language("pl")
    assert form.numbers["width_m"][0].edit.text() == "20,5"
    assert window.chill_panel.windowTitle() == "Ochładzalniki"
    assert window.chill_panel.chills() == typed
    window.set_language("en")


@needs_3d
def test_closing_while_placing_leaves_no_picker(session: _Session) -> None:
    window = session.start()
    _complete(window).place_button.click()
    session.answers = [_BUTTONS.Discard]
    assert window.close()
    assert window._chill_picker is None


def test_closing_the_window_asks_about_unsaved_chills(session: _Session) -> None:
    window = session.start(view_3d=False)
    _complete(window)
    session.answers = [_BUTTONS.Cancel]
    assert not window.close()
    assert session.questions == ["The chills have unsaved changes. Save them?"]
    assert len(window.chill_panel.forms) == 1
    session.answers = [_BUTTONS.Discard]
    assert window.close()
