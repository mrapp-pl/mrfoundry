"""Where a proposed riser stands on the casting: base point and axis.

:func:`place_risers` looks for a place for every riser of
:func:`mrfoundry.workflow.propose_risers` that stands on its zone with the whole base. The riser
stands upright: its axis is the direction of the mold top. A place is a flat face at a right angle
to it, where

* the whole base lies on the face, and on the zone that carries the riser,
* nothing of the casting is above the base, up to the mold top, and
* the base keeps clear of the risers placed before it, seen from above.

Of all such places the one whose base center is closest to the hot spot is taken. This is a choice
of the program, not a rule from the literature. Neither the feeding distance is checked nor the
thickness of the metal between the base and the hot spot: a base can stand on a thin arm of the zone
when no closer face has room for it. When there is no place, the result gives the
largest base that would fit (:attr:`NoRiserPlace.largest_diameter_m`).

**How the place is found.** The clearance of a point is its distance to the nearest edge of the
face, to the nearest part of the casting above it, seen from above, to the nearest other riser and
to the nearest voxel of another zone right under the face. A base of radius ``R`` fits where the
clearance is ``R``. The clearance changes by no more than the distance between two points, so a
square whose center has too little of it for its size holds no place and is left out; the others are
divided until the place is known to :data:`_RESOLUTION` of the radius. The base can stick out by
that much.

**Limits.** A curved or inclined surface gives no place, also when a riser could be fitted to it.
The border to another zone is known to about half a voxel. A riser whose bottom cools stands on a
neck, whose size is not known, so it gets no place.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m
from mrfoundry.project import MoldOrientation
from mrfoundry.workflow.hot_spots import FeedingZoneAnalysis
from mrfoundry.workflow.risers import RiserProposals

__all__ = ["NoPlaceReason", "NoRiserPlace", "RiserPlace", "place_risers"]

NoPlaceReason = Literal["no size", "on a neck", "no flat face", "too wide"]
"""Why a riser has no place: it has no size; its bottom cools; its zone has no flat face with free
space above it; or no such face has room for the base."""

_RESOLUTION: Final = 1e-3
"""Accuracy of a place and of the largest base, as a fraction of the radius of the base. A numerical
tolerance, not a physical constant."""

_BATCH: Final = 32
"""Squares looked at in one step; it changes the run time only."""

_Array = NDArray[np.float64]


@dataclass(frozen=True)
class RiserPlace:
    """Where a riser stands.

    Attributes:
        base_m: Center of its base, a point on the casting surface, in model coordinates.
        axis: Unit vector from the casting into the riser: the direction of the mold top.
        offset_m: Distance of the axis from the hot spot.
    """

    base_m: tuple[float, float, float]
    axis: tuple[float, float, float]
    offset_m: float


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

    The risers are placed from the widest to the narrowest, so a wide one is not kept from the only
    face it fits on by a narrow one.

    Args:
        analysis: The analysis that ``proposals`` were made from.
        mesh: The surface mesh of the casting that it was made from.
        proposals: Result of :func:`mrfoundry.workflow.propose_risers`.
        orientation: The direction of the mold top.
    """
    frame = _frame(orientation.up)
    casting = _Casting(mesh, analysis, frame)
    places: dict[int, RiserPlace | NoRiserPlace] = {}
    taken: list[tuple[float, float, float]] = []  # center and radius, seen from above
    sized = []
    for riser in proposals.risers:
        if riser.riser is None:
            places[riser.zone] = NoRiserPlace("no size")
        elif riser.carrier_modulus_with_riser_m is None:
            places[riser.zone] = NoRiserPlace("on a neck")
        else:
            sized.append((riser.zone, riser.position_m, 0.5 * riser.riser.diameter_m))
    for zone, position_m, radius_m in sorted(sized, key=lambda entry: (-entry[2], entry[0])):
        target = frame @ np.asarray(position_m)
        faces = [
            _FreeFace(casting, zone, level_m, members, taken)
            for level_m, members in casting.levels()
            if casting.has_metal_of(zone, level_m)
        ]
        found = [
            (math.dist((*center, face.level_m), target), face.level_m, center)
            for face in faces
            if (center := face.closest(target[:2], radius_m)) is not None
        ]
        if found:
            _, level_m, center = min(found)
            offset_m = math.dist(center, target[:2])
            base = frame.T @ np.array([*center, level_m])
            places[zone] = RiserPlace(
                (float(base[0]), float(base[1]), float(base[2])), orientation.up, offset_m
            )
            taken.append((*center, radius_m))
            continue
        largest_m = max((face.largest_radius_m(radius_m) for face in faces), default=0.0)
        places[zone] = (
            NoRiserPlace("too wide", 2.0 * largest_m)
            if largest_m > 0.0
            else NoRiserPlace("no flat face")
        )
    return dict(sorted(places.items()))


def _frame(up: tuple[float, float, float]) -> _Array:
    """Rotation into coordinates whose third axis is ``up``."""
    axis = np.asarray(up, dtype=np.float64)
    first = np.zeros(3)
    first[int(np.argmin(np.abs(axis)))] = 1.0
    first -= axis * (first @ axis)
    first /= np.linalg.norm(first)
    return np.stack([first, np.cross(axis, first), axis])


class _Casting:
    """The casting with the mold top along the third axis."""

    def __init__(self, mesh: SurfaceMesh, analysis: FeedingZoneAnalysis, frame: _Array) -> None:
        self.tolerance_m = contact_tolerance_m(mesh.vertices_m)
        self.faces = mesh.faces
        self.points = mesh.vertices_m @ frame.T
        self.triangles: _Array = self.points[mesh.faces]
        grid = analysis.hot_spots.field.grid
        index = np.argwhere(analysis.hot_spots.zones > 0)
        centers = np.asarray(grid.origin_m) + (index + 0.5) * np.asarray(grid.spacing_m)
        self.voxels: _Array = centers @ frame.T
        self.labels = analysis.hot_spots.zones[tuple(index.T)]
        self.diagonal_m = math.hypot(*grid.spacing_m)

    def levels(self) -> Iterator[tuple[float, NDArray[np.int64]]]:
        """Height and triangles of every flat upward face, all faces of one height together."""
        heights = self.triangles[:, :, 2]
        one, two = (self.triangles[:, n, :2] - self.triangles[:, 0, :2] for n in (1, 2))
        area = 0.5 * (one[:, 0] * two[:, 1] - one[:, 1] * two[:, 0])
        flat = (np.ptp(heights, axis=1) <= self.tolerance_m) & (area > 0.0)
        left = np.flatnonzero(flat)
        while left.size:
            level_m = float(heights[left[np.argmax(area[left])]].mean())
            same = np.all(np.abs(heights[left] - level_m) <= self.tolerance_m, axis=1)
            if not same.any():
                return
            yield level_m, left[same]
            left = left[~same]

    def right_under(self, level_m: float) -> NDArray[np.bool_]:
        """The voxels whose center is at most a voxel diagonal below ``level_m``."""
        depth = level_m - self.voxels[:, 2]
        under: NDArray[np.bool_] = (depth > 0.0) & (depth <= self.diagonal_m)
        return under

    def has_metal_of(self, zone: int, level_m: float) -> bool:
        return bool(np.any(self.labels[self.right_under(level_m)] == zone))


class _FreeFace:
    """The flat faces of one height, with what limits a base on them."""

    def __init__(
        self,
        casting: _Casting,
        zone: int,
        level_m: float,
        members: NDArray[np.int64],
        taken: list[tuple[float, float, float]],
    ) -> None:
        self.level_m = level_m
        self.face: _Array = casting.triangles[members][:, :, :2]
        self.low, self.high = self.face.min(axis=(0, 1)), self.face.max(axis=(0, 1))
        rim = casting.points[_rim(casting.faces[members])][:, :, :2]
        self.above, sides = _seen_from_above(casting.triangles, level_m + casting.tolerance_m)
        self.above = self.above[self._near(self.above)]
        self.edges: _Array = np.concatenate([rim, sides[self._near(sides)]])
        under = casting.right_under(level_m)
        own = under & (casting.labels == zone)
        self.own = cKDTree(casting.voxels[own][:, :2])
        others = casting.voxels[under & ~own][:, :2]
        self.others = cKDTree(others) if len(others) else None
        self.diagonal_m = casting.diagonal_m
        self.taken = np.array(taken, dtype=np.float64).reshape(-1, 3)

    def _near(self, shapes: _Array) -> NDArray[np.bool_]:
        """Which shapes overlap the box around the faces."""
        near: NDArray[np.bool_] = np.all(
            (shapes.min(axis=1) <= self.high) & (shapes.max(axis=1) >= self.low), axis=1
        )
        return near

    def clearance_m(self, centers: _Array) -> tuple[_Array, _Array]:
        """The largest radius of a base at each of ``centers``, and how far they are inside the
        metal of the zone; both are negative where there is no place."""
        edge_m = _distance_to_segments_m(centers, self.edges)
        inside = _in_any_triangle(centers, self.face) & ~_in_any_triangle(centers, self.above)
        clear_m: _Array = np.where(inside, edge_m, -edge_m)
        if self.others is not None:
            clear_m = np.minimum(clear_m, self.others.query(centers)[0])
        for x, y, radius_m in self.taken:
            clear_m = np.minimum(clear_m, np.hypot(*(centers - (x, y)).T) - radius_m)
        own_m: _Array = self.diagonal_m - self.own.query(centers)[0]
        return clear_m, own_m

    def closest(self, target: _Array, radius_m: float) -> tuple[float, float] | None:
        """The center closest to ``target`` where a base of ``radius_m`` fits, or ``None``."""
        step_m = _RESOLUTION * radius_m
        best_m = math.inf
        best: tuple[float, float] | None = None
        center, half_m = self._square(target)
        squares = [(0.0, *center, half_m)]  # least distance to the target, center, half edge
        while squares and squares[0][0] < best_m:
            batch = [heapq.heappop(squares) for _ in range(min(_BATCH, len(squares)))]
            centers = np.array([(x, y) for _, x, y, _ in batch])
            clear_m, own_m = self.clearance_m(centers)
            spare_m = np.minimum(clear_m - radius_m, own_m) + step_m
            for (_, x, y, half), spare in zip(batch, spare_m, strict=True):
                distance_m = math.hypot(x - target[0], y - target[1])
                if spare >= 0.0 and distance_m < best_m:
                    best_m, best = distance_m, (x, y)
                if half * math.sqrt(2.0) <= 0.5 * step_m or spare < -half * math.sqrt(2.0):
                    continue
                for part in _quarters(x, y, half):
                    dx, dy = (
                        max(0.0, abs(c - t) - part[2])
                        for c, t in zip(part[:2], target, strict=True)
                    )
                    if (least_m := math.hypot(dx, dy)) < best_m - 0.5 * step_m:
                        heapq.heappush(squares, (least_m, *part))
        return best

    def largest_radius_m(self, wanted_m: float) -> float:
        """The radius of the largest base that fits, 0 when none does."""
        step_m = _RESOLUTION * wanted_m
        best_m = 0.0
        center, half_m = self._square(0.5 * (self.low + self.high))
        squares = [(-math.inf, *center, half_m)]  # minus the most that fits, center, half edge
        while squares and -squares[0][0] > best_m + step_m:
            batch = [heapq.heappop(squares) for _ in range(min(_BATCH, len(squares)))]
            clear_m, own_m = self.clearance_m(np.array([(x, y) for _, x, y, _ in batch]))
            for (_, x, y, half), clear, own in zip(batch, clear_m, own_m, strict=True):
                if own >= 0.0:
                    best_m = max(best_m, float(clear))
                reach_m = half * math.sqrt(2.0)
                if clear + reach_m > best_m + step_m and own + reach_m >= 0.0:
                    for part in _quarters(x, y, half):
                        heapq.heappush(squares, (-float(clear + reach_m), *part))
        return best_m

    def _square(self, middle: _Array) -> tuple[tuple[float, float], float]:
        """A square around ``middle`` that holds the faces."""
        half_m = float(np.max(np.maximum(self.high - middle, middle - self.low)))
        return (float(middle[0]), float(middle[1])), half_m


def _quarters(x: float, y: float, half_m: float) -> list[tuple[float, float, float]]:
    part_m = 0.5 * half_m
    return [(x + a * part_m, y + b * part_m, part_m) for a in (-1.0, 1.0) for b in (-1.0, 1.0)]


def _rim(faces: NDArray[np.int64]) -> NDArray[np.int64]:
    """The edges of ``faces`` that only one of them has."""
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    _, first, count = np.unique(
        np.sort(edges, axis=1), axis=0, return_index=True, return_counts=True
    )
    rim: NDArray[np.int64] = edges[first[count == 1]]
    return rim


def _seen_from_above(triangles: _Array, level_m: float) -> tuple[_Array, _Array]:
    """The parts of ``triangles`` above ``level_m``, seen from above: triangles and their edges."""
    above = triangles[:, :, 2] > level_m
    whole = triangles[above.all(axis=1)]
    pieces = [whole]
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
    flat = np.concatenate(pieces)[:, :, :2]
    return flat, np.concatenate([flat[:, [0, 1]], flat[:, [1, 2]], flat[:, [2, 0]]])


def _distance_to_segments_m(points: _Array, segments: _Array) -> _Array:
    """The distance of each point to the nearest of ``segments``."""
    start, along = segments[:, 0], segments[:, 1] - segments[:, 0]
    length2 = np.einsum("ij,ij->i", along, along)
    nearest = np.empty(len(points))
    for n, point in enumerate(points):
        offset = point - start
        share = np.einsum("ij,ij->i", offset, along) / np.where(length2 > 0.0, length2, 1.0)
        gap = offset - np.clip(share, 0.0, 1.0)[:, None] * along
        nearest[n] = math.sqrt(float(np.einsum("ij,ij->i", gap, gap).min()))
    return nearest


def _in_any_triangle(points: _Array, triangles: _Array) -> NDArray[np.bool_]:
    """Whether each point lies in one of ``triangles``, their edges included. Triangles seen from
    the side, without an area, hold no point."""
    a, b, c = (triangles[:, n] for n in range(3))
    turn = _cross(b - a, c - a)
    a, b, c = (corner[turn != 0.0] for corner in (a, b, c))
    sign = np.sign(turn[turn != 0.0])
    held = np.zeros(len(points), dtype=np.bool_)
    for n, point in enumerate(points):
        sides = (sign * _cross(q - p, point - p) for p, q in ((a, b), (b, c), (c, a)))
        held[n] = bool(np.any(np.logical_and.reduce([side >= 0.0 for side in sides])))
    return held


def _cross(a: _Array, b: _Array) -> _Array:
    result: _Array = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    return result
