"""Where line segments cross the triangles of a surface mesh."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Final

import numpy as np
from numpy.typing import NDArray

__all__ = ["TriangleGrid"]

# Margin on the barycentric coordinates of a crossing, so that rounding cannot let a segment
# slip between two triangles that share an edge: such a crossing is reported on both. A
# numerical tolerance, not a physical constant.
_EDGE_TOLERANCE: Final = 1e-9
# Cells of the grid per triangle, and the bounds on their number. More cells leave fewer
# triangles to test per segment and take longer to fill. Software parameters.
_CELLS_PER_TRIANGLE: Final = 1
_MIN_CELLS: Final = 512
_MAX_CELLS: Final = 1_000_000
# Largest expected number of (cell, triangle) entries: many long triangles get larger cells.
# A software limit.
_MAX_ENTRIES: Final = 500_000
# By how much of a cell every triangle reaches into the cells beside it, so that rounding on
# the way of a segment from cell to cell cannot miss it. A numerical tolerance.
_CELL_MARGIN: Final = 1e-6
# Largest number of segments followed at once, and of (segment, triangle) pairs tested at
# once unless one cell holds more. They bound the memory, not the result.
_SEGMENT_CHUNK: Final = 50_000
_PAIR_CHUNK: Final = 200_000


class TriangleGrid:
    """The triangles of a surface mesh on a uniform grid of cells, prepared once for any
    number of segments.

    Every cell lists the triangles that reach into it. A segment is followed from cell to
    cell and tested against the triangles of the cells it passes through; it leaps over
    empty cells by the distance to the nearest cell that is not empty.

    Args:
        triangles_m: Corners of the triangles, shape ``(n, 3, 3)``.

    Raises:
        ValueError: A coordinate is not finite.
    """

    def __init__(self, triangles_m: NDArray[np.float64]) -> None:
        _require_finite(triangles_m)
        self._triangles_m = triangles_m
        if len(triangles_m) == 0:
            return
        from scipy.ndimage import distance_transform_cdt  # heavy: only where it is needed

        lo, hi = triangles_m.min(axis=(0, 1)), triangles_m.max(axis=(0, 1))
        self._cell_m = _cell_size_m(triangles_m, hi - lo)
        self._origin_m = lo
        self._dims = np.floor((hi - lo) / self._cell_m).astype(np.int64) + 1
        triangle, cell = _cells_of_triangles((triangles_m - lo) / self._cell_m, self._dims)
        order = np.argsort(cell, kind="stable")
        self._entries = triangle[order]
        counts = np.bincount(cell, minlength=int(np.prod(self._dims)))
        self._first = np.concatenate([[0], np.cumsum(counts)])
        # Chessboard distance in cells to the nearest cell with a triangle.
        self._leap = distance_transform_cdt(
            counts.reshape(self._dims) == 0, metric="chessboard"
        ).ravel()

    def crossings(
        self, starts_m: NDArray[np.float64], ends_m: NDArray[np.float64]
    ) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
        """Every crossing of the given segments with the triangles.

        A segment in the plane of a triangle does not cross it, and neither does any segment
        cross a triangle without area. A crossing on the edge between two triangles is
        reported on both.

        Args:
            starts_m: One end of every segment, shape ``(m, 3)``.
            ends_m: The other end, shape ``(m, 3)``.

        Returns:
            For every crossing the index of the segment, the index of the triangle and the
            position on the segment, from 0 at its start to 1 at its end; sorted by segment,
            then by position, then by triangle.

        Raises:
            ValueError: A coordinate is not finite.
        """
        _require_finite(starts_m)
        _require_finite(ends_m)
        found = [(np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0))]
        if len(self._triangles_m):
            for begin in range(0, len(starts_m), _SEGMENT_CHUNK):
                part = slice(begin, begin + _SEGMENT_CHUNK)
                for segment, triangle in self._near_pairs(starts_m[part], ends_m[part]):
                    segment += begin
                    hit, position = _positions(
                        self._triangles_m[triangle], starts_m[segment], ends_m[segment]
                    )
                    found.append((segment[hit], triangle[hit], position))
        segments, triangles, positions = (np.concatenate(part) for part in zip(*found, strict=True))
        order = np.lexsort((triangles, positions, segments))
        segments, triangles, positions = segments[order], triangles[order], positions[order]
        # A triangle in several cells on the way of a segment is found more than once.
        new = np.ones(len(segments), dtype=bool)
        new[1:] = (np.diff(segments) != 0) | (np.diff(triangles) != 0)
        return segments[new], triangles[new], positions[new]

    def _near_pairs(
        self, starts_m: NDArray[np.float64], ends_m: NDArray[np.float64]
    ) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
        """Pairs of a segment and a triangle in a cell that the segment passes through."""
        start = (starts_m - self._origin_m) / self._cell_m
        along = (ends_m - starts_m) / self._cell_m
        # The part of every segment inside the grid.
        with np.errstate(divide="ignore", invalid="ignore"):
            sides = np.stack([-_CELL_MARGIN - start, self._dims + _CELL_MARGIN - start]) / along
        still = along == 0.0
        beside = still & ((start < -_CELL_MARGIN) | (start > self._dims + _CELL_MARGIN))
        enter = np.where(still, 0.0, sides.min(axis=0)).max(axis=1).clip(min=0.0)
        leave = np.where(still, 1.0, sides.max(axis=0)).min(axis=1).clip(max=1.0)
        segment = np.flatnonzero((enter <= leave) & ~beside.any(axis=1))
        start, along = start[segment], along[segment]
        leave = leave[segment]
        cell = np.floor(start + enter[segment, None] * along).astype(np.int64)
        cell = np.clip(cell, 0, self._dims - 1)
        while len(segment):
            index = np.ravel_multi_index(tuple(cell.T), tuple(self._dims))
            yield from self._cell_pairs(segment, index)
            # The block of cells around this one that hold no triangle, or this cell alone.
            reach = np.maximum(self._leap[index], 1)[:, None]
            low, high = cell - reach + 1, cell + reach
            forward = along > 0.0
            with np.errstate(divide="ignore", invalid="ignore"):
                out = np.where(along == 0.0, np.inf, (np.where(forward, high, low) - start) / along)
            axis = out.argmin(axis=1)
            rows = np.arange(len(segment))
            position = out[rows, axis]
            # Never back along any axis, whatever the rounding.
            at = np.floor(start + np.minimum(position, 1.0)[:, None] * along).astype(np.int64)
            at = np.clip(at, np.where(forward, cell, low), np.where(forward, high - 1, cell))
            at[rows, axis] = np.where(forward[rows, axis], high[rows, axis], low[rows, axis] - 1)
            on = (position <= leave) & np.all((at >= 0) & (at < self._dims), axis=1)
            segment, start, along, leave, cell = (
                segment[on],
                start[on],
                along[on],
                leave[on],
                at[on],
            )

    def _cell_pairs(
        self, segment: NDArray[np.int64], cell: NDArray[np.int64]
    ) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
        """Every segment with every triangle of its cell, in chunks."""
        counts = self._first[cell + 1] - self._first[cell]
        some = np.flatnonzero(counts)
        segment, counts, first = segment[some], counts[some], self._first[cell[some]]
        end = np.cumsum(counts)
        begin = 0
        while begin < len(segment):
            done = int(end[begin - 1]) if begin else 0
            stop = max(int(np.searchsorted(end, done + _PAIR_CHUNK, side="right")), begin + 1)
            size = counts[begin:stop]
            within = np.arange(int(size.sum())) - np.repeat(end[begin:stop] - size - done, size)
            yield (
                np.repeat(segment[begin:stop], size),
                self._entries[np.repeat(first[begin:stop], size) + within],
            )
            begin = stop


def _require_finite(coordinates: NDArray[np.float64]) -> None:
    if not np.all(np.isfinite(coordinates)):
        raise ValueError("coordinates must be finite")


def _positions(
    triangles_m: NDArray[np.float64], starts_m: NDArray[np.float64], ends_m: NDArray[np.float64]
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Which segments cross the triangle of the same row, and their positions there."""
    direction, corner = ends_m - starts_m, triangles_m[:, 0]
    e1, e2 = triangles_m[:, 1] - corner, triangles_m[:, 2] - corner
    # Moeller and Trumbore: the barycentric coordinates u, v and the position t of the
    # crossing are ratios of triple products.
    p = np.cross(direction, e2)
    determinant = np.einsum("ij,ij->i", e1, p)
    crossing = np.flatnonzero(determinant != 0.0)
    s = (starts_m - corner)[crossing]
    q = np.cross(s, e1[crossing])
    scale = determinant[crossing]
    u = np.einsum("ij,ij->i", s, p[crossing]) / scale
    v = np.einsum("ij,ij->i", direction[crossing], q) / scale
    t = np.einsum("ij,ij->i", e2[crossing], q) / scale
    inside = (u >= -_EDGE_TOLERANCE) & (v >= -_EDGE_TOLERANCE) & (u + v <= 1 + _EDGE_TOLERANCE)
    hit = inside & (t >= 0.0) & (t <= 1.0)
    return crossing[hit], t[hit]


def _cell_size_m(triangles_m: NDArray[np.float64], extent_m: NDArray[np.float64]) -> float:
    """Edge of the cubic cells: see the constants at the top of the module."""
    longest = float(extent_m.max())
    if longest == 0.0:
        return 1.0
    cells = min(max(_CELLS_PER_TRIANGLE * len(triangles_m), _MIN_CELLS), _MAX_CELLS)
    # A flat model has cells along two axes only.
    cell = max(
        math.cbrt(float(np.prod(np.maximum(extent_m, 1e-3 * longest))) / cells),
        longest / 1024.0,
    )
    edges = triangles_m[:, 1:] - triangles_m[:, :1]
    area = 0.5 * float(np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1).sum())
    length = float(np.ptp(triangles_m, axis=1).max(axis=1).sum())
    while area / cell**2 + length / cell + len(triangles_m) > max(
        _MAX_ENTRIES, 2 * len(triangles_m)
    ):
        cell *= 2.0
    return cell


def _cells_of_triangles(
    triangles: NDArray[np.float64], dims: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The cells that each triangle, in units of a cell from the corner of the grid, reaches
    into: indices of the triangles and of the cells.

    Each triangle starts on blocks of ``2**k`` cells per side no smaller than its box, so at
    most eight of them. The blocks it reaches into are halved until they are single cells: a
    large triangle takes the cells along it, not all those of its box.
    """
    low = triangles.min(axis=1) - _CELL_MARGIN
    high = triangles.max(axis=1) + _CELL_MARGIN
    level = np.ceil(np.log2(np.maximum((high - low).max(axis=1), 1.0))).astype(np.int64)
    # Only a triangle larger than a cell has blocks to halve.
    large = np.flatnonzero(level > 0)
    place = np.zeros(len(triangles), np.int64)
    place[large] = np.arange(len(large))
    axes = _separating_axes(triangles[large])
    corners = np.stack(np.meshgrid([0, 1], [0, 1], [0, 1], indexing="ij"), axis=-1).reshape(-1, 3)
    owner = np.empty(0, np.int64)
    block = np.empty((0, 3), np.int64)
    for k in range(int(level.max()), -1, -1):
        edge = 2**k
        # Halve the blocks of the level above.
        owner = np.repeat(owner, 8)
        block = (2 * block[:, None] + corners).reshape(-1, 3)
        reached = _reaches(axes, place[owner], block, edge)
        owner, block = owner[reached], block[reached]
        new = np.flatnonzero(level == k)
        first = np.floor(low[new] / edge).astype(np.int64)
        last = np.floor(high[new] / edge).astype(np.int64)
        fresh = (first[:, None] + corners).reshape(-1, 3)
        inside = np.all(fresh <= np.repeat(last, 8, axis=0), axis=1)
        owner = np.concatenate([owner, np.repeat(new, 8)[inside]])
        block = np.concatenate([block, fresh[inside]])
        # The margin can reach past the grid.
        inside = np.all((block >= 0) & (block * edge < dims), axis=1)
        owner, block = owner[inside], block[inside]
    cell = np.ravel_multi_index(tuple(block.T), tuple(dims))
    return owner, np.asarray(cell, dtype=np.int64)


_SeparatingAxis = tuple[
    NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]
]
"""An axis per triangle, the range of the triangle along it, and how far a box with half an
edge of 1 reaches along it."""


def _separating_axes(triangles: NDArray[np.float64]) -> list[_SeparatingAxis]:
    """The 13 axes that can separate each triangle from a box along the coordinate axes: its
    normal, the normals of the box and the products of the edges of both."""
    units = np.eye(3)
    edges = np.roll(triangles, -1, axis=1) - triangles
    axes = [np.cross(edges[:, 0], edges[:, 1])]
    axes += [np.broadcast_to(unit, (len(triangles), 3)) for unit in units]
    axes += [np.cross(edges[:, side], unit) for side in range(3) for unit in units]
    ranges = []
    for axis in axes:
        along = np.einsum("ijk,ik->ij", triangles, axis)
        reach = np.abs(axis).sum(axis=1)
        ranges.append((axis, along.min(axis=1), along.max(axis=1), reach))
    return ranges


def _reaches(
    axes: list[_SeparatingAxis],
    owner: NDArray[np.int64],
    block: NDArray[np.int64],
    edge: int,
) -> NDArray[np.int64]:
    """Which blocks of cells their triangle reaches into, by the separating axis theorem."""
    half = 0.5 * edge + _CELL_MARGIN
    left = np.arange(len(owner))
    center = (block + 0.5) * edge
    for axis, low, high, reach in axes:
        radius = half * reach[owner]
        along = np.einsum("ij,ij->i", center, axis[owner])
        near = (along >= low[owner] - radius) & (along <= high[owner] + radius)
        left, owner, center = left[near], owner[near], center[near]
    return left
