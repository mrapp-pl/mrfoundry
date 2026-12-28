"""Transparent model, outline, stereo and zoom to a point in the View menu (issue #1911).

The window tests read the state of a 3D view that need not render, as in
test_main_window_camera.py; the F key itself is pressed in test_view_3d_keys.py. The tests that
read the picture or the size of the view are skipped on the Windows CI runners, which cannot
create the VTK OpenGL context.
"""

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.app.main_window_camera import CameraPose, StandardView, pose_at_point, standard_view
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, Shortcut

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_BOX_MM = (100.0, 80.0, 50.0)
_KEYS = {
    "wireframe_action": "Ctrl+Shift+W",
    "outline_action": "Ctrl+Shift+B",
    "stereo_action": "Ctrl+Shift+3",
}
_ZOOM = 1.21**2  # one zoom to a point is two notches of the mouse wheel
_needs_view = pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)


def test_the_shortcut_table_has_the_decided_keys() -> None:
    for name, key in _KEYS.items():
        assert WINDOW_SHORTCUTS[name] == Shortcut(fallback=key), name
    assert WINDOW_SHORTCUTS["zoom_to_point_action"] == Shortcut(fallback="F", view_3d_only=True)


def _isometric_pose() -> CameraPose:
    direction, up = standard_view(StandardView.ISOMETRIC, np.array([0.0, 0.0, 1.0]))
    center = np.array([0.3, -0.2, 0.1])
    return CameraPose(position_m=center + 0.5 * direction, focal_point_m=center, up=up)


def test_a_zoom_to_a_point_centers_it_and_keeps_the_viewing_direction() -> None:
    pose = _isometric_pose()
    point = np.array([0.35, -0.1, 0.12])
    moved = pose_at_point(pose, point, diagonal_m=0.2)
    np.testing.assert_allclose(moved.focal_point_m, point)
    np.testing.assert_allclose(
        moved.position_m - point, (pose.position_m - pose.focal_point_m) / _ZOOM
    )
    np.testing.assert_allclose(moved.up, pose.up)


def test_repeated_zooms_to_a_point_stop_near_it() -> None:
    pose = _isometric_pose()
    point = np.array([0.35, -0.1, 0.12])
    for _ in range(200):
        pose = pose_at_point(pose, point, diagonal_m=0.2)
    assert np.linalg.norm(pose.position_m - point) == pytest.approx(5e-3 * 0.2)


# -- the window --------------------------------------------------------------------------


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[..., "MainWindow"]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make(*, view_3d: bool = True) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=view_3d)
        if sys.platform != "win32" or "CI" not in os.environ:
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.set_language("en")
        dispose_window(qapp, window)


def _load_box(window: "MainWindow", folder: Path) -> None:
    import trimesh
    from PySide6.QtWidgets import QApplication

    model = folder / "block.stl"
    trimesh.creation.box(extents=list(_BOX_MM)).export(model, file_type="stl")
    assert window.load_model(model, "mm")
    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _view_state(window: "MainWindow") -> dict[str, bool]:
    """What the 3D view draws, read from VTK and not through the module under test."""
    plotter, model, outline = window.plotter, window._model_actor, window._outline_actor
    assert plotter is not None
    assert model is not None
    assert plotter.render_window is not None
    return {
        "wireframe_action": model.GetProperty().GetRepresentation() == 1,  # VTK_WIREFRAME
        "outline_action": outline is not None and bool(plotter.renderer.HasViewProp(outline)),
        "stereo_action": bool(plotter.render_window.GetStereoRender()),
    }


def _prop_count(window: "MainWindow") -> int:
    """How many objects the 3D view draws, also those the window no longer knows."""
    assert window.plotter is not None
    return int(window.plotter.renderer.GetViewProps().GetNumberOfItems())


def _checks(window: "MainWindow") -> dict[str, bool]:
    return {name: action.isChecked() for name, action in window.display_actions.items()}


@pytest.mark.gui
def test_the_actions_are_checkable_entries_of_the_view_menu(
    make_window: Callable[..., "MainWindow"],
) -> None:
    window = make_window(view_3d=False)
    assert set(window.display_actions) == set(_KEYS)
    entries = window.view_menu.actions()
    for name, action in window.display_actions.items():
        assert getattr(window, name) is action
        assert action in entries
        assert action.isCheckable()
    zoom = window.camera_actions["zoom_to_point_action"]
    assert zoom in entries
    assert not zoom.isCheckable()


@pytest.mark.gui
def test_a_held_key_runs_its_action_once(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window(view_3d=False)
    assert not any(action.autoRepeat() for action in window.display_actions.values())
    # A repeat would pick another point: the first step moves the chosen one to the center.
    assert not window.camera_actions["zoom_to_point_action"].autoRepeat()
    assert window.camera_actions["zoom_in_action"].autoRepeat()  # the moves do repeat


@pytest.mark.gui
def test_the_actions_are_disabled_without_a_shown_model(
    make_window: Callable[..., "MainWindow"],
) -> None:
    from mrfoundry.app import main_window_camera, main_window_display

    window = make_window(view_3d=False)
    assert not any(action.isEnabled() for action in window.display_actions.values())
    assert not window.camera_actions["zoom_to_point_action"].isEnabled()
    # The functions behind them do nothing either.
    main_window_display.set_wireframe(window, True)
    main_window_display.set_outline(window, True)
    main_window_display.set_stereo(window, True)
    main_window_camera.zoom_to_cursor(window)
    assert not any(_checks(window).values())


@pytest.mark.gui
@pytest.mark.parametrize("name", list(_KEYS))
def test_each_action_switches_its_part_of_the_view_on_and_off(
    make_window: Callable[..., "MainWindow"], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    window = make_window()
    action = window.display_actions[name]
    off = dict.fromkeys(_KEYS, False)
    assert action.isEnabled()
    assert _view_state(window) == _checks(window) == off
    count = _prop_count(window)
    rendered: list[tuple[dict[str, bool], int]] = []  # what each rendered frame shows
    monkeypatch.setattr(
        window.plotter,
        "render",
        lambda: rendered.append((_view_state(window), _prop_count(window))),
    )
    action.trigger()
    on = {**off, name: True}
    count_on = count + (name == "outline_action")  # the outline is an object of its own
    assert _view_state(window) == _checks(window) == on
    assert _prop_count(window) == count_on
    assert rendered[-1:] == [(on, count_on)]
    rendered.clear()
    action.trigger()
    assert _view_state(window) == _checks(window) == off
    assert _prop_count(window) == count
    assert rendered[-1:] == [(off, count)]


@pytest.mark.gui
def test_another_model_keeps_the_display_and_the_check_marks_show_it(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    for action in window.display_actions.values():
        action.trigger()
    first = window._model_actor
    _load_box(window, tmp_path)
    assert window._model_actor is not first
    assert _view_state(window) == _checks(window) == dict.fromkeys(_KEYS, True)
    # The outline is that of the new model.
    assert window._outline_actor is not None
    assert window.surface_mesh is not None
    low, high = window.surface_mesh.bounds_m
    bounds = np.array(window._outline_actor.GetBounds())
    np.testing.assert_allclose(bounds[::2], low, atol=1e-7)
    np.testing.assert_allclose(bounds[1::2], high, atol=1e-7)

    for action in window.display_actions.values():
        action.trigger()
    _load_box(window, tmp_path)
    assert _view_state(window) == _checks(window) == dict.fromkeys(_KEYS, False)


@pytest.mark.gui
def test_a_check_mark_follows_the_view_and_not_the_last_click(
    make_window: Callable[..., "MainWindow"],
) -> None:
    window = make_window()
    assert window._model_actor is not None
    window._model_actor.GetProperty().SetRepresentationToWireframe()
    window._update_actions()
    assert _checks(window)["wireframe_action"]


@pytest.mark.gui
def test_stereo_is_the_red_and_blue_kind(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window()
    window.display_actions["stereo_action"].trigger()
    assert window.plotter is not None
    assert window.plotter.render_window is not None
    assert window.plotter.render_window.GetStereoTypeAsString() == "RedBlue"


def _put_cursor_over(window: "MainWindow", point_m: tuple[float, float, float]) -> None:
    """Move the mouse cursor to where ``point_m`` is drawn in the 3D view."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    plotter = window.plotter
    assert plotter is not None
    assert plotter.render_window is not None
    scale = plotter.devicePixelRatioF()
    # A view without its first frame does not know the size of the widget yet.
    plotter.render_window.SetSize(round(plotter.width() * scale), round(plotter.height() * scale))
    renderer = plotter.renderer
    renderer.SetWorldPoint(*point_m, 1.0)
    renderer.WorldToDisplay()
    x_px, y_px, _depth = renderer.GetDisplayPoint()
    position = QPoint(round(x_px / scale), round(plotter.height() - 1 - y_px / scale))
    assert plotter.rect().contains(position)
    QCursor.setPos(plotter.mapToGlobal(position))


def _camera(window: "MainWindow") -> tuple[np.ndarray, np.ndarray]:
    assert window.plotter is not None
    camera = window.plotter.camera
    return np.array(camera.GetPosition()), np.array(camera.GetFocalPoint())


@pytest.mark.gui
@_needs_view
@pytest.mark.parametrize("wireframe", [False, True])
def test_the_point_under_the_cursor_becomes_the_center_of_the_view(
    make_window: Callable[..., "MainWindow"], tmp_path: Path, wireframe: bool
) -> None:
    window = make_window()
    _load_box(window, tmp_path)
    window.camera_actions["isometric_view_action"].trigger()
    if wireframe:
        window.display_actions["wireframe_action"].trigger()
    assert window.surface_mesh is not None
    low, high = window.surface_mesh.bounds_m
    # On the top face, away from the center and from the edges of the two triangles.
    target = low + np.array([0.8, 0.3, 1.0]) * (high - low)
    _put_cursor_over(window, tuple(target))
    position, focal_point = _camera(window)

    window.camera_actions["zoom_to_point_action"].trigger()

    new_position, new_focal_point = _camera(window)
    # The cursor is on a whole pixel, so the point is met to within about one.
    np.testing.assert_allclose(new_focal_point, target, atol=1e-3)
    assert new_focal_point[2] == pytest.approx(high[2], abs=1e-6)
    np.testing.assert_allclose(
        new_position - new_focal_point, (position - focal_point) / _ZOOM, atol=1e-9
    )


@pytest.mark.gui
@_needs_view
def test_zoom_to_a_point_does_nothing_beside_the_model(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    window = make_window()
    _load_box(window, tmp_path)
    window.camera_actions["isometric_view_action"].trigger()
    window.display_actions["outline_action"].trigger()
    assert window.surface_mesh is not None
    center = window.surface_mesh.bounds_m.mean(axis=0)
    _put_cursor_over(window, tuple(center))
    before = _camera(window)
    assert window.plotter is not None
    corner = window.plotter.mapToGlobal(QPoint(2, 2))  # in the view, beside the model
    outside = window.plotter.mapToGlobal(QPoint(window.plotter.width() // 2, -5))
    for position in (corner, outside):
        QCursor.setPos(position)
        window.camera_actions["zoom_to_point_action"].trigger()
        np.testing.assert_array_equal(_camera(window), before)
    _put_cursor_over(window, tuple(center))  # and over the model it does move
    window.camera_actions["zoom_to_point_action"].trigger()
    assert not np.array_equal(_camera(window), before)


@pytest.mark.gui
def test_the_texts_are_translated(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window(view_3d=False)
    actions = {
        **window.display_actions,
        "zoom_to_point_action": window.camera_actions["zoom_to_point_action"],
    }
    assert [action.text() for action in actions.values()] == [
        "&Transparent model (wireframe)",
        "Show &outline",
        "Stereo re&d/blue",
        "&Zoom to the point under the cursor",
    ]
    english = {name: (action.text(), action.statusTip()) for name, action in actions.items()}
    window.set_language("pl")
    for name, action in actions.items():
        assert action.text() != english[name][0], name
        assert action.statusTip() != english[name][1], name
