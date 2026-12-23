"""Standard views and keyboard camera moves (issue #1773).

The first tests check the camera math and need no window. The window tests read the camera of a
3D view that need not render, as in test_main_window_view_actions.py; the keys themselves are
pressed in test_view_3d_keys.py.
"""

import math
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.app.main_window_camera import (
    CameraPose,
    Direction,
    StandardView,
    Vector,
    panned_pose,
    rotated_pose,
    standard_view,
    view_frame,
    zoomed_pose,
)
from mrfoundry.app.main_window_mold import oblique_view_vector
from mrfoundry.app.project_panel import MOLD_TOP_LABELS
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, Shortcut
from mrfoundry.project import MoldOrientation, MoldUpAxis

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_BOX_MM = (100.0, 80.0, 50.0)
_LONG_BOX_MM = (400.0, 40.0, 40.0)
_BAR_MM = (2000.0, 20.0, 20.0)
_TALL_BOX_MM = (40.0, 40.0, 120.0)
_VIEW_ANGLE_DEG = 30.0
_DIAGONAL_M = 0.2
_TOLERANCE = 1e-9
_UPS = [*MOLD_TOP_LABELS]

_KEYS = {
    "front_view_action": "Ctrl+1",
    "back_view_action": "Ctrl+2",
    "left_view_action": "Ctrl+3",
    "right_view_action": "Ctrl+4",
    "top_view_action": "Ctrl+5",
    "bottom_view_action": "Ctrl+6",
    "isometric_view_action": "Ctrl+7",
}
_VIEW_KEYS = {
    "rotate_left_15_action": "Left",
    "rotate_right_15_action": "Right",
    "rotate_up_15_action": "Up",
    "rotate_down_15_action": "Down",
    "rotate_left_90_action": "Shift+Left",
    "rotate_right_90_action": "Shift+Right",
    "rotate_up_90_action": "Shift+Up",
    "rotate_down_90_action": "Shift+Down",
    "pan_left_action": "Ctrl+Left",
    "pan_right_action": "Ctrl+Right",
    "pan_up_action": "Ctrl+Up",
    "pan_down_action": "Ctrl+Down",
    "zoom_in_action": "+",
    "zoom_out_action": "-",
    "zoom_to_point_action": "F",
}


def _close(actual: object, expected: object) -> None:
    np.testing.assert_allclose(
        np.asarray(actual, dtype=float), np.asarray(expected, dtype=float), atol=_TOLERANCE
    )


def _up(axis: MoldUpAxis) -> Vector:
    return np.asarray(MoldOrientation.from_axis(axis).up, dtype=np.float64)


def _pose(view: StandardView, up: Vector | None = None) -> CameraPose:
    """A camera in ``view``, at a center that is not the origin."""
    direction, view_up = standard_view(view, np.array([0.0, 0.0, 1.0]) if up is None else up)
    center = np.array([0.3, -0.2, 0.1])
    unit = direction / np.linalg.norm(direction)
    return CameraPose(position_m=center + 0.5 * unit, focal_point_m=center, up=view_up)


def _in_picture(pose: CameraPose, point: Vector) -> tuple[float, float]:
    """Where ``point`` is in the picture: to the right of its center and above it."""
    forward = pose.focal_point_m - pose.position_m
    right = np.cross(forward, pose.up)
    offset = point - pose.position_m
    depth = float(offset @ forward)
    return float(offset @ right) / depth, float(offset @ pose.up) / depth


# -- the table of keys -------------------------------------------------------------------


def test_the_shortcut_table_has_the_decided_keys() -> None:
    for name, key in _KEYS.items():
        assert WINDOW_SHORTCUTS[name] == Shortcut(fallback=key), name
    for name, key in _VIEW_KEYS.items():
        assert WINDOW_SHORTCUTS[name] == Shortcut(fallback=key, view_3d_only=True), name
    limited = {name for name, shortcut in WINDOW_SHORTCUTS.items() if shortcut.view_3d_only}
    assert limited == set(_VIEW_KEYS)


# -- standard views ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("view", "looks_along", "picture_up"),
    [
        (StandardView.FRONT, (0, 1, 0), (0, 0, 1)),
        (StandardView.BACK, (0, -1, 0), (0, 0, 1)),
        (StandardView.LEFT, (1, 0, 0), (0, 0, 1)),
        (StandardView.RIGHT, (-1, 0, 0), (0, 0, 1)),
        (StandardView.TOP, (0, 0, -1), (0, 1, 0)),
        (StandardView.BOTTOM, (0, 0, 1), (0, -1, 0)),
        (StandardView.ISOMETRIC, (-1, -1, -1), (0, 0, 1)),
    ],
)
def test_the_standard_views_of_a_model_with_z_up(
    view: StandardView, looks_along: tuple[int, ...], picture_up: tuple[int, ...]
) -> None:
    direction, up = standard_view(view, np.array([0.0, 0.0, 1.0]))
    _close(-direction, looks_along)
    _close(up, picture_up)


@pytest.mark.parametrize("axis", _UPS)
def test_the_view_frame_is_right_handed_and_that_of_the_mold_top_view(axis: MoldUpAxis) -> None:
    up = _up(axis)
    right, back = view_frame(up)
    _close(np.array([right, back, up]) @ np.array([right, back, up]).T, np.eye(3))
    _close(np.cross(right, back), up)
    _close(right + back + up, oblique_view_vector(up))


def test_the_view_frame_of_an_oblique_mold_top() -> None:
    up = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    right, back = view_frame(up)
    _close(np.array([right, back, up]) @ np.array([right, back, up]).T, np.eye(3))
    _close(right + back + up, oblique_view_vector(up))


@pytest.mark.parametrize("axis", _UPS)
def test_the_mold_top_is_the_top_of_the_standard_views(axis: MoldUpAxis) -> None:
    up = _up(axis)
    for view in StandardView:
        direction, view_up = standard_view(view, up)
        if view is StandardView.TOP:
            _close(direction, up)
        elif view is StandardView.BOTTOM:
            _close(direction, -up)
        else:
            _close(view_up, up)


# -- moves -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        (Direction.LEFT, StandardView.RIGHT),
        (Direction.RIGHT, StandardView.LEFT),
        (Direction.UP, StandardView.BOTTOM),
        (Direction.DOWN, StandardView.TOP),
    ],
)
@pytest.mark.parametrize("axis", _UPS)
def test_a_large_rotation_leads_from_front_to_the_next_standard_view(
    axis: MoldUpAxis, direction: Direction, expected: StandardView
) -> None:
    turned = rotated_pose(_pose(StandardView.FRONT, _up(axis)), direction, 90.0)
    wanted = _pose(expected, _up(axis))
    _close(turned.position_m, wanted.position_m)
    _close(turned.focal_point_m, wanted.focal_point_m)
    _close(turned.up, wanted.up)


@pytest.mark.parametrize("view", list(StandardView))
@pytest.mark.parametrize(
    ("there", "back"), [(Direction.LEFT, Direction.RIGHT), (Direction.UP, Direction.DOWN)]
)
def test_small_rotations_add_up_and_undo_each_other(
    view: StandardView, there: Direction, back: Direction
) -> None:
    start = _pose(view)
    pose = start
    for _ in range(6):
        pose = rotated_pose(pose, there, 15.0)
    large = rotated_pose(start, there, 90.0)
    _close(pose.position_m, large.position_m)
    _close(pose.up, large.up)
    for _ in range(6):
        pose = rotated_pose(pose, back, 15.0)
    _close(pose.position_m, start.position_m)


@pytest.mark.parametrize("move", ["rotate", "pan"])
@pytest.mark.parametrize(
    ("direction", "right", "up"),
    [
        (Direction.LEFT, -1, 0),
        (Direction.RIGHT, 1, 0),
        (Direction.UP, 0, 1),
        (Direction.DOWN, 0, -1),
    ],
)
def test_the_model_moves_in_the_picture_as_the_arrow_points(
    move: str, direction: Direction, right: int, up: int
) -> None:
    pose = _pose(StandardView.FRONT)
    # A point of the model between the center and the camera: a rotation moves it too.
    point = pose.focal_point_m + 0.1 * (pose.position_m - pose.focal_point_m)
    moved = (
        rotated_pose(pose, direction, 15.0)
        if move == "rotate"
        else panned_pose(pose, direction, _VIEW_ANGLE_DEG)
    )
    x, y = _in_picture(moved, point)
    assert (
        round(np.sign(x) * (abs(x) > _TOLERANCE)),
        round(np.sign(y) * (abs(y) > _TOLERANCE)),
    ) == (
        right,
        up,
    )


def test_a_pan_step_is_a_tenth_of_the_shown_height_and_keeps_the_direction() -> None:
    pose = _pose(StandardView.ISOMETRIC)
    moved = panned_pose(pose, Direction.UP, _VIEW_ANGLE_DEG)
    shift = moved.focal_point_m - pose.focal_point_m
    _close(moved.position_m - pose.position_m, shift)
    distance = np.linalg.norm(pose.position_m - pose.focal_point_m)
    height = 2.0 * distance * math.tan(math.radians(_VIEW_ANGLE_DEG / 2))
    assert np.linalg.norm(shift) == pytest.approx(0.1 * height)


def test_zooming_in_and_out_again_gives_the_same_view() -> None:
    pose = _pose(StandardView.ISOMETRIC)
    nearer = zoomed_pose(pose, zoom_in=True, diagonal_m=_DIAGONAL_M)
    _close((pose.position_m - pose.focal_point_m) / 1.21, nearer.position_m - pose.focal_point_m)
    again = zoomed_pose(nearer, zoom_in=False, diagonal_m=_DIAGONAL_M)
    _close(again.position_m, pose.position_m)


@pytest.mark.parametrize("zoom_in", [True, False])
def test_a_held_zoom_key_stops_and_keeps_the_viewing_direction(zoom_in: bool) -> None:
    start = _pose(StandardView.ISOMETRIC)
    pose = start
    for _ in range(1000):
        pose = zoomed_pose(pose, zoom_in=zoom_in, diagonal_m=_DIAGONAL_M)
    offset = pose.position_m - pose.focal_point_m
    distance = float(np.linalg.norm(offset))
    assert distance == pytest.approx((5e-3 if zoom_in else 1e2) * _DIAGONAL_M)
    first = start.position_m - start.focal_point_m
    np.testing.assert_allclose(offset / distance, first / np.linalg.norm(first), atol=1e-6)


@pytest.mark.parametrize("zoom_in", [True, False])
def test_a_camera_beyond_a_zoom_limit_does_not_jump_back(zoom_in: bool) -> None:
    pose = _pose(StandardView.FRONT)
    # The mouse has no limit, so the camera can be beyond that of the keys: here the limit
    # follows from a model far larger (zoom in) or smaller (zoom out) than the distance.
    moved = zoomed_pose(pose, zoom_in=zoom_in, diagonal_m=1e6 if zoom_in else 1e-6)
    _close(moved.position_m, pose.position_m)


# -- the window --------------------------------------------------------------------------


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[..., "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make(*, view_3d: bool = True) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=view_3d)
        # The Windows CI runners cannot create the VTK OpenGL context: there the window is
        # not shown, and the tests read its camera only.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


def _camera(window: "MainWindow") -> CameraPose:
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    return CameraPose(
        position_m=np.array(camera.GetPosition()),
        focal_point_m=np.array(camera.GetFocalPoint()),
        up=np.array(camera.GetViewUp()),
    )


def _direction(pose: CameraPose) -> Vector:
    """The unit vector from the center of the view to the camera."""
    offset: Vector = pose.position_m - pose.focal_point_m
    return offset / np.linalg.norm(offset)


@pytest.mark.gui
def test_every_camera_action_is_in_the_view_menu(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window(view_3d=False)
    assert set(window.camera_actions) == {*_KEYS, *_VIEW_KEYS}
    in_menus = [
        action
        for menu in (window.standard_views_menu, window.move_view_menu)
        for action in menu.actions()
        if not action.isSeparator()
    ]
    in_menus.append(window.view_menu.actions()[-2])  # Zoom to the point under the cursor
    assert in_menus == list(window.camera_actions.values())
    for menu in (window.standard_views_menu, window.move_view_menu):
        assert menu.menuAction() in window.view_menu.actions()


@pytest.mark.gui
def test_the_camera_actions_are_disabled_without_a_3d_view(
    make_window: Callable[..., "MainWindow"],
) -> None:
    from mrfoundry.app import main_window_camera

    window = make_window(view_3d=False)
    assert not any(action.isEnabled() for action in window.camera_actions.values())
    # The functions behind them do nothing either.
    main_window_camera.show_standard_view(window, StandardView.FRONT)
    main_window_camera.rotate_view(window, Direction.LEFT, 15.0)
    main_window_camera.pan_view(window, Direction.LEFT)
    main_window_camera.zoom_view(window, zoom_in=True)


@pytest.mark.gui
def test_the_camera_actions_stay_enabled_while_a_job_runs(
    make_window: Callable[..., "MainWindow"], monkeypatch: pytest.MonkeyPatch
) -> None:
    window = make_window()
    assert all(action.isEnabled() for action in window.camera_actions.values())
    monkeypatch.setattr(type(window), "is_busy", property(lambda _self: True))
    window._update_actions()
    assert all(action.isEnabled() for action in window.camera_actions.values())
    monkeypatch.undo()


@pytest.mark.gui
def test_a_standard_view_turns_the_camera_and_shows_the_whole_model(
    make_window: Callable[..., "MainWindow"],
) -> None:
    window = make_window()
    for view in StandardView:
        for _ in range(3):
            window.camera_actions["zoom_in_action"].trigger()
        window.camera_actions["pan_left_action"].trigger()
        window.camera_actions[f"{view.value}_view_action"].trigger()
        pose = _camera(window)
        direction, up = standard_view(view, np.array([0.0, 0.0, 1.0]))
        _close(_direction(pose), direction / np.linalg.norm(direction))
        _close(pose.up, up)
        window.reset_view()  # the whole model was shown already
        _close(_camera(window).position_m, pose.position_m)


@pytest.mark.gui
def test_the_moves_reach_the_camera(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window()
    window.camera_actions["front_view_action"].trigger()
    front = _camera(window)
    distance = np.linalg.norm(front.position_m - front.focal_point_m)

    window.camera_actions["rotate_left_90_action"].trigger()
    _close(_direction(_camera(window)), (1, 0, 0))  # the right side
    for _ in range(6):
        window.camera_actions["rotate_right_15_action"].trigger()
    _close(_camera(window).position_m, front.position_m)

    window.camera_actions["pan_up_action"].trigger()
    panned = _camera(window)
    assert panned.focal_point_m[2] < front.focal_point_m[2]  # the camera goes down
    window.camera_actions["pan_down_action"].trigger()
    _close(_camera(window).focal_point_m, front.focal_point_m)

    window.camera_actions["zoom_in_action"].trigger()
    zoomed = _camera(window)
    assert np.linalg.norm(zoomed.position_m - zoomed.focal_point_m) == pytest.approx(
        distance / 1.21
    )
    window.camera_actions["zoom_out_action"].trigger()
    _close(_camera(window).position_m, front.position_m)


def _show_box(window: "MainWindow", tmp_path: Path, extents_mm: tuple[float, ...]) -> None:
    """Make a new project from a box and wait until its model is shown."""
    import time

    import trimesh
    from PySide6.QtWidgets import QApplication

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=list(extents_mm)).export(model, file_type="stl")
    assert window.create_project(model, "mm", tmp_path / "block.mrcast")
    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


@pytest.mark.gui
def test_the_mold_top_is_up_in_the_standard_views(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    _show_box(window, tmp_path, _BOX_MM)

    assert window.set_mold_top("+y")
    chosen = _camera(window)
    window.camera_actions["front_view_action"].trigger()
    _close(_camera(window).up, (0, 1, 0))
    window.camera_actions["top_view_action"].trigger()
    _close(_direction(_camera(window)), (0, 1, 0))
    # Isometric is the view that choosing the mold top turned to.
    window.camera_actions["isometric_view_action"].trigger()
    _close(_camera(window).position_m, chosen.position_m)
    _close(_camera(window).up, chosen.up)


@pytest.mark.gui
def test_the_whole_parting_plane_is_within_the_clipping_range(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    """A long model from the side: the plane reaches in front of and behind it (issue #1927)."""
    window = make_window()
    _show_box(window, tmp_path, _LONG_BOX_MM)
    assert window.set_mold_top("+z")
    window.camera_actions["front_view_action"].trigger()
    for _ in range(2):
        window.camera_actions["rotate_down_15_action"].trigger()
    before = _camera(window)

    assert window.set_parting_plane(0.0)

    after = _camera(window)
    _close(after.position_m, before.position_m)
    _close(after.focal_point_m, before.focal_point_m)
    _close(after.up, before.up)
    assert window.plotter is not None
    assert window.parting_plane_actor is not None
    corners = np.asarray(window.parting_plane_actor.GetMapper().GetInput().points)
    depths_m = (corners - after.position_m) @ -_direction(after)
    near_m, far_m = window.plotter.renderer.GetActiveCamera().GetClippingRange()
    assert near_m < depths_m.min()
    assert depths_m.max() < far_m


@pytest.mark.gui
@pytest.mark.parametrize(
    ("extents_mm", "view_actions", "toward_corner"),
    [
        (_BAR_MM, ["right_view_action"], (1, 0, 0)),
        (_BOX_MM, ["right_view_action"], (1, 0, 0)),
        (_BOX_MM, ["isometric_view_action"], (1, 1, 1)),
        # From below, the arrow is behind the whole model: the far plane is farthest away.
        (_TALL_BOX_MM, ["isometric_view_action", "rotate_up_90_action"], (1, 1, -1)),
    ],
    ids=["bar-right", "box-right", "box-isometric", "tall-box-from-below"],
)
def test_the_zoom_limit_keeps_the_center_in_front_of_the_near_plane(
    make_window: Callable[..., "MainWindow"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extents_mm: tuple[float, ...],
    view_actions: list[str],
    toward_corner: tuple[int, ...],
) -> None:
    """Else the surface zoomed to is cut away and the inside is drawn (issue #2020)."""
    from mrfoundry.app import main_window_camera

    window = make_window()
    _show_box(window, tmp_path, extents_mm)
    assert window.plotter is not None
    # The middle of the end face, or the corner nearest to the camera. The box is centered.
    point_m = 0.5e-3 * np.asarray(extents_mm) * np.asarray(toward_corner)
    monkeypatch.setattr(main_window_camera, "model_point_under_cursor", lambda _window: point_m)

    def check_the_limit() -> None:
        cut_away = []
        for key in ("zoom_to_point_action", "zoom_in_action"):
            for name in view_actions:
                window.camera_actions[name].trigger()
            window.camera_actions["zoom_to_point_action"].trigger()  # centers the point
            for _ in range(60):
                window.camera_actions[key].trigger()
            pose = _camera(window)
            _close(pose.focal_point_m, point_m)
            distance_m = float(np.linalg.norm(pose.position_m - point_m))
            window.camera_actions[key].trigger()
            _close(_camera(window).position_m, pose.position_m)  # this is the limit
            assert window.plotter is not None
            near_m, _ = window.plotter.renderer.GetActiveCamera().GetClippingRange()
            if near_m >= distance_m:
                cut_away.append((key, near_m, distance_m))
        assert not cut_away

    check_the_limit()
    # The arrow and the plane reach beyond the model and move both clipping planes away.
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(-0.5e-3 * extents_mm[2])  # at the bottom of the model
    check_the_limit()


@pytest.mark.gui
def test_another_mold_top_does_not_fit_the_view_to_the_removed_plane(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    """The camera is the same with and without a parting plane before (issue #2001)."""
    window = make_window()
    _show_box(window, tmp_path, _BOX_MM)
    assert window.set_mold_top("-z")
    assert window.set_mold_top("+x")
    without_plane = _camera(window)

    assert window.set_mold_top("-z")
    assert window.set_parting_plane(-0.005)  # 20 mm above the bottom
    assert window.set_mold_top("+x")

    assert window.parting_plane_actor is None
    with_plane = _camera(window)
    _close(with_plane.position_m, without_plane.position_m)
    _close(with_plane.focal_point_m, without_plane.focal_point_m)
    _close(with_plane.up, without_plane.up)
    window.reset_view()  # the view was fitted to the model already
    _close(_camera(window).position_m, with_plane.position_m)


@pytest.mark.gui
def test_the_same_mold_top_keeps_the_plane_in_the_fitted_view(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    _show_box(window, tmp_path, _BOX_MM)
    assert window.set_mold_top("-z")
    model_only = _camera(window)
    assert window.set_parting_plane(-0.005)

    assert window.set_mold_top("-z")

    assert window.parting_plane is not None
    assert window.parting_plane_actor is not None
    fitted = _camera(window)
    assert np.linalg.norm(fitted.position_m - fitted.focal_point_m) > np.linalg.norm(
        model_only.position_m - model_only.focal_point_m
    )
    window.reset_view()  # the view was fitted to the model and the plane already
    _close(_camera(window).position_m, fitted.position_m)


@pytest.mark.gui
def test_the_camera_texts_are_translated(make_window: Callable[..., "MainWindow"]) -> None:
    window = make_window(view_3d=False)
    assert window.standard_views_menu.title() == "&Standard views"
    assert window.move_view_menu.title() == "&Move the view"
    actions = window.camera_actions
    assert actions["rotate_left_15_action"].text() == "Rotate &left by 15°"
    assert actions["rotate_left_90_action"].text() == "Rotate left by 90°"
    english = {name: (action.text(), action.statusTip()) for name, action in actions.items()}
    window.set_language("pl")
    for name, action in actions.items():
        assert action.text() != english[name][0], name
        assert action.statusTip() != english[name][1], name
    assert actions["rotate_left_90_action"].text() == "Obróć w lewo o 90°"
