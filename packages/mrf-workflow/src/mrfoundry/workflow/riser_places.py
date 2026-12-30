"""Where a proposed riser stands on the casting: base point and axis.

:func:`place_risers` looks for a place for every riser of
:func:`mrfoundry.workflow.propose_risers` that stands on its zone with the whole base. The riser
stands upright: its axis is the direction of the mold top. A place is a flat face at a right angle
to it, where

* the whole base lies on the face, and on the zone that carries the riser, and
* nothing of the casting is above the base, up to the mold top.

Two risers therefore do not overlap: no two zones share a part of a face.

Of all such places the one whose base center is closest to the hot spot is taken. This is a choice
of the program, not a rule from the literature. Neither the feeding distance is checked nor the
thickness of the metal between the base and the hot spot: a base can stand on a thin arm of the zone
when no closer face has room for it. When there is no place, the result gives the
largest base that would fit (:attr:`NoRiserPlace.largest_diameter_m`).

**How the place is found.** All flat faces of one height are drawn on a raster of square cells with
one cell center at the hot spot, seen from above. A cell is free when its center lies on a face, no
part of the casting above the face touches the cell, and the voxel next to it under the face belongs
to the zone. The distance of a free cell to the nearest cell that is not free gives the largest base
around it. Seams between triangles or touching bodies therefore do not limit a base. A cell is
:data:`_CELLS_PER_RADIUS` times smaller than the radius of the base, but no raster has many more
than :data:`_MAX_CELLS` cells: the base can stick out by about two cells.

**Limits.** A curved or inclined surface gives no place, also when a riser could be fitted to it.
The border to another zone is known to about half a voxel. A riser whose bottom cools stands on a
neck, whose size is not known, so it gets no place.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow.hot_spots import FeedingZoneAnalysis
from mrfoundry.workflow.risers import RiserProposals

__all__ = ["NoPlaceReason", "NoRiserPlace", "RiserPlace", "place_risers"]

NoPlaceReason = Literal["no size", "on a neck", "no flat face", "too wide"]
"""Why a riser has no place: it has no size; its bottom cools; its zone has no flat face with free
space above it; or no such face has room for the base."""

_CELLS_PER_RADIUS: Final = 250
"""Cells of the raster along the radius of the base. A numerical resolution, not a physical
constant."""

_MAX_CELLS: Final = 4_000_000
"""Cells of one raster; a larger face gets larger cells. It bounds the memory and the run time."""

_FIT_CELLS: Final = 1.5
"""Cells by which the measured clearance may miss the radius. A base that just fits is up to that
much too wide on the raster: half a cell at the edge of a face, half a cell for a wall beside it
that marks the cells it touches, and half a cell for the position of the center."""

_SEAM_CELLS: Final = 1e-6
"""Widening of a triangle on the raster, in cells, so that rounding leaves no gap at a seam."""

_Array = NDArray[np.float64]


@dataclass(frozen=True)
class RiserPlace:
    """Where a riser stands.

    Attributes:
        base_m: Center of its base, a point on the casting surface, in model coordinates.
        axis: Unit vector from the casting into the riser: the direction of the mold top.
        offset_m: Distance of the axis from the hot spot.
        height_m: Height of the base above the hot spot, along the axis; negative below it.
    """

    base_m: tuple[float, float, float]
    axis: tuple[float, float, float]
    offset_m: float
    height_m: float


@dataclass(frozen=True)
class NoRiserPlace:
    """Why a riser has no place.

    Attributes:
        reason: See :data:`NoPlaceReason`.
        largest_diameter_m: With ``"too wide"``, the diameter of the largest base that has a place
            on the zone; else ``None``.
    """

    reason: NoPlaceReason
    largest_diameter_m: float | None = None


def place_risers(
    analysis: FeedingZoneAnalysis,
    mesh: SurfaceMesh,
    proposals: RiserProposals,
    orientation: MoldOrientation,
) -> dict[int, RiserPlace | NoRiserPlace]:
    """The place of every riser of ``proposals``, by the label of the zone that carries it.

    Args:
        analysis: The analysis that ``proposals`` were made from.
        mesh: The surface mesh of the casting that it was made from.
        proposals: Result of :func:`mrfoundry.workflow.propose_risers`.
        orientation: The direction of the mold top.
    """
    frame = _frame(orientation.up)
    casting = _Casting(mesh, analysis, frame)
    places: dict[int, RiserPlace | NoRiserPlace] = {}
    for riser in proposals.risers:
        zone = riser.zone
        if riser.riser is None:
            places[zone] = NoRiserPlace("no size")
            continue
        if riser.carrier_modulus_with_riser_m is None:
            places[zone] = NoRiserPlace("on a neck")
            continue
        radius_m = 0.5 * riser.riser.diameter_m
        target = frame @ np.asarray(riser.position_m)
        base = _closest(casting, zone, target, radius_m)
        if base is None:
            largest_m = _largest_radius_m(casting, zone, target, radius_m)
            places[zone] = (
                NoRiserPlace("too wide", 2.0 * largest_m)
                if largest_m > 0.0
                else NoRiserPlace("no flat face")
            )
            continue
        point = frame.T @ base
        places[zone] = RiserPlace(
            base_m=(float(point[0]), float(point[1]), float(point[2])),
            axis=orientation.up,
            offset_m=math.dist(base[:2], target[:2]),
            height_m=float(base[2] - target[2]),
        )
    return places


def _closest(
    casting: _Casting,
    zone: int,
    target: _Array,
    radius_m: float,
) -> _Array | None:
    """The center closest to ``target`` where a base of ``radius_m`` fits, or ``None``."""
    best: _Array | None = None
    best_m = math.inf
    for level in sorted(casting.levels, key=lambda level: abs(level.height_m - target[2])):
        if abs(level.height_m - target[2]) >= best_m:
            break
        if level.width_m < 2.0 * radius_m * (1.0 - _FIT_CELLS / _CELLS_PER_RADIUS):
            continue
        x, y, clear_m, cell_m = casting.clearance_m(level, zone, target, radius_m)
        row, column = np.nonzero(clear_m >= radius_m - _FIT_CELLS * cell_m)
        if not row.size:
            continue
        distance2 = (x[column] - target[0]) ** 2 + (y[row] - target[1]) ** 2
        first = int(np.argmin(distance2))
        distance_m = math.hypot(math.sqrt(distance2[first]), level.height_m - target[2])
        if distance_m < best_m:
            best_m = distance_m
            best = np.array([x[column[first]], y[row[first]], level.height_m])
    return best


def _largest_radius_m(
    casting: _Casting,
    zone: int,
    target: _Array,
    radius_m: float,
) -> float:
    """The radius of the largest base with a place on the zone, 0 when there is none."""
    largest_m = 0.0
    for level in sorted(casting.levels, key=lambda level: -level.width_m):
        if 0.5 * level.width_m <= largest_m:
            break
        *_, clear_m, _ = casting.clearance_m(level, zone, target, radius_m)
        # On the raster an exact fit can come out half a cell too wide.
        largest_m = max(largest_m, min(float(clear_m.max()), 0.5 * level.width_m))
    return largest_m


def _frame(up: tuple[float, float, float]) -> _Array:
    """Rotation into coordinates whose third axis is ``up``."""
    axis = np.asarray(up, dtype=np.float64)
    first = np.zeros(3)
    first[int(np.argmin(np.abs(axis)))] = 1.0
    first -= axis * (first @ axis)
    first /= np.linalg.norm(first)
    return np.stack([first, np.cross(axis, first), axis])


@dataclass(frozen=True, eq=False)
class _Level:
    """All flat faces of one height."""

    height_m: float
    triangles: _Array
    low: _Array
    high: _Array

    @property
    def width_m(self) -> float:
        """The shorter side of the box around the faces: no base is wider."""
        return float(np.min(self.high - self.low))


class _Casting:
    """The casting with the mold top along the third axis."""

    def __init__(self, mesh: SurfaceMesh, analysis: FeedingZoneAnalysis, frame: _Array) -> None:
        self.tolerance_m = contact_tolerance_m(mesh.vertices_m)
        self.triangles: _Array = (mesh.vertices_m @ frame.T)[mesh.faces]
        self.low, self.high = self.triangles.min(axis=1), self.triangles.max(axis=1)
        grid = analysis.hot_spots.field.grid
        index = np.argwhere(analysis.hot_spots.zones > 0)
        centers = np.asarray(grid.origin_m) + (index + 0.5) * np.asarray(grid.spacing_m)
        self.voxels: _Array = centers @ frame.T
        self.labels = analysis.hot_spots.zones[tuple(index.T)]
        self.diagonal_m = math.hypot(*grid.spacing_m)
        self.levels = tuple(self._levels())

    def _levels(self) -> Iterator[_Level]:
        """The flat faces by height. Faces that point down are among them: they have metal above
        or none below. So a body that is turned inside out needs no care."""
        flat = np.flatnonzero(self.high[:, 2] - self.low[:, 2] <= self.tolerance_m)
        flat = flat[np.argsort(self.low[flat, 2], kind="stable")]
        lows = self.low[flat, 2]
        start = 0
        while start < len(flat):
            end = int(np.searchsorted(lows, lows[start] + self.tolerance_m, side="right"))
            members = flat[start:end]
            yield _Level(
                height_m=float(np.median(self.high[members, 2])),
                triangles=self.triangles[members][:, :, :2],
                low=self.low[members, :2].min(axis=0),
                high=self.high[members, :2].max(axis=0),
            )
            start = end

    def clearance_m(
        self,
        level: _Level,
        zone: int,
        target: _Array,
        radius_m: float,
    ) -> tuple[_Array, _Array, _Array, float]:
        """The columns, the rows, the largest radius of a base around each cell, and the cell."""
        cell_m = max(
            radius_m / _CELLS_PER_RADIUS,
            math.sqrt(float(np.prod(level.high - level.low)) / _MAX_CELLS),
        )
        # One cell more on each side, which is never free.
        first = np.floor((level.low - target[:2]) / cell_m) - 1.0
        count = (np.ceil((level.high - target[:2]) / cell_m) + 1.0 - first).astype(np.int64) + 1
        origin = target[:2] + first * cell_m
        x, y = (origin[n] + cell_m * np.arange(count[n]) for n in range(2))
        shape = (int(count[1]), int(count[0]))
        blank = np.zeros(shape)

        depth = level.height_m - self.voxels[:, 2]
        under = np.flatnonzero((depth > 0.0) & (depth <= self.diagonal_m))
        if not np.any(self.labels[under] == zone):
            return x, y, blank, cell_m
        free = _covered((level.triangles - origin) / cell_m, shape)

        limit_m = level.height_m + self.tolerance_m
        near = (
            (self.high[:, 2] > limit_m)
            & np.all(self.high[:, :2] >= level.low, axis=1)
            & np.all(self.low[:, :2] <= level.high, axis=1)
        )
        above = (_seen_from_above(self.triangles[near], limit_m) - origin) / cell_m
        free &= ~_covered(above, shape)
        _clear_edges(free, above)

        row, column = np.nonzero(free)
        if not row.size:
            return x, y, blank, cell_m
        distance_m, nearest = cKDTree(self.voxels[under][:, :2]).query(
            np.column_stack([x[column], y[row]])
        )
        free[row, column] = (self.labels[under][nearest] == zone) & (distance_m <= self.diagonal_m)
        # The edge of the free area is half a cell before the first cell that is not free.
        clear_m = np.maximum(cell_m * (distance_transform_edt(free) - 0.5), 0.0)
        return x, y, clear_m, cell_m


def _covered(triangles: _Array, shape: tuple[int, int]) -> NDArray[np.bool_]:
    """The cells whose center lies in one of ``triangles``, in cells; cell (row, column) has its
    center at ``(column, row)``."""
    change = np.zeros((shape[0], shape[1] + 1), dtype=np.int32)
    ys = triangles[:, :, 1]
    first = np.maximum(np.ceil(ys.min(axis=1) - _SEAM_CELLS), 0.0).astype(np.int64)
    last = np.minimum(np.floor(ys.max(axis=1) + _SEAM_CELLS), shape[0] - 1.0).astype(np.int64)
    rows = np.maximum(last - first + 1, 0)
    which = np.repeat(np.arange(len(triangles)), rows)
    row = np.arange(len(which)) - np.repeat(np.cumsum(rows) - rows, rows) + first[which]
    left, right = np.full(len(which), np.inf), np.full(len(which), -np.inf)
    for n in range(3):
        start, end = triangles[which, n], triangles[which, (n + 1) % 3]
        rise = end[:, 1] - start[:, 1]
        level = np.abs(rise) <= _SEAM_CELLS
        share = np.clip((row - start[:, 1]) / np.where(level, 1.0, rise), 0.0, 1.0)
        met = (row >= np.minimum(start[:, 1], end[:, 1]) - _SEAM_CELLS) & (
            row <= np.maximum(start[:, 1], end[:, 1]) + _SEAM_CELLS
        )
        at = start[:, 0] + share * (end[:, 0] - start[:, 0])
        for x in (np.where(level, start[:, 0], at), np.where(level, end[:, 0], at)):
            left = np.where(met, np.minimum(left, x), left)
            right = np.where(met, np.maximum(right, x), right)
    crossed = left <= right
    begin = np.clip(np.ceil(left[crossed] - _SEAM_CELLS), 0, shape[1]).astype(np.int64)
    stop = np.clip(np.floor(right[crossed] + _SEAM_CELLS) + 1, 0, shape[1]).astype(np.int64)
    some = begin < stop
    np.add.at(change, (row[crossed][some], begin[some]), 1)
    np.add.at(change, (row[crossed][some], stop[some]), -1)
    covered: NDArray[np.bool_] = np.cumsum(change, axis=1)[:, :-1] > 0
    return covered


def _clear_edges(free: NDArray[np.bool_], triangles: _Array) -> None:
    """Mark the cells that the edges of ``triangles`` cross as not free, so that a wall thinner than
    a cell is not lost."""
    for n in range(3):
        start, along = triangles[:, n], triangles[:, (n + 1) % 3] - triangles[:, n]
        steps = np.ceil(np.max(np.abs(along), axis=1)).astype(np.int64) + 1
        which = np.repeat(np.arange(len(triangles)), steps)
        step = np.arange(len(which)) - np.repeat(np.cumsum(steps) - steps, steps)
        share = step / np.maximum(steps[which] - 1, 1)
        cells = np.rint(start[which] + share[:, None] * along[which]).astype(np.int64)
        inside = np.all((cells >= 0) & (cells < (free.shape[1], free.shape[0])), axis=1)
        free[cells[inside, 1], cells[inside, 0]] = False


def _seen_from_above(triangles: _Array, level_m: float) -> _Array:
    """The parts of ``triangles`` above ``level_m`` as triangles, seen from above."""
    above = triangles[:, :, 2] > level_m
    pieces = [triangles[above.all(axis=1)]]
    for count in (1, 2):
        cut = np.flatnonzero(above.sum(axis=1) == count)
        # The corner that is alone on its side first, the order of the others kept.
        alone = np.argmax(above[cut] == (count == 1), axis=1)
        apex, second, third = (triangles[cut, (alone + n) % 3] for n in range(3))
        at = []
        for end in (second, third):
            share = (level_m - apex[:, 2]) / (end[:, 2] - apex[:, 2])
            at.append(apex + share[:, None] * (end - apex))
        if count == 1:
            pieces.append(np.stack([apex, *at], axis=1))
        else:
            pieces.append(np.stack([at[0], second, third], axis=1))
            pieces.append(np.stack([at[0], third, at[1]], axis=1))
    seen: _Array = np.concatenate(pieces)[:, :, :2]
    return seen
