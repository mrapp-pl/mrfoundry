"""The voxel faces that a section through a voxel grid shows (no Qt, no VTK).

A section keeps the whole voxels on one side of a plane between two voxel layers, and hides those
in front of it. What can be seen then are faces of voxels: those on the plane, which belong to the
layer of the section, and the outside of the voxels behind it. :class:`SolidFaces` finds the
outside once and gives the faces for any section, so that moving a section costs as much as the
surface of the solid and not as its volume. Every face names its voxel, so its color is the stored
value of that voxel. Nothing is interpolated.

:func:`section_keeps_low` tells which side is in front of the section for a camera.

:class:`SolidEdges` holds the edges of the outside, and gives those that draw its outline for a
camera: the ones between a face that looks toward the camera and one that looks away. The other
edges would be a line at every step of a curved surface.

Coordinates are in meters. A face direction is ``2 * axis`` toward lower and ``2 * axis + 1`` toward
higher coordinates, as in :class:`~mrfoundry.mesh.boundary_surface.FaceDirection`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "FaceQuads",
    "SolidEdges",
    "SolidFaces",
    "metal_layers",
    "section_keeps_low",
    "visible_directions",
]

_AXES: Final = 3
_DIRECTIONS: Final = 2 * _AXES


def _corner_offsets() -> NDArray[np.intp]:
    """The corners of a face, counterclockwise from outside: shape ``(directions, 4, 3)``."""
    table = np.zeros((_DIRECTIONS, 4, _AXES), dtype=np.intp)
    for axis in range(_AXES):
        u, v = (np.eye(_AXES, dtype=np.intp)[(axis + step) % _AXES] for step in (1, 2))
        corners = np.stack([0 * u, u, u + v, v])
        table[2 * axis] = corners[::-1]
        table[2 * axis + 1] = corners + np.eye(_AXES, dtype=np.intp)[axis]
    return table


_CORNERS: Final = _corner_offsets()


@dataclass(frozen=True, eq=False)
class FaceQuads:
    """Faces of voxels to draw.

    Attributes:
        cells: the voxel of each face, as its position in ``values.ravel()`` of a C-ordered
            array of the grid's shape.
        points_m: the corners, four in a row for each face, shape ``(4 * faces, 3)``.
    """

    cells: NDArray[np.intp]
    points_m: NDArray[np.float64]


def metal_layers(mask: NDArray[np.bool_], axis: int) -> tuple[int, int] | None:
    """The first and the last layer along ``axis`` with a voxel of ``mask``; ``None`` without."""
    others = tuple(other for other in range(mask.ndim) if other != axis)
    layers = np.flatnonzero(mask.any(axis=others))
    return (int(layers[0]), int(layers[-1])) if layers.size else None


class SolidFaces:
    """The outside of the voxels in ``solid``, and the faces that a section of them shows."""

    def __init__(
        self, solid: NDArray[np.bool_], origin_m: Sequence[float], spacing_m: Sequence[float]
    ) -> None:
        self._solid = solid
        self._lattice_m = [
            origin_m[axis] + np.arange(solid.shape[axis] + 1) * spacing_m[axis]
            for axis in range(_AXES)
        ]
        cells, directions = [], []
        for direction in range(_DIRECTIONS):
            axis, high = divmod(direction, 2)
            exposed = solid.copy()
            own, neighbor = [slice(None)] * _AXES, [slice(None)] * _AXES
            own[axis], neighbor[axis] = slice(None, -1), slice(1, None)
            if not high:
                own, neighbor = neighbor, own
            exposed[tuple(own)] &= ~solid[tuple(neighbor)]
            found = np.flatnonzero(exposed)
            cells.append(found)
            directions.append(np.full(found.size, direction, dtype=np.int8))
        self.cells: NDArray[np.intp] = np.concatenate(cells)
        """The voxel of each outside face, as in :class:`FaceQuads`."""
        self.directions: NDArray[np.int8] = np.concatenate(directions)
        """The direction of each outside face."""

    def _layer_of(self, cells: NDArray[np.intp], axis: int) -> NDArray[np.intp]:
        shape = self._solid.shape
        layers: NDArray[np.intp] = cells // int(np.prod(shape[axis + 1 :])) % shape[axis]
        return layers

    def _quads(self, cells: NDArray[np.intp], directions: NDArray[np.int8]) -> FaceQuads:
        points_m = np.empty((cells.size, 4, _AXES))
        for axis in range(_AXES):
            corners = self._layer_of(cells, axis)[:, None] + _CORNERS[directions, :, axis]
            points_m[:, :, axis] = self._lattice_m[axis][corners]
        return FaceQuads(cells=cells, points_m=points_m.reshape(-1, _AXES))

    def section(self, axis: int, layer: int, *, keep_low: bool) -> tuple[FaceQuads, FaceQuads]:
        """The faces to draw for a section, whose first shown layer is ``layer``.

        Args:
            axis: the axis that the section is perpendicular to.
            layer: the layer whose voxels lie on the section.
            keep_low: whether the layers below ``layer`` are kept, and those above it hidden, or
                the other way round.

        Returns:
            The faces on the section, one for each voxel of the layer, and the other outside faces
            of the kept voxels.
        """
        places = list(np.nonzero(np.take(self._solid, layer, axis=axis)))
        places.insert(axis, np.full(places[0].size, layer, dtype=np.intp))
        cells = np.asarray(np.ravel_multi_index(tuple(places), self._solid.shape), dtype=np.intp)
        toward_viewer = 2 * axis + int(keep_low)
        cut = self._quads(cells, np.full(cells.size, toward_viewer, dtype=np.int8))
        layers = self._layer_of(self.cells, axis)
        kept = layers <= layer if keep_low else layers >= layer
        kept &= (layers != layer) | (self.directions != toward_viewer)
        return cut, self._quads(self.cells[kept], self.directions[kept])


def section_keeps_low(
    position_m: float, toward_viewer: float, layer_m: tuple[float, float], *, before: bool
) -> bool:
    """Whether a section keeps the lower layers, so that the camera sees the section.

    Args:
        position_m: the coordinate of the camera along the axis of the section.
        toward_viewer: for a parallel projection, the component of the direction to the viewer
            along that axis; 0 for a perspective, where the position decides.
        layer_m: the lower and the upper side of the layer on the section.
        before: the answer while neither side can be seen, so that the picture stays as it is.
    """
    if toward_viewer:
        return toward_viewer > 0.0
    low_m, high_m = layer_m
    if position_m > high_m:
        return True
    return before if position_m >= low_m else False


def visible_directions(
    position_m: Sequence[float],
    toward_viewer: Sequence[float],
    bounds_m: Sequence[tuple[float, float]],
    *,
    parallel: bool,
) -> int:
    """The face directions that look toward the camera, one bit for each.

    In a perspective they are those of a box with ``bounds_m`` that the camera sees. In a parallel
    projection, and for a camera inside the box, the direction ``toward_viewer`` decides.
    """
    inside = all(
        low_m <= position <= high_m
        for position, (low_m, high_m) in zip(position_m, bounds_m, strict=True)
    )
    bits = 0
    for axis, (low_m, high_m) in enumerate(bounds_m):
        if parallel or inside:
            sees_low, sees_high = toward_viewer[axis] < 0.0, toward_viewer[axis] > 0.0
        else:
            sees_low, sees_high = position_m[axis] < low_m, position_m[axis] > high_m
        bits |= int(sees_low) << (2 * axis) | int(sees_high) << (2 * axis + 1)
    return bits


class SolidEdges:
    """The edges of the outside of a solid, each once, with the directions of its faces."""

    def __init__(self, faces: SolidFaces) -> None:
        shape = np.array(faces._solid.shape) + 1
        strides = np.array([shape[1] * shape[2], shape[2], 1])
        voxels = np.stack([faces._layer_of(faces.cells, axis) for axis in range(_AXES)], axis=1)
        first = voxels @ strides
        ends = first[:, None] + (_CORNERS @ strides)[faces.directions]
        following = np.roll(ends, -1, axis=1)
        # An edge is known by its lower lattice point and its axis.
        steps = np.abs(following - ends)
        axes = np.where(steps == strides[0], 0, np.where(steps == strides[1], 1, 2))
        keys = (np.minimum(ends, following) * _AXES + axes).ravel()
        bits = np.repeat(np.left_shift(1, faces.directions.astype(np.uint8)), 4).astype(np.uint8)
        order = np.argsort(keys, kind="stable")
        keys, bits = keys[order], bits[order]
        starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]][: keys.size])
        joined = np.bitwise_or.reduceat(bits, starts) if starts.size else bits
        # Two faces in one plane have one direction: no edge to see.
        bent = joined & (joined - np.uint8(1)) != 0
        low, axis = np.divmod(keys[starts][bent], _AXES)
        self._directions = joined[bent]
        lattice = np.stack(np.unravel_index(low, tuple(shape)), axis=1)
        far = lattice + np.eye(_AXES, dtype=np.intp)[axis]
        self._ends_m = np.empty((low.size, 2, _AXES))
        for column in range(_AXES):
            self._ends_m[:, 0, column] = faces._lattice_m[column][lattice[:, column]]
            self._ends_m[:, 1, column] = faces._lattice_m[column][far[:, column]]

    def outline_m(self, visible: int) -> NDArray[np.float64]:
        """The ends of the edges of the outline, two rows each.

        ``visible`` holds the directions of :func:`visible_directions`.
        """
        seen = np.uint8(visible)
        chosen = (self._directions & seen != 0) & (self._directions & ~seen != 0)
        ends_m: NDArray[np.float64] = self._ends_m[chosen].reshape(-1, _AXES)
        return ends_m
