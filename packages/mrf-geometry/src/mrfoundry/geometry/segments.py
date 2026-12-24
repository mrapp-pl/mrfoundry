"""Where line segments cross the triangles of a surface mesh."""

from __future__ import annotations

from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import _box_pairs

__all__ = ["segment_crossings"]

# Margin on the barycentric coordinates of a crossing, so that rounding cannot let a segment
# slip between two triangles that share an edge: such a crossing is reported on both. A
# numerical tolerance, not a physical constant.
_EDGE_TOLERANCE: Final = 1e-9


def segment_crossings(
    triangles_m: NDArray[np.float64],
    starts_m: NDArray[np.float64],
    ends_m: NDArray[np.float64],
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    """Every crossing of the given segments with the given triangles.

    A segment in the plane of a triangle does not cross it, and neither does any segment
    cross a triangle without area. A crossing on the edge between two triangles is reported
    on both.

    Args:
        triangles_m: Corners of the triangles, shape ``(n, 3, 3)``.
        starts_m: One end of every segment, shape ``(m, 3)``.
        ends_m: The other end, shape ``(m, 3)``.

    Returns:
        For every crossing the index of the segment, the index of the triangle and the
        position on the segment, from 0 at its start to 1 at its end; sorted by segment,
        then by position, then by triangle.

    Raises:
        ValueError: A coordinate is not finite.
    """
    if len(starts_m) == 0 or len(triangles_m) == 0:
        return np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0)
    segment_boxes = np.stack([np.minimum(starts_m, ends_m), np.maximum(starts_m, ends_m)], axis=1)
    triangle_boxes = np.stack([triangles_m.min(axis=1), triangles_m.max(axis=1)], axis=1)
    found = [(np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0))]
    for segment, triangle in _box_pairs(segment_boxes, triangle_boxes, 0.0):
        start, direction = starts_m[segment], ends_m[segment] - starts_m[segment]
        corner = triangles_m[triangle, 0]
        e1, e2 = triangles_m[triangle, 1] - corner, triangles_m[triangle, 2] - corner
        # Moeller and Trumbore: the barycentric coordinates u, v and the position t of the
        # crossing are ratios of triple products.
        p = np.cross(direction, e2)
        determinant = np.einsum("ij,ij->i", e1, p)
        crossing = np.flatnonzero(determinant != 0.0)
        s = (start - corner)[crossing]
        q = np.cross(s, e1[crossing])
        scale = determinant[crossing]
        u = np.einsum("ij,ij->i", s, p[crossing]) / scale
        v = np.einsum("ij,ij->i", direction[crossing], q) / scale
        t = np.einsum("ij,ij->i", e2[crossing], q) / scale
        inside = (u >= -_EDGE_TOLERANCE) & (v >= -_EDGE_TOLERANCE) & (u + v <= 1 + _EDGE_TOLERANCE)
        hit = inside & (t >= 0.0) & (t <= 1.0)
        found.append((segment[crossing[hit]], triangle[crossing[hit]], t[hit]))
    segments, triangles, positions = (np.concatenate(part) for part in zip(*found, strict=True))
    order = np.lexsort((triangles, positions, segments))
    segments, triangles, positions = segments[order], triangles[order], positions[order]
    # The broad phase can give a pair more than once.
    new = np.ones(len(segments), dtype=bool)
    new[1:] = (np.diff(segments) != 0) | (np.diff(triangles) != 0)
    return segments[new], triangles[new], positions[new]
