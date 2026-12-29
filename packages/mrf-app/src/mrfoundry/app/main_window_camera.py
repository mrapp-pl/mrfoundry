"""Standard views and keyboard camera moves of the main window (View menu).

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_mold` and :mod:`mrfoundry.app.main_window_texts`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, and translated texts in the ``MainWindow`` context as literal
``QCoreApplication.translate("MainWindow", "...")`` calls.

The first part of the module is the camera math: pure functions on a :class:`CameraPose`
that need no window and no OpenGL. The second part applies them to the camera of the 3D view.

**Another window.** :func:`add_view_keys` gives the same keys to the 3D view of a window that has no
View menu, such as that of :mod:`mrfoundry.app.solidification_results_window`.

**Standard views.** The up direction is the mold top of the open project, or the +Z axis of the
model without one. The other two directions are those of the oblique view that choosing a mold
top turns to (:func:`~mrfoundry.app.main_window_mold.oblique_view_vector`), so Isometric is
that same view. See :func:`view_frame` and :func:`standard_view`.

**Moves.** An arrow names the way the model moves in the picture, as when it is dragged with the
mouse in that direction. Only the camera moves; the model keeps its coordinates.

**Zoom to a point.** The point of the model under the cursor moves to the center of the view and
the camera comes nearer; the viewing direction stays (:func:`zoom_to_cursor`).

**Fitting again.** :class:`FittedCamera` remembers where the app put the camera when it last fitted
the view. After a panel or a language switch has narrowed the view, :func:`refit_untouched_view`
fits it again, unless the user has moved the camera since.

The keys come from :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`. The arrow keys, ``+``, ``-``
and ``F`` act only while the 3D view has the focus (:func:`limit_keys_to_view`).
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from functools import partial
from typing import TYPE_CHECKING, Final, cast

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtGui import QAction, QCursor, QKeyEvent
from PySide6.QtWidgets import QWidget
from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkRenderingCore import vtkCellPicker, vtkProp, vtkRenderer

from mrfoundry.app.main_window_mold import oblique_view_vector
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, key_sequences, without_mnemonic

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

    from mrfoundry.app.main_window import MainWindow

Vector = NDArray[np.float64]

ROTATE_STEP_DEG: Final = 15
"""Rotation of the arrow keys."""
ROTATE_LARGE_STEP_DEG: Final = 90
"""Rotation of Shift with the arrow keys: from one standard view to the next."""

_DEFAULT_UP: Final = (0.0, 0.0, 1.0)
"""The up direction of the standard views without a mold top: the +Z axis of the model."""
_PAN_STEP_PER_VIEW_HEIGHT: Final = 0.1
_ZOOM_FACTOR: Final = 1.21
"""One zoom step: the same as one notch of the mouse wheel in VTK's trackball style."""
_ZOOM_STEPS_TO_POINT: Final = 2
"""Zoom steps of one zoom to a point."""
# Zooming stops at these distances from the center of the view, as multiples of the model
# diagonal. A held key repeats: without a limit the camera would reach the center within
# seconds and lose its viewing direction to rounding.
#
# The nearest distance also keeps the center of the view in front of the near clipping plane.
# VTK (ResetCameraClippingRange) puts that plane no nearer than 0.001 of the far plane, and the
# far plane at up to 1.76 times the diagonal of everything drawn. The mold-top arrow and the
# parting plane reach beyond the model. With both, and the plane within the height of the model,
# the near plane of the boxes tried was at up to 0.0029 of the model diagonal for a mold top
# along an axis, and at up to 0.0037 for an oblique one.
_MIN_DISTANCE_PER_DIAGONAL: Final = 5e-3
_MAX_DISTANCE_PER_DIAGONAL: Final = 1e2
_UP_ROUNDING: Final = 1e-12
"""Rounding of the unit vector that is up in the picture; a turn of the view is far larger."""


class StandardView(Enum):
    """The standard views, in the order of their keys Ctrl+1 to Ctrl+7."""

    FRONT = "front"
    BACK = "back"
    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"
    ISOMETRIC = "isometric"


class Direction(Enum):
    """A direction in the picture."""

    LEFT = "left"
    RIGHT = "right"
    UP = "up"
    DOWN = "down"


# -- camera math (no window, no OpenGL) --------------------------------------------------


@dataclass(frozen=True)
class CameraPose:
    """Where the camera is, the point it looks at (the center of the view) and its up vector."""

    position_m: Vector
    focal_point_m: Vector
    up: Vector


def view_frame(up: Vector) -> tuple[Vector, Vector]:
    """Return the unit vectors to the right side and to the back of the model.

    With the unit vector ``up`` they form the right-handed frame (right, back, up) of
    :func:`~mrfoundry.app.main_window_mold.oblique_view_vector`, which is their sum. They
    are taken from that sum, so the frame is defined in one place. For ``up = +z`` they are
    +x and +y.
    """
    level = oblique_view_vector(up) - up  # right + back
    right = 0.5 * (level + np.cross(level, up))
    return right, np.cross(up, right)


def standard_view(view: StandardView, up: Vector) -> tuple[Vector, Vector]:
    """Return the direction from the model to the camera, and the up vector of the picture.

    The camera looks against the returned direction. In the front, back, left, right and
    isometric views ``up`` is up in the picture; in the top view the back of the model is up,
    and in the bottom view its front, as when the front view is turned by 90 degrees.
    """
    right, back = view_frame(up)
    return {
        StandardView.FRONT: (-back, up),
        StandardView.BACK: (back, up),
        StandardView.LEFT: (-right, up),
        StandardView.RIGHT: (right, up),
        StandardView.TOP: (up, back),
        StandardView.BOTTOM: (-up, -back),
        StandardView.ISOMETRIC: (oblique_view_vector(up), up),
    }[view]


def _picture_axes(pose: CameraPose) -> tuple[Vector, Vector]:
    """Return the unit vectors that point right and up in the picture."""
    forward = pose.focal_point_m - pose.position_m
    right = np.cross(forward, pose.up)
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    up /= np.linalg.norm(up)
    return right, up


def _rotated(vector: Vector, axis: Vector, angle_rad: float) -> Vector:
    """Return ``vector`` turned by ``angle_rad`` around the unit vector ``axis``."""
    turned: Vector = (
        math.cos(angle_rad) * vector
        + math.sin(angle_rad) * np.cross(axis, vector)
        + (1.0 - math.cos(angle_rad)) * float(axis @ vector) * axis
    )
    return turned


def rotated_pose(pose: CameraPose, direction: Direction, angle_deg: float) -> CameraPose:
    """Return ``pose`` after turning the model by ``angle_deg`` toward ``direction``.

    The camera turns the other way around the center of the view: around the vertical axis of
    the picture for left and right, and around its horizontal axis for up and down.
    """
    right, up = _picture_axes(pose)
    axis, sign = {
        Direction.LEFT: (up, 1.0),
        Direction.RIGHT: (up, -1.0),
        Direction.UP: (right, 1.0),
        Direction.DOWN: (right, -1.0),
    }[direction]
    angle_rad = sign * math.radians(angle_deg)
    offset_m = pose.position_m - pose.focal_point_m
    return CameraPose(
        position_m=pose.focal_point_m + _rotated(offset_m, axis, angle_rad),
        focal_point_m=pose.focal_point_m,
        up=_rotated(up, axis, angle_rad),
    )


def panned_pose(pose: CameraPose, direction: Direction, view_angle_deg: float) -> CameraPose:
    """Return ``pose`` after moving the model one step toward ``direction`` in the picture.

    The step is a fixed part of the height shown at the center of the view, so it looks the
    same at every zoom. ``view_angle_deg`` is the vertical view angle of the camera.
    """
    right, up = _picture_axes(pose)
    toward = {
        Direction.LEFT: -right,
        Direction.RIGHT: right,
        Direction.UP: up,
        Direction.DOWN: -up,
    }[direction]
    distance_m = float(np.linalg.norm(pose.position_m - pose.focal_point_m))
    height_m = 2.0 * distance_m * math.tan(0.5 * math.radians(view_angle_deg))
    shift_m = -_PAN_STEP_PER_VIEW_HEIGHT * height_m * toward  # the camera moves the other way
    return replace(
        pose,
        position_m=pose.position_m + shift_m,
        focal_point_m=pose.focal_point_m + shift_m,
    )


def zoomed_pose(pose: CameraPose, *, zoom_in: bool, diagonal_m: float) -> CameraPose:
    """Return ``pose`` one zoom step nearer to the center of the view, or farther from it.

    The distance stays within limits that follow from the model diagonal ``diagonal_m``. A
    camera that is already beyond a limit (the mouse has none) is never moved back to it.
    """
    offset_m = pose.position_m - pose.focal_point_m
    distance_m = float(np.linalg.norm(offset_m))
    if zoom_in:
        nearest_m = _MIN_DISTANCE_PER_DIAGONAL * diagonal_m
        target_m = min(distance_m, max(distance_m / _ZOOM_FACTOR, nearest_m))
    else:
        farthest_m = _MAX_DISTANCE_PER_DIAGONAL * diagonal_m
        target_m = max(distance_m, min(distance_m * _ZOOM_FACTOR, farthest_m))
    return replace(pose, position_m=pose.focal_point_m + target_m / distance_m * offset_m)


def pose_at_point(pose: CameraPose, point_m: Vector, *, diagonal_m: float) -> CameraPose:
    """Return ``pose`` moved to have ``point_m`` at the center of the view, and nearer to it.

    The viewing direction stays. The zoom has the limits of :func:`zoomed_pose`.
    """
    shift_m = point_m - pose.focal_point_m
    pose = replace(pose, position_m=pose.position_m + shift_m, focal_point_m=point_m)
    for _ in range(_ZOOM_STEPS_TO_POINT):
        pose = zoomed_pose(pose, zoom_in=True, diagonal_m=diagonal_m)
    return pose


# -- the 3D view of the window -----------------------------------------------------------


def _camera_pose(renderer: vtkRenderer) -> CameraPose:
    camera = renderer.GetActiveCamera()
    return CameraPose(
        position_m=np.array(camera.GetPosition(), dtype=np.float64),
        focal_point_m=np.array(camera.GetFocalPoint(), dtype=np.float64),
        up=np.array(camera.GetViewUp(), dtype=np.float64),
    )


class FittedCamera:
    """Where the camera of the 3D view was put when the view was last fitted.

    VTK sends ``ResetCameraEvent`` at the end of every fit (``ResetCamera``): on opening a model,
    on a standard view, on Reset view and on turning to a mold top. The keys and the mouse move
    the camera without it.
    """

    def __init__(self, renderer: vtkRenderer) -> None:
        self._pose: CameraPose | None = None
        renderer.AddObserver(vtkCommand.ResetCameraEvent, self._on_fitted)

    def _on_fitted(self, renderer: vtkRenderer, _event: str) -> None:
        self._pose = _camera_pose(renderer)

    def is_untouched(self, renderer: vtkRenderer) -> bool:
        """Whether the camera of ``renderer`` is still exactly where the last fit put it.

        The up vectors are compared as seen in the picture. A click with the left mouse button
        may make VTK set the camera's own up vector perpendicular to the viewing direction,
        which does not change the picture.
        """
        if self._pose is None:
            return False
        pose = _camera_pose(renderer)
        return (
            np.array_equal(pose.position_m, self._pose.position_m)
            and np.array_equal(pose.focal_point_m, self._pose.focal_point_m)
            and np.allclose(
                _picture_axes(pose)[1], _picture_axes(self._pose)[1], rtol=0.0, atol=_UP_ROUNDING
            )
        )


def refit_untouched_view(window: "MainWindow") -> None:
    """Show the whole model again in the same direction, unless the user has moved the camera.

    Call it when a panel that narrows the 3D view is shown, or when new texts may have made the
    panels wider. Qt may give the 3D view its new size only in a later pass of the event loop, so
    the dock layout is brought up to date first.
    """
    fitted = window._fitted_camera
    if window.plotter is None or fitted is None or not window.has_shown_model:
        return
    if not fitted.is_untouched(window.plotter.renderer):
        return
    layout = window.layout()
    if layout is not None:
        layout.activate()
    window.reset_view()


def _turn_to_view(plotter: "QtInteractor", view: StandardView, up: Vector) -> None:
    """Turn the camera of ``plotter`` to ``view`` and show everything that is drawn."""
    direction, view_up = standard_view(view, up)
    plotter.renderer.view_vector(direction, viewup=view_up, render=False)
    plotter.render()


def show_standard_view(window: "MainWindow", view: StandardView) -> None:
    """Turn the 3D view to ``view`` and show the whole model; nothing without a shown model."""
    if window.plotter is None or not window.has_shown_model:
        return
    orientation = window.mold_orientation
    up = np.asarray(orientation.up if orientation is not None else _DEFAULT_UP, dtype=np.float64)
    _turn_to_view(window.plotter, view, up)


def _apply_move(plotter: "QtInteractor", move: Callable[[CameraPose], CameraPose]) -> None:
    """Apply ``move`` to the camera of ``plotter``."""
    renderer = plotter.renderer
    camera = renderer.GetActiveCamera()
    pose = move(_camera_pose(renderer))
    camera.SetPosition(*pose.position_m)
    camera.SetFocalPoint(*pose.focal_point_m)
    camera.SetViewUp(*pose.up)
    renderer.ResetCameraClippingRange()
    plotter.render()


def _move_camera(window: "MainWindow", move: Callable[[CameraPose], CameraPose]) -> None:
    """Apply ``move`` to the camera of the 3D view; nothing without a shown model."""
    if window.plotter is None or not window.has_shown_model:
        return
    _apply_move(window.plotter, move)


def rotate_view(window: "MainWindow", direction: Direction, angle_deg: float) -> None:
    """Turn the model in the picture by ``angle_deg`` toward ``direction``."""
    _move_camera(window, partial(rotated_pose, direction=direction, angle_deg=angle_deg))


def pan_view(window: "MainWindow", direction: Direction) -> None:
    """Move the model in the picture one step toward ``direction``."""
    if window.plotter is None:
        return
    view_angle_deg = window.plotter.renderer.GetActiveCamera().GetViewAngle()
    _move_camera(window, partial(panned_pose, direction=direction, view_angle_deg=view_angle_deg))


def zoom_view(window: "MainWindow", *, zoom_in: bool) -> None:
    """Zoom the 3D view one step in or out."""
    surface = window._surface_mesh
    if surface is None:
        return
    _move_camera(window, partial(zoomed_pose, zoom_in=zoom_in, diagonal_m=surface.diagonal_m))


def _point_under_cursor(plotter: "QtInteractor", actor: vtkProp | None = None) -> Vector | None:
    """Return the nearest drawn point under the mouse cursor, or ``None`` beside everything.

    With ``actor`` only its points count, else those of everything pickable.
    """
    position = plotter.mapFromGlobal(QCursor.pos())
    if not plotter.rect().contains(position):
        return None
    # VTK counts device pixels from the bottom left corner of the view.
    scale = plotter.devicePixelRatioF()
    picker = vtkCellPicker()
    if actor is not None:
        picker.PickFromListOn()
        picker.AddPickList(actor)
    x_px = position.x() * scale
    y_px = (plotter.height() - position.y() - 1) * scale
    if not picker.Pick(x_px, y_px, 0.0, plotter.renderer):
        return None
    return np.array(picker.GetPickPosition(), dtype=np.float64)


def model_point_under_cursor(window: "MainWindow") -> Vector | None:
    """Return the nearest point of the model under the mouse cursor, or ``None`` beside it.

    Only the model counts: not the slice, the markers, the parting plane or the mold top. In a
    wireframe the space between the lines counts as the model.
    """
    plotter, actor = window.plotter, window._model_actor
    if plotter is None or actor is None:
        return None
    return _point_under_cursor(plotter, actor)


def zoom_to_cursor(window: "MainWindow") -> None:
    """Zoom to the point of the model under the cursor; nothing when there is none."""
    surface, point_m = window._surface_mesh, model_point_under_cursor(window)
    if surface is None or point_m is None:
        return
    _move_camera(window, partial(pose_at_point, point_m=point_m, diagonal_m=surface.diagonal_m))


# -- the View menu -----------------------------------------------------------------------


def add_camera_actions(window: "MainWindow") -> dict[str, QAction]:
    """Fill the two camera submenus of the View menu and return the camera actions by name.

    The last action, Zoom to the point under the cursor, is for the View menu itself.

    Each action is also set as the window attribute of that name, where the shortcut table
    (:data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`) looks it up.
    """
    actions: dict[str, QAction] = {}

    def add(name: str, run: Callable[[], None]) -> QAction:
        action = QAction(window)
        action.triggered.connect(lambda _checked=False: run())
        setattr(window, name, action)
        actions[name] = action
        return action

    for view in StandardView:
        window.standard_views_menu.addAction(
            add(f"{view.value}_view_action", partial(show_standard_view, window, view))
        )
    menu = window.move_view_menu
    for angle_deg in (ROTATE_STEP_DEG, ROTATE_LARGE_STEP_DEG):
        for direction in Direction:
            name = f"rotate_{direction.value}_{angle_deg}_action"
            menu.addAction(add(name, partial(rotate_view, window, direction, angle_deg)))
        menu.addSeparator()
    for direction in Direction:
        menu.addAction(add(f"pan_{direction.value}_action", partial(pan_view, window, direction)))
    menu.addSeparator()
    menu.addAction(add("zoom_in_action", partial(zoom_view, window, zoom_in=True)))
    menu.addAction(add("zoom_out_action", partial(zoom_view, window, zoom_in=False)))
    # A held key must not repeat it: after the first step another point is under the cursor.
    add("zoom_to_point_action", partial(zoom_to_cursor, window)).setAutoRepeat(False)
    return actions


class _MenuBarKeys(QObject):
    """Event filter that keeps the keys of the 3D view from acting while the menu bar has focus.

    The camera actions are in a menu of the menu bar, so Qt counts them as actions of the menu
    bar too. With the menu bar focused (after Alt) the arrow keys would then turn the model
    instead of moving between the menus. Accepting the ``ShortcutOverride`` event tells Qt to
    send the key to the menu bar as an ordinary key press.
    """

    def __init__(self, keys: frozenset[Qt.Key], parent: QObject) -> None:
        super().__init__(parent)
        self._keys = keys

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and cast(QKeyEvent, event).key() in self._keys
        ):
            event.accept()
            return True
        return super().eventFilter(watched, event)


def limit_keys_to_view(window: "MainWindow") -> None:
    """Make the ``view_3d_only`` keys of the shortcut table act only in the focused 3D view."""
    keys: set[Qt.Key] = set()
    for name, shortcut in WINDOW_SHORTCUTS.items():
        if not shortcut.view_3d_only:
            continue
        action = window.camera_actions[name]
        action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        if window.plotter is not None:
            window.plotter.addAction(action)
        for sequence in key_sequences(shortcut):
            keys.add(sequence[0].key())  # type: ignore[index]  # missing in the PySide6 stubs
    window.menuBar().installEventFilter(_MenuBarKeys(frozenset(keys), window))


# -- the 3D view of a window without a View menu -----------------------------------------


def _drawn_diagonal_m(renderer: vtkRenderer) -> float | None:
    """The diagonal of the box around everything drawn; ``None`` when nothing is drawn."""
    bounds_m = np.array(renderer.ComputeVisiblePropBounds(), dtype=np.float64)
    low_m, high_m = bounds_m[::2], bounds_m[1::2]
    if np.any(low_m > high_m):  # how VTK says that there are no bounds
        return None
    return float(np.linalg.norm(high_m - low_m))


def add_view_keys(window: QWidget, plotter: "QtInteractor") -> dict[str, QAction]:
    """Give ``window`` the camera keys of the main window for its 3D view ``plotter``.

    The keys are those of :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`, for Reset view and all
    camera actions, and act where they act in the main window: the ``view_3d_only`` ones in the
    focused view, the others anywhere in ``window``. The mold top is taken as +Z. F and the zoom
    limits count everything that is drawn as the model; while nothing is drawn, the keys do nothing.

    Returns the actions by their names in the table. They are in no menu, so they have no texts.
    """
    renderer = plotter.renderer
    up = np.asarray(_DEFAULT_UP, dtype=np.float64)

    def reset(_diagonal_m: float) -> None:
        renderer.reset_camera(render=False)
        plotter.render()

    def turn(_diagonal_m: float, view: StandardView) -> None:
        _turn_to_view(plotter, view, up)

    def zoom(diagonal_m: float, *, zoom_in: bool) -> None:
        _apply_move(plotter, partial(zoomed_pose, zoom_in=zoom_in, diagonal_m=diagonal_m))

    def rotate(_diagonal_m: float, direction: Direction, angle_deg: float) -> None:
        _apply_move(plotter, partial(rotated_pose, direction=direction, angle_deg=angle_deg))

    def pan(_diagonal_m: float, direction: Direction) -> None:
        angle_deg = renderer.GetActiveCamera().GetViewAngle()
        _apply_move(plotter, partial(panned_pose, direction=direction, view_angle_deg=angle_deg))

    def zoom_to_point(diagonal_m: float) -> None:
        point_m = _point_under_cursor(plotter)
        if point_m is not None:
            _apply_move(plotter, partial(pose_at_point, point_m=point_m, diagonal_m=diagonal_m))

    runs: dict[str, Callable[[float], None]] = {
        "reset_view_action": reset,
        "zoom_in_action": partial(zoom, zoom_in=True),
        "zoom_out_action": partial(zoom, zoom_in=False),
        "zoom_to_point_action": zoom_to_point,
    }
    for view in StandardView:
        runs[f"{view.value}_view_action"] = partial(turn, view=view)
    for direction in Direction:
        runs[f"pan_{direction.value}_action"] = partial(pan, direction=direction)
        for angle_deg in (ROTATE_STEP_DEG, ROTATE_LARGE_STEP_DEG):
            runs[f"rotate_{direction.value}_{angle_deg}_action"] = partial(
                rotate, direction=direction, angle_deg=angle_deg
            )

    def trigger(run: Callable[[float], None]) -> None:
        diagonal_m = _drawn_diagonal_m(renderer)
        if diagonal_m is not None:
            run(diagonal_m)

    actions: dict[str, QAction] = {}
    for name, run in runs.items():
        shortcut = WINDOW_SHORTCUTS[name]
        action = QAction(window)
        action.setShortcuts(key_sequences(shortcut))
        action.triggered.connect(lambda _checked=False, run=run: trigger(run))
        if shortcut.view_3d_only:
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            plotter.addAction(action)
        else:
            window.addAction(action)
        actions[name] = action
    # A held key must not repeat it: after the first step another point is under the cursor.
    actions["zoom_to_point_action"].setAutoRepeat(False)
    return actions


# -- the texts of the View menu ----------------------------------------------------------


def retranslate_camera_actions(window: "MainWindow") -> None:
    """Set the texts of the two camera submenus and their actions in the current language."""
    window.standard_views_menu.setTitle(QCoreApplication.translate("MainWindow", "&Standard views"))
    window.move_view_menu.setTitle(QCoreApplication.translate("MainWindow", "&Move the view"))
    for name, (text, status_tip) in _action_texts().items():
        window.camera_actions[name].setText(text)
        window.camera_actions[name].setStatusTip(status_tip)


def _action_texts() -> dict[str, tuple[str, str]]:
    """Return the menu text and the status tip of each camera action by its name."""
    view_tip = QCoreApplication.translate(
        "MainWindow", "Turn the 3D view to this standard view and show the whole model"
    )
    rotate_tip = QCoreApplication.translate(
        "MainWindow", "Rotate the 3D view around its center; the model itself does not move"
    )
    pan_tip = QCoreApplication.translate(
        "MainWindow", "Pan the 3D view; the model itself does not move"
    )
    zoom_tip = QCoreApplication.translate("MainWindow", "Zoom the 3D view around its center")
    texts = {
        "front_view_action": (
            QCoreApplication.translate("MainWindow", "&Front view"),
            view_tip,
        ),
        "back_view_action": (QCoreApplication.translate("MainWindow", "&Back view"), view_tip),
        "left_view_action": (QCoreApplication.translate("MainWindow", "&Left view"), view_tip),
        "right_view_action": (QCoreApplication.translate("MainWindow", "&Right view"), view_tip),
        "top_view_action": (QCoreApplication.translate("MainWindow", "&Top view"), view_tip),
        "bottom_view_action": (
            QCoreApplication.translate("MainWindow", "B&ottom view"),
            view_tip,
        ),
        "isometric_view_action": (
            QCoreApplication.translate("MainWindow", "&Isometric view"),
            view_tip,
        ),
        "pan_left_action": (QCoreApplication.translate("MainWindow", "Pan left"), pan_tip),
        "pan_right_action": (QCoreApplication.translate("MainWindow", "Pan right"), pan_tip),
        "pan_up_action": (QCoreApplication.translate("MainWindow", "Pan up"), pan_tip),
        "pan_down_action": (QCoreApplication.translate("MainWindow", "Pan down"), pan_tip),
        "zoom_in_action": (QCoreApplication.translate("MainWindow", "Zoom &in"), zoom_tip),
        "zoom_out_action": (QCoreApplication.translate("MainWindow", "Zoom &out"), zoom_tip),
        "zoom_to_point_action": (
            QCoreApplication.translate("MainWindow", "&Zoom to the point under the cursor"),
            QCoreApplication.translate(
                "MainWindow",
                "Center the 3D view on the point of the model under the cursor and zoom in",
            ),
        ),
    }
    rotate_texts = {
        Direction.LEFT: QCoreApplication.translate("MainWindow", "Rotate &left by {angle}°"),
        Direction.RIGHT: QCoreApplication.translate("MainWindow", "Rotate &right by {angle}°"),
        Direction.UP: QCoreApplication.translate("MainWindow", "Rotate &up by {angle}°"),
        Direction.DOWN: QCoreApplication.translate("MainWindow", "Rotate &down by {angle}°"),
    }
    for direction, template in rotate_texts.items():
        small = template.format(angle=ROTATE_STEP_DEG)
        # Only the small step has a mnemonic: both steps are in one menu.
        large = without_mnemonic(template).format(angle=ROTATE_LARGE_STEP_DEG)
        texts[f"rotate_{direction.value}_{ROTATE_STEP_DEG}_action"] = (small, rotate_tip)
        texts[f"rotate_{direction.value}_{ROTATE_LARGE_STEP_DEG}_action"] = (large, rotate_tip)
    return texts
