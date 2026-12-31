"""The parts of a gating system in the 3D view.

:class:`GatingPartsView` draws the shapes of :mod:`mrfoundry.app.gating_part_geometry` beside the
casting. It knows nothing of the panel: whoever has shapes gives them to
:meth:`GatingPartsView.show`. The parts cannot be picked, so placing ingates, risers and
thermocouples on the casting, and zooming to a point of it, work as without them. Only while the
parts themselves are placed (:mod:`mrfoundry.app.gating_part_picking`) can they be picked, and one
sees through them, because most of their points lie inside (:meth:`GatingPartsView.set_placing`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import numpy as np
import pyvista as pv

from mrfoundry.app.gating_part_geometry import PartShape
from mrfoundry.app.gating_part_record import PartKind

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["GatingPartsView", "part_surface"]

_COLORS: Final = {
    PartKind.SPRUE: "seagreen",
    PartKind.RUNNER: "mediumseagreen",
    PartKind.INGATE: "yellowgreen",
    PartKind.FILTER: "slategray",
}
_OPACITY_PLACING: Final = 0.5


def part_surface(shape: PartShape) -> pv.PolyData:
    """Return the surface of ``shape``, in meters."""
    faces = np.concatenate([(len(face), *face) for face in shape.faces])
    return pv.PolyData(shape.points_m, faces)


def _same(first: PartShape, second: PartShape) -> bool:
    return (
        first.kind is second.kind
        and first.faces == second.faces
        and np.array_equal(first.points_m, second.points_m)
    )


class GatingPartsView:
    """The drawn parts of one 3D view, by the names that the caller gives them."""

    def __init__(self, plotter: QtInteractor) -> None:
        self._plotter = plotter
        self._drawn: dict[str, tuple[PartShape, pv.Actor]] = {}
        self._placing = False

    @property
    def actors(self) -> dict[str, pv.Actor]:
        """The actor of every part that is in the 3D view now."""
        props = self._plotter.renderer.GetViewProps()
        return {
            name: actor for name, (_, actor) in self._drawn.items() if props.IsItemPresent(actor)
        }

    def show(self, shapes: Mapping[str, PartShape]) -> None:
        """Draw ``shapes`` instead of the parts before; the camera does not move.

        A part that did not change stays as it is. One that left the view, as every object does
        when a model is drawn anew, is drawn again.
        """
        present = self.actors
        keep = {
            name for name in present if name in shapes and _same(self._drawn[name][0], shapes[name])
        }
        if keep == present.keys() == shapes.keys():
            self._drawn = {name: self._drawn[name] for name in keep}
            return
        for name, actor in present.items():
            if name not in keep:
                self._plotter.remove_actor(actor, render=False)
        self._drawn = {
            name: self._drawn[name] if name in keep else (shape, self._add(shape))
            for name, shape in shapes.items()
        }
        # A part can reach beyond everything drawn before it, where the view would cut it off.
        self._plotter.renderer.ResetCameraClippingRange()
        self._plotter.render()

    def set_placing(self, placing: bool) -> None:
        """Let the parts be picked and show the points inside them, or neither."""
        if placing == self._placing:
            return
        self._placing = placing
        for actor in self.actors.values():
            actor.SetPickable(placing)
            actor.prop.opacity = self._opacity
        self._plotter.render()

    @property
    def _opacity(self) -> float:
        return _OPACITY_PLACING if self._placing else 1.0

    def _add(self, shape: PartShape) -> pv.Actor:
        actor = self._plotter.add_mesh(
            part_surface(shape),
            color=_COLORS[shape.kind],
            opacity=self._opacity,
            pickable=self._placing,
            render=False,
            reset_camera=False,
        )
        assert isinstance(actor, pv.Actor)
        return actor
