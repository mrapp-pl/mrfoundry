"""Where a proposed riser stands on the casting: base point and axis.

:func:`place_risers` looks for a place for every riser of
:func:`mrfoundry.workflow.propose_risers` that stands on its zone with the whole base. The riser
stands upright: its axis is the direction of the mold top. A place is a flat face at a right angle
to it, where

* the whole base lies on the face, and on the zone that carries the riser, and
* nothing of the casting is above the base, up to the mold top.

Two risers therefore overlap by no more than the raster is coarse: no two zones share a part of a
face. :func:`overlapping_risers` names such pairs.

Of all such places the one whose base center is closest to the hot spot is taken. This is a choice
of the program, not a rule from the literature. Neither the feeding distance is checked nor the
thickness of the metal between the base and the hot spot: a base can stand on a thin arm of the zone
when no closer face has room for it. A riser can touch a wall of the casting beside it, although its
size counts its whole side as cooling. When there is no place, the result gives the
largest base that would fit (:attr:`NoRiserPlace.largest_diameter_m`).

**How the place is found.** All flat faces of one height are drawn on a raster of square cells with
one cell center at the hot spot, seen from above. A cell is free when its center lies on a face, no
part of the casting above the face touches the cell, and the voxel next to it under the face belongs
to the zone. The distance of a free cell to the nearest cell that is not free gives the largest base
around it. Seams between triangles or touching bodies do not limit a base when they are closed to
within the contact tolerance. A gap in a face that is thinner than a cell can be lost. A cell is
:data:`_CELLS_PER_RADIUS` times smaller than the radius of the base, but no raster has many more
than :data:`_MAX_CELLS` cells: the base can stick out by about two cells.

**Limits.** A curved or inclined surface gives no place, also when a riser could be fitted to it.
The border to another zone is known to about half a voxel. A riser whose bottom cools stands on a
neck, whose size is not known, so it gets no place.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import combinations
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.risers import RiserDimensions, RiserKind, RiserPlacement, RiserSpec
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow.hot_spots import FeedingZoneAnalysis
from mrfoundry.workflow.risers import ProposedRiser, RiserProposals

__all__ = [
    "NoPlaceReason",
    "NoRiserPlace",
    "RiserPlace",
    "overlapping_risers",
    "place_risers",
    "riser_spec",
    "riser_specs",
    "risers_below_the_top",
]

NoPlaceReason = Literal["no size", "on a neck", "no flat face", "too wide"]
"""Why a riser has no place: it has no size; its bottom cools; its zone has no flat face with free
space above it; or no such face has room for the base."""

_CELLS_PER_RADIUS: Final = 250
"""Cells of the raster along the radius of the base. A numerical resolution, not a physical
constant."""

_COARSE_CELLS_PER_RADIUS: Final = 50
"""The same on a raster that only tells on which faces a base has no room."""

_COARSE_ERROR_CELLS: Final = 5.0
"""Cells by which that raster can show too little room: 2 for the position of the center and the
edges (see :data:`_FIT_CELLS`) and 3 for the squares of :data:`_ZONE_CELLS`."""

_MAX_CELLS: Final = 4_000_000
"""Cells of one raster; a larger face gets larger cells."""

_MAX_COARSE_CELLS: Final = 160_000
"""The same for the raster of :data:`_COARSE_CELLS_PER_RADIUS`."""

_FIRST_REACH: Final = 2.5
"""Half the width of the first raster around the hot spot, in radii of the base. A wider one is
drawn only when no place on the first is surely the closest."""

_ZONE_CELLS: Final = 4
"""Cells along the side of the squares that get their zone together. The border between zones is
known to half a voxel only."""

_PORTION: Final = 2_000_000
"""Rows of triangles, or steps along edges, that are drawn at once. It bounds the memory."""

_EDGE_CELLS: Final = 4
"""Cells that a raster reaches beyond the base at its edge."""

_FIT_CELLS: Final = 1.5
"""Cells by which the measured clearance may miss the radius. A base that just fits is up to that
much too wide on the raster: half a cell at the edge of a face, half a cell for a wall beside it
that marks the cells it touches, and half a cell for the position of the center."""

_Array = NDArray[np.float64]


@dataclass(frozen=True)
class RiserPlace:
    """Where a riser stands.

    Attributes:
        placement: The center of its base, a point on a flat face of the casting, and its axis, the
            direction of the mold top.
        offset_m: Distance of the axis from the hot spot.
        height_m: Height of the base above the hot spot, along the axis; negative below it.
    """

    placement: RiserPlacement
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
            placement=RiserPlacement(
                base_m=(float(point[0]), float(point[1]), float(point[2])), axis=orientation.up
            ),
            offset_m=math.dist(base[:2], target[:2]),
            height_m=float(base[2] - target[2]),
        )
    return places


def riser_spec(riser: ProposedRiser, place: RiserPlace, kind: RiserKind) -> RiserSpec:
    """The description of a proposed riser at its place, for the CAD and the project.

    Its sources stay empty: they need a page, and the inputs of a proposal have only source keys
    (:attr:`ProposedRiser.source_keys`).

    Args:
        riser: The riser; ``ValueError`` when it has no size.
        place: Its place, from :func:`place_risers`.
        kind: Open or blind. The proposal does not tell it, so the user has to.
    """
    if riser.riser is None:
        raise ValueError(f"the riser on zone {riser.zone} has no size")
    return RiserSpec(
        id=f"zone_{riser.zone}",
        kind=kind,
        dimensions=RiserDimensions(
            body_d_m=riser.riser.diameter_m, body_h_m=riser.riser.height_m, neck=None
        ),
        placement=place.placement,
    )


def riser_specs(
    proposals: RiserProposals, places: Mapping[int, RiserPlace | NoRiserPlace], kind: RiserKind
) -> tuple[RiserSpec, ...]:
    """:func:`riser_spec` of every riser of ``proposals`` that has a place in ``places``.

    Args:
        proposals: Result of :func:`mrfoundry.workflow.propose_risers`.
        places: Result of :func:`place_risers` for them.
        kind: Open or blind, the same for all of them.
    """
    return tuple(
        riser_spec(riser, place, kind)
        for riser in proposals.risers
        if isinstance(place := places.get(riser.zone), RiserPlace)
    )


def overlapping_risers(
    proposals: RiserProposals, places: Mapping[int, RiserPlace | NoRiserPlace]
) -> tuple[tuple[int, int], ...]:
    """The pairs of zones whose risers share a volume at their places."""
    placed = [
        (riser.zone, riser.riser, place.placement)
        for riser in proposals.risers
        if riser.riser is not None and isinstance(place := places.get(riser.zone), RiserPlace)
    ]
    pairs = []
    for (zone, size, at), (other_zone, other_size, other_at) in combinations(placed, 2):
        apart = np.subtract(other_at.base_m, at.base_m)
        # All risers have the same axis.
        rise_m = float(apart @ np.asarray(at.axis))
        beside_m = math.sqrt(max(float(apart @ apart) - rise_m**2, 0.0))
        if (
            beside_m < 0.5 * (size.diameter_m + other_size.diameter_m)
            and -other_size.height_m < rise_m < size.height_m
        ):
            pairs.append((zone, other_zone))
    return tuple(pairs)


def risers_below_the_top(
    proposals: RiserProposals,
    places: Mapping[int, RiserPlace | NoRiserPlace],
    mesh: SurfaceMesh,
) -> tuple[int, ...]:
    """The zones whose risers end below the highest point of the casting at their places.

    The top of the mold is not below that point, so such a riser is no open one
    (:data:`mrfoundry.core.risers.RiserKind`) as it is.
    """
    zones = []
    for riser in proposals.risers:
        place = places.get(riser.zone)
        if riser.riser is None or not isinstance(place, RiserPlace):
            continue
        axis = np.asarray(place.placement.axis)
        end_m = float(axis @ np.asarray(place.placement.base_m)) + riser.riser.height_m
        if end_m < float(np.max(mesh.vertices_m @ axis)) - contact_tolerance_m(mesh.vertices_m):
            zones.append(riser.zone)
    return tuple(zones)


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
        fits_m = radius_m * (1.0 - _FIT_CELLS / _CELLS_PER_RADIUS)
        if level.width_m < 2.0 * fits_m or casting.room_m(level, zone, target, radius_m) < fits_m:
            continue
        beside_m = math.sqrt(best_m**2 - (level.height_m - target[2]) ** 2)
        reach_m = _FIRST_REACH * radius_m
        while True:
            # A place farther beside the hot spot than this could have a closer one that the edge of
            # the raster hides.
            sure_m = reach_m - radius_m * (1.0 + _EDGE_CELLS / _CELLS_PER_RADIUS)
            x, y, clear_m, cell_m = casting.clearance_m(level, zone, target, radius_m, reach_m)
            row, column = np.nonzero(clear_m >= radius_m - _FIT_CELLS * cell_m)
            found_m = math.inf
            if row.size:
                distance2 = (x[column] - target[0]) ** 2 + (y[row] - target[1]) ** 2
                first = int(np.argmin(distance2))
                found_m = math.sqrt(distance2[first])
                if found_m < beside_m:
                    beside_m = found_m
                    best_m = math.hypot(found_m, level.height_m - target[2])
                    best = np.array([x[column[first]], y[row[first]], level.height_m])
            if beside_m <= sure_m or reach_m >= level.reach_m(target):
                break
            reach_m = beside_m + radius_m * (1.0 + 2.0 * _EDGE_CELLS / _CELLS_PER_RADIUS)
    return best


def _largest_radius_m(
    casting: _Casting,
    zone: int,
    target: _Array,
    radius_m: float,
) -> float:
    """The radius of the largest base with a place on the zone, 0 when there is none."""
    largest_m = 0.0
    rooms = [(casting.room_m(level, zone, target, radius_m), level) for level in casting.levels]
    for room_m, level in sorted(rooms, key=lambda entry: -entry[0]):
        if room_m <= largest_m:
            break
        *_, clear_m, _ = casting.clearance_m(level, zone, target, radius_m, math.inf)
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

    def reach_m(self, target: _Array) -> float:
        """Half the width of a square around ``target`` that holds all faces."""
        return float(np.max(np.abs([self.low - target[:2], self.high - target[:2]])))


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
        self._rooms_m: dict[tuple[float, int, float], float] = {}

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

    def room_m(self, level: _Level, zone: int, target: _Array, radius_m: float) -> float:
        """A radius that no base on the faces exceeds, 0 when none has room."""
        key = (level.height_m, zone, radius_m)
        if key not in self._rooms_m:
            *_, clear_m, cell_m = self.clearance_m(
                level, zone, target, radius_m, math.inf, coarse=True
            )
            room_m = float(clear_m.max()) + _COARSE_ERROR_CELLS * cell_m
            self._rooms_m[key] = min(room_m, 0.5 * level.width_m) if cell_m > 0.0 else 0.0
        return self._rooms_m[key]

    def clearance_m(
        self,
        level: _Level,
        zone: int,
        target: _Array,
        radius_m: float,
        reach_m: float,
        *,
        coarse: bool = False,
    ) -> tuple[_Array, _Array, _Array, float]:
        """The columns, the rows, the largest radius of a base around each cell, and the cell, for
        the part of the faces at most ``reach_m`` beside ``target`` along both axes. The cell is 0
        when the zone has no metal under the faces there."""
        # Imported here so that importing mrfoundry.workflow does not load SciPy.
        from scipy.ndimage import distance_transform_edt
        from scipy.spatial import cKDTree

        low = np.maximum(level.low, target[:2] - reach_m)
        high = np.minimum(level.high, target[:2] + reach_m)
        if np.any(high <= low):
            return np.zeros(1), np.zeros(1), np.zeros((1, 1)), 0.0
        per_radius, most = (
            (_COARSE_CELLS_PER_RADIUS, _MAX_COARSE_CELLS)
            if coarse
            else (_CELLS_PER_RADIUS, _MAX_CELLS)
        )
        cell_m = max(radius_m / per_radius, math.sqrt(float(np.prod(high - low)) / most))
        # One cell more on each side.
        first = np.floor((low - target[:2]) / cell_m) - 1.0
        count = (np.ceil((high - target[:2]) / cell_m) + 1.0 - first).astype(np.int64) + 1
        origin = target[:2] + first * cell_m
        x, y = (origin[n] + cell_m * np.arange(count[n]) for n in range(2))
        shape = (int(count[1]), int(count[0]))
        blank = np.zeros(shape)

        depth = level.height_m - self.voxels[:, 2]
        under = np.flatnonzero((depth > 0.0) & (depth <= self.diagonal_m))
        if not np.any(self.labels[under] == zone):
            return x, y, blank, 0.0
        seam = self.tolerance_m / cell_m
        free = _covered((level.triangles - origin) / cell_m, shape, seam)

        limit_m = level.height_m + self.tolerance_m
        near = (
            (self.high[:, 2] > limit_m)
            & np.all(self.high[:, :2] >= low, axis=1)
            & np.all(self.low[:, :2] <= high, axis=1)
        )
        above = (_seen_from_above(self.triangles[near], limit_m) - origin) / cell_m
        free &= ~_covered(above, shape, seam)
        _clear_edges(free, above)
        free[[0, -1]] = False
        free[:, [0, -1]] = False

        middle = 0.5 * (_ZONE_CELLS - 1)
        across, down = np.meshgrid(
            *(origin[n] + cell_m * (np.arange(0, count[n], _ZONE_CELLS) + middle) for n in range(2))
        )
        # In space, so that of two layers of voxels the one at the face counts.
        points = np.column_stack(
            [across.ravel(), down.ravel(), np.full(across.size, level.height_m)]
        )
        distance_m, nearest = cKDTree(self.voxels[under]).query(points)
        own = (self.labels[under][nearest] == zone) & (distance_m <= math.sqrt(2) * self.diagonal_m)
        squares = np.ones((_ZONE_CELLS, _ZONE_CELLS), dtype=np.bool_)
        free &= np.kron(own.reshape(across.shape), squares)[: shape[0], : shape[1]]
        # The edge of the free area is half a cell before the first cell that is not free.
        clear_m = np.maximum(cell_m * (distance_transform_edt(free) - 0.5), 0.0)
        return x, y, clear_m, cell_m


def _portions(counts: NDArray[np.int64]) -> Iterator[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """``counts[n]`` entries for each item ``n``, as pairs of the item and the number of the entry,
    at most about :data:`_PORTION` at once."""
    total = np.cumsum(counts)
    start = 0
    while start < len(counts):
        done = total[start - 1] if start else 0
        end = max(int(np.searchsorted(total, done + _PORTION, side="right")), start + 1)
        some = counts[start:end]
        which = np.repeat(np.arange(start, end), some)
        yield which, np.arange(len(which)) - np.repeat(np.cumsum(some) - some, some)
        start = end


def _covered(triangles: _Array, shape: tuple[int, int], seam: float) -> NDArray[np.bool_]:
    """The cells whose center is within ``seam`` of one of ``triangles``, along both axes. All in
    cells; cell (row, column) has its center at ``(column, row)``."""
    change = np.zeros((shape[0], shape[1] + 1), dtype=np.int32)
    low, high = triangles.min(axis=1) - seam, triangles.max(axis=1) + seam
    inside = np.all(high >= 0.0, axis=1) & np.all(low <= (shape[1] - 1, shape[0] - 1), axis=1)
    triangles, low, high = triangles[inside], low[inside], high[inside]
    first = np.maximum(np.ceil(low[:, 1]), 0.0).astype(np.int64)
    last = np.minimum(np.floor(high[:, 1]), shape[0] - 1.0).astype(np.int64)
    for which, entry in _portions(np.maximum(last - first + 1, 0)):
        row = first[which] + entry
        left, right = np.full(len(which), np.inf), np.full(len(which), -np.inf)
        for n in range(3):
            start, end = triangles[which, n], triangles[which, (n + 1) % 3]
            rise = end[:, 1] - start[:, 1]
            met = (np.minimum(start[:, 1], end[:, 1]) <= row + seam) & (
                np.maximum(start[:, 1], end[:, 1]) >= row - seam
            )
            level = rise == 0.0
            # The part of the edge between the two lines that are ``seam`` from the row.
            for side, corner in ((-seam, 0.0), (seam, 1.0)):
                share = (row + side - start[:, 1]) / np.where(level, 1.0, rise)
                share = np.where(level, corner, np.clip(share, 0.0, 1.0))
                x = start[:, 0] + share * (end[:, 0] - start[:, 0])
                left = np.where(met, np.minimum(left, x), left)
                right = np.where(met, np.maximum(right, x), right)
        crossed = left <= right
        begin = np.clip(np.ceil(left[crossed] - seam), 0, shape[1]).astype(np.int64)
        stop = np.clip(np.floor(right[crossed] + seam) + 1, 0, shape[1]).astype(np.int64)
        some = begin < stop
        np.add.at(change, (row[crossed][some], begin[some]), 1)
        np.add.at(change, (row[crossed][some], stop[some]), -1)
    covered: NDArray[np.bool_] = np.cumsum(change, axis=1)[:, :-1] > 0
    return covered


def _clear_edges(free: NDArray[np.bool_], triangles: _Array) -> None:
    """Mark the cells that the edges of ``triangles`` cross as not free, so that a wall thinner than
    a cell is not lost."""
    limits = np.array([free.shape[1], free.shape[0]]) - 0.5
    for n in range(3):
        start, along = triangles[:, n], triangles[:, (n + 1) % 3] - triangles[:, n]
        # The part of each edge on the raster, as shares of its length.
        still = along == 0.0
        step = np.where(still, 1.0, along)
        to_low, to_high = (-0.5 - start) / step, (limits - start) / step
        on = (start >= -0.5) & (start <= limits)
        enter = np.where(still, np.where(on, 0.0, np.inf), np.minimum(to_low, to_high))
        leave = np.where(still, 1.0, np.maximum(to_low, to_high))
        begin = np.maximum(enter.max(axis=1), 0.0)
        length = np.minimum(leave.min(axis=1), 1.0) - begin
        crosses = length >= 0.0
        start, along, begin, length = (v[crosses] for v in (start, along, begin, length))
        steps = np.ceil(np.max(np.abs(along), axis=1) * length).astype(np.int64) + 1
        for which, entry in _portions(steps):
            share = begin[which] + length[which] * entry / np.maximum(steps[which] - 1, 1)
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
