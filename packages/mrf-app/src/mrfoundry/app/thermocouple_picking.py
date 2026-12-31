"""Placing the thermocouples of a simulation on the casting in the 3D view.

:class:`ThermocouplePicker` is an :class:`~mrfoundry.app.ingate_picking.IngatePicker` for the
thermocouples of the form of the simulation inputs. The form keeps the points; the picker shows them
(:meth:`ThermocouplePicker.show_thermocouples`) and tells where the user clicked
(:attr:`ThermocouplePicker.place_clicked`). It differs from the one for the ingates:

- a click on the casting adds no point: the owner knows which thermocouple it is for;
- markers cannot be selected, dragged or deleted here, and a click on one goes to the casting behind
  it, because the point of a marker can be deep in the metal;
- a marker has the name of its thermocouple, and is drawn in front of the casting that hides it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

import numpy as np
import pyvista as pv
from PySide6.QtCore import QPointF, Signal

from mrfoundry.app.ingate_picking import IngatePicker, Point
from mrfoundry.app.thermocouple_place import surface_place
from mrfoundry.geometry.surface_mesh import SurfaceMesh

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["ThermocouplePicker"]

_IN_FRONT_DEPTH_UNITS: Final = -66000.0
"""Shift of a marker in the depth buffer. VTK divides it by 65000 to get a share of the whole range,
so the marker is in front of everything else."""


class ThermocouplePicker(IngatePicker):
    """The markers of the thermocouples on one drawn casting, and the pick mode for one of them."""

    place_clicked = Signal(object)
    """The user clicked on the casting, at this
    :class:`~mrfoundry.app.thermocouple_place.SurfacePlace`."""
    escaped = Signal()
    """The user ended the pick mode with Esc."""

    _edits_markers = False

    def __init__(self, plotter: QtInteractor, model_actor: pv.Actor, mesh: SurfaceMesh) -> None:
        """Prepare the picker for ``mesh``, drawn as ``model_actor`` in ``plotter``."""
        super().__init__(plotter, model_actor)
        self._mesh = mesh
        self._names: tuple[str, ...] = ()
        self._escape.activated.connect(self.escaped)  # after stop()

    def show_thermocouples(self, thermocouples: Sequence[tuple[str, Point | None]]) -> None:
        """Show a marker with its name for every one of ``thermocouples`` that has a point."""
        names = tuple(name for name, _point in thermocouples)
        if self.is_removed:
            return
        renamed, self._names = names != self._names, names
        points_m = [point_m for _name, point_m in thermocouples]
        self.set_points(points_m)
        if renamed:
            self._update_labels()
            self._plotter.render()

    def _label_text(self, number: int) -> str:
        return self._names[number - 1]

    def _new_sphere(self, point_m: Point) -> pv.Actor:
        sphere = super()._new_sphere(point_m)
        mapper = sphere.GetMapper()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(0.0, _IN_FRONT_DEPTH_UNITS)
        return sphere

    def _on_click(self, position: QPointF) -> None:
        picker = self._picked(*self._pixel(position), self._model_actor)
        if picker is None:
            return
        corners = picker.GetDataSet().GetCell(picker.GetCellId()).GetPoints()
        a, b, c = (np.array(corners.GetPoint(index)) for index in range(3))
        x_m, y_m, z_m = picker.GetPickPosition()
        point_m = np.array((x_m, y_m, z_m))
        normal = np.cross(b - a, c - a)
        # The side that is seen is the outer one, whichever way the triangle was drawn.
        if normal @ (np.array(self._camera.GetPosition()) - point_m) < 0.0:
            normal = -normal
        outward = (float(normal[0]), float(normal[1]), float(normal[2]))
        self.place_clicked.emit(surface_place(self._mesh, (x_m, y_m, z_m), outward))
