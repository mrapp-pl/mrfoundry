"""Bounding boxes of triangles in a frame that fits a turned part.

The boxes of long, narrow triangles along the axes of a model are nearly empty when the part is
turned against the axes, and those of neighbors overlap: the pairs of boxes that meet then grow with
the square of the triangles (issue #2711). In a frame along the faces of the part they are tight.
The boxes only choose which pairs of triangles are tested: every pair closer than the distance asked
for is found in any frame, and which farther pairs come too depends on the frame.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import _box_pairs

__all__ = ["near_pairs_of_one_shell", "turned_boxes"]

# Width of the cells in which the unit normals are counted, about 1 degree: the frame needs no
# exact direction. A numerical parameter, not a physical constant.
_NORMAL_CELL: Final = 0.02


def near_pairs_of_one_shell(
    triangles_m: NDArray[np.float64],
    normals: NDArray[np.float64],
    distance_m: float,
    reach_m: NDArray[np.float64] | None = None,
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Pairs of triangles that can be closer than a distance, in chunks.

    Every pair that is closer comes, both ways round, and each triangle with itself; so do pairs
    that are farther apart but whose boxes (:func:`turned_boxes`) are not. A pair can come more than
    once. The first two arguments are those of :func:`turned_boxes`.

    With ``reach_m``, points of shape ``(n, k, 3)``, the second triangle of a pair stands for the
    box of its own points there: every pair comes whose first triangle is closer than the distance
    to the convex hull of the points of the second.
    """
    frame = _tighter_frame(triangles_m, normals)
    boxes = _boxes(triangles_m, frame)
    return _box_pairs(boxes, boxes if reach_m is None else _boxes(reach_m, frame), distance_m)


def turned_boxes(
    triangles_m: NDArray[np.float64], normals: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Boxes of the triangles, along the axes or along two frequent normals, whichever is tighter.

    Args:
        triangles_m: Corners, shape ``(n, 3, 3)``.
        normals: Unit normals, shape ``(n, 3)``; zero for a triangle without area.

    Returns:
        Lowest and highest corner of each box, shape ``(n, 2, 3)``, all in the same frame. Two
        triangles closer than a distance have boxes closer than it on every axis, up to rounding.
    """
    return _boxes(triangles_m, _tighter_frame(triangles_m, normals))


def _tighter_frame(
    triangles_m: NDArray[np.float64], normals: NDArray[np.float64]
) -> NDArray[np.float64] | None:
    """The turned frame, or ``None`` when the boxes along the axes are as tight."""
    frame = _frame(triangles_m, normals)
    if frame is None or _size(_boxes(triangles_m, frame)) >= _size(_boxes(triangles_m, None)):
        return None
    return frame


def _boxes(corners: NDArray[np.float64], frame: NDArray[np.float64] | None) -> NDArray[np.float64]:
    if frame is not None:
        corners = corners @ frame
    return np.stack([corners.min(axis=1), corners.max(axis=1)], axis=1)


def _size(boxes: NDArray[np.float64]) -> float:
    """The sum of the half surface of the boxes: a flat box counts too, unlike by its volume."""
    x, y, z = (boxes[:, 1] - boxes[:, 0]).T
    return float((x * y + y * z + z * x).sum())


def _frame(
    triangles_m: NDArray[np.float64], normals: NDArray[np.float64]
) -> NDArray[np.float64] | None:
    """The axes of the frame as columns: the normal of most area, the one of most area across it,
    and the direction across both. ``None`` when there are no two such normals."""
    edges = triangles_m[:, 1:] - triangles_m[:, :1]
    areas = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1)
    first = _frequent(normals, areas)
    if first is None:
        return None
    across = np.abs(normals @ first) < _NORMAL_CELL
    second = _frequent(normals[across], areas[across])
    if second is None:
        return None
    second = second - (second @ first) * first
    second /= np.linalg.norm(second)
    return np.stack([first, second, np.cross(first, second)], axis=1)


def _frequent(
    normals: NDArray[np.float64], areas: NDArray[np.float64]
) -> NDArray[np.float64] | None:
    """A normal from the cell with most area, opposite normals taken together."""
    if not len(normals) or not areas.max() > 0.0:
        return None
    cells = np.rint(normals / _NORMAL_CELL).astype(np.int64)
    leading = cells[np.arange(len(cells)), np.argmax(cells != 0, axis=1)]
    cells = np.where(leading[:, None] < 0, -cells, cells)
    _, cell_of = np.unique(cells, axis=0, return_inverse=True)
    total = np.bincount(cell_of.ravel(), weights=areas)
    members = np.flatnonzero(cell_of.ravel() == np.argmax(total))
    normal: NDArray[np.float64] = normals[members[np.argmax(areas[members])]]
    return normal
