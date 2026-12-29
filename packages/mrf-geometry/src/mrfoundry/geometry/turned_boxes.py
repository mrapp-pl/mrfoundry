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

from mrfoundry.geometry.shells import _box_pair_tests, _box_pairs

__all__ = ["near_pairs_of_one_shell"]

# Width of the cells in which the unit normals are counted, about 1 degree: the frame needs no
# exact direction. A numerical parameter, not a physical constant.
_NORMAL_CELL: Final = 0.02


def near_pairs_of_one_shell(
    triangles_m: NDArray[np.float64],
    normals: NDArray[np.float64],
    distance_m: float,
    reach_m: NDArray[np.float64] | None = None,
) -> tuple[float, Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]]:
    """Pairs of triangles that can be closer than a distance.

    The boxes of the triangles lie along the axes, or along two frequent normals where that leaves
    fewer than half as many boxes to compare. Tight boxes alone do not make a search fast: the walls
    of a cylinder with a fan of triangles on its end are tighter in the turned frame, but there the
    flat ends fill every cell of the grid. Where the boxes along both take too many cells to count,
    they stay along the axes, although the other frame would sometimes be faster.

    Args:
        triangles_m: Corners, shape ``(n, 3, 3)``.
        normals: Unit normals, shape ``(n, 3)``; zero for a triangle without area.
        distance_m: The distance.
        reach_m: Points, shape ``(n, k, 3)``. With them, the second triangle of a pair stands for
            the box of its own points there: every pair comes whose first triangle is closer than
            the distance to the convex hull of the points of the second.

    Returns:
        How many boxes are compared, infinite when they take too many cells to count, and the pairs
        in chunks. Every pair that is closer comes, both ways round, and each triangle with itself;
        so do pairs that are farther apart but whose boxes are not. A pair can come more than once.
    """
    best: tuple[float, NDArray[np.float64], NDArray[np.float64]] | None = None
    for frame in (None, _frame(triangles_m, normals)):
        if frame is None and best is not None:
            continue
        boxes = _boxes(triangles_m, frame)
        others = boxes if reach_m is None else _boxes(reach_m, frame)
        tests = _box_pair_tests(boxes, others, distance_m)
        if best is None or tests < 0.5 * best[0]:
            best = tests, boxes, others
    assert best is not None
    return best[0], _box_pairs(best[1], best[2], distance_m)


def _boxes(corners: NDArray[np.float64], frame: NDArray[np.float64] | None) -> NDArray[np.float64]:
    if frame is not None:
        corners = corners @ frame
    return np.stack([corners.min(axis=1), corners.max(axis=1)], axis=1)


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
