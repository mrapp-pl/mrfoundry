"""Thickness of the flat walls along the grid axes: on the voxel grid against the surface.

With the bounding-box alignment only the outer faces of a model lie on voxel faces. An inner wall
is as thick on the grid as the number of voxel centers inside it, so its thickness can be wrong by
up to one voxel edge although enough voxels lie across it (issue #2480). This module states that
error. It is a number and not a check: no warning comes from it. Only the proposal of a better
spacing has a limit (:data:`LEAST_ERROR_TO_IMPROVE`).

**Method.** Every flat face perpendicular to a grid axis is sampled at the columns of voxel centers
along that axis, with the sampling points of the voxel fill (:mod:`mrfoundry.mesh.voxelization`,
the center of a voxel moved by a small shift). In every column, a face where the metal begins and
the next face where it ends bound a wall. The true thickness is the distance of the two faces, the
thickness on the grid the number of voxels between them times the voxel edge. A pair is a wall only
where the grid agrees with it: all voxels between the faces are metal and the next one on each side
is not. So a hole that another surface makes in a wall, a gap that the grid closes and a face inside
the metal of an overlapping body give no wall. A wall between two neighboring voxel centers has no
voxel at all: the grid misses it (:attr:`FlatWalls.missing`).

The columns between the same two faces with the same number of voxels are one :class:`FlatWall`.
Curved faces and faces oblique to the grid have no wall here (a facet that happens to lie along the
grid has one), and neither has the metal on both sides of a gap that the grid closes.
:attr:`FlatWalls.surface_share` says how much of the surface the walls cover. The hidden faces of
overlapping bodies count as surface, so they lower it. Known limits: metal that begins or ends at
an oblique face in the same voxel as a flat one can be taken for a wall between flat faces, or hide
one.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import (
    coordinate_band_voxels,
    layout_voxel_grid,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.generate import MAX_CELLS
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.mesh.voxelization import sample_shift_m

__all__ = [
    "LEAST_ERROR_TO_IMPROVE",
    "BetterSpacing",
    "FlatWall",
    "FlatWalls",
    "better_spacing",
    "flat_walls",
]


@dataclass(frozen=True)
class FlatWall:
    """A wall between two flat faces perpendicular to a grid axis.

    Attributes:
        axis: The axis across the wall: 0, 1 or 2 for x, y or z.
        start_m: Coordinate of the face where the metal begins.
        end_m: Coordinate of the face where it ends.
        voxels: Voxels across the wall on the grid; 0 when the grid misses the wall.
        spacing_m: Voxel edge length across the wall.
        area_m2: Area of the voxel columns through the wall.
    """

    axis: int
    start_m: float
    end_m: float
    voxels: int
    spacing_m: float
    area_m2: float

    @property
    def thickness_m(self) -> float:
        """The true thickness, between the two faces of the surface."""
        return self.end_m - self.start_m

    @property
    def grid_thickness_m(self) -> float:
        """The thickness on the grid."""
        return self.voxels * self.spacing_m

    @property
    def error(self) -> float:
        """Thickness on the grid over the true one, minus 1: negative when too thin on the grid."""
        return self.grid_thickness_m / self.thickness_m - 1.0


@dataclass(frozen=True)
class FlatWalls:
    """The flat walls along the grid axes of one grid.

    Attributes:
        walls: The walls, in no particular order.
        surface_share: Part of the surface area that lies on a wall of :attr:`walls`, from 0 to 1.
            The area on the walls is counted in whole voxel columns, so the share is approximate.
            Those the grid misses are left out.
        tolerance_m: Thickness difference that is only coordinate rounding (the coordinate band of
            :mod:`mrfoundry.mesh.alignment`); not a physical constant.
    """

    walls: tuple[FlatWall, ...]
    surface_share: float
    tolerance_m: float

    def is_exact(self, wall: FlatWall) -> bool:
        """Whether the grid gives ``wall`` its true thickness, to within coordinate rounding."""
        return abs(wall.grid_thickness_m - wall.thickness_m) <= self.tolerance_m

    @property
    def on_grid(self) -> tuple[FlatWall, ...]:
        """The walls with at least one voxel across them."""
        return tuple(wall for wall in self.walls if wall.voxels > 0)

    @property
    def missing(self) -> tuple[FlatWall, ...]:
        """The walls without a voxel, the one with the largest area first."""
        return tuple(
            sorted((w for w in self.walls if w.voxels == 0), key=lambda w: w.area_m2, reverse=True)
        )

    @property
    def worst(self) -> FlatWall | None:
        """The wall with the largest relative error; the larger one of two with the same error.

        ``None`` when every wall on the grid :meth:`is_exact`. The :attr:`missing` ones are left
        out: a sliver that the grid misses would hide the error of every other wall.
        """
        wrong = [wall for wall in self.on_grid if not self.is_exact(wall)]
        if not wrong:
            return None
        largest = max(abs(wall.error) for wall in wrong)
        return max(
            (w for w in wrong if math.isclose(abs(w.error), largest, rel_tol=_SAME_ERROR)),
            key=lambda wall: wall.area_m2,
        )


@dataclass(frozen=True)
class BetterSpacing:
    """A voxel spacing that fits the flat walls better than that of a grid.

    Attributes:
        spacing_m: The requested voxel edge length, with :data:`_SPACING_DIGITS` digits.
        error: The largest absolute relative thickness error of a wall with it.
        cell_count: Cells of the grid it gives, padding included.
    """

    spacing_m: float
    error: float
    cell_count: int


LEAST_ERROR_TO_IMPROVE: Final = 0.005
"""Relative thickness error below which :func:`better_spacing` proposes no other spacing.

Our own threshold for a text, not a physical constant and not from a source: an error of 0.5 % is
0.05 mm on a wall of 10 mm, and a finer grid for it can take eight times as many voxels (issue
#3249). The error itself is still stated."""

_SPACING_DIGITS = 4
"""Significant digits of a proposed spacing, so that it can be typed (not a physical constant)."""

_SAME_ERROR = 1e-6
"""Relative difference below which two thickness errors count as the same (not a physical
constant): the errors of two equal walls differ by the rounding of their coordinates."""


def flat_walls(grid: VoxelGrid, surface_mesh: SurfaceMesh) -> FlatWalls:
    """Compare the flat walls along the grid axes on ``grid`` with ``surface_mesh``.

    Args:
        grid: A voxel grid of the surface.
        surface_mesh: The surface the grid was filled from.
    """
    triangles = surface_mesh.triangles_m
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    shift = sample_shift_m(triangles, spacing)
    band_m = coordinate_band_voxels(max_abs_coordinate_m(triangles), spacing) * spacing
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    weights = find_shells(surface_mesh).face_weights
    if weights is not None:
        normals = normals * weights[:, None]
    first_sample = np.asarray(grid.origin_m) + 0.5 * spacing + shift
    voxels = (triangles - first_sample) / spacing
    walls: list[FlatWall] = []
    for axis in range(3):
        flat = (np.ptp(triangles[:, :, axis], axis=1) <= band_m[axis]) & (normals[:, axis] != 0.0)
        if flat.any():
            walls += _walls_along(
                axis,
                grid,
                triangles[flat][:, :, axis].mean(axis=1),
                voxels[flat],
                normals[flat, axis] < 0.0,
                float(band_m[axis]),
            )
    surface_m2 = float(np.linalg.norm(normals, axis=1).sum()) / 2.0
    # Two faces per wall. The columns can cover a little more than the faces, so at most all.
    walls_m2 = 2.0 * math.fsum(wall.area_m2 for wall in walls if wall.voxels > 0)
    share = walls_m2 / surface_m2 if surface_m2 > 0 else 0.0
    return FlatWalls(
        walls=tuple(walls), surface_share=min(share, 1.0), tolerance_m=2.0 * float(band_m.max())
    )


def better_spacing(
    walls: FlatWalls, grid: VoxelGrid, surface_mesh: SurfaceMesh
) -> BetterSpacing | None:
    """The spacing near that of ``grid`` that fits all of the walls on it best.

    The walls that ``grid`` misses do not count.

    Only the spacings that divide an extent of the bounding box evenly are tried, from the largest
    voxel edge of ``grid`` down to half of it (at most about eight times as many voxels). The voxels
    across each wall follow from the layout alone, so no grid is generated.

    Returns:
        The coarsest of several spacings with the same largest error. ``None`` when no spacing has
        a smaller error than ``grid``, or only one with more than ``MAX_CELLS`` cells, and when the
        largest error on ``grid`` is below :data:`LEAST_ERROR_TO_IMPROVE`.
    """
    worst = walls.worst
    if worst is None or abs(worst.error) < LEAST_ERROR_TO_IMPROVE:
        return None
    bounds = surface_mesh.bounds_m
    axes = np.array([wall.axis for wall in walls.on_grid])
    faces = np.array([(wall.start_m, wall.end_m) for wall in walls.on_grid])
    largest = max(grid.spacing_m)
    tried = {
        _rounded_up(float(extent) / cells)
        for extent in bounds[1] - bounds[0]
        for cells in range(
            math.floor(extent / largest) + 1,
            math.floor(2.0 * extent / largest * (1.0 + _SAME_ERROR)) + 1,
        )
    }
    best: BetterSpacing | None = None
    least = abs(worst.error)
    for spacing_m in sorted(tried, reverse=True):
        layout = layout_voxel_grid(
            bounds, spacing_m, grid.alignment, padding_voxels=grid.padding_voxels
        )
        if layout.cell_count > MAX_CELLS:
            break
        spacing = np.asarray(layout.spacing_m)
        first = np.asarray(layout.origin_m) + 0.5 * spacing + sample_shift_m(bounds, spacing)
        counted = np.ceil((faces - first[axes, None]) / spacing[axes, None])
        difference = (counted[:, 1] - counted[:, 0]) * spacing[axes] - np.ptp(faces, axis=1)
        wrong = np.abs(difference) > walls.tolerance_m
        error = float(np.max(np.abs(difference) / np.ptp(faces, axis=1), where=wrong, initial=0.0))
        if error < least * (1.0 - _SAME_ERROR):
            best, least = BetterSpacing(spacing_m, error, layout.cell_count), error
    return best


def _rounded_up(spacing_m: float) -> float:
    """``spacing_m`` rounded up to :data:`_SPACING_DIGITS`, so that it still gives as few cells."""
    step = 10.0 ** (math.floor(math.log10(spacing_m)) + 1 - _SPACING_DIGITS)
    return float(f"{math.ceil(spacing_m / step * (1.0 - _SAME_ERROR)) * step:.{_SPACING_DIGITS}g}")


def _walls_along(
    axis: int,
    grid: VoxelGrid,
    height_m: NDArray[np.float64],
    voxels: NDArray[np.float64],
    enters: NDArray[np.bool_],
    band_m: float,
) -> Iterable[FlatWall]:
    """The walls across ``axis``, from its flat triangles.

    ``height_m`` is the coordinate of every triangle on the axis, ``voxels`` its corners in voxels
    from the first sampling point, and ``enters`` whether the metal begins at it.
    """
    mask = np.moveaxis(grid.mask, axis, 2)
    across = [other for other in range(3) if other != axis]
    layers = mask.shape[2]
    plane, plane_m = _planes(height_m, band_m)
    triangle, column = _columns(voxels[:, :, across], (mask.shape[0], mask.shape[1]))
    if len(column) == 0:
        return []
    # The faces of every column from below; where two bodies touch, the next one begins first.
    order = np.lexsort((~enters[triangle], plane[triangle], column))
    triangle, column = triangle[order], column[order]
    entering, level = enters[triangle], plane[triangle]
    # The first sampling point that is not below the face, as the voxel fill counts it.
    first = np.ceil(voxels[triangle][:, :, axis].mean(axis=1)).astype(np.int64)
    inside = np.clip(first, 1, layers - 1)
    columns = mask.reshape(-1, layers)
    above, below = columns[column, inside], columns[column, inside - 1]
    ends = np.flatnonzero(~entering & ~above)
    starts = np.flatnonzero(entering & ~below)
    if len(ends) == 0 or len(starts) == 0:
        return []
    enclosing = np.cumsum(np.where(entering, 1, -1))
    outside = enclosing - np.where(entering, 1, -1)
    # The next end above every start, in the same column.
    following = np.searchsorted(ends, starts)
    starts, following = starts[following < len(ends)], following[following < len(ends)]
    kept = column[starts] == column[ends[following]]
    starts, following = starts[kept], following[kept]
    if len(starts) == 0:
        return []
    # Overlapping bodies can begin in the same voxel: the metal begins at the first of them.
    new = np.diff(following, prepend=-1).astype(bool) | np.diff(first[starts], prepend=-1).astype(
        bool
    )
    lowest = starts[np.flatnonzero(new)[np.cumsum(new) - 1]]
    kept = outside[starts] <= outside[lowest]
    starts, following = starts[kept], following[kept]
    # Of several starts below one end the last one: the metal of the others ends at a surface that
    # is not flat.
    kept = np.diff(following, append=-1) != 0
    starts, following = starts[kept], following[kept]
    # They can end in the same voxel as well: the metal ends at the last of them.
    while True:
        after = np.minimum(following + 1, len(ends) - 1)
        inner = enclosing[ends[following]] > outside[starts]
        inner &= (after > following) & (column[ends[after]] == column[starts])
        inner &= first[ends[after]] == first[ends[following]]
        if not inner.any():
            break
        following = np.where(inner, after, following)
    end = ends[following]
    kept = _is_metal(columns, column[starts], first[starts], first[end])
    kept &= _stays_inside(enclosing, outside[starts], starts, end)
    starts, end = starts[kept], end[kept]
    groups, counts = np.unique(
        np.stack([level[starts], level[end], first[end] - first[starts]], axis=1),
        axis=0,
        return_counts=True,
    )
    spacing = grid.spacing_m
    column_m2 = spacing[across[0]] * spacing[across[1]]
    return [
        FlatWall(
            axis=axis,
            start_m=float(plane_m[start]),
            end_m=float(plane_m[stop]),
            voxels=int(count),
            spacing_m=spacing[axis],
            area_m2=float(number) * column_m2,
        )
        for (start, stop, count), number in zip(groups.tolist(), counts.tolist(), strict=True)
        if stop > start
    ]


def _planes(
    height_m: NDArray[np.float64], band_m: float
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """The plane of every triangle and the coordinate of every plane, from below.

    Triangles whose coordinates differ by rounding (at most ``band_m``) are on one plane.
    """
    values, inverse = np.unique(height_m, return_inverse=True)
    index = np.concatenate([[0], np.cumsum(np.diff(values) > band_m)]).astype(np.int64)
    first = np.flatnonzero(np.diff(index, prepend=-1))
    return index[inverse], values[first]


def _columns(
    corners: NDArray[np.float64], shape: tuple[int, int]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The pairs of a triangle and a column of ``shape`` whose sampling line meets it.

    ``corners`` are the triangle corners in the plane, in voxels from the first sampling line. Each
    row of sampling lines is cut by exactly two edges of a triangle that it meets, both taken
    half-open, so a line through an edge that two triangles share meets one of them.
    """
    u, v = corners[:, :, 0], corners[:, :, 1]
    low = np.clip(np.ceil(v.min(axis=1)), 0, shape[1]).astype(np.int64)
    high = np.clip(np.ceil(v.max(axis=1)), 0, shape[1]).astype(np.int64)
    triangle, row = _expand(low, high)
    left = np.full(len(row), np.inf)
    right = np.full(len(row), -np.inf)
    for a, b in ((0, 1), (1, 2), (2, 0)):
        # The lower end first, so that both triangles at an edge calculate the same crossing.
        swap = v[:, a] > v[:, b]
        u_low, u_high = np.where(swap, u[:, b], u[:, a]), np.where(swap, u[:, a], u[:, b])
        v_low, v_high = np.where(swap, v[:, b], v[:, a]), np.where(swap, v[:, a], v[:, b])
        cut = np.flatnonzero((v_low[triangle] <= row) & (row < v_high[triangle]))
        t = triangle[cut]
        part = (row[cut] - v_low[t]) / (v_high[t] - v_low[t])
        crossing = u_low[t] + part * (u_high[t] - u_low[t])
        left[cut] = np.minimum(left[cut], crossing)
        right[cut] = np.maximum(right[cut], crossing)
    met = np.flatnonzero(left <= right)
    triangle, row = triangle[met], row[met]
    begin = np.clip(np.ceil(left[met]), 0, shape[0]).astype(np.int64)
    stop = np.clip(np.ceil(right[met]), 0, shape[0]).astype(np.int64)
    span, line = _expand(begin, stop)
    return triangle[span], line * shape[1] + row[span]


def _expand(
    begin: NDArray[np.int64], stop: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Every integer of the ranges ``[begin, stop)`` and the index of its range."""
    counts = np.maximum(stop - begin, 0)
    index = np.repeat(np.arange(len(counts)), counts)
    offset = np.arange(len(index)) - np.repeat(np.cumsum(counts) - counts, counts)
    return index, begin[index] + offset


def _is_metal(
    columns: NDArray[np.bool_],
    column: NDArray[np.int64],
    first: NDArray[np.int64],
    stop: NDArray[np.int64],
) -> NDArray[np.bool_]:
    """Whether every voxel ``[first, stop)`` of each column is metal; true for an empty range."""
    metal = np.ones(len(column), dtype=bool)
    asked = np.flatnonzero(first < stop)
    if len(asked) == 0:
        return metal
    cells, start = columns.reshape(-1), column[asked] * columns.shape[1]
    # Each range and what lies between it and the next one; only the first of the two is used.
    ends = np.stack([start + first[asked], start + stop[asked]], axis=1).reshape(-1)
    past = ends == len(cells)  # an end has to be the index of a cell, so the last one is apart
    ends[past] -= 1
    metal[asked] = np.logical_and.reduceat(cells, ends)[0::2] & (cells[-1] | ~past[1::2])
    return metal


def _stays_inside(
    enclosing: NDArray[np.int64],
    outside: NDArray[np.int64],
    start: NDArray[np.int64],
    end: NDArray[np.int64],
) -> NDArray[np.bool_]:
    """Whether the metal that begins at face ``start`` does not end before face ``end``.

    ``enclosing`` counts the bodies above every face and ``outside`` those below ``start``. A gap
    between two walls that the grid closes ends the first wall.
    """
    inside = np.ones(len(start), dtype=bool)
    for offset in range(1, int((end - start).max(initial=0))):
        between = np.flatnonzero(inside & (start + offset < end))
        inside[between] = enclosing[start[between] + offset] > outside[between]
    return inside
