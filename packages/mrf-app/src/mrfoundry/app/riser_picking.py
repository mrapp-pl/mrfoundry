"""The risers of the list in the 3D view, and placing them on the casting with the mouse.

:class:`RiserPicker` is an :class:`~mrfoundry.app.ingate_picking.IngatePicker` for the list of
:class:`~mrfoundry.app.riser_panel.RiserPanel`. The panel keeps the risers. The picker draws them
(:meth:`RiserPicker.show_risers`) and only asks for changes: :attr:`RiserPicker.base_placed` and
:attr:`RiserPicker.riser_selected`. Its owner enters them into the panel and shows the list again,
also for every step of a drag, so the view and the panel cannot differ.

A riser with a :class:`~mrfoundry.core.risers.RiserSpec` is drawn as its body and neck. One without,
because a value is missing or wrong, has a mark at its base point, if it has one. Each has the
number of the panel. Two kinds of typing errors are not drawn, as the view would have to show the
empty space around them: a base point far from the casting, and a body or neck many times the size
of the casting, which leaves the mark.

While the pick mode is on, it differs from the one for the ingates:

- a click on the casting sets the base point of the selected riser, and adds none;
- a click on a riser selects it, and the next click on the casting is for that one;
- dragging a riser moves its base point over the surface, and the base point keeps its distance on
  the screen from the mouse, wherever the riser was grabbed. Where the casting hides the base point,
  a drag turns the camera;
- Delete does nothing: a riser is more than its point, and the panel deletes it.

Nothing is calculated: the picker proposes no size, and does not judge the contact with the casting.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, cast

import pyvista as pv
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent

from mrfoundry.app.ingate_picking import IngatePicker, Point, _is_drag
from mrfoundry.core.risers import RiserSpec

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["RiserPicker"]

_COLOR: Final = "deepskyblue"
_COLOR_SELECTED: Final = "red"
_SIDES: Final = 64
"""Flat sides of a drawn cylinder."""
_DRAWN_WITHIN_DIAGONALS: Final = 10.0
"""A body or neck with a larger size than this, in diagonals of the casting, is not drawn."""
_HIDDEN_GAP_PER_RADIUS: Final = 0.1
"""The casting hides a base point that lies this far behind its surface, in largest mark radii. A
base point that was typed is often a little inside the casting."""

type _Shape = tuple[float, float, float, float, Point] | None
"""Diameter and height of the body and of the neck (0 without one) and the axis; ``None`` for a
mark."""


class RiserPicker(IngatePicker):
    """The risers on one drawn casting, and the pick mode for their base points."""

    base_placed = Signal(int, object)
    """The user placed the riser with this number (from 1) at this :data:`Point`."""
    riser_selected = Signal(int)
    """The user clicked or grabbed the riser with this number (from 1)."""
    escaped = Signal()
    """The user ended the pick mode with Esc."""

    def __init__(self, plotter: QtInteractor, model_actor: pv.Actor) -> None:
        """Prepare the picker for the casting drawn as ``model_actor`` in ``plotter``."""
        super().__init__(plotter, model_actor)
        self._shapes: list[_Shape] = []
        """What the actors in ``_spheres`` draw, in the same order."""
        self._target: int | None = None
        self._grabbed_px = QPointF()
        """From the mouse to the base point of the pressed riser, on the screen."""
        self._escape.activated.connect(self.escaped)  # after stop()

    # -- the risers ----------------------------------------------------------------------

    def show_risers(
        self,
        bases_m: Sequence[Point | None],
        specs: Sequence[RiserSpec | None],
        selected: int | None,
    ) -> None:
        """Draw the risers of a list, the first with the number 1.

        Args:
            bases_m: The base point of every riser, or ``None`` where it is missing.
            specs: The record of every riser, or ``None`` where it is not valid.
            selected: The number of the selected riser. The next click on the casting is for it.
        """
        if self.is_removed:
            return
        placed = {number: base for number, base in enumerate(bases_m, start=1) if base}
        shapes = [self._shape(specs[number - 1]) for number in placed]
        numbers, points = list(placed), list(placed.values())
        moved = (numbers, points, shapes) != (self._numbers, self._points, self._shapes)
        if not moved and selected == self._target:
            return
        if numbers != self._numbers:
            self._press = None  # its index may no longer hold
        self._target = selected
        if moved:
            self._draw(numbers, points, shapes)
        self._selected = numbers.index(selected) if selected in placed else None
        for index, actor in enumerate(self._spheres):
            actor.prop.color = _COLOR_SELECTED if index == self._selected else _COLOR
        self._plotter.render()

    def _draw(self, numbers: list[int], points: list[Point], shapes: list[_Shape]) -> None:
        """Draw the risers, without rendering; an actor of the same shape is only moved."""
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
                actor = self._new_solid(point_m, shape)
            actor.SetVisibility(self._is_near(point_m))
            actors.append(actor)
        for actor, _shape in old.values():
            self._plotter.remove_actor(actor, render=False)
        self._numbers, self._points = numbers, points
        self._spheres, self._shapes = actors, shapes
        self._resize_spheres()
        self._update_labels()
        self._keep_markers_unclipped()

    def _shape(self, spec: RiserSpec | None) -> _Shape:
        if spec is None:
            return None
        size, neck = spec.dimensions, spec.dimensions.neck
        neck_d_m, neck_h_m = (0.0, 0.0) if neck is None else (neck.d_m, neck.h_m)
        lengths_m = (size.body_d_m, size.body_h_m, neck_d_m, neck_h_m)
        diagonal_m: float = self._model_actor.GetLength()
        if max(lengths_m) > _DRAWN_WITHIN_DIAGONALS * diagonal_m:
            return None
        return (*lengths_m, spec.placement.axis)

    def _new_solid(
        self, base_m: Point, shape: tuple[float, float, float, float, Point]
    ) -> pv.Actor:
        body_d_m, body_h_m, neck_d_m, neck_h_m, axis = shape
        solid = _cylinder(body_d_m, neck_h_m, body_h_m, axis)
        if neck_h_m > 0.0:
            solid = solid.append_polydata(_cylinder(neck_d_m, 0.0, neck_h_m, axis))
        actor = self._plotter.add_mesh(solid, render=False, reset_camera=False)
        # The place is in the actor and not in the vertices, which are single precision.
        actor.SetPosition(*base_m)
        return actor

    def _resize_spheres(self) -> None:
        """Fit the marks to the current camera, without rendering; a drawn riser has its size."""
        for actor, point_m, shape in zip(self._spheres, self._points, self._shapes, strict=True):
            if shape is None:
                actor.SetScale(self._radius_m(point_m) / self._largest_radius_m)

    # -- the pick mode -------------------------------------------------------------------

    def remove(self) -> None:
        """Leave the mode and remove the risers from the view for good."""
        self._shapes.clear()
        super().remove()

    def _select(self, index: int | None) -> None:
        if index is not None:
            self.riser_selected.emit(self._numbers[index])

    def _add_point(self, point_m: Point) -> None:
        """Place the selected riser, after a click on the casting."""
        if self._target is not None:
            self.base_placed.emit(self._target, point_m)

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
        _marker, point_m = self._pick(event.position() + self._grabbed_px, with_markers=False)
        if point_m is not None:
            self.base_placed.emit(self._numbers[press.marker], point_m)
        return True

    def _position_of(self, index: int) -> QPointF:
        """Return where the view shows the base point at ``index``, in its coordinates."""
        renderer = self._plotter.renderer
        renderer.SetWorldPoint(*self._points[index], 1.0)
        renderer.WorldToDisplay()
        x_px, y_px, _depth = renderer.GetDisplayPoint()
        scale = self._plotter.devicePixelRatioF()
        return QPointF(x_px / scale, self._plotter.height() - y_px / scale - 1)

    def _pick(self, position: QPointF, *, with_markers: bool) -> tuple[int | None, Point | None]:
        """Return the riser or the point of the casting that is seen at ``position``.

        A drawn riser counts also where the casting hides its base point; a mark does not.
        """
        if with_markers:
            solids = {
                actor: index
                for index, actor in enumerate(self._spheres)
                if self._shapes[index] is not None
            }
            scale = self._plotter.devicePixelRatioF()
            x_px = position.x() * scale
            y_px = (self._plotter.height() - position.y() - 1) * scale
            picker = self._picked(x_px, y_px, self._model_actor, *solids)
            solid = None if picker is None else solids.get(cast(pv.Actor, picker.GetActor()))
            if solid is not None:
                return solid, None
            index, point_m = super()._pick(position, with_markers=True)
            if index is None or self._shapes[index] is None:
                return index, point_m
            # Beside a thin riser, but so near its base point that a mark would be hit.
        return super()._pick(position, with_markers=False)

    def _is_hidden(self, index: int) -> bool:
        renderer = self._plotter.renderer
        renderer.SetWorldPoint(*self._points[index], 1.0)
        renderer.WorldToDisplay()
        x_px, y_px, _depth = renderer.GetDisplayPoint()
        picker = self._picked(x_px, y_px, self._model_actor)
        if picker is None:
            return False
        camera_m = self._camera.GetPosition()
        gap_m = math.dist(camera_m, self._points[index]) - math.dist(
            camera_m, picker.GetPickPosition()
        )
        return gap_m > _HIDDEN_GAP_PER_RADIUS * self._largest_radius_m


def _cylinder(d_m: float, from_m: float, height_m: float, axis: Point) -> pv.PolyData:
    """Return a cylinder on ``axis`` through the origin that starts ``from_m`` along it."""
    x, y, z = axis
    middle_m = from_m + height_m / 2
    return pv.Cylinder(
        center=(x * middle_m, y * middle_m, z * middle_m),
        direction=axis,
        radius=d_m / 2,
        height=height_m,
        resolution=_SIDES,
    )
