"""The risers of the list in the 3D view, and placing them with the mouse (needs Qt).

The clicks and drags are real Qt mouse events on a shown 3D view, so most of these tests need a VTK
OpenGL context and are skipped on the Windows CI runners, as test_ingate_picking.py. The expected
places come from the camera math of this file, not from VTK's picker. Every size is a test value
that is easy to follow, not an engineering value.
"""

import math
import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pyvista as pv
import trimesh
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.riser_file import read_riser_file
from mrfoundry.app.riser_picking import RiserPicker
from mrfoundry.app.thermocouple_picking import ThermocouplePicker

pytestmark = pytest.mark.gui

needs_3d = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)

_BUTTONS = QMessageBox.StandardButton
_JOB_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 20
_NEAR_M = 2e-3
"""More than two pixels cover on a face of the box in the isometric view."""
_ROUNDING_M = 1e-6
"""Vertices in the 3D view are single precision."""

type Point = tuple[float, float, float]

# Places on the top face of the box of 200 x 100 x 100 mm, which the isometric view shows.
_LEFT: Point = (0.05, 0.05, 0.1)
_MIDDLE: Point = (0.1, 0.05, 0.1)
_RIGHT: Point = (0.16, 0.05, 0.1)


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

    def start(self, *, view_3d: bool = True, risers: int = 0) -> MainWindow:
        """Show a window with a project of the box, and ``risers`` new risers in the panel."""
        self.window = create_main_window(self.app, self.settings, language="en", view_3d=view_3d)
        self.window.show()
        self.window.activateWindow()
        self.new_project("first")
        self.window.risers_action.trigger()
        for _ in range(risers):
            self.window.riser_panel.add_button.click()
        self.settle()
        if view_3d:
            self.fit_view()
        return self.window

    def new_project(self, name: str) -> None:
        assert self.window.create_project(self.model, "mm", self.folder / f"{name}.mrcast")
        self.finish_job()
        assert self.window.set_mold_top("+z")
        self.settle()

    def fit_view(self) -> None:
        view = self.window.plotter
        assert view is not None
        if not view.isValid():
            # Without an OpenGL context (offscreen) Qt does not pass the size of the view on.
            assert view.render_window is not None
            view.render_window.SetSize(view.width(), view.height())
        self.window.reset_view()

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


def _picker(window: MainWindow) -> RiserPicker:
    picker = window._riser_view.picker
    assert picker is not None
    return picker


def _is_placing(window: MainWindow) -> bool:
    picker = window._riser_view.picker
    return picker is not None and picker.is_active


def _drawn(window: MainWindow) -> dict[int, pv.Actor]:
    """The visible risers in the 3D view, by their numbers."""
    picker = window._riser_view.picker
    if picker is None:
        return {}
    actors = dict(zip(picker.numbers, picker._spheres, strict=True))
    present = _view(window).renderer.GetViewProps()
    assert all(present.IsItemPresent(actor) for actor in actors.values())
    return {number: actor for number, actor in actors.items() if actor.GetVisibility()}


def _size_m(actor: pv.Actor) -> tuple[float, float, float]:
    x_low, x_high, y_low, y_high, z_low, z_high = actor.GetBounds()
    return x_high - x_low, y_high - y_low, z_high - z_low


def _type_base(window: MainWindow, index: int, point_m: Point) -> None:
    form = window.riser_panel.forms[index]
    for entry, value_m in zip(form.base, point_m, strict=True):
        entry.edit.setText(f"{value_m * 1000:g}")


def _type_size(window: MainWindow, index: int, *sizes_mm: str) -> None:
    form = window.riser_panel.forms[index]
    form.kind.set_choice("open")
    entries = (form.body_d, form.body_h, form.neck_d, form.neck_h)
    for entry, text in zip(entries, sizes_mm, strict=False):
        entry.edit.setText(text)


def _place(window: MainWindow, index: int) -> None:
    window.riser_panel.forms[index].place_button.click()


def _base(window: MainWindow, index: int = 0) -> Point:
    base = window.riser_panel.base_points_m[index]
    assert base is not None
    return base


def _highlighted(window: MainWindow) -> list[int]:
    forms = window.riser_panel.forms
    return [index for index, form in enumerate(forms) if form.heading.autoFillBackground()]


# -- placing ---------------------------------------------------------------------------


@needs_3d
def test_a_click_sets_the_base_point_and_the_file_has_it(session: _Session) -> None:
    window = session.start(risers=1)
    panel = window.riser_panel
    before = _camera(window)
    _place(window, 0)
    assert _is_placing(window)
    assert not panel.forms[0].place_note.isHidden()
    _click(window, _pixel(window, _MIDDLE))
    assert _base(window) == pytest.approx(_MIDDLE, abs=_NEAR_M)
    assert _base(window)[2] == pytest.approx(0.1, abs=1e-9), "on the face"
    _type_size(window, 0, "40", "60")
    [spec] = panel.riser_specs()
    assert spec.placement.base_m == _base(window)
    assert spec.placement.axis == (0.0, 0.0, 1.0)
    path = session.folder / "risers.json"
    assert panel.save_file(path)
    assert read_riser_file(path) == (spec,)
    assert not panel.is_modified
    assert _camera(window) == before


@needs_3d
def test_a_second_click_moves_the_same_riser_and_keeps_its_axis(session: _Session) -> None:
    window = session.start(risers=1)
    for entry, text in zip(window.riser_panel.forms[0].axis, "100", strict=True):
        entry.edit.setText(text)
    _place(window, 0)
    _click(window, _pixel(window, _LEFT))
    _click(window, _pixel(window, _RIGHT))
    assert _base(window) == pytest.approx(_RIGHT, abs=_NEAR_M)
    assert [entry.value for entry in window.riser_panel.forms[0].axis] == [1.0, 0.0, 0.0]
    assert len(window.riser_panel.forms) == 1


@needs_3d
def test_a_click_beside_the_casting_places_nothing(session: _Session) -> None:
    window = session.start(risers=1)
    _place(window, 0)
    _click(window, QPoint(3, 3))
    assert window.riser_panel.base_points_m == (None,)
    assert _is_placing(window)


@needs_3d
def test_esc_ends_the_placing_and_the_riser_stays(session: _Session) -> None:
    window = session.start(risers=1)
    button = window.riser_panel.forms[0].place_button
    _place(window, 0)
    _click(window, _pixel(window, _MIDDLE))
    placed = _base(window)
    assert window.focusWidget() is window.plotter
    _escape(window)
    assert not _is_placing(window)
    assert not button.isChecked()
    assert window.focusWidget() is button
    _click(window, _pixel(window, _RIGHT))
    assert _base(window) == placed
    assert list(_drawn(window)) == [1]


@needs_3d
def test_the_button_ends_the_placing_too(session: _Session) -> None:
    window = session.start(risers=2)
    first, second = (form.place_button for form in window.riser_panel.forms)
    first.click()
    second.click()
    assert _is_placing(window)
    assert (first.isChecked(), second.isChecked()) == (False, True)
    second.click()
    assert not _is_placing(window)
    assert (first.isChecked(), second.isChecked()) == (False, False)


@needs_3d
def test_the_delete_key_deletes_no_riser(session: _Session) -> None:
    window = session.start(risers=1)
    _place(window, 0)
    _click(window, _pixel(window, _MIDDLE))
    placed = _base(window)
    QTest.keyClick(_view(window), Qt.Key.Key_Delete)
    QTest.keyClick(_view(window), Qt.Key.Key_Backspace)
    assert window.riser_panel.base_points_m == (placed,)


def test_without_a_3d_view_there_is_no_button(session: _Session) -> None:
    window = session.start(view_3d=False, risers=1)
    _type_base(window, 0, _MIDDLE)
    _type_size(window, 0, "40", "60")
    assert window.riser_panel.forms[0].place_button.isHidden()
    assert len(window.riser_panel.riser_specs()) == 1


# -- what is drawn ---------------------------------------------------------------------


@needs_3d
def test_the_drawing_follows_the_numbers_of_the_panel(session: _Session) -> None:
    window = session.start(risers=1)
    before = _camera(window)
    assert _drawn(window) == {}
    _type_base(window, 0, _MIDDLE)
    mark = _drawn(window)[1]
    assert mark.GetCenter() == pytest.approx(_MIDDLE, abs=_ROUNDING_M)
    assert max(_size_m(mark)) < 0.01

    _type_size(window, 0, "40", "60")
    body = _drawn(window)[1]
    assert _size_m(body) == pytest.approx((0.04, 0.04, 0.06), abs=_ROUNDING_M)
    assert body.GetCenter() == pytest.approx((0.1, 0.05, 0.13), abs=_ROUNDING_M)

    _type_size(window, 0, "40", "60", "20", "10")
    assert _size_m(_drawn(window)[1]) == pytest.approx((0.04, 0.04, 0.07), abs=_ROUNDING_M)
    points = np.asarray(_drawn(window)[1].GetMapper().GetInput().GetPoints().GetData())
    neck = points[points[:, 2] < 0.01 - _ROUNDING_M]
    assert np.linalg.norm(neck[:, :2], axis=1).max() == pytest.approx(0.01, abs=_ROUNDING_M)

    for entry, text in zip(window.riser_panel.forms[0].axis, "100", strict=True):
        entry.edit.setText(text)
    x_low, x_high, *_rest = _drawn(window)[1].GetBounds()
    assert (x_low, x_high) == pytest.approx((0.1, 0.17), abs=_ROUNDING_M)

    window.riser_panel.forms[0].body_h.edit.setText("")  # a missing size leaves the mark
    assert max(_size_m(_drawn(window)[1])) < 0.01
    window.riser_panel.forms[0].base[1].edit.setText("")
    assert _drawn(window) == {}
    assert _camera(window) == before


@needs_3d
def test_the_drawing_is_that_of_the_valid_risers(session: _Session) -> None:
    window = session.start(risers=3)
    for index, point_m in enumerate((_LEFT, _MIDDLE, _RIGHT)):
        _type_base(window, index, point_m)
        _type_size(window, index, "20", "30")
    panel = window.riser_panel
    panel.forms[1].id.edit.setText("riser_1")  # the id of the first riser
    assert [spec is None for spec in panel.specs_by_riser] == [False, True, False]
    assert tuple(spec for spec in panel.specs_by_riser if spec) == panel.riser_specs()
    drawn = _drawn(window)
    heights = {number: _size_m(actor)[2] for number, actor in drawn.items()}
    assert heights[1] == pytest.approx(0.03, abs=_ROUNDING_M)
    assert heights[2] < 0.01
    assert heights[3] == pytest.approx(0.03, abs=_ROUNDING_M)
    panel.delete_riser(0)
    drawn = _drawn(window)
    assert [drawn[number].GetCenter()[0] for number in (1, 2)] == pytest.approx(
        [_MIDDLE[0], _RIGHT[0]], abs=_ROUNDING_M
    )


@needs_3d
def test_typing_errors_do_not_empty_the_view(session: _Session) -> None:
    window = session.start(risers=2)
    _type_base(window, 0, (100.0, 0.05, 0.1))
    _type_base(window, 1, _MIDDLE)
    _type_size(window, 1, "40", "60000")
    drawn = _drawn(window)
    assert list(drawn) == [2]
    assert max(_size_m(drawn[2])) < 0.01, "the mark only"
    assert len(window.riser_panel.riser_specs()) == 1, "the list is not concerned"


@needs_3d
def test_in_a_low_window_the_pressed_button_stays_in_sight(session: _Session) -> None:
    window = session.start(risers=2)
    window.resize(1000, 420)
    session.settle()
    panel = window.riser_panel
    button = panel.forms[1].place_button
    panel.scroll_area.ensureWidgetVisible(button)
    session.settle()
    button.click()
    session.settle()
    assert _highlighted(window) == [1]
    assert button.visibleRegion().boundingRect() == button.rect()


# -- choosing and dragging -------------------------------------------------------------


def _two_risers(session: _Session) -> MainWindow:
    """Risers of 20 mm diameter and 30 mm height at the left and the right."""
    window = session.start(risers=2)
    for index, point_m in enumerate((_LEFT, _RIGHT)):
        _type_base(window, index, point_m)
        _type_size(window, index, "20", "30")
    assert window.riser_panel.is_complete
    return window


def _on_body(window: MainWindow, base_m: Point) -> QPoint:
    """The middle of a body of 30 mm height."""
    return _pixel(window, (base_m[0], base_m[1], base_m[2] + 0.015))


@needs_3d
def test_a_click_on_a_riser_selects_it_for_the_next_click(session: _Session) -> None:
    window = _two_risers(session)
    assert _highlighted(window) == []
    _place(window, 0)
    assert _highlighted(window) == [0]
    colors = {number: actor.prop.color for number, actor in _drawn(window).items()}
    assert colors[1] != colors[2]
    _click(window, _on_body(window, _RIGHT))
    assert _highlighted(window) == [1]
    swapped = {number: actor.prop.color for number, actor in _drawn(window).items()}
    assert swapped == {1: colors[2], 2: colors[1]}
    buttons = [form.place_button.isChecked() for form in window.riser_panel.forms]
    assert buttons == [False, True]
    assert window.riser_panel.base_points_m == (_LEFT, _RIGHT), "a selection moves nothing"
    _click(window, _pixel(window, _MIDDLE))
    assert _base(window, 0) == _LEFT
    assert _base(window, 1) == pytest.approx(_MIDDLE, abs=_NEAR_M)


@needs_3d
def test_a_drag_moves_the_riser_over_the_casting(session: _Session) -> None:
    window = _two_risers(session)
    panel = window.riser_panel
    path = session.folder / "risers.json"
    assert panel.save_file(path)
    before = _camera(window)
    _place(window, 0)
    # The right riser, by its body: the base point follows and does not jump to the mouse.
    start = _on_body(window, _RIGHT)
    way = _pixel(window, _MIDDLE) - _pixel(window, _RIGHT)
    _press(window, start)
    _move(window, start + way / 2)
    assert _MIDDLE[0] < _base(window, 1)[0] < _RIGHT[0], "the panel follows during the drag"
    _move(window, start + way)
    dragged = _base(window, 1)
    assert dragged == pytest.approx(_MIDDLE, abs=_NEAR_M)
    _move(window, QPoint(3, 3))
    assert _base(window, 1) == dragged, "beside the casting it stays"
    _release(window, QPoint(3, 3))
    assert _highlighted(window) == [1]
    assert panel.is_modified
    assert _base(window, 0) == _LEFT
    assert _drawn(window)[2].GetCenter()[:2] == pytest.approx(dragged[:2], abs=_ROUNDING_M)
    assert _camera(window) == before


@needs_3d
def test_a_mark_can_be_dragged(session: _Session) -> None:
    window = session.start(risers=1)
    _type_base(window, 0, _LEFT)
    _place(window, 0)
    _drag(window, _pixel(window, _LEFT), _pixel(window, _RIGHT))
    assert _base(window) == pytest.approx(_RIGHT, abs=_NEAR_M)


@needs_3d
def test_any_other_drag_turns_the_camera(session: _Session) -> None:
    window = _two_risers(session)
    before = _camera(window)
    at = _pixel(window, _MIDDLE)
    _place(window, 0)
    _drag(window, at, at + QPoint(60, 0))
    assert _camera(window) != before
    assert window.riser_panel.base_points_m == (_LEFT, _RIGHT)
    # Without the mode, a drag on a riser is one of the camera too.
    _place(window, 0)
    assert not _is_placing(window)
    before = _camera(window)
    at = _on_body(window, _LEFT)
    _drag(window, at, at + QPoint(60, 0))
    assert _camera(window) != before
    assert window.riser_panel.base_points_m == (_LEFT, _RIGHT)


@needs_3d
def test_a_riser_behind_the_casting_can_be_selected_but_not_dragged(session: _Session) -> None:
    window = session.start(risers=2)
    # On the bottom face, on the far side of the casting, with a body wider than the box.
    bottom = (0.1, 0.05, 0.0)
    _type_base(window, 0, bottom)
    _type_size(window, 0, "300", "20")
    form = window.riser_panel.forms[0]
    for entry, text in zip(form.axis, ("0", "0", "-1"), strict=True):
        entry.edit.setText(text)
    session.fit_view()
    _place(window, 1)
    at = _pixel(window, (0.23, 0.05, 0.0))
    _click(window, at)
    assert _highlighted(window) == [0]
    before = _camera(window)
    _drag(window, at, at - QPoint(40, 0))
    assert _base(window) == bottom
    assert _camera(window) != before


# -- the ends of the placing -----------------------------------------------------------


@needs_3d
def test_deleting_the_riser_ends_its_placing(session: _Session) -> None:
    window = _two_risers(session)
    _place(window, 1)
    window.riser_panel.delete_riser(0)
    assert _is_placing(window), "the other riser is still there, with another number"
    _click(window, _pixel(window, _MIDDLE))
    assert _base(window) == pytest.approx(_MIDDLE, abs=_NEAR_M)
    window.riser_panel.delete_riser(0)
    assert not _is_placing(window)
    assert _drawn(window) == {}
    _click(window, _pixel(window, _MIDDLE))
    assert window.riser_panel.forms == []


@needs_3d
def test_another_list_ends_the_placing(session: _Session) -> None:
    window = _two_risers(session)
    path = session.folder / "risers.json"
    assert window.riser_panel.save_file(path)
    _place(window, 0)
    assert window.riser_panel.open_file(path)
    assert not _is_placing(window)
    assert list(_drawn(window)) == [1, 2]


@needs_3d
def test_another_project_removes_the_risers(session: _Session) -> None:
    window = _two_risers(session)
    _place(window, 0)
    old = _picker(window)
    session.answers = [_BUTTONS.Discard, _BUTTONS.Discard]
    assert window.create_project(session.model, "mm", session.folder / "second.mrcast")
    assert not old.is_active, "a riser placed while it loads would be lost"
    session.finish_job()
    assert old.is_removed
    assert _drawn(window) == {}
    window.riser_panel.add_button.click()
    session.fit_view()
    _place(window, 0)
    _click(window, _pixel(window, _MIDDLE))
    assert _base(window) == pytest.approx(_MIDDLE, abs=_NEAR_M)


@needs_3d
def test_save_as_keeps_the_risers_in_the_view(session: _Session) -> None:
    window = _two_risers(session)
    assert window.save_project_as(session.folder / "other.mrcast")
    session.finish_job()
    assert list(_drawn(window)) == [1, 2]


@needs_3d
def test_a_closed_panel_ends_the_placing_and_the_risers_stay(session: _Session) -> None:
    window = _two_risers(session)
    _place(window, 0)
    window.riser_panel.close()
    session.settle()
    assert not _is_placing(window)
    assert list(_drawn(window)) == [1, 2]


@needs_3d
def test_only_one_picker_is_in_the_mode(session: _Session) -> None:
    window = _two_risers(session)
    _place(window, 0)
    ingates = window.gating_input_panel
    ingates.place_button.click()
    assert not _is_placing(window)
    assert not window.riser_panel.forms[0].place_button.isChecked()
    _click(window, _pixel(window, _MIDDLE))
    assert ingates.ingate_points_m[0] == pytest.approx(_MIDDLE, abs=_NEAR_M)
    assert window.riser_panel.base_points_m == (_LEFT, _RIGHT)
    _place(window, 0)
    assert not ingates.place_button.isChecked()
    assert _is_placing(window)
    assert window.focusWidget() is window.plotter
    _escape(window)
    assert not _is_placing(window), "one shortcut answers Esc"


@needs_3d
def test_a_thermocouple_and_a_riser_are_not_placed_at_the_same_time(session: _Session) -> None:
    window = _two_risers(session)
    assert window._model_actor is not None
    assert window.surface_mesh is not None
    thermocouples = ThermocouplePicker(_view(window), window._model_actor, window.surface_mesh)
    _place(window, 0)
    thermocouples.start()
    assert not _is_placing(window)
    assert not window.riser_panel.forms[0].place_button.isChecked()
    _click(window, _pixel(window, _MIDDLE))
    assert window.riser_panel.base_points_m == (_LEFT, _RIGHT)
    _place(window, 0)
    assert not thermocouples.is_active
    _escape(window)
    assert not _is_placing(window), "one shortcut answers Esc"


@needs_3d
def test_closing_the_window_removes_the_risers(session: _Session) -> None:
    window = _two_risers(session)
    _place(window, 0)
    picker = _picker(window)
    session.answers = [_BUTTONS.Discard, _BUTTONS.Discard]
    assert window.close()
    assert picker.is_removed
    assert window._riser_view.picker is None
