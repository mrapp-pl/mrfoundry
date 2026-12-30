"""The pick mode that places the ingates on the casting in the 3D view.

The clicks and drags are real Qt mouse events on a shown 3D view, so these tests need a VTK
OpenGL context and are skipped on the Windows CI runners, as test_view_3d_keys.py. The
expected places come from the camera math of this file, not from VTK's picker.
"""

import gc
import math
import os
import sys
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh

if TYPE_CHECKING:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.ingate_picking import IngatePicker
    from mrfoundry.app.main_window import MainWindow, View3D

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(
        sys.platform == "win32" and "CI" in os.environ,
        reason="the Windows CI runners cannot create a VTK OpenGL context",
    ),
]

Vector = NDArray[np.float64]

_SIZE_M = np.array((0.1, 0.08, 0.06))
"""Edges of the box used as the casting."""
_OFFSETS_M = {"origin": (0.0, 0.0, 0.0), "far": (1000.0, -2000.0, 500.0)}
"""Lowest corner of the box: a part near the origin and one far from it."""
# Places on the box as fractions of its edges; the isometric view shows these three faces.
_TOP = (0.4, 0.5, 1.0)
_BACK = (0.6, 1.0, 0.4)
_RIGHT = (1.0, 0.6, 0.5)
_ON_SURFACE_M = 1e-9


@pytest.fixture(params=list(_OFFSETS_M))
def corner_m(request: pytest.FixtureRequest) -> Vector:
    return np.array(_OFFSETS_M[request.param])


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    corner_m: Vector,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    shown = create_main_window(qapp, settings, language="en", view_3d=True)
    shown.show()
    shown.activateWindow()
    assert QTest.qWaitForWindowActive(shown), "the window must be active for its shortcuts"
    view = shown.plotter
    assert view is not None
    if not view.isValid():
        # Without an OpenGL context (offscreen) Qt does not pass the size of the view on.
        assert view.render_window is not None
        view.render_window.SetSize(view.width(), view.height())
    shown.show_surface(_box(corner_m))
    qapp.processEvents()
    yield shown
    dispose_window(qapp, shown)


def _box(corner_m: Vector) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh((((0.0, 0.0, 0.0), (0.1, 0.08, 0.06)),))
    return SurfaceMesh.from_arrays(np.asarray(mesh.vertices) + corner_m, mesh.faces)


@pytest.fixture
def view(window: "MainWindow") -> "View3D":
    from mrfoundry.app.main_window import View3D

    assert isinstance(window.plotter, View3D)
    return window.plotter


@pytest.fixture
def picker(window: "MainWindow", view: "View3D") -> "IngatePicker":
    from mrfoundry.app.ingate_picking import IngatePicker

    assert window._model_actor is not None
    started = IngatePicker(view, window._model_actor)
    started.start()
    return started


def _pixel(view: "View3D", point_m: Vector) -> "QPoint":
    """Return where the camera shows ``point_m``, in widget coordinates."""
    from PySide6.QtCore import QPoint

    camera = view.renderer.GetActiveCamera()
    position = np.array(camera.GetPosition())
    forward = np.array(camera.GetFocalPoint()) - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, camera.GetViewUp())
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    ray = point_m - position
    half_height = math.tan(math.radians(camera.GetViewAngle()) / 2) * (ray @ forward)
    return QPoint(
        round(view.width() / 2 + (ray @ right) / half_height * view.height() / 2),
        round(view.height() / 2 - (ray @ up) / half_height * view.height() / 2),
    )


def _pixel_size_m(view: "View3D") -> float:
    """Upper bound of the distance on a face of the box that two pixels cover."""
    camera = view.renderer.GetActiveCamera()
    half_angle = math.radians(camera.GetViewAngle()) / 2
    # Each face is seen at an angle whose cosine is at least 1/2 in the isometric view.
    return float(2 * 2 * 2 * camera.GetDistance() * math.tan(half_angle) / view.height())


def _click(view: "View3D", at: "QPoint", modifier: str = "NoModifier") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mouseClick(view, Qt.MouseButton.LeftButton, getattr(Qt.KeyboardModifier, modifier), at)
    QTest.keyRelease(view, Qt.Key.Key_Shift)  # no modifier stays held


def _press(view: "View3D", at: "QPoint") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _move(view: "View3D", to: "QPoint", *, held: bool = True) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    buttons = Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(to),
        QPointF(view.mapToGlobal(to)),
        Qt.MouseButton.NoButton,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, event)


def _release(view: "View3D", at: "QPoint") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)


def _drag(view: "View3D", start: "QPoint", *stops: "QPoint") -> None:
    _press(view, start)
    for stop in stops:
        _move(view, stop)
    _release(view, stops[-1])


def _wheel_in(view: "View3D", at: "QPoint", notches: int) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    for _ in range(notches):
        event = QWheelEvent(
            QPointF(at),
            QPointF(view.mapToGlobal(at)),
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(view, event)


def _key(view: "View3D", name: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    # Shortcuts work only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(view.window())
    QTest.keyClick(view, getattr(Qt.Key, name))


def _camera(view: "View3D") -> list[tuple[float, ...]]:
    camera = view.renderer.GetActiveCamera()
    return [camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()]


def _place(corner_m: Vector, fractions: tuple[float, float, float]) -> Vector:
    return np.asarray(corner_m + np.array(fractions) * _SIZE_M)


def _place_points(view: "View3D", corner_m: Vector) -> list[Vector]:
    """Click on three faces and return the places clicked."""
    places = [_place(corner_m, fractions) for fractions in (_TOP, _BACK, _RIGHT)]
    for place in places:
        _click(view, _pixel(view, place))
    return places


def _assert_near(view: "View3D", point_m: tuple[float, ...], expected_m: Vector) -> None:
    assert np.linalg.norm(np.array(point_m) - expected_m) < _pixel_size_m(view)


def _assert_markers_match(picker: "IngatePicker") -> None:
    """Every point has its sphere and its number in the renderer, and nothing else is there."""
    props = picker._props
    assert len(picker._spheres) == len(picker.points_m)
    for sphere, point_m in zip(picker._spheres, picker.points_m, strict=True):
        assert props.IsItemPresent(sphere)
        np.testing.assert_allclose(sphere.center, point_m, rtol=0, atol=1e-6)
    if not picker.points_m:
        assert picker._labels is None
        return
    assert picker._labels is not None
    assert props.IsItemPresent(picker._labels)
    np.testing.assert_allclose(_label_points_m(picker), picker.points_m, rtol=0, atol=1e-6)
    assert _label_numbers(picker) == [str(n + 1) for n in range(len(picker.points_m))]


def _label_numbers(picker: "IngatePicker") -> list[str]:
    """Return the texts the label actor draws, in the order of its points."""
    assert picker._labels is not None
    hierarchy = picker._labels.GetMapper().GetInputAlgorithm()
    hierarchy.Update()
    labels = hierarchy.GetInput().GetPointData().GetAbstractArray("labels")
    return [str(labels.GetValue(i)) for i in range(labels.GetNumberOfValues())]


def _label_points_m(picker: "IngatePicker") -> Vector:
    assert picker._labels is not None
    hierarchy = picker._labels.GetMapper().GetInputAlgorithm()
    hierarchy.Update()
    points = hierarchy.GetInput().GetPoints()
    return np.array([points.GetPoint(i) for i in range(points.GetNumberOfPoints())])


def _show_plate(
    window: "MainWindow", corner_m: Vector, thickness_m: float, width_m: float = 0.5
) -> "IngatePicker":
    """Show a square plate in the top view and start a picker on it."""
    from mrfoundry.app.ingate_picking import IngatePicker
    from mrfoundry.app.main_window_camera import StandardView, show_standard_view

    mesh = t0.boxes_union_mesh((((0.0, 0.0, 0.0), (width_m, width_m, thickness_m)),))
    window.show_surface(SurfaceMesh.from_arrays(np.asarray(mesh.vertices) + corner_m, mesh.faces))
    show_standard_view(window, StandardView.TOP)
    assert window.plotter is not None
    assert window._model_actor is not None
    started = IngatePicker(window.plotter, window._model_actor)
    started.start()
    return started


def test_a_click_returns_the_point_on_the_surface_in_model_coordinates(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    assert view.window().focusWidget() is view  # also when another window is active
    changes: list[int] = []
    picker.points_changed.connect(lambda: changes.append(len(picker.points_m)))

    places = _place_points(view, corner_m)

    assert len(picker.points_m) == 3
    for point_m, place in zip(picker.points_m, places, strict=True):
        assert all(type(value) is float for value in point_m)
        _assert_near(view, point_m, place)
    top, back, right = (np.array(point_m) - corner_m for point_m in picker.points_m)
    assert top[2] == pytest.approx(_SIZE_M[2], abs=_ON_SURFACE_M)
    assert back[1] == pytest.approx(_SIZE_M[1], abs=_ON_SURFACE_M)
    assert right[0] == pytest.approx(_SIZE_M[0], abs=_ON_SURFACE_M)
    assert changes == [1, 2, 3]
    _assert_markers_match(picker)


def test_a_click_beside_the_casting_adds_nothing(view: "View3D", picker: "IngatePicker") -> None:
    from PySide6.QtCore import QPoint

    _click(view, QPoint(3, view.height() // 2))
    assert picker.points_m == ()
    _assert_markers_match(picker)


def test_a_click_does_not_turn_the_camera(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    before = _camera(view)
    at = _pixel(view, _place(corner_m, _TOP))
    _drag(view, at, at + QPoint(2, 1))  # a shaky click
    assert len(picker.points_m) == 1
    _assert_near(view, picker.points_m[0], _place(corner_m, _TOP))
    assert _camera(view) == before


def test_a_camera_drag_in_the_mode_places_no_point(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    at = _pixel(view, _place(corner_m, _TOP))
    before = _camera(view)
    _drag(view, at, at + QPoint(30, 0), at + QPoint(60, 20))
    turned = _camera(view)
    assert turned != before
    # A drag that comes back to where it started is no click either.
    _drag(view, at, at + QPoint(40, 0), at)
    assert picker.points_m == ()
    # The camera has let go of the mouse.
    after = _camera(view)
    _move(view, at + QPoint(50, 50), held=False)
    assert _camera(view) == after


def test_a_camera_drag_in_the_mode_turns_the_camera_as_outside_it(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    at = _pixel(view, _place(corner_m, _TOP))
    camera = view.renderer.GetActiveCamera()
    position, focal_point, up = _camera(view)
    _drag(view, at, at + QPoint(30, 0), at + QPoint(60, 20))
    inside = _camera(view)
    picker.stop()
    camera.SetPosition(*position)
    camera.SetFocalPoint(*focal_point)
    camera.SetViewUp(*up)
    _drag(view, at, at + QPoint(30, 0), at + QPoint(60, 20))
    # The rotation is applied in one step or two, which differs only in the second order.
    np.testing.assert_allclose(np.array(inside), np.array(_camera(view)), rtol=0, atol=0.02)


def test_a_click_with_shift_goes_to_the_camera(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _click(view, _pixel(view, _place(corner_m, _TOP)), "ShiftModifier")
    assert picker.points_m == ()


def test_the_right_button_ends_a_click_that_has_not_been_released(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    at = _pixel(view, _place(corner_m, _TOP))
    _press(view, at)
    QTest.mouseClick(view, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, at)
    _release(view, at)
    assert picker.points_m == ()


def test_dragging_a_marker_moves_its_point_over_the_surface(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    _place_points(view, corner_m)
    top, back, right = picker.points_m
    before = _camera(view)
    changes: list[tuple[object, ...]] = []
    picker.points_changed.connect(lambda: changes.append(picker.points_m))
    target = _place(corner_m, (0.2, 1.0, 0.7))

    # Over the edge of the casting and back: beside it the point waits.
    _drag(
        view,
        _pixel(view, np.array(back)),
        QPoint(3, view.height() // 2),
        _pixel(view, target),
    )

    assert picker.points_m[0] == top
    assert picker.points_m[2] == right
    _assert_near(view, picker.points_m[1], target)
    assert picker.points_m[1][1] == pytest.approx(corner_m[1] + _SIZE_M[1], abs=_ON_SURFACE_M)
    assert picker.selected_index == 1
    assert _camera(view) == before
    assert changes == [picker.points_m]
    _assert_markers_match(picker)


def test_a_marker_dropped_beside_the_casting_stays_at_its_last_place(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    _place_points(view, corner_m)
    points = picker.points_m
    _drag(view, _pixel(view, np.array(points[0])), QPoint(3, view.height() // 2))
    assert picker.points_m == points


def test_a_click_on_a_marker_selects_it_and_delete_renumbers_the_rest(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _place_points(view, corner_m)
    top, back, right = picker.points_m
    assert picker.selected_index == 2
    old = picker._spheres[0].prop.color
    assert picker._spheres[2].prop.color != old

    _click(view, _pixel(view, np.array(top)))
    assert list(picker.points_m) == [top, back, right]
    assert picker.selected_index == 0
    assert picker._spheres[0].prop.color != old
    assert picker._spheres[2].prop.color == old
    _key(view, "Key_Delete")
    assert list(picker.points_m) == [back, right]
    assert picker.selected_index is None
    _assert_markers_match(picker)

    _key(view, "Key_Delete")  # nothing is selected
    assert list(picker.points_m) == [back, right]
    _click(view, _pixel(view, np.array(top)))
    assert picker.points_m[:2] == (back, right)
    assert len(picker.points_m) == 3
    _assert_markers_match(picker)


def test_delete_point_refuses_an_index_without_a_point(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _place_points(view, corner_m)
    for index in (-1, 3):
        with pytest.raises(IndexError):
            picker.delete_point(index)
    assert len(picker.points_m) == 3


def test_a_marker_behind_the_casting_does_not_take_the_click(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from mrfoundry.app.main_window_camera import StandardView, show_standard_view

    show_standard_view(window, StandardView.TOP)
    _click(view, _pixel(view, _place(corner_m, (0.5, 0.5, 1.0))))
    show_standard_view(window, StandardView.BOTTOM)
    _click(view, _pixel(view, _place(corner_m, (0.5, 0.5, 0.0))))
    assert [round((point_m[2] - corner_m[2]) / _SIZE_M[2]) for point_m in picker.points_m] == [1, 0]


def test_esc_leaves_the_mode_and_keeps_the_points(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit

    states: list[bool] = []
    picker.active_changed.connect(states.append)
    _place_points(view, corner_m)
    points = picker.points_m
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor

    _key(view, "Key_Escape")
    assert not picker.is_active
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
    before = _camera(view)
    _click(view, _pixel(view, _place(corner_m, (0.8, 0.2, 1.0))))
    _key(view, "Key_Delete")
    assert picker.points_m == points
    assert _camera(view) == before
    _assert_markers_match(picker)

    picker.start()
    edit = QLineEdit(window)
    window.tool_bar.addWidget(edit)
    QApplication.processEvents()  # a widget that is not shown yet gets no focus
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(window)
    edit.setFocus()
    assert edit.hasFocus()
    QTest.keyClick(edit, Qt.Key.Key_Escape)
    assert states == [False, True, False]


def test_esc_during_a_marker_drag_keeps_the_place_reached(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _place_points(view, corner_m)
    changes: list[tuple[object, ...]] = []
    picker.points_changed.connect(lambda: changes.append(picker.points_m))
    target = _pixel(view, _place(corner_m, (0.2, 1.0, 0.7)))
    before = _camera(view)
    _press(view, _pixel(view, np.array(picker.points_m[1])))
    _move(view, target)
    _key(view, "Key_Escape")
    moved = picker.points_m
    assert changes == [moved]
    _move(view, _pixel(view, _place(corner_m, _BACK)))
    _release(view, target)
    assert picker.points_m == moved
    assert _camera(view) == before


def test_a_lost_release_ends_the_drag(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _place_points(view, corner_m)
    sent: list[object] = []
    picker.points_changed.connect(lambda: sent.append("changed"))
    picker.point_placed.connect(lambda *placed: sent.append(placed))
    target = _place(corner_m, (0.2, 1.0, 0.7))
    _press(view, _pixel(view, np.array(picker.points_m[1])))
    _move(view, _pixel(view, target))
    moved = picker.points_m
    _assert_near(view, moved[1], target)
    assert not sent, "the drag has not ended"

    # The button went up elsewhere, so the view only sees a move without it.
    elsewhere = _pixel(view, _place(corner_m, (0.7, 1.0, 0.6)))
    _move(view, elsewhere, held=False)
    assert picker.points_m == moved
    assert sent == ["changed", (2, moved[1])]

    # A button pressed elsewhere does not go on with the drag.
    _move(view, elsewhere)
    assert picker.points_m == moved
    assert len(sent) == 2, "the end of the drag is sent once"


def test_the_camera_and_the_zoom_to_a_point_work_as_before(
    window: "MainWindow",
    view: "View3D",
    picker: "IngatePicker",
    corner_m: Vector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    from mrfoundry.app.main_window_camera import model_point_under_cursor

    _place_points(view, corner_m)
    at = _pixel(view, _place(corner_m, _TOP))
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: view.mapToGlobal(at)))
    for active in (True, False):
        if not active:
            picker.stop()
        # The surface behind the marker, not the marker.
        point_m = model_point_under_cursor(window)
        assert point_m is not None
        assert point_m[2] == pytest.approx(corner_m[2] + _SIZE_M[2], abs=_ON_SURFACE_M)
    before = _camera(view)
    _drag(view, at, at + QPoint(5, 0))  # no drag threshold outside the mode
    assert _camera(view) != before
    assert len(picker.points_m) == 3


@pytest.mark.parametrize("active", [True, False])
def test_removing_the_model_removes_the_markers_and_the_observer(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector, active: bool
) -> None:
    from PySide6.QtWidgets import QApplication

    _place_points(view, corner_m)
    if not active:
        picker.stop()
    props = picker._props
    actors = [*picker._spheres, picker._labels]
    assert props.HasObserver("ModifiedEvent")

    window.show_surface(_box(corner_m))
    QApplication.processEvents()

    assert not any(props.IsItemPresent(actor) for actor in actors)
    assert not props.HasObserver("ModifiedEvent")
    assert picker.points_m == ()
    assert not picker.is_active
    _click(view, _pixel(view, _place(corner_m, _TOP)))
    assert picker.points_m == ()
    with pytest.raises(RuntimeError):
        picker.start()
    # The next model gets its own picker.
    from mrfoundry.app.ingate_picking import IngatePicker

    assert window._model_actor is not None
    successor = IngatePicker(view, window._model_actor)
    successor.start()
    _place_points(view, corner_m)
    assert len(successor.points_m) == 3
    _assert_markers_match(successor)


def test_a_removed_picker_is_not_kept_alive(
    window: "MainWindow", view: "View3D", corner_m: Vector
) -> None:
    from mrfoundry.app.ingate_picking import IngatePicker

    assert window._model_actor is not None
    picker = IngatePicker(view, window._model_actor)
    picker.start()
    _place_points(view, corner_m)
    reference = weakref.ref(picker)
    picker.remove()
    picker.remove()  # a second call does nothing
    del picker
    gc.collect()
    assert reference() is None


def test_closing_the_view_removes_the_markers_and_the_observer(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    _place_points(view, corner_m)
    props = picker._props
    assert window.close()
    assert not props.HasObserver("ModifiedEvent")
    assert picker._spheres == []
    assert picker._labels is None
    assert not picker.is_active


def test_the_model_must_be_shown(window: "MainWindow", view: "View3D") -> None:
    import pyvista as pv

    from mrfoundry.app.ingate_picking import IngatePicker

    with pytest.raises(ValueError, match="must be shown"):
        IngatePicker(view, pv.Actor())


@pytest.mark.parametrize("way", ["model", "remove"])
def test_only_the_markers_go_with_the_model_or_the_picker(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector, way: str
) -> None:
    before = view.renderer.GetViewProps().GetNumberOfItems()
    _place_points(view, corner_m)
    _drag(
        view,
        _pixel(view, np.array(picker.points_m[1])),
        _pixel(view, _place(corner_m, (0.2, 1.0, 0.7))),
    )
    # Three spheres and one actor for the numbers, also after they were drawn again.
    assert view.renderer.GetViewProps().GetNumberOfItems() == before + 4
    if way == "model":
        assert window._model_actor is not None
        view.remove_actor(window._model_actor)
        before -= 1
    else:
        picker.remove()
    assert view.renderer.GetViewProps().GetNumberOfItems() == before
    assert not picker._props.HasObserver("ModifiedEvent")


def test_other_actors_in_front_of_the_casting_are_ignored(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    import pyvista as pv

    place = _place(corner_m, _TOP)
    cover = view.add_mesh(pv.Sphere(radius=0.01), reset_camera=False)
    cover.SetPosition(*place)
    _click(view, _pixel(view, place))
    _assert_near(view, picker.points_m[0], place)


@pytest.mark.usefixtures("picker")
def test_a_marker_in_a_close_view_of_a_plate_is_not_cut_open(
    window: "MainWindow", view: "View3D", corner_m: Vector
) -> None:
    from mrfoundry.app.main_window_camera import zoom_view

    picker = _show_plate(window, corner_m, 0.01)
    for _ in range(10):
        zoom_view(window, zoom_in=True)
    at = view.rect().center()
    _click(view, at)
    _click(view, at)  # through a hole in the marker this would add a second point
    assert len(picker.points_m) == 1
    camera = view.renderer.GetActiveCamera()
    top_m = picker.points_m[0][2] + picker._radius_m(picker.points_m[0])
    assert camera.GetClippingRange()[0] < camera.GetPosition()[2] - top_m


@pytest.mark.usefixtures("picker")
def test_a_marker_on_the_other_side_of_a_thin_wall_does_not_take_the_click(
    window: "MainWindow", view: "View3D", corner_m: Vector
) -> None:
    from mrfoundry.app.main_window_camera import StandardView, show_standard_view

    thickness_m = 0.004
    picker = _show_plate(window, corner_m, thickness_m)
    at = view.rect().center()
    _click(view, at)
    assert picker._radius_m(picker.points_m[0]) > thickness_m
    show_standard_view(window, StandardView.BOTTOM)
    _click(view, at)
    heights_m = [point_m[2] - corner_m[2] for point_m in picker.points_m]
    assert heights_m == pytest.approx([thickness_m, 0.0], abs=_ON_SURFACE_M)
    _click(view, at)  # this one is on the near side
    assert len(picker.points_m) == 2
    assert picker.selected_index == 1


def test_a_press_after_a_lost_release_reports_the_moved_point(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    _place_points(view, corner_m)
    changes: list[tuple[object, ...]] = []
    picker.points_changed.connect(lambda: changes.append(picker.points_m))
    _press(view, _pixel(view, np.array(picker.points_m[1])))
    _move(view, _pixel(view, _place(corner_m, (0.2, 1.0, 0.7))))
    _press(view, QPoint(3, view.height() // 2))
    assert changes == [picker.points_m]


def test_a_release_far_from_the_press_is_no_click(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QPoint

    at = _pixel(view, _place(corner_m, _TOP))
    _press(view, at)
    _release(view, at + QPoint(100, 0))
    assert picker.points_m == ()


def test_a_click_while_the_middle_button_pans_adds_nothing(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    at = _pixel(view, _place(corner_m, _TOP))
    left, middle = Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton
    for kind, buttons in (
        (QEvent.Type.MouseButtonPress, left | middle),
        (QEvent.Type.MouseButtonRelease, middle),
    ):
        event = QMouseEvent(
            kind,
            QPointF(at),
            QPointF(view.mapToGlobal(at)),
            left,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(view, event)
    assert picker.points_m == ()


def test_a_click_on_a_scaled_display(
    view: "View3D",
    picker: "IngatePicker",
    corner_m: Vector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if view.isValid():
        pytest.skip("with an OpenGL context Qt sets the size of the render window itself")
    assert view.render_window is not None
    scale = 2
    monkeypatch.setattr(view, "devicePixelRatioF", lambda: float(scale))
    view.render_window.SetSize(scale * view.width(), scale * view.height())
    place = _place(corner_m, _TOP)
    _click(view, _pixel(view, place))
    _assert_near(view, picker.points_m[0], place)


def _point(place: Vector) -> tuple[float, float, float]:
    x_m, y_m, z_m = map(float, place)
    return x_m, y_m, z_m


def test_points_of_a_list_get_its_numbers(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    top, back, right = (_point(_place(corner_m, fractions)) for fractions in (_TOP, _BACK, _RIGHT))
    changes: list[object] = []
    picker.points_changed.connect(lambda: changes.append("changed"))
    picker.point_placed.connect(lambda *placed: changes.append(placed))
    picker.point_deleted.connect(changes.append)

    picker.set_points([None, back, None, right])
    assert list(picker.numbers) == [2, 4]
    assert picker.points_m == (back, right)
    assert not changes, "the caller knows its own points"

    # A click fills in the first number without a point.
    _click(view, _pixel(view, _place(corner_m, _TOP)))
    assert list(picker.numbers) == [1, 2, 4]
    assert picker.points_m[0] == pytest.approx(top, abs=_pixel_size_m(view))
    assert picker.selected_index == 0
    assert changes == ["changed", (1, picker.points_m[0])]

    # The selection stays when other points change, and ends when its own point does.
    placed = picker.points_m[0]
    picker.set_points([placed, back, right])
    assert picker.selected_index == 0
    picker.set_points([None, back, top, right])
    assert picker.selected_index is None

    changes.clear()
    picker.delete_point(0)
    assert list(picker.numbers) == [2, 3]
    assert picker.points_m == (top, right)
    assert changes == ["changed", 2]


@pytest.mark.parametrize(
    ("before", "selected", "after", "expected"),
    [
        pytest.param("ABCD", 2, "BCD", 1, id="the row above removed"),
        pytest.param("ABCD", 1, "ABC", 1, id="the row below removed"),
        pytest.param("ABCD", 1, "ACD", None, id="the selected row removed"),
        pytest.param("-ABC", 1, "ABC", 1, id="a row without a point removed"),
        pytest.param("ABC", 1, "-BC", 0, id="a point above being typed"),
        pytest.param("AB", 1, "CD", None, id="a file with other ingates"),
        pytest.param("A", 0, "B", None, id="a file with one other ingate"),
        pytest.param("AB", 1, "CBD", 1, id="a file with an ingate at the selected point"),
        pytest.param("AB", 1, "AD", None, id="the selected point edited"),
        pytest.param("AB", 1, "AB", 1, id="nothing changed"),
        # Which of two ingates at the same point is left cannot be seen from the points.
        pytest.param("ABB", 1, "BB", None, id="same point, the row above removed"),
        pytest.param("BB", 0, "B", None, id="same point, one of them removed"),
        pytest.param("BBA", 0, "BA", None, id="same point, one of three removed"),
        pytest.param("AB", 1, "BB", None, id="another point becomes the same"),
    ],
)
def test_the_selection_never_goes_to_another_ingate(
    view: "View3D",
    picker: "IngatePicker",
    corner_m: Vector,
    before: str,
    selected: int,
    after: str,
    expected: int | None,
) -> None:
    fractions = {"A": _TOP, "B": _BACK, "C": _RIGHT, "D": (0.7, 0.2, 1.0)}
    points = {name: _point(_place(corner_m, place)) for name, place in fractions.items()}
    picker.set_points([points.get(name) for name in before])
    picker._select(selected)

    picker.set_points([points.get(name) for name in after])

    assert picker.selected_index == expected
    red = [index for index, sphere in enumerate(picker._spheres) if sphere.prop.color == "red"]
    assert red == ([] if expected is None else [expected])
    _key(view, "Key_Delete")
    left = [points[name] for name in after if name != "-"]
    if expected is not None:
        del left[expected]
    assert list(picker.points_m) == left


def test_a_dragged_point_is_sent_with_its_number(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    placed: list[tuple[int, object]] = []
    picker.point_placed.connect(lambda number, point: placed.append((number, point)))
    x_m, y_m, z_m = map(float, _place(corner_m, _TOP))
    picker.set_points([None, (x_m, y_m, z_m)])
    _drag(view, _pixel(view, _place(corner_m, _TOP)), _pixel(view, _place(corner_m, (0.6, 0.5, 1))))
    assert placed == [(2, picker.points_m[0])]
    assert picker.points_m[0] != (x_m, y_m, z_m)


@pytest.mark.parametrize("end", ["release", "Esc"])
def test_a_drag_goes_on_when_the_list_still_has_the_point_from_before_it(
    view: "View3D", picker: "IngatePicker", corner_m: Vector, end: str
) -> None:
    placed: list[tuple[int, object]] = []
    picker.point_placed.connect(lambda number, point: placed.append((number, point)))
    top, back = (_point(_place(corner_m, fractions)) for fractions in (_TOP, _BACK))
    half_way, target = (_place(corner_m, (x, 0.5, 1.0)) for x in (0.5, 0.7))
    listed = [None, back, top]
    picker.set_points(listed)
    _press(view, _pixel(view, np.array(top)))
    picker.set_points(listed)  # also before the mouse has moved
    _move(view, _pixel(view, half_way))
    dragged = picker.points_m
    _assert_near(view, dragged[1], half_way)

    picker.set_points(listed)
    assert picker.points_m == dragged, "the marker stays under the mouse"
    assert picker.selected_index == 1
    _move(view, _pixel(view, target))
    picker.set_points(listed)
    assert not placed, "the drag has not ended"
    if end == "Esc":
        _key(view, "Key_Escape")
    _release(view, _pixel(view, target))

    assert placed == [(3, picker.points_m[1])]
    _assert_near(view, picker.points_m[1], target)
    assert picker.points_m[0] == back
    np.testing.assert_allclose(picker._spheres[1].center, picker.points_m[1], rtol=0, atol=1e-6)

    # After the drag the list decides again, also when it takes the old point back.
    picker.set_points(listed)
    assert picker.points_m == (back, top)


@pytest.mark.parametrize(
    "after",
    [
        pytest.param("BC", id="the dragged row removed"),
        pytest.param("AB", id="another row removed"),
        pytest.param("DBC", id="the dragged row edited"),
        pytest.param("ABD", id="another row edited"),
        pytest.param("ABCD", id="a row added"),
        pytest.param("D", id="a file with another ingate"),
        pytest.param("", id="no points"),
    ],
)
def test_a_change_of_the_list_ends_the_drag(
    view: "View3D", picker: "IngatePicker", corner_m: Vector, after: str
) -> None:
    placed: list[object] = []
    picker.point_placed.connect(lambda *sent: placed.append(sent))
    fractions = {"A": _TOP, "B": _BACK, "C": _RIGHT, "D": (0.7, 0.2, 1.0)}
    points = {name: _point(_place(corner_m, place)) for name, place in fractions.items()}
    picker.set_points([points[name] for name in "ABC"])
    _press(view, _pixel(view, np.array(points["A"])))
    _move(view, _pixel(view, _place(corner_m, (0.5, 0.5, 1.0))))
    assert picker.points_m[0] != points["A"]

    picker.set_points([points[name] for name in after])
    target = _pixel(view, _place(corner_m, (0.6, 0.5, 1.0)))
    _move(view, target)
    _release(view, target)

    assert list(picker.points_m) == [points[name] for name in after]
    _assert_markers_match(picker)
    assert not placed


def test_a_point_far_from_the_casting_has_no_marker_and_does_not_move_the_view(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    top = _point(_place(corner_m, _TOP))
    window.reset_view()
    before = _camera(view)
    picker.set_points([(1e300, 0.0, 0.0), top])
    window.reset_view()
    clipping = view.renderer.GetActiveCamera().GetClippingRange()
    assert all(map(math.isfinite, clipping))
    for now, was in zip(_camera(view), before, strict=True):
        assert now == pytest.approx(was, abs=0.02)
    # It keeps its number: a click goes on with the next one.
    _click(view, _pixel(view, _place(corner_m, _BACK)))
    assert list(picker.numbers) == [1, 2, 3]


def test_a_removed_picker_takes_no_points(
    window: "MainWindow", picker: "IngatePicker", corner_m: Vector
) -> None:
    assert not picker.is_removed
    window.show_surface(_box(corner_m))
    assert picker.is_removed
    picker.set_points([_point(_place(corner_m, _TOP))])
    assert picker.points_m == ()


@pytest.mark.usefixtures("picker")
@pytest.mark.parametrize("view_name", ["TOP", "ISOMETRIC"])
def test_a_second_click_selects_the_marker_at_every_zoom_of_the_wheel(
    window: "MainWindow", view: "View3D", corner_m: Vector, view_name: str
) -> None:
    from mrfoundry.app.main_window_camera import StandardView, show_standard_view

    picker = _show_plate(window, corner_m, 0.02, width_m=1.0)
    show_standard_view(window, StandardView[view_name])
    at = view.rect().center()
    camera = view.renderer.GetActiveCamera()
    closest_m = math.inf
    for notch in range(40):
        _click(view, at)
        assert len(picker.points_m) == 1, notch
        point_m = picker.points_m[0]
        closest_m = min(closest_m, math.dist(point_m, camera.GetPosition()))
        _click(view, at)
        assert picker.points_m == (point_m,), notch
        assert picker.selected_index == 0
        picker.delete_point(0)
        _wheel_in(view, at, 1)
    # A marker has a radius of 21 mm in the view of the whole plate.
    assert closest_m < 0.01


@pytest.mark.usefixtures("picker")
def test_two_close_ingates_can_be_placed_selected_and_dragged_after_zooming_in(
    window: "MainWindow", view: "View3D", corner_m: Vector
) -> None:
    picker = _show_plate(window, corner_m, 0.02, width_m=1.0)
    _wheel_in(view, view.rect().center(), 14)
    first = corner_m + np.array((0.5, 0.5, 0.02))
    second = first + np.array((0.005, 0.0, 0.0))
    _click(view, _pixel(view, first))
    _click(view, _pixel(view, second))
    assert len(picker.points_m) == 2
    for index, place in enumerate((first, second)):
        _assert_near(view, picker.points_m[index], place)
        _click(view, _pixel(view, place))
        assert len(picker.points_m) == 2
        assert picker.selected_index == index
    for index, place in enumerate((first, second)):
        target = place + np.array((0.0, 0.01, 0.0))
        _drag(view, _pixel(view, place), _pixel(view, target))
        assert len(picker.points_m) == 2
        _assert_near(view, picker.points_m[index], target)


def test_a_place_seen_through_a_cut_marker_belongs_to_it(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    at = _pixel(view, _place(corner_m, _TOP))
    _click(view, at)
    point_m = picker.points_m[0]
    camera = view.renderer.GetActiveCamera()
    # The near plane between the front of the marker and its point.
    forward = np.array(camera.GetDirectionOfProjection())
    depth_m = float((np.array(point_m) - camera.GetPosition()) @ forward)
    near_m = depth_m - 0.1 * float(np.ptp(picker._spheres[0].bounds[4:]))
    camera.SetClippingRange(near_m, 2 * depth_m)
    _click(view, at)
    assert picker.points_m == (point_m,)


@pytest.mark.parametrize("view_name", ["FRONT", "RIGHT", "TOP", "ISOMETRIC"])
def test_the_markers_have_their_full_size_in_a_view_of_the_whole_model(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector, view_name: str
) -> None:
    from mrfoundry.app.main_window_camera import StandardView, show_standard_view

    diagonal_m = float(np.linalg.norm(_SIZE_M))
    picker.set_points([_point(_place(corner_m, (x, y, 1.0))) for x in (0, 1) for y in (0, 1)])
    _wheel_in(view, view.rect().center(), 10)
    heights_m = [np.ptp(sphere.bounds[4:]) for sphere in picker._spheres]
    assert max(heights_m) < 0.015 * diagonal_m, "zoomed in they are smaller"
    show_standard_view(window, StandardView[view_name])
    fitted_m = [np.ptp(sphere.bounds[4:]) for sphere in picker._spheres]
    # The diameter: 3 % of the diagonal of the box, for each marker.
    assert fitted_m == pytest.approx([0.03 * diagonal_m] * 4, rel=1e-6)


def test_a_removed_picker_leaves_the_camera_alone(
    view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    camera = view.renderer.GetActiveCamera()
    tag = picker._camera_observer_tag
    assert camera.GetCommand(tag) is not None
    picker.remove()
    assert camera.GetCommand(tag) is None


def test_a_view_of_the_whole_model_does_not_depend_on_the_zoom_before_it(
    window: "MainWindow", view: "View3D", picker: "IngatePicker", corner_m: Vector
) -> None:
    from mrfoundry.app.main_window_camera import refit_untouched_view

    corners = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    picker.set_points([_point(_place(corner_m, corner)) for corner in corners])
    window.reset_view()
    before = _camera(view)
    _wheel_in(view, view.rect().center(), 10)
    assert _camera(view) != before
    window.reset_view()
    np.testing.assert_allclose(np.array(_camera(view)), np.array(before), rtol=0, atol=1e-6)
    # The window still knows this view as one that the user has not moved.
    assert window._fitted_camera is not None
    assert window._fitted_camera.is_untouched(view.renderer)
    refit_untouched_view(window)
    np.testing.assert_allclose(np.array(_camera(view)), np.array(before), rtol=0, atol=1e-6)
