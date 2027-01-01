"""Placing the parts of the gating system with the mouse.

:class:`GatingPartPicker` is an :class:`~mrfoundry.app.ingate_picking.IngatePicker` for the panel
"Gating system" (:class:`~mrfoundry.app.gating_parts_panel.GatingPartsPanel`). The panel holds the
parts. The picker marks the points that the panel names (:meth:`GatingPartPicker.show`) and only
asks for changes: :attr:`GatingPartPicker.point_set` and :attr:`GatingPartPicker.level_clicked`. Its
owner enters them into the panel and shows the marks again, also for every step of a drag, so the
view and the panel cannot differ. No size and no direction is ever asked for.

What a click sets while the pick mode is on depends on the part that is placed:

- **ingate:** its point on the casting, or on the runner, whichever is seen at the mouse;
- **runner:** the next point of its line, in the plane perpendicular to the direction of its height
  at the level that the panel has. Without a level, a click on the casting gives one;
- **sprue:** the center of its bottom, on the runner, or beside it in a plane as for the runner;
- **filter:** the center of its box. A click hits the surface of the runner, and the center is the
  middle of the section of the runner there (:func:`.gating_part_geometry.middle_of_runner_m`).

Only the drawn runner counts beside the casting; the other parts are looked through. What the
casting hides cannot be set: a place of the plane behind it takes no click. A place farther from the
casting than the 3D view can show with it takes none either.

A drag of a mark moves its point over the same surface or in the same plane, and the point keeps its
distance on the screen from the mouse. Beside that surface it stays at the last place on it. A mark
that the casting hides, or that has no surface to move on, cannot be dragged. Delete does nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from enum import Enum, auto
from typing import TYPE_CHECKING, Final, cast

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent

from mrfoundry.app.gating_part_geometry import middle_of_runner_m, seen_in_plane_m
from mrfoundry.app.gating_part_record import PartKind
from mrfoundry.app.gating_parts_panel import FARTHEST_DIAGONALS, NEXT_POINT, PartMark, PlacedPart
from mrfoundry.app.ingate_picking import IngatePicker, Point, _is_drag

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["GatingPartPicker"]

_COLOR: Final = "gold"
_COLOR_PLACED: Final = "red"
_HIDDEN_GAP_PER_RADIUS: Final = 0.1
"""The casting hides a point that lies this far behind its surface, in largest mark radii. A typed
point is often a little inside the casting."""
_ON_RUNNER_PER_RADIUS: Final = 1e-3
"""A point this close to the surface of the runner, in largest mark radii, lies on it; the rest is
rounding."""
_ON_RUNNER: Final = {
    PartKind.SPRUE: "bottom_m",
    PartKind.INGATE: "runner_point_m",
    PartKind.FILTER: "center_m",
}
"""The point that a click on the runner sets."""
_ON_CASTING: Final = "casting_point_m"


class _Place(Enum):
    """What a point is moved on."""

    CASTING = auto()
    RUNNER = auto()
    PLANE = auto()


class GatingPartPicker(IngatePicker):
    """The marks of the gating parts on one drawn casting, and the pick mode for their points."""

    point_set = Signal(str, object)
    """The user set the point in this field of the placed part to this :data:`Point`; the field is
    :data:`~mrfoundry.app.gating_parts_panel.NEXT_POINT` for a click that is for a runner."""
    level_clicked = Signal(object)
    """The user clicked on the casting at this :data:`Point` to give the level of the plane."""
    escaped = Signal()
    """The user ended the pick mode with Esc."""

    def __init__(
        self,
        plotter: QtInteractor,
        model_actor: pv.Actor,
        runner_actor: Callable[[], pv.Actor | None],
    ) -> None:
        """Prepare the picker for the casting drawn as ``model_actor`` in ``plotter``.

        ``runner_actor`` gives the runner that is drawn at the moment, if there is one.
        """
        super().__init__(plotter, model_actor)
        self._runner_actor = runner_actor
        self._marks: tuple[PartMark, ...] = ()
        """What the actors in ``_spheres`` mark, in the same order."""
        self._part: PlacedPart | None = None
        self._grabbed_px = QPointF()
        """From the mouse to the point of the pressed mark, on the screen."""
        self._dragged_on: _Place | None = None
        self._escape.activated.connect(self.escaped)  # after stop()

    # -- the marks -----------------------------------------------------------------------

    @property
    def marks(self) -> dict[PartMark, pv.Actor]:
        """The marks and what is drawn for each."""
        return dict(zip(self._marks, self._spheres, strict=True))

    def show(self, marks: Sequence[PartMark], part: PlacedPart | None) -> None:
        """Draw ``marks``; ``part`` is what the next click is for."""
        if self.is_removed:
            return
        self._part = part
        if tuple(marks) == self._marks:
            return
        before = [(mark.kind, mark.label, mark.field) for mark in self._marks]
        same = before == [(mark.kind, mark.label, mark.field) for mark in marks]
        self._marks = tuple(marks)
        self._points = [mark.point_m for mark in marks]
        self._numbers = list(range(1, len(marks) + 1))
        if same:
            for actor, point_m in zip(self._spheres, self._points, strict=True):
                actor.SetPosition(*point_m)
                actor.SetVisibility(self._is_near(point_m))
        else:
            self._press = None  # its index may no longer hold
            for actor in self._spheres:
                self._plotter.remove_actor(actor, render=False)
            self._spheres = [self._new_sphere(point_m) for point_m in self._points]
            for mark, actor in zip(marks, self._spheres, strict=True):
                actor.prop.color = _COLOR_PLACED if mark.field else _COLOR
        self._resize_spheres()
        self._update_labels()
        self._keep_markers_unclipped()
        self._plotter.render()

    def _label_text(self, number: int) -> str:
        return self._marks[number - 1].label

    def _is_near(self, point_m: Point) -> bool:
        """Whether the 3D view can show ``point_m`` with the casting, as for the parts."""
        diagonal_m: float = self._model_actor.GetLength()
        distance_m = np.linalg.norm(np.subtract(point_m, self._center_m))
        return bool(distance_m <= FARTHEST_DIAGONALS * diagonal_m)

    def remove(self) -> None:
        """Leave the mode and remove the marks from the view for good."""
        self._marks = ()
        super().remove()

    # -- the pick mode -------------------------------------------------------------------

    def _select(self, index: int | None) -> None:
        """Do nothing: the panel chooses the part."""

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
            grabbed_m = self._grab_point_m(self._press.marker)
            self._grabbed_px = self._position_of(grabbed_m) - event.position()
        return handled

    def _on_move(self, event: QMouseEvent) -> bool:
        press = self._press
        if press is None or press.marker is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return super()._on_move(event)
        mark = self._marks[press.marker]
        if not press.dragging:
            if not _is_drag(press, event):
                return True
            self._dragged_on = self._place_of(mark)
            if self._dragged_on is None:
                self._press = None
                self._plotter.mousePressEvent(press.event)  # type: ignore[no-untyped-call]
                return False
            press.dragged_from_m = mark.point_m
        assert self._dragged_on is not None
        point_m = self._point_on(self._dragged_on, event.position() + self._grabbed_px)
        if point_m is not None:
            self.point_set.emit(mark.field, point_m)
        return True

    def _on_click(self, position: QPointF) -> None:
        """Set the point that a click at ``position`` is for, if it hits a place for it."""
        part = self._part
        if part is None:
            return
        point_m = None
        if part.kind in _ON_RUNNER:
            point_m = self._point_on(_Place.RUNNER, position)
        if point_m is not None:
            self.point_set.emit(_ON_RUNNER[part.kind], point_m)
        elif part.kind is PartKind.INGATE:
            point_m = self._point_on(_Place.CASTING, position)
            if point_m is not None:
                self.point_set.emit(_ON_CASTING, point_m)
        elif part.kind in (PartKind.SPRUE, PartKind.RUNNER) and part.direction is not None:
            if part.level_m is None:
                point_m = self._point_on(_Place.CASTING, position)
                if point_m is not None:
                    self.level_clicked.emit(point_m)
                return
            point_m = self._point_on(_Place.PLANE, position)
            if point_m is not None:
                field = NEXT_POINT if part.kind is PartKind.RUNNER else _ON_RUNNER[part.kind]
                self.point_set.emit(field, point_m)

    # -- places --------------------------------------------------------------------------

    def _place_of(self, mark: PartMark) -> _Place | None:
        """What the point of ``mark`` is dragged on, or ``None`` if there is nothing."""
        part = self._part
        if part is None:
            return None
        if mark.field == _ON_CASTING:
            return _Place.CASTING
        has_plane = part.direction is not None and part.level_m is not None
        plane = _Place.PLANE if has_plane else None
        if mark.kind is PartKind.RUNNER:
            return plane
        if self._runner_actor() is None:
            return plane if mark.kind is PartKind.SPRUE else None
        if mark.kind is PartKind.SPRUE and has_plane and not self._is_on_runner(mark.point_m):
            return plane
        return _Place.RUNNER

    def _is_on_runner(self, point_m: Point) -> bool:
        runner = self._runner_actor()
        assert runner is not None
        surface = pv.wrap(runner.GetMapper().GetInput())
        _cell, nearest_m = surface.find_closest_cell(point_m, return_closest_point=True)
        distance_m = np.linalg.norm(np.subtract(nearest_m, point_m))
        return bool(distance_m <= _ON_RUNNER_PER_RADIUS * self._largest_radius_m)

    def _point_on(self, place: _Place, position: QPointF) -> Point | None:
        """Return the point that is seen at ``position`` on ``place``, if there is one."""
        x_px, y_px = self._pixel(position)
        if place is _Place.PLANE:
            return self._point_in_plane(x_px, y_px)
        runner = self._runner_actor()
        if place is _Place.CASTING:
            target, actors = self._model_actor, [self._model_actor]
        elif runner is not None:
            target, actors = runner, [self._model_actor, runner]
        else:
            return None
        picker = self._picked(x_px, y_px, *actors)
        if picker is None or picker.GetActor() is not target:
            return None
        x_m, y_m, z_m = picker.GetPickPosition()
        part = self._part
        if part is not None and part.kind is PartKind.FILTER and part.runner is not None:
            return middle_of_runner_m(part.runner, (x_m, y_m, z_m))
        return x_m, y_m, z_m

    def _point_in_plane(self, x_px: float, y_px: float) -> Point | None:
        part = self._part
        if part is None or part.direction is None or part.level_m is None:
            return None
        eye_m = self._camera.GetPosition()
        renderer = self._plotter.renderer
        renderer.SetDisplayPoint(x_px, y_px, 1.0)
        renderer.DisplayToWorld()
        *far, scale = renderer.GetWorldPoint()
        x, y, z = np.subtract(np.divide(far, scale), eye_m).tolist()
        point_m = seen_in_plane_m(eye_m, (x, y, z), part.direction, part.level_m)
        if point_m is None or not self._is_near(point_m):
            return None
        return None if self._is_behind_casting(x_px, y_px, point_m) else point_m

    def _grab_point_m(self, index: int) -> Point:
        """The point that a drag of the mark at ``index`` moves over the screen.

        The center of a filter lies inside the runner, so it is followed on the side of the runner
        that is seen. Its middle there gives the same center.
        """
        mark, part = self._marks[index], self._part
        if mark.kind is not PartKind.FILTER or part is None or part.runner is None:
            return mark.point_m
        up = np.array(part.runner.up) / np.linalg.norm(part.runner.up)
        from_eye_m = np.subtract(self._camera.GetPosition(), mark.point_m)
        side = 1.0 if from_eye_m @ up >= 0.0 else -1.0
        x_m, y_m, z_m = (np.array(mark.point_m) + side * part.runner.height_m / 2.0 * up).tolist()
        return x_m, y_m, z_m

    # -- what is seen --------------------------------------------------------------------

    def _display_of(self, point_m: Point) -> tuple[float, float]:
        """Return the pixel of VTK that shows ``point_m``."""
        renderer = self._plotter.renderer
        renderer.SetWorldPoint(*point_m, 1.0)
        renderer.WorldToDisplay()
        x_px, y_px, _depth = renderer.GetDisplayPoint()
        return x_px, y_px

    def _position_of(self, point_m: Point) -> QPointF:
        """Return where the view shows ``point_m``, in its coordinates."""
        x_px, y_px = self._display_of(point_m)
        scale = self._plotter.devicePixelRatioF()
        return QPointF(x_px / scale, self._plotter.height() - y_px / scale - 1)

    def _pick(self, position: QPointF, *, with_markers: bool) -> tuple[int | None, Point | None]:
        """Return the mark of the placed part that is seen at ``position``; never a point.

        The parts are looked through, also the runner: its own points lie inside it.
        """
        if not with_markers:
            return None, None
        marks = {
            actor: index
            for index, actor in enumerate(self._spheres)
            if self._marks[index].field and not self._is_hidden(index)
        }
        picker = self._picked(*self._pixel(position), self._model_actor, *marks)
        return (None if picker is None else marks.get(cast(pv.Actor, picker.GetActor()))), None

    def _is_hidden(self, index: int) -> bool:
        point_m = self._points[index]
        return self._is_behind_casting(*self._display_of(point_m), point_m)

    def _is_behind_casting(self, x_px: float, y_px: float, point_m: Point) -> bool:
        """Whether the casting is in front of ``point_m``, which that pixel shows."""
        picker = self._picked(x_px, y_px, self._model_actor)
        if picker is None:
            return False
        behind_m = np.subtract(point_m, picker.GetPickPosition())
        gap_m = float(behind_m @ np.array(self._camera.GetDirectionOfProjection()))
        return gap_m > _HIDDEN_GAP_PER_RADIUS * self._largest_radius_m
