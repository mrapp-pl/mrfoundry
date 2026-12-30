"""Placing the ingates on the casting in the 3D view.

:class:`IngatePicker` holds the points where the metal enters one shown casting, in model
coordinates in meters: the ``point_m`` of :class:`~mrfoundry.workflow.gating.IngateInput`.
Each point has a marker with its number. The caller may keep a list with the same numbers, such
as the ingates of :class:`~mrfoundry.app.gating_input_panel.GatingInputPanel`: it hands its points
over with :meth:`IngatePicker.set_points` and follows :attr:`IngatePicker.point_placed` and
:attr:`IngatePicker.point_deleted`. An entry of that list without a point keeps its number, and the
next click fills it in. Without such a list the numbers count from 1 without a gap.

While the pick mode is on (:meth:`IngatePicker.start`):

- a click on the casting adds a point there, and a click beside it adds nothing;
- a click on a marker selects its point, and dragging a marker moves the point over the
  surface; beside the casting the point stays at the last place on it;
- the markers get smaller in the model as the camera comes closer, so zooming in separates two
  points that are close together;
- Delete or Backspace, with the 3D view focused, deletes the selected point;
- any other mouse movement controls the camera as always, also a drag that starts on the
  casting, and never places a point;
- Esc leaves the mode. The points and their markers stay.

A left press is held back until it is clear whether it is a click or a drag, so a click does
not turn the camera at all. A press with Shift, Ctrl or Alt goes to the camera at once.

A picker belongs to one drawn model. When the actor of that model leaves the 3D view, also
because the view closes, the picker removes its markers and everything it listens with
(:meth:`IngatePicker.remove`). Only one picker of a view may be in the mode at a time: two
would both answer Esc, and then Qt gives it to neither. So a picker that starts stops the others of
its view. The points are never stored, and nothing is calculated here.

:class:`~mrfoundry.app.thermocouple_picking.ThermocouplePicker` is built on this one. It changes
what a click does and how a marker looks.
"""

from __future__ import annotations

import bisect
import math
import weakref
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

import pyvista as pv
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import QApplication
from vtkmodules.vtkRenderingCore import vtkCellPicker

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["IngatePicker", "Point"]

type Point = tuple[float, float, float]

_RADIUS_PER_DIAGONAL: Final = 0.015
"""Largest radius of a marker sphere, as a multiple of the diagonal of the model."""
_RADIUS_PER_CAMERA_DISTANCE: Final = 0.0105
"""Largest radius of a marker sphere, as a multiple of its distance from the camera. It keeps the
size on the screen when the camera comes closer, and the camera never gets into a marker.

A view fitted to the whole model has the camera 1 / (2 sin 15 deg) = 1.93 diagonals from the center
(the view angle of the camera is 30 deg), so no point on the casting is closer than 1.43. There the
radius is still that of :data:`_RADIUS_PER_DIAGONAL`: 0.0105 * 1.43 = 0.015."""
_SHOWN_WITHIN_DIAGONALS: Final = 1.0
"""A point farther than this from the center of the model, in diagonals of the model, has no marker:
it is a typing error, and the view would have to show the empty space up to it. A point on the
casting is at most half a diagonal away."""
_HIDDEN_GAP_PER_RADIUS: Final = 1e-3
"""A surface this far in front of a point, in largest marker radii, hides it; less is rounding."""
_COLOR: Final = "orange"
_COLOR_SELECTED: Final = "red"
_LABEL_FONT_SIZE: Final = 16
_DELETE_KEYS: Final = (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)


@dataclass
class _Press:
    """A left press in the pick mode that was not passed on to the camera."""

    event: QMouseEvent
    marker: int | None
    """Index of the pressed marker, or ``None`` for a press anywhere else."""
    dragged_from_m: Point | None = None
    """Where the marker was before it was moved, or ``None`` while it is not being moved. A list of
    the caller keeps this point until :attr:`IngatePicker.point_placed` at the end of the drag."""

    @property
    def dragging(self) -> bool:
        """Whether the marker is being moved."""
        return self.dragged_from_m is not None


class IngatePicker(QObject):
    """The ingate points of one drawn casting, their markers and the pick mode."""

    points_changed = Signal()
    """A point was added, moved (sent once, at the end of the drag) or deleted, or the model
    was removed and its points with it."""
    point_placed = Signal(int, object)
    """The user added a point or moved it to another place: its number and the :data:`Point`."""
    point_deleted = Signal(int)
    """The user deleted the point with this number; the later numbers moved up."""
    active_changed = Signal(bool)
    """The pick mode was switched on or off."""

    _edits_markers = True
    """Whether the user can select, drag and delete a marker in the 3D view."""

    def __init__(self, plotter: QtInteractor, model_actor: pv.Actor) -> None:
        """Prepare the picker for the model drawn as ``model_actor`` in ``plotter``.

        Raises:
            ValueError: ``model_actor`` is not in the 3D view.
        """
        super().__init__(plotter)
        # The renderer keeps this collection for its whole life and changes it whenever an
        # actor comes or goes, so watching it needs no help from the code that draws the model.
        self._props = plotter.renderer.GetViewProps()
        if not self._props.IsItemPresent(model_actor):
            raise ValueError("the model must be shown in the 3D view before placing ingates on it")
        self._plotter = plotter
        self._model_actor = model_actor
        self._largest_radius_m: float = _RADIUS_PER_DIAGONAL * model_actor.GetLength()
        self._center_m: Point = model_actor.GetCenter()
        self._points: list[Point] = []
        self._numbers: list[int] = []
        self._spheres: list[pv.Actor] = []
        self._labels: pv.Actor | None = None
        self._selected: int | None = None
        self._press: _Press | None = None
        self._active = False
        self._removed = False
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), plotter)
        self._escape.setEnabled(False)
        self._escape.activated.connect(self.stop)
        reference = weakref.ref(self)

        def on_props_modified(_caller: object, _event: str) -> None:
            picker = reference()
            if picker is not None:
                picker._remove_without_model()

        self._observer_tag = self._props.AddObserver("ModifiedEvent", on_props_modified)

        def on_camera_modified(_caller: object, _event: str) -> None:
            picker = reference()
            if picker is not None:
                picker._resize_spheres()

        # Whoever moves the camera sets the clipping range and renders after it.
        self._camera = plotter.renderer.GetActiveCamera()
        self._camera_observer_tag = self._camera.AddObserver("ModifiedEvent", on_camera_modified)

        def on_fitted(_caller: object, _event: str) -> None:
            picker = reference()
            if picker is not None:
                picker._fit_again()

        self._refitting = False
        self._fit_observer_tag = plotter.renderer.AddObserver("ResetCameraEvent", on_fitted)

    # -- points --------------------------------------------------------------------------

    @property
    def points_m(self) -> tuple[Point, ...]:
        """The points in the order of their numbers, in model coordinates."""
        return tuple(self._points)

    @property
    def numbers(self) -> tuple[int, ...]:
        """The numbers of :attr:`points_m`, in the same order."""
        return tuple(self._numbers)

    @property
    def selected_index(self) -> int | None:
        """Index of the selected point in :attr:`points_m`, or ``None``."""
        return self._selected

    def set_points(self, points_m: Sequence[Point | None]) -> None:
        """Show ``points_m``, the first with the number 1; ``None`` has a number but no point.

        No signal is sent. If the points changed, the selection follows the selected point to
        its new number, also when the list is from another file. It ends when that point is gone
        or was edited, or when several numbers had or have it: the caller may have removed any of
        them, and Delete must not hit an ingate that the user did not select. Nothing happens
        once the model of this picker is no longer shown.

        A marker that is being dragged stays under the mouse while ``points_m`` still has the
        points from before the drag. Any other change of the points ends the drag, and the dragged
        point is lost.
        """
        placed = {number: point for number, point in enumerate(points_m, start=1) if point}
        if self._removed or placed == self._listed_points():
            return
        selected = None if self._selected is None else self._points[self._selected]
        was_alone = selected is not None and self._points.count(selected) == 1
        self._press = None  # its marker index may no longer hold
        for sphere in self._spheres:
            self._plotter.remove_actor(sphere, render=False)
        self._numbers, self._points = list(placed), list(placed.values())
        self._spheres = [self._new_sphere(point) for point in self._points]
        self._update_labels()
        self._keep_markers_unclipped()
        if selected is not None and was_alone and self._points.count(selected) == 1:
            self._select(self._points.index(selected))
        else:
            self._select(None)

    def _listed_points(self) -> dict[int, Point]:
        """Return the points by number as a list of the caller has them: without a running drag."""
        listed = dict(zip(self._numbers, self._points, strict=True))
        press = self._press
        if press is not None and press.marker is not None and press.dragged_from_m is not None:
            listed[self._numbers[press.marker]] = press.dragged_from_m
        return listed

    def delete_point(self, index: int) -> None:
        """Delete the point at ``index`` of :attr:`points_m`; the later numbers move up.

        Raises:
            IndexError: There is no point at ``index``.
        """
        if not 0 <= index < len(self._points):
            raise IndexError(f"no ingate point at index {index} of {len(self._points)}")
        self._press = None  # its marker index may no longer hold
        del self._points[index]
        number = self._numbers.pop(index)
        self._numbers[index:] = [later - 1 for later in self._numbers[index:]]
        self._plotter.remove_actor(self._spheres.pop(index), render=False)
        self._update_labels()
        self._select(None)
        self.points_changed.emit()
        self.point_deleted.emit(number)

    def _new_sphere(self, point_m: Point) -> pv.Actor:
        sphere = self._plotter.add_mesh(
            pv.Sphere(radius=self._largest_radius_m), render=False, reset_camera=False
        )
        # The place is in the actor and not in the vertices, which are single precision.
        sphere.SetPosition(*point_m)
        sphere.SetScale(self._radius_m(point_m) / self._largest_radius_m)
        sphere.SetVisibility(self._is_near(point_m))
        return sphere

    def _radius_m(self, point_m: Point) -> float:
        """Return the radius of the marker at ``point_m`` for the current camera."""
        distance_m = math.dist(point_m, self._camera.GetPosition())
        return min(self._largest_radius_m, _RADIUS_PER_CAMERA_DISTANCE * distance_m)

    def _resize_spheres(self) -> None:
        """Fit the markers to the current camera, without rendering."""
        for sphere, point_m in zip(self._spheres, self._points, strict=True):
            sphere.SetScale(self._radius_m(point_m) / self._largest_radius_m)

    def _fit_again(self) -> None:
        """Repeat a fit of the view to everything shown, now that the markers have their full size.

        VTK measured them before it moved the camera, so they were still small after zooming in.
        """
        if self._refitting or not self._spheres:
            return
        self._refitting = True
        try:
            self._plotter.renderer.ResetCamera()
        finally:
            self._refitting = False

    def _is_near(self, point_m: Point) -> bool:
        """Whether ``point_m`` is close enough to the model to get a marker."""
        diagonal_m: float = self._model_actor.GetLength()
        return math.dist(point_m, self._center_m) <= _SHOWN_WITHIN_DIAGONALS * diagonal_m

    def _add_point(self, point_m: Point) -> None:
        # The lowest number without a point: the first gap, or the one after the last.
        number = next(
            (free for free, taken in enumerate(self._numbers, start=1) if free != taken),
            len(self._numbers) + 1,
        )
        index = bisect.bisect(self._numbers, number)
        self._numbers.insert(index, number)
        self._points.insert(index, point_m)
        self._spheres.insert(index, self._new_sphere(point_m))
        self._update_labels()
        self._keep_markers_unclipped()
        self._select(index)
        self.points_changed.emit()
        self.point_placed.emit(number, point_m)

    def _move_point(self, index: int, point_m: Point) -> None:
        self._points[index] = point_m
        self._spheres[index].SetPosition(*point_m)
        self._resize_spheres()
        self._spheres[index].SetVisibility(True)  # a drag never leaves the casting
        self._update_labels()
        self._keep_markers_unclipped()
        self._plotter.render()

    def _keep_markers_unclipped(self) -> None:
        """Make room for the markers in front of the casting, where the near plane may be."""
        self._plotter.renderer.ResetCameraClippingRange()

    def _select(self, index: int | None) -> None:
        self._selected = index
        for number, sphere in enumerate(self._spheres):
            sphere.prop.color = _COLOR_SELECTED if number == index else _COLOR
        self._plotter.render()

    def _update_labels(self) -> None:
        """Draw the numbers again, without rendering."""
        if self._labels is not None:
            self._plotter.remove_actor(self._labels, render=False)
            self._labels = None
        shown = {
            number: point
            for number, point in zip(self._numbers, self._points, strict=True)
            if self._is_near(point)
        }
        if shown:
            self._labels = self._plotter.add_point_labels(
                list(shown.values()),
                [self._label_text(number) for number in shown],
                font_size=_LABEL_FONT_SIZE,
                show_points=False,
                shape=None,
                always_visible=True,
                pickable=False,
                render=False,
                reset_camera=False,
            )

    def _label_text(self, number: int) -> str:
        """The text beside the marker of the point with this number."""
        return str(number)

    # -- the pick mode -------------------------------------------------------------------

    @property
    def is_removed(self) -> bool:
        """Whether the model of this picker is no longer shown: a new model needs a new picker."""
        return self._removed

    @property
    def is_active(self) -> bool:
        """Whether the pick mode is on."""
        return self._active

    def start(self) -> None:
        """Switch the pick mode on, and that of any other picker of the view off; focus the view.

        Raises:
            RuntimeError: The model of this picker is no longer shown.
        """
        if self._removed:
            raise RuntimeError("the model of this ingate picker is no longer shown")
        if self._active:
            return
        for other in self._plotter.findChildren(IngatePicker):
            other.stop()
        self._active = True
        self._plotter.installEventFilter(self)
        self._plotter.setCursor(Qt.CursorShape.CrossCursor)
        self._plotter.setFocus()
        self._escape.setEnabled(True)
        self.active_changed.emit(True)

    def stop(self) -> None:
        """Switch the pick mode off; the points and their markers stay."""
        if not self._active:
            return
        self._active = False
        self._plotter.removeEventFilter(self)
        self._plotter.unsetCursor()
        self._escape.setEnabled(False)
        self._end_press()
        self.active_changed.emit(False)

    def remove(self) -> None:
        """Leave the mode and remove the points, the markers and the observer for good."""
        if self._removed:
            return
        self._removed = True
        self._props.RemoveObserver(self._observer_tag)
        self._camera.RemoveObserver(self._camera_observer_tag)
        self._plotter.renderer.RemoveObserver(self._fit_observer_tag)
        had_points = bool(self._points)
        self._press = None
        self._points.clear()
        self._numbers.clear()
        self._selected = None
        for sphere in self._spheres:
            self._plotter.remove_actor(sphere, render=False)
        self._spheres.clear()
        self._update_labels()
        self.stop()
        self._escape.deleteLater()
        self.setParent(None)  # the 3D view outlives its models
        if had_points:
            self.points_changed.emit()

    def _remove_without_model(self) -> None:
        if not self._props.IsItemPresent(self._model_actor):
            self.remove()

    # -- mouse and keys ------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Handle the clicks, the marker drags and the delete keys of the 3D view."""
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return self._on_press(cast(QMouseEvent, event))
        if kind == QEvent.Type.MouseMove:
            return self._on_move(cast(QMouseEvent, event))
        if kind == QEvent.Type.MouseButtonRelease:
            return self._on_release(cast(QMouseEvent, event))
        if (
            self._edits_markers
            and kind == QEvent.Type.KeyPress
            and cast(QKeyEvent, event).key() in _DELETE_KEYS
        ):
            if self._selected is not None:
                self.delete_point(self._selected)
            return True
        return super().eventFilter(watched, event)

    def _on_press(self, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            self._give_press_to_camera()
            return False
        self._end_press()  # the release of the press before went elsewhere
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return False
        if event.buttons() != Qt.MouseButton.LeftButton:
            return False  # another button is already moving the camera
        marker, _point = self._pick(event.position(), with_markers=self._edits_markers)
        self._press = _Press(event.clone(), marker)
        return True

    def _on_move(self, event: QMouseEvent) -> bool:
        press = self._press
        if press is None:
            return False
        if not event.buttons() & Qt.MouseButton.LeftButton:
            self._end_press()  # the release went elsewhere, for example to a dialog
            return False
        if not press.dragging:
            if not _is_drag(press, event):
                return True
            if press.marker is None:
                self._give_press_to_camera()
                return False
            press.dragged_from_m = self._points[press.marker]
            self._select(press.marker)
        assert press.marker is not None
        _marker, point_m = self._pick(event.position(), with_markers=False)
        if point_m is not None:
            self._move_point(press.marker, point_m)
        return True

    def _on_release(self, event: QMouseEvent) -> bool:
        press = self._press
        if press is None or event.button() != Qt.MouseButton.LeftButton:
            return False
        if press.dragging:
            self._end_press()
            return True
        if press.marker is None and _is_drag(press, event):
            self._give_press_to_camera()
            return False
        self._press = None
        if press.marker is not None:
            self._select(press.marker)
            return True
        # Where the button went down: the few pixels of a shaky click do not count.
        self._on_click(press.event.position())
        return True

    def _on_click(self, position: QPointF) -> None:
        """Add the point of the casting that is seen at ``position``, if there is one."""
        _marker, point_m = self._pick(position, with_markers=False)
        if point_m is not None:
            self._add_point(point_m)

    def _give_press_to_camera(self) -> None:
        """Pass a held back press on to the camera; a marker keeps its press."""
        press = self._press
        if press is not None and press.marker is None:
            self._press = None
            self._plotter.mousePressEvent(press.event)  # type: ignore[no-untyped-call]

    def _end_press(self) -> None:
        press, self._press = self._press, None
        if press is not None and press.dragging and press.marker is not None:
            self.points_changed.emit()
            self.point_placed.emit(self._numbers[press.marker], self._points[press.marker])

    def _pixel(self, position: QPointF) -> tuple[float, float]:
        """Return the pixel of VTK at ``position`` of the view."""
        # VTK counts device pixels from the bottom left corner of the view.
        scale = self._plotter.devicePixelRatioF()
        return position.x() * scale, (self._plotter.height() - position.y() - 1) * scale

    def _pick(self, position: QPointF, *, with_markers: bool) -> tuple[int | None, Point | None]:
        """Return the marker or the point of the casting that is seen at ``position``.

        At most one of the two is given: the nearer one. A marker whose point is on the far side
        does not count, even where its sphere reaches through a thin wall. Everything else in
        the 3D view is ignored. In a wireframe the space between the lines counts as the casting.
        """
        x_px, y_px = self._pixel(position)
        seen = (
            [index for index in range(len(self._points)) if not self._is_hidden(index)]
            if with_markers
            else []
        )
        picker = self._picked(
            x_px, y_px, self._model_actor, *(self._spheres[index] for index in seen)
        )
        if picker is None:
            return None, None
        actor = picker.GetActor()
        for index, sphere in enumerate(self._spheres):
            if actor is sphere:
                return index, None
        x_m, y_m, z_m = picker.GetPickPosition()
        point_m = (x_m, y_m, z_m)
        # A place inside a marker was seen through it: the near plane of the camera, which stays
        # a little in front of the camera, can cut the front of the marker off.
        for index in sorted(seen, key=lambda index: math.dist(self._points[index], point_m)):
            if math.dist(self._points[index], point_m) <= self._radius_m(self._points[index]):
                return index, None
        return None, point_m

    def _is_hidden(self, index: int) -> bool:
        """Whether the casting is in front of the point at ``index``."""
        renderer = self._plotter.renderer
        renderer.SetWorldPoint(*self._points[index], 1.0)
        renderer.WorldToDisplay()
        x_px, y_px, _depth = renderer.GetDisplayPoint()
        picker = self._picked(x_px, y_px, self._model_actor)
        if picker is None:
            return False
        gap_m = math.dist(picker.GetPickPosition(), self._points[index])
        return gap_m > _HIDDEN_GAP_PER_RADIUS * self._largest_radius_m

    def _picked(self, x_px: float, y_px: float, *actors: pv.Actor) -> vtkCellPicker | None:
        """Return the picker that hit the nearest of ``actors`` at a pixel of VTK, if any."""
        picker = vtkCellPicker()
        picker.PickFromListOn()
        for actor in actors:
            picker.AddPickList(actor)
        return picker if picker.Pick(x_px, y_px, 0.0, self._plotter.renderer) else None


def _is_drag(press: _Press, event: QMouseEvent) -> bool:
    """Whether the mouse has moved too far since ``press`` for a click."""
    way = event.position() - press.event.position()
    return way.manhattanLength() >= QApplication.startDragDistance()
