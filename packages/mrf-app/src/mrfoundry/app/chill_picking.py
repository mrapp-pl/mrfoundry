"""The chills in the 3D view, and placing them on the casting with the mouse.

:class:`ChillPicker` is an :class:`~mrfoundry.app.ingate_picking.IngatePicker` for the chills of
:class:`~mrfoundry.app.chill_panel.ChillPanel`, on the pattern of
:class:`~mrfoundry.app.riser_picking.RiserPicker`. The panel keeps the chills. The picker draws them
(:meth:`ChillPicker.show_chills`) and only asks for changes: :attr:`ChillPicker.placed` and
:attr:`ChillPicker.chill_selected`. Its owner enters them into the panel and shows the chills again,
also for every step of a drag, so the view and the panel cannot differ.

A chill with a :class:`~mrfoundry.app.chill_geometry.ChillShape` is drawn as its body. One without,
because a value is missing or wrong, has a mark in the middle of its contact face, if that point is
set and near the casting. Each has the number of the panel.

While the pick mode is on:

- a click on the casting puts the contact face of the selected chill there, along the surface;
- a click on a chill selects it, and the next click on the casting is for that one;
- dragging a chill moves it over the surface and turns it with the surface. The middle of the
  contact face keeps its distance on the screen from the mouse. Where the casting hides that point,
  a drag turns the camera;
- Delete does nothing: a chill is more than its point, and the panel deletes it.

What the picker knows of the surface is the triangle at the place: its normal, and whether the
surface bends at its edges (:class:`~mrfoundry.app.chill_geometry.ContactPlace`). It does not check
the contact.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, cast

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from vtkmodules.vtkCommonCore import vtkIdList

from mrfoundry.app.chill_geometry import ChillShape, ContactPlace
from mrfoundry.app.ingate_picking import IngatePicker, Point, _is_drag
from mrfoundry.app.thermocouple_place import surface_place

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from pyvistaqt import QtInteractor

    from mrfoundry.geometry import SurfaceMesh

__all__ = ["ChillPicker"]

_COLOR: Final = "darkorchid"
_COLOR_PLACED: Final = "magenta"
"""The chill that is being placed. No riser and no part of the gating system has these colors."""
_HIDDEN_GAP_PER_RADIUS: Final = 0.1
"""The casting hides a point that lies this far behind its surface, in largest mark radii. A typed
point is often a little inside the casting."""
_BEND_RAD: Final = math.radians(0.5)
"""Two neighboring triangles at a larger angle than this bend the surface. Below it lies the
rounding of an STL file, whose coordinates have single precision."""


class ChillPicker(IngatePicker):
    """The chills on one drawn casting, and the pick mode for their places."""

    placed = Signal(int, object)
    """The user put the chill with this number (from 1) on this
    :class:`~mrfoundry.app.chill_geometry.ContactPlace`."""
    chill_selected = Signal(int)
    """The user clicked or grabbed the chill with this number (from 1)."""
    escaped = Signal()
    """The user ended the pick mode with Esc."""

    def __init__(self, plotter: QtInteractor, model_actor: pv.Actor, mesh: SurfaceMesh) -> None:
        """Prepare the picker for the casting ``mesh`` drawn as ``model_actor`` in ``plotter``."""
        super().__init__(plotter, model_actor)
        self._mesh = mesh
        self._shapes: list[ChillShape | None] = []
        """What the actors in ``_spheres`` draw, in the same order; ``None`` for a mark."""
        self._target: int | None = None
        self._placed_index: int | None = None
        """Index of the chill that has the color of the placed one."""
        self._grabbed_px = QPointF()
        """From the mouse to the middle of the contact face of the pressed chill, on the screen."""
        self._escape.activated.connect(self.escaped)  # after stop()

    # -- the chills ----------------------------------------------------------------------

    @property
    def chills(self) -> dict[int, tuple[pv.Actor, ChillShape | None]]:
        """What is drawn for each chill, by its number."""
        drawn = zip(self._spheres, self._shapes, strict=True)
        return dict(zip(self._numbers, drawn, strict=True))

    def show_chills(
        self,
        contacts_m: Sequence[Point | None],
        shapes: Sequence[ChillShape | None],
        selected: int | None,
    ) -> None:
        """Draw the chills of the panel, the first with the number 1.

        Args:
            contacts_m: The middle of the contact face of every chill, or ``None`` where it is
                missing.
            shapes: The shape of every chill, or ``None`` where it is not drawn.
            selected: The number of the chill that the next click on the casting is for.
        """
        if self.is_removed:
            return
        points = {number: point for number, point in enumerate(contacts_m, start=1) if point}
        drawn = [shapes[number - 1] for number in points]
        if list(points) != self._numbers:
            self._press = None  # its index may no longer hold
        self._target = selected
        before = self._numbers, self._points, self._shapes
        moved = (list(points), list(points.values()), drawn) != before
        if moved:
            self._draw(list(points), list(points.values()), drawn)
        placed = self._numbers.index(selected) if self.is_active and selected in points else None
        if not moved and placed == self._placed_index:
            return
        self._placed_index = placed
        for index, actor in enumerate(self._spheres):
            actor.prop.color = _COLOR_PLACED if index == placed else _COLOR
        self._plotter.render()

    def _draw(
        self, numbers: list[int], points: list[Point], shapes: list[ChillShape | None]
    ) -> None:
        """Draw the chills, without rendering; an actor of the same shape is only moved."""
        old = {
            number: (actor, shape)
            for number, actor, shape in zip(self._numbers, self._spheres, self._shapes, strict=True)
        }
        actors = []
        for number, point_m, shape in zip(numbers, points, shapes, strict=True):
            if number in old and old[number][1] == shape:
                actor, _shape = old.pop(number)
                actor.SetPosition(*point_m)
            elif shape is None:
                actor = self._new_sphere(point_m)
            else:
                actor = self._new_body(point_m, shape)
            actor.SetVisibility(shape is not None or self._is_near(point_m))
            actors.append(actor)
        for actor, _shape in old.values():
            self._plotter.remove_actor(actor, render=False)
        self._numbers, self._points = numbers, points
        self._spheres, self._shapes = actors, shapes
        self._resize_spheres()
        self._update_labels()
        self._keep_markers_unclipped()

    def _new_body(self, contact_m: Point, shape: ChillShape) -> pv.Actor:
        faces = np.concatenate([(len(face), *face) for face in shape.faces])
        body = pv.PolyData(np.array(shape.corners_m), faces)
        actor = self._plotter.add_mesh(body, render=False, reset_camera=False)
        # The place is in the actor and not in the vertices, which are single precision.
        actor.SetPosition(*contact_m)
        return actor

    def _resize_spheres(self) -> None:
        """Fit the marks to the current camera, without rendering; a drawn chill has its size."""
        for actor, point_m, shape in zip(self._spheres, self._points, self._shapes, strict=True):
            if shape is None:
                actor.SetScale(self._radius_m(point_m) / self._largest_radius_m)

    # -- the pick mode -------------------------------------------------------------------

    def remove(self) -> None:
        """Leave the mode and remove the chills from the view for good."""
        self._shapes.clear()
        super().remove()

    def _select(self, index: int | None) -> None:
        if index is not None:
            self.chill_selected.emit(self._numbers[index])

    def _end_press(self) -> None:
        self._press = None  # every step of a drag is in the panel already

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Handle the clicks and the drags of the 3D view."""
        if event.type() == QEvent.Type.KeyPress and cast(QKeyEvent, event).key() in (
            Qt.Key.Key_Delete,
            Qt.Key.Key_Backspace,
        ):
            return False
        return super().eventFilter(watched, event)

    def _on_press(self, event: QMouseEvent) -> bool:
        handled = super()._on_press(event)
        if self._press is not None and self._press.marker is not None:
            self._grabbed_px = self._position_of(self._press.marker) - event.position()
        return handled

    def _on_move(self, event: QMouseEvent) -> bool:
        press = self._press
        if press is None or press.marker is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return super()._on_move(event)
        if not press.dragging:
            if not _is_drag(press, event):
                return True
            if self._is_hidden(press.marker):
                self._press = None
                self._plotter.mousePressEvent(press.event)  # type: ignore[no-untyped-call]
                return False
            press.dragged_from_m = self._points[press.marker]
            self._select(press.marker)
        place = self._place_at(event.position() + self._grabbed_px)
        if place is not None:
            self.placed.emit(self._numbers[press.marker], place)
        return True

    def _on_click(self, position: QPointF) -> None:
        """Put the selected chill on the place of the casting that is seen at ``position``."""
        place = self._place_at(position)
        if place is not None and self._target is not None:
            self.placed.emit(self._target, place)

    # -- the surface ---------------------------------------------------------------------

    def _place_at(self, position: QPointF) -> ContactPlace | None:
        """Return the place on the casting that is seen at ``position``, if there is one."""
        picker = self._picked(*self._pixel(position), self._model_actor)
        if picker is None or picker.GetCellId() < 0:
            return None
        surface = cast(pv.PolyData, pv.wrap(self._model_actor.GetMapper().GetInput()))
        cell = picker.GetCellId()
        corners = _corners_m(surface, cell)
        normal = _normal(corners)
        if normal is None:
            return None  # a triangle without an area
        point = np.array(picker.GetPickPosition())
        point -= float((point - corners[0]) @ normal) * normal  # what rounding left
        x_m, y_m, z_m = point.tolist()
        bend_m = _bend_m(surface, cell, point, normal)
        nx, ny, nz = normal.tolist()
        # The metal is looked for: a model can be inside out, and the camera inside the casting.
        inward = surface_place(self._mesh, (x_m, y_m, z_m), (nx, ny, nz)).inward
        nx, ny, nz = (0.0 - np.array(inward)).tolist()
        return ContactPlace((x_m, y_m, z_m), (nx, ny, nz), bend_m)

    def _position_of(self, index: int) -> QPointF:
        """Return where the view shows the point at ``index``, in its coordinates."""
        x_px, y_px = self._display_of(index)
        scale = self._plotter.devicePixelRatioF()
        return QPointF(x_px / scale, self._plotter.height() - y_px / scale - 1)

    def _display_of(self, index: int) -> tuple[float, float]:
        """Return the pixel of VTK that shows the point at ``index``."""
        renderer = self._plotter.renderer
        renderer.SetWorldPoint(*self._points[index], 1.0)
        renderer.WorldToDisplay()
        x_px, y_px, _depth = renderer.GetDisplayPoint()
        return x_px, y_px

    def _pick(self, position: QPointF, *, with_markers: bool) -> tuple[int | None, Point | None]:
        """Return the chill that is seen at ``position``; never a point of the casting.

        A drawn chill counts also where the casting hides the middle of its contact face; a mark
        does not.
        """
        if not with_markers:
            return None, None
        seen = {
            actor: index
            for index, actor in enumerate(self._spheres)
            if self._shapes[index] is not None or not self._is_hidden(index)
        }
        picker = self._picked(*self._pixel(position), self._model_actor, *seen)
        return (None if picker is None else seen.get(cast(pv.Actor, picker.GetActor()))), None

    def _is_hidden(self, index: int) -> bool:
        picker = self._picked(*self._display_of(index), self._model_actor)
        if picker is None:
            return False
        behind_m = np.subtract(self._points[index], picker.GetPickPosition())
        gap_m = float(behind_m @ np.array(self._camera.GetDirectionOfProjection()))
        return gap_m > _HIDDEN_GAP_PER_RADIUS * self._largest_radius_m


def _corners_m(surface: pv.PolyData, cell: int) -> NDArray[np.float64]:
    """The three corners of a triangle, one row each."""
    ids = vtkIdList()
    surface.GetCellPoints(cell, ids)
    return np.array([surface.GetPoint(ids.GetId(index)) for index in range(3)])


def _normal(corners_m: NDArray[np.float64]) -> NDArray[np.float64] | None:
    """The unit normal of a triangle by the order of its corners; ``None`` without an area."""
    across = np.cross(corners_m[1] - corners_m[0], corners_m[2] - corners_m[0])
    length = math.hypot(*across)
    return None if length == 0.0 else across / length


def _bend_m(
    surface: pv.PolyData, cell: int, point: NDArray[np.float64], normal: NDArray[np.float64]
) -> float | None:
    """How far from ``point`` the surface bends at an edge of the triangle ``cell``, if it does.

    The drawn surface is cut open along its sharp edges, so there is no neighbor beyond one.
    """
    ids = vtkIdList()
    surface.GetCellPoints(cell, ids)
    nearest_m = None
    for index in range(3):
        edge, neighbors = vtkIdList(), vtkIdList()
        for end in (ids.GetId(index), ids.GetId((index + 1) % 3)):
            edge.InsertNextId(end)
        surface.GetCellNeighbors(cell, edge, neighbors)
        normals = [
            _normal(_corners_m(surface, neighbors.GetId(number)))
            for number in range(neighbors.GetNumberOfIds())
        ]
        if not any(
            other is not None and float(other @ normal) < math.cos(_BEND_RAD) for other in normals
        ):
            continue
        start, end_m = (np.array(surface.GetPoint(edge.GetId(number))) for number in range(2))
        way = end_m - start
        share = min(1.0, max(0.0, float((point - start) @ way) / float(way @ way)))
        distance_m = math.dist(point, start + share * way)
        nearest_m = distance_m if nearest_m is None else min(nearest_m, distance_m)
    return nearest_m
