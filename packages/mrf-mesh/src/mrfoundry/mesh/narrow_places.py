"""Narrow places of the metal, found on the surface mesh and not on the voxel grid.

The thinnest-wall estimate reads the distance field of the voxel grid, and the thin-section measure
of :mod:`mrfoundry.mesh.fill_check` reads samples spread evenly over the surface. Neither sees a
place that is narrow only at a point or along a line, or whose faces are small: the metal under the
tip of a drilled hole, at the root of a notch or a groove, beside a small pore, or in a small pin.
The mesh itself has a corner, an edge or a triangle there, so the search starts from
these.

**What counts.** Two points of the surface with metal between them are the two sides of a narrow
place when the ball over the line between them holds no other surface. The line then stands at a
right angle on both faces, or ends on a corner or an edge, and its length is the diameter of the
largest ball that fits there. The ball may be cut by :data:`BALL_TOLERANCE` of its radius, because
the triangles of a round face lie beside the face. Two flat faces with a small angle between them
pass, too: their ball is cut by ``1 - cos(a)`` when each leans by ``a``, so up to 11.5 degrees
each. A ball that touches at one side only, or at the faces of a corner, is no narrow place.

**Where the search starts.** The center of every triangle; the middle of every edge between two
triangles of one plane, which is the center of a rectangle; samples along every edge that points
into the metal, and its ends. The way into the metal is the normal there, or the mean of the normals
around the edge or the corner.

**Low pins and ribs.** A pin that is lower than wide is narrow only near its foot. So a second
search starts on both faces beside every edge that points into the metal, close to the edge. What it
finds is told besides the place of the first search. A pin or rib of less than
:data:`LEAST_HEIGHT_VOXELS` voxel edges above its foot is left out, because most often the grid does
not contain it.

**How it goes on.** A ball as wide as the limit asked about is laid against each start. Where it
holds no other surface, no thinner place begins, and nearly all starts of a thick casting end here.
Elsewhere it shrinks until it is free, and the start is kept when the ball then reaches an opposite
face. From an edge or a corner a ball also turns while it shrinks, until it touches the surface at
one more point, because the nearest face can lie at an angle to the mean normal; the line to that
point also moves to where the two triangles are closest, as at two grooves that cross. Where another
part of the surface cuts the ball over the two ends of a line, that part takes the place of the end
nearer to it, and the line gets shorter: so the search slides to the narrowest place between two
round faces, such as crossing bores. The starts are taken in batches, and a place found lowers the
limit for the batches after it, so a large mesh with many narrow places costs little more than one
without. A wide ball can meet another surface before that of a much thinner place beside it, so
after every find the search is repeated for places half as thick.

Every result passes the test of the ball, and the middle of its line lies in the metal, so a wrong
start can miss a place but cannot invent one.

**Limits.** The place has to be reachable from a start: between two round faces that both have few
triangles, or under a corner whose nearest face lies more than about 60 degrees off its mean normal,
it can be missed. So can the crossing of two sharp, slender grooves, which lies between the samples
of a long edge. In random blocks with two voids each, searched up to 12 mm, both searches together
missed 5 of the 356 places below that limit, all less than 6 % below it. The thickness of the others
was at most 1.1 % too large and never too small. A pin, a rib or a mark lower than about half its
width is no narrow place, because the ball between its sides reaches its top. Sides that lean by
more than about 10 degrees, or a rounded foot, can hide a taller one. The height counts from the
upper end of a chamfer at the foot. It is not checked where the first search finds the mark, as with
most letters, and not between the arms of a cross, where the length of an arm counts instead. A
cross, or a pin that is narrower at its foot than above it, can be named twice, once by each search.
The faces of a wall that tapers get a line where a start lies, not at the thin end. Where bodies
overlap, the faces of one inside the other still cut the balls, so a thinner place there can go
unnamed, or a thicker one is named. On a rough scanned surface a place can be a tip of the
roughness. The sides of the metal must be known, so nothing is searched in a mesh whose triangles
are not consistently oriented. A large mesh that is round about one point and wavy costs most,
because every ball then ends near that point, equally far from all triangles.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh.fill_check import BoundaryTest
from mrfoundry.mesh.resolution import DISTANCE_FIELD_RTOL, MIN_VOXELS_ACROSS_WALL
from mrfoundry.mesh.surface_distance import _MAX_THREADS
from mrfoundry.native import TriangleBvh

__all__ = [
    "BALL_TOLERANCE",
    "LEAST_HEIGHT_VOXELS",
    "NARROW_PLACE_QUANTITY",
    "PLACE_RESOLVED",
    "PLACE_WALL_ADVICE",
    "NarrowPlace",
    "narrow_place_warning",
    "narrow_place_warning_on",
    "narrowest_low_place",
    "narrowest_place",
    "read_narrow_place_message",
]

NARROW_PLACE_QUANTITY: Final = "narrow_place_thickness_m"
"""Quantity of the warning about a narrow place that the thinnest-wall estimate leaves out."""

PLACE_WALL_ADVICE: Final = "give its thickness as the thinnest wall"
"""Advice of the warning about a narrow place with too few voxels across it. It helps only when the
voxel spacing is not given."""

PLACE_RESOLVED: Final = "the grid is fine enough there and only the estimate is concerned"
"""End of the warning about a narrow place with enough voxels across it. As with
:data:`~mrfoundry.mesh.resolution.SECTION_RESOLVED`, nothing has to be done: its thickness as the
thinnest wall could even make the grid coarser."""

BALL_TOLERANCE: Final = 0.02
"""Share of its radius by which the ball of a narrow place may be cut (module docstring). A
numerical parameter, not a physical constant."""

LEAST_HEIGHT_VOXELS: Final = 0.5
"""Least height above its foot of a pin, rib or mark that the second search names, in voxel edges.
Our own choice, from the grid and not from foundry practice: voxel centers lie one edge apart, so
along the grid a mark of half an edge lies between two layers of them in half of all positions and a
lower one more often than not. The analysis then does not contain it. The edge is the one along the
height; across the grid it is the length of the height direction with each component times its own
edge, which lies between the smallest and the largest edge."""

_FLAT_COSINE: Final = 1.0 - 1e-6
"""Cosine of the angle between two triangles from which on they count as one plane."""

_SAMPLES_PER_LIMIT: Final = 4.0
"""Samples along an edge for each length of the limit."""

_MAX_EDGE_SAMPLES: Final = 50
_TRACE_STEPS: Final = 40
"""Steps along the end of a line to the opposite face. A line that needs more grazes the face."""

_OPPOSITE_COSINE: Final = 0.9
"""Cosine of the angle to the way into the metal up to which a surface point counts as nearly
opposite. Two faces that lean more to each other form an edge, and the line slides into it."""

_EDGE_MARGIN: Final = math.radians(0.1)
"""A line from an edge stays this far inside the angle between the normals of its two faces. A line
along one of these normals is found from that face, and around the foot of a raised mark it runs in
the plane the mark stands on. A numerical parameter."""

_FOOT_SHARE: Final = 0.05
"""A start beside a foot lies this share of the triangle's height off the edge. The ball there is
free when the pin or rib is about half as tall as wide. A numerical parameter."""

_LEAST_FOOT_SHARE: Final = 1e-3
"""The least such share, where the triangle is narrow, and then the least distance from its corners
as a share of the edge. A numerical parameter."""

_FIRST_BATCH: Final = 2048
_BATCH_GROWTH: Final = 8
"""The starts are taken in batches spread over the mesh, each this many times larger than the one
before: a place found early lowers the limit for the rest."""

_SHRINK_ROUNDS: Final = 12
_STRAIGHT_ROUNDS: Final = 2
"""Rounds before the ball at an edge or a corner turns to its last contact."""

_SLIDE_ROUNDS: Final = 12
_LEAST_SHARE: Final = 1e-3
"""Metal thinner than this share of the limit asked about is a sliver of the model and no place of a
casting. A numerical parameter."""

_SETTLED: Final = 1e-3
"""Relative change below which a ball or a line counts as settled."""

_BOUNDARY_BATCH: Final = 256


@dataclass(frozen=True)
class NarrowPlace:
    """A narrow place of the metal.

    Attributes:
        thickness_m: Distance between its two sides.
        center_m: The point halfway between them.
    """

    thickness_m: float
    center_m: tuple[float, float, float]


@dataclass
class _Starts:
    points: NDArray[np.float64]
    inward: NDArray[np.float64]
    triangle: NDArray[np.int64]
    pointed: NDArray[np.bool_]
    """Whether the start lies on an edge or a corner, which has no normal of its own."""
    least_cosine: NDArray[np.float64]
    """How far a line may turn away from ``inward``, as the cosine of the angle."""
    reach: NDArray[np.float64]
    """From the middle of a line to a point that must lie in the metal, too. Zero: no such point."""

    def of(self, keep: NDArray[np.bool_] | NDArray[np.int64]) -> _Starts:
        return _Starts(
            self.points[keep],
            self.inward[keep],
            self.triangle[keep],
            self.pointed[keep],
            self.least_cosine[keep],
            self.reach[keep],
        )


_StartsOf = Callable[[SurfaceMesh, NDArray[np.float64], float], _Starts]


@dataclass
class _Lines:
    """Lines through the metal: both ends and the triangle of each."""

    start: NDArray[np.float64]
    start_triangle: NDArray[np.int64]
    end: NDArray[np.float64]
    end_triangle: NDArray[np.int64]

    def of(self, keep: NDArray[np.bool_] | NDArray[np.int64]) -> _Lines:
        return _Lines(
            self.start[keep], self.start_triangle[keep], self.end[keep], self.end_triangle[keep]
        )

    @classmethod
    def join(cls, parts: list[_Lines]) -> _Lines:
        return cls(
            np.concatenate([part.start for part in parts]),
            np.concatenate([part.start_triangle for part in parts]),
            np.concatenate([part.end for part in parts]),
            np.concatenate([part.end_triangle for part in parts]),
        )

    @property
    def length(self) -> NDArray[np.float64]:
        length: NDArray[np.float64] = np.linalg.norm(self.end - self.start, axis=1)
        return length

    @property
    def center(self) -> NDArray[np.float64]:
        center: NDArray[np.float64] = 0.5 * (self.start + self.end)
        return center


def _dot(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    product: NDArray[np.float64] = np.einsum("ij,ij->i", a, b)
    return product


def _closest_on(points: NDArray[np.float64], triangles: NDArray[np.float64]) -> NDArray[np.float64]:
    """The point of each triangle that is closest to the point of the same row."""
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    squared = _dot(normal, normal)
    inside = squared > 0.0
    squared[~inside] = 1.0
    foot = points - (_dot(points - triangles[:, 0], normal) / squared)[:, None] * normal
    nearest = np.full(len(points), np.inf)
    closest = np.empty_like(points)
    for k in range(3):
        start, end = triangles[:, k], triangles[:, (k + 1) % 3]
        edge = end - start
        inside &= _dot(np.cross(edge, foot - start), normal) >= 0.0
        length = _dot(edge, edge)
        length[length == 0.0] = 1.0
        along = np.clip(_dot(points - start, edge) / length, 0.0, 1.0)
        on_edge = start + along[:, None] * edge
        distance = _dot(points - on_edge, points - on_edge)
        nearer = distance < nearest
        nearest[nearer] = distance[nearer]
        closest[nearer] = on_edge[nearer]
    closest[inside] = foot[inside]
    return closest


def _off_the_edge(
    points: NDArray[np.float64], triangles: NDArray[np.float64], length_m: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Points on triangles, moved a little away from the edges they lie on, into the triangle.

    The test of the material boundary steps off the triangle at a right angle. From the tip of a
    sharp notch or core corner that step ends in the metal behind the other face. The way goes at a
    right angle to the edge: toward the middle of a long triangle it would hardly leave the edge.
    """
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    step = 0.5 * BALL_TOLERANCE * length_m
    way = np.zeros_like(points)
    for k in range(3):
        start, edge = triangles[:, k], triangles[:, (k + 1) % 3] - triangles[:, k]
        aside = np.cross(normal, edge)
        size = np.linalg.norm(aside, axis=1)
        size[size == 0.0] = 1.0
        aside /= size[:, None]
        # Not beyond half the way to the opposite corner.
        step = np.minimum(step, 0.5 * _dot(triangles[:, (k + 2) % 3] - start, aside))
        way += (_dot(points - start, aside) < step)[:, None] * aside
    size = np.linalg.norm(way, axis=1)
    size[size == 0.0] = 1.0
    moved: NDArray[np.float64] = points + (step / size)[:, None] * way
    return moved


class _Surface:
    """The nearest surface point of many points at once."""

    def __init__(
        self, mesh: SurfaceMesh, inward_normals: NDArray[np.float64], threads: int
    ) -> None:
        self.triangles = mesh.triangles_m
        self.inward = inward_normals
        self._tree = TriangleBvh(mesh.vertices_m, mesh.faces)
        self._threads = min(threads, _MAX_THREADS)

    def distance(self, points: NDArray[np.float64]) -> NDArray[np.float64]:
        return self._tree.nearest(points, threads=self._threads)[0]

    def in_metal(self, point: NDArray[np.float64]) -> bool:
        """Whether the surface, seen from the point, closes around it with the metal inside: the sum
        of the solid angles of its triangles, seen from the metal side."""
        corners = self.triangles - point
        a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
        size_a, size_b, size_c = (np.linalg.norm(one, axis=1) for one in (a, b, c))
        normal = np.cross(b - a, c - a)
        volume = np.abs(_dot(a, normal))
        # The plane of the triangle has the point on its metal side, or on the other one.
        volume *= np.sign(-_dot(a, self.inward))
        below = size_a * size_b * size_c
        below += _dot(a, b) * size_c + _dot(b, c) * size_a + _dot(c, a) * size_b
        return float(np.arctan2(volume, below).sum()) > math.pi

    def nearest_triangle(
        self, points: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
        distance, triangle = self._tree.nearest(points, threads=self._threads)
        return distance, triangle.astype(np.int64)

    def nearest(
        self, points: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.int64]]:
        distance, triangle = self.nearest_triangle(points)
        return distance, _closest_on(points, self.triangles[triangle]), triangle


def _starts(mesh: SurfaceMesh, inward_normals: NDArray[np.float64], limit_m: float) -> _Starts:
    """The points the search starts from (module docstring)."""
    vertices, faces = mesh.vertices_m, mesh.faces.astype(np.int64)
    used = np.flatnonzero(_dot(inward_normals, inward_normals) > 0.0)  # those with an area
    faces, normals = faces[used], inward_normals[used]
    points = [vertices[faces].mean(axis=1)]
    inward = [normals]
    index = [used]

    edge, (first, _), (second, corner) = _shared_edges(faces)
    cosine = _dot(normals[first], normals[second])
    flat = cosine >= _FLAT_COSINE
    points.append(vertices[edge[flat]].mean(axis=1))
    inward.append(normals[first[flat]])
    index.append(used[first[flat]])

    # The second triangle lies on the inner side of the first one at an outer edge of the metal,
    # and on the outer side where the edge points into it.
    height = _dot(vertices[corner] - vertices[edge[:, 0]], normals[first])
    mean = normals[first] + normals[second]
    length = np.linalg.norm(mean, axis=1)
    into = ~flat & (height < 0.0) & (length > _SETTLED)
    edge, mean, owner_of = edge[into], mean[into] / length[into, None], first[into]
    # The mean encloses half the angle between the two normals with each of them.
    widest = np.arccos(np.minimum(0.5 * length[into], 1.0)) - _EDGE_MARGIN
    a, b = vertices[edge[:, 0]], vertices[edge[:, 1]]
    row, along = _samples(_sample_count(np.linalg.norm(b - a, axis=1), limit_m))
    points.append(a[row] + along[:, None] * (b - a)[row])
    inward.append(mean[row])
    index.append(used[owner_of[row]])

    corners = np.unique(edge)
    total = np.zeros_like(vertices)
    some = np.zeros(len(vertices), dtype=np.int64)
    for k in range(3):
        one = vertices[faces[:, (k + 1) % 3]] - vertices[faces[:, k]]
        two = vertices[faces[:, (k + 2) % 3]] - vertices[faces[:, k]]
        angle = np.arctan2(np.linalg.norm(np.cross(one, two), axis=1), _dot(one, two))
        np.add.at(total, faces[:, k], angle[:, None] * normals)
        some[faces[:, k]] = used
    length = np.linalg.norm(total[corners], axis=1)
    corners, length = corners[length > _SETTLED], length[length > _SETTLED]
    points.append(vertices[corners])
    inward.append(total[corners] / length[:, None])
    index.append(some[corners])

    on_faces = len(points[0]) + len(points[1])
    count_all = sum(map(len, points))
    least_cosine = np.zeros(count_all)
    least_cosine[on_faces : on_faces + len(row)] = np.cos(np.maximum(widest, 0.0))[row]
    return _Starts(
        np.concatenate(points),
        np.concatenate(inward),
        np.concatenate(index),
        np.arange(count_all) >= on_faces,
        least_cosine,
        np.zeros((count_all, 3)),
    )


def _foot_starts(
    mesh: SurfaceMesh,
    inward_normals: NDArray[np.float64],
    limit_m: float,
    spacing_m: tuple[float, float, float],
) -> _Starts:
    """The starts on both faces beside the edges that point into the metal, close to the edge.

    An edge between two facets of a round face is no foot: the centers of its triangles serve there.
    """
    vertices, faces = mesh.vertices_m, mesh.faces.astype(np.int64)
    used = np.flatnonzero(_dot(inward_normals, inward_normals) > 0.0)
    faces, normals = faces[used], inward_normals[used]
    edge, one, two = _shared_edges(faces)
    height = _dot(vertices[two[1]] - vertices[edge[:, 0]], normals[one[0]])
    foot = (_dot(normals[one[0]], normals[two[0]]) < _OPPOSITE_COSINE) & (height < 0.0)
    a, way = vertices[edge[foot, 0]], vertices[edge[foot, 1]] - vertices[edge[foot, 0]]
    sides = normals[one[0][foot]], normals[two[0][foot]]
    row, along = _on_straight_edges(edge[foot], a, way, sides, limit_m)
    points, side, reach = [], [], []
    for owner, corner in (one, two):
        up = vertices[corner[foot]] - a
        across = _dot(up, way) / _dot(way, way)
        up -= across[:, None] * way
        # Not beyond the other two edges: a start outside its triangle lies in the air or the metal.
        across = across[row]
        least = np.maximum(across, 1.0 - across) * _LEAST_FOOT_SHARE
        inside = np.clip(along, least, 1.0 - least)
        share = np.minimum(
            np.minimum(inside / np.maximum(across, inside), _FOOT_SHARE),
            (1.0 - inside) / np.maximum(1.0 - across, 1.0 - inside),
        )
        points.append(a[row] + inside[:, None] * way[row] + share[:, None] * up[row])
        side.append(owner[foot][row])
        size = np.linalg.norm(up, axis=1)
        least_height = LEAST_HEIGHT_VOXELS * np.linalg.norm(up * np.array(spacing_m), axis=1) / size
        reach.append(np.maximum((least_height / size)[row] - share, 0.0)[:, None] * up[row])
    of_side = np.concatenate(side)
    count = len(of_side)
    return _Starts(
        np.concatenate(points),
        normals[of_side],
        used[of_side],
        np.zeros(count, dtype=bool),
        np.zeros(count),
        np.concatenate(reach),
    )


def _on_straight_edges(
    edge: NDArray[np.int64],
    a: NDArray[np.float64],
    way: NDArray[np.float64],
    sides: tuple[NDArray[np.float64], NDArray[np.float64]],
    limit_m: float,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Samples of the whole straight edges between two planes, however the mesh divides them: the
    piece of each, and how far along the piece it lies (0 to 1).

    An odd number has the middle of the whole edge: a square pin is narrow only there.
    """
    # Loaded here: the app imports this module at its start, and must not load SciPy for it.
    from scipy.sparse import coo_array
    from scipy.sparse.csgraph import connected_components

    count = len(edge)
    length = np.linalg.norm(way, axis=1)
    unit = way / length[:, None]
    piece = np.tile(np.arange(count), 2)
    order = np.argsort(edge.T.ravel(), kind="stable")
    vertex, piece = edge.T.ravel()[order], piece[order]
    pairs = [np.zeros((0, 2), dtype=np.int64)]
    for step in range(1, len(vertex)):
        same = np.flatnonzero(vertex[step:] == vertex[:-step])
        if len(same) == 0:
            break
        p, q = piece[same], piece[same + step]
        (n1, n2), flat = sides, _FLAT_COSINE
        straight = np.abs(_dot(unit[p], unit[q])) >= flat
        straight &= ((_dot(n1[p], n1[q]) >= flat) & (_dot(n2[p], n2[q]) >= flat)) | (
            (_dot(n1[p], n2[q]) >= flat) & (_dot(n2[p], n1[q]) >= flat)
        )
        pairs.append(np.stack([p[straight], q[straight]], axis=1))
    p, q = np.concatenate(pairs).T
    joined = coo_array((np.ones(len(p)), (p, q)), shape=(count, count))
    wholes, whole = connected_components(joined, directed=False)
    _, first = np.unique(whole, return_index=True)
    # The wholes one after another on a line, and on it the pieces and the samples.
    direction = unit[first][whole]
    ahead = _dot(way, direction) > 0.0
    begin = _dot(np.where(ahead[:, None], a, a + way) - a[first][whole], direction)
    least = np.full(wholes, np.inf)
    np.minimum.at(least, whole, begin)
    whole_m = np.bincount(whole, length, wholes)
    offset = np.cumsum(whole_m) - whole_m
    begin += offset[whole] - least[whole]
    order = np.argsort(begin, kind="stable")
    of_whole, share = _samples(_sample_count(whole_m, limit_m) | 1)
    place = offset[of_whole] + share * whole_m[of_whole]
    row = order[np.maximum(np.searchsorted(begin[order], place, side="right") - 1, 0)]
    along = np.clip((place - begin[row]) / length[row], 0.0, 1.0)
    return row, np.where(ahead[row], along, 1.0 - along)


def _shared_edges(
    faces: NDArray[np.int64],
) -> tuple[
    NDArray[np.int64],
    tuple[NDArray[np.int64], NDArray[np.int64]],
    tuple[NDArray[np.int64], NDArray[np.int64]],
]:
    """Both ends of the edges between two faces, and for each of the two the face and the corner
    opposite to the edge."""
    ends = np.concatenate([faces[:, [k, (k + 1) % 3]] for k in range(3)])
    opposite = np.concatenate([faces[:, (k + 2) % 3] for k in range(3)])
    owner = np.tile(np.arange(len(faces)), 3)
    ends = np.sort(ends, axis=1)
    order = np.lexsort((ends[:, 1], ends[:, 0]))
    ends, opposite, owner = ends[order], opposite[order], owner[order]
    pair = np.flatnonzero((ends[1:] == ends[:-1]).all(axis=1))
    first, second = (owner[pair], opposite[pair]), (owner[pair + 1], opposite[pair + 1])
    return ends[pair], first, second


def _sample_count(length_m: NDArray[np.float64], limit_m: float) -> NDArray[np.int64]:
    count = np.ceil(length_m / limit_m * _SAMPLES_PER_LIMIT)
    return np.clip(count, 1, _MAX_EDGE_SAMPLES).astype(np.int64)


def _samples(count: NDArray[np.int64]) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """The edge of each sample, and how far along the edge it lies (0 to 1)."""
    row = np.repeat(np.arange(len(count)), count)
    along = (np.arange(len(row)) - np.repeat(np.cumsum(count) - count, count) + 0.5) / count[row]
    return row, along


def _straight(surface: _Surface, starts: _Starts, limit_m: float, least_m: float) -> _Lines:
    """The lines from the starts to the opposite face.

    A ball that touches the start shrinks until no surface cuts it by more than the tolerance. A
    surface point ``q`` cuts the balls between two radii by more than that, so the next ball has the
    smaller of the two and no free ball is jumped over. The opposite face of a narrow place then
    stands at the far end of the ball. Where the last cut came from a point nearly opposite, the
    line to that point is taken as well, for :func:`_free` to slide.
    """
    count = len(starts.points)
    radius = np.full(count, 0.5 * limit_m)
    contact = np.full_like(starts.points, np.nan)
    contact_triangle = np.zeros(count, dtype=np.int64)
    cut = BALL_TOLERANCE * (2.0 - BALL_TOLERANCE)
    active = np.arange(count)
    for _ in range(_SHRINK_ROUNDS):
        if len(active) == 0:
            break
        center = starts.points[active] + radius[active, None] * starts.inward[active]
        distance, triangle = surface.nearest_triangle(center)
        inside = distance < radius[active] * (1.0 - BALL_TOLERANCE) * (1.0 - _SETTLED)
        active, triangle = active[inside], triangle[inside]
        touched = _closest_on(center[inside], surface.triangles[triangle])
        contact[active], contact_triangle[active] = touched, triangle
        line = touched - starts.points[active]
        across = _dot(line, starts.inward[active])
        root = np.sqrt(np.maximum(across**2 - cut * _dot(line, line), 0.0))
        radius[active] = np.minimum(radius[active], (across - root) / cut)
        active = active[2.0 * radius[active] > least_m]
    # A ball that was never cut has no opposite face, or one within the tolerance of the limit.
    large = np.isfinite(contact[:, 0]) & (2.0 * radius > least_m)

    along = 2.0 * radius * (1.0 - BALL_TOLERANCE)
    farthest = 2.0 * radius * (1.0 + BALL_TOLERANCE)
    arrived = np.zeros(count, dtype=bool)
    active = np.flatnonzero(large)
    for _ in range(_TRACE_STEPS):
        if len(active) == 0:
            break
        distance = surface.distance(
            starts.points[active] + along[active, None] * starts.inward[active]
        )
        done = distance <= least_m
        arrived[active[done]] = True
        along[active[~done]] += distance[~done]
        active = active[~done]
        active = active[along[active] < farthest[active]]
    row = np.flatnonzero(arrived)
    _, end, triangle = surface.nearest(starts.points[row] + along[row, None] * starts.inward[row])

    line = contact - starts.points
    length = np.linalg.norm(line, axis=1)
    opposite = np.flatnonzero(large & (_dot(line, starts.inward) > _OPPOSITE_COSINE * length))
    lines = _Lines.join(
        [
            _Lines(starts.points[row], starts.triangle[row], end, triangle),
            _Lines(
                starts.points[opposite],
                starts.triangle[opposite],
                contact[opposite],
                contact_triangle[opposite],
            ),
        ]
    )
    return lines.of(_reaching(surface, lines, starts.reach[np.concatenate([row, opposite])]))


def _reaching(surface: _Surface, lines: _Lines, reach: NDArray[np.float64]) -> NDArray[np.bool_]:
    """Whether the metal goes on from the middle of each line over the whole of ``reach``."""
    far = np.linalg.norm(reach, axis=1)
    # Along the pin and not along its side: with a draft, that way ends at the other side.
    across = surface.inward[lines.start_triangle] - surface.inward[lines.end_triangle]
    tiny = np.finfo(np.float64).tiny
    share = _dot(reach, across) / np.maximum(_dot(across, across), tiny)
    reach = reach - share[:, None] * across
    reach *= (far / np.maximum(np.linalg.norm(reach, axis=1), tiny))[:, None]
    reaching: NDArray[np.bool_] = far == 0.0
    # Half the length of the line is free, or the line is dropped later.
    gone = 0.5 * lines.length * (1.0 - BALL_TOLERANCE)
    reaching |= gone >= far
    center = lines.center
    active = np.flatnonzero(~reaching)
    for _ in range(_TRACE_STEPS):
        if len(active) == 0:
            break
        way = (gone[active] / far[active])[:, None] * reach[active]
        distance = surface.distance(center[active] + way)
        gone[active] += distance
        reaching[active] = gone[active] >= far[active]
        active = active[~reaching[active] & (distance > _SETTLED * far[active])]
    return reaching


def _shrinking(surface: _Surface, starts: _Starts, limit_m: float, least_m: float) -> _Lines:
    """The lines from edges and corners to where a ball through the start touches the surface."""
    inward = starts.inward.copy()
    radius = np.full(len(inward), 0.5 * limit_m)
    end = np.full_like(starts.points, np.nan)
    triangle = np.zeros(len(inward), dtype=np.int64)
    active = np.arange(len(inward))
    contacts = []
    for step in range(_SHRINK_ROUNDS):
        if step == _STRAIGHT_ROUNDS:
            # A ball can turn into a face of its own edge and lose a contact that was right.
            contacts.append((end.copy(), triangle.copy()))
        if len(active) == 0:
            break
        center = starts.points[active] + radius[active, None] * inward[active]
        distance, touched, index = surface.nearest(center)
        line = touched - starts.points[active]
        length = np.linalg.norm(line, axis=1)
        inside = (distance < radius[active] * (1.0 - 0.1 * _SETTLED)) & (length > least_m)
        active, line, length = active[inside], line[inside], length[inside]
        end[active], triangle[active] = touched[inside], index[inside]
        across = np.maximum(_dot(line, inward[active]), np.finfo(np.float64).tiny)
        new = 0.5 * length**2 / across
        if step >= _STRAIGHT_ROUNDS:  # by now the ball touches the face it will end on
            inward[active] = line / length[:, None]
            new = 0.5 * length
        old = radius[active]
        radius[active] = np.minimum(new, old)
        active = active[radius[active] < old * (1.0 - _SETTLED)]
    # The lines from corners stay as they are: the shortest line between two corners at the foot of
    # a raised mark runs through that mark, and any other corner lies on edges that are searched.
    on_edge = starts.least_cosine > 0.0
    here = np.isfinite(end[:, 0])
    before, before_triangle = contacts[0] if contacts else (end, triangle)
    other = np.isfinite(before[:, 0]) & on_edge & (before != end).any(axis=1)
    lines = _lines_from(starts, end, triangle, here)
    earlier = _lines_from(starts, before, before_triangle, other)
    parts = [(lines, here)]
    parts.append((_shortest(surface, lines.of(on_edge[here])), here & on_edge))
    parts += [(earlier, other), (_shortest(surface, earlier), other)]
    kept = []
    for one, of_start in parts:
        line, some = one.end - one.start, starts.of(of_start)
        into = _dot(line, some.inward) > some.least_cosine * np.linalg.norm(line, axis=1)
        kept.append(one.of(into))
    return _Lines.join(kept)


def _lines_from(
    starts: _Starts,
    end: NDArray[np.float64],
    triangle: NDArray[np.int64],
    keep: NDArray[np.bool_],
) -> _Lines:
    return _Lines(starts.points[keep], starts.triangle[keep], end[keep], triangle[keep])


def _shortest(surface: _Surface, lines: _Lines) -> _Lines:
    """The lines moved to the shortest distance between the two triangles they end on.

    Two edges that cross each other are close at one point only, and no start needs to lie there.
    """
    start, end = lines.start.copy(), lines.end.copy()
    first, second = surface.triangles[lines.start_triangle], surface.triangles[lines.end_triangle]
    active = np.arange(len(start))
    length = lines.length
    for _ in range(_SLIDE_ROUNDS):
        if len(active) == 0:
            break
        start[active] = _closest_on(end[active], first[active])
        end[active] = _closest_on(start[active], second[active])
        new = np.linalg.norm(end[active] - start[active], axis=1)
        shorter = new < length[active] * (1.0 - _SETTLED)
        length[active] = new
        active = active[shorter]
    # The ends have left the start and its contact, so the line can now run through the air.
    line, least = end - start, _SETTLED * length
    into = (_dot(line, surface.inward[lines.start_triangle]) > least) & (
        _dot(line, surface.inward[lines.end_triangle]) < -least
    )
    start[~into], end[~into] = lines.start[~into], lines.end[~into]
    return _Lines(start, lines.start_triangle, end, lines.end_triangle)


def _free(surface: _Surface, lines: _Lines, limit_m: float, least_m: float) -> _Lines:
    """The lines whose ball holds no other surface, after sliding to the narrowest place."""
    found = []
    for _ in range(_SLIDE_ROUNDS):
        length = lines.length
        lines = lines.of((length < limit_m) & (length > least_m))
        if len(lines.start) == 0:
            break
        length, center = lines.length, lines.center
        distance, cut, triangle = surface.nearest(center)
        free = distance >= 0.5 * length * (1.0 - BALL_TOLERANCE)
        found.append(lines.of(free))
        lines, cut, triangle = lines.of(~free), cut[~free], triangle[~free]
        nearer_start = np.linalg.norm(cut - lines.start, axis=1) < np.linalg.norm(
            cut - lines.end, axis=1
        )
        lines.start = np.where(nearer_start[:, None], cut, lines.start)
        lines.start_triangle = np.where(nearer_start, triangle, lines.start_triangle)
        lines.end = np.where(nearer_start[:, None], lines.end, cut)
        lines.end_triangle = np.where(nearer_start, lines.end_triangle, triangle)
    return _Lines.join(found) if found else lines


def narrowest_place(
    surface_mesh: SurfaceMesh,
    limit_m: float,
    inward_normals: NDArray[np.float64],
    *,
    on_boundary: BoundaryTest | None = None,
    threads: int = 1,
) -> NarrowPlace | None:
    """The narrowest place of the metal below a thickness (module docstring).

    Args:
        surface_mesh: The closed surface of the casting.
        limit_m: Only places thinner than this are searched.
        inward_normals: Unit normal of every triangle toward the metal, zero for one without area.
        on_boundary: Which surface points lie on the boundary of the material; ``None`` when
            every point does.
        threads: Number of threads for the distances. The result does not depend on it.

    Returns:
        The place, or ``None`` when no place below the limit is found.
    """
    return _search(surface_mesh, limit_m, inward_normals, _starts, on_boundary, threads)


def narrowest_low_place(
    surface_mesh: SurfaceMesh,
    limit_m: float,
    inward_normals: NDArray[np.float64],
    spacing_m: tuple[float, float, float],
    *,
    on_boundary: BoundaryTest | None = None,
    threads: int = 1,
) -> NarrowPlace | None:
    """The narrowest pin, rib or mark that is narrow only near its foot (module docstring).

    Args:
        surface_mesh: As in :func:`narrowest_place`, like the arguments that are not listed here.
        limit_m: As there. Below a place that :func:`narrowest_place` finds, it finds only others.
        spacing_m: Voxel edges of the grid, of which the place has to be
            :data:`LEAST_HEIGHT_VOXELS` tall.
    """
    starts_of = functools.partial(_foot_starts, spacing_m=spacing_m)
    return _search(surface_mesh, limit_m, inward_normals, starts_of, on_boundary, threads)


def _search(
    surface_mesh: SurfaceMesh,
    limit_m: float,
    inward_normals: NDArray[np.float64],
    starts_of: _StartsOf,
    on_boundary: BoundaryTest | None,
    threads: int,
) -> NarrowPlace | None:
    if not limit_m > 0.0:
        return None
    surface = _Surface(surface_mesh, inward_normals, threads)
    floor_m = _LEAST_SHARE * limit_m
    place: NarrowPlace | None = None
    found = _narrowest_below(surface, surface_mesh, limit_m, floor_m, on_boundary, starts_of)
    while found is not None:
        place = found
        # A wide ball can meet another surface before the one of a much thinner place beside it.
        limit_m = 0.5 * place.thickness_m
        found = _narrowest_below(surface, surface_mesh, limit_m, floor_m, on_boundary, starts_of)
    return place


def _narrowest_below(
    surface: _Surface,
    surface_mesh: SurfaceMesh,
    limit_m: float,
    floor_m: float,
    on_boundary: BoundaryTest | None,
    starts_of: _StartsOf,
) -> NarrowPlace | None:
    """The narrowest place that balls as wide as the limit find."""
    starts = starts_of(surface_mesh, surface.inward, limit_m)
    least_m = max(surface_mesh.contact_tolerance_m, limit_m * _SETTLED**2)
    order = np.random.default_rng(0).permutation(len(starts.points))
    place: NarrowPlace | None = None
    first, size = 0, _FIRST_BATCH
    while first < len(order) and limit_m > max(least_m, floor_m):
        # In the order of the mesh, whose neighbors lie side by side: the tree is faster so.
        batch = starts.of(np.sort(order[first : first + size]))
        first, size = first + size, size * _BATCH_GROWTH
        found = _narrowest_of(surface, batch, limit_m, least_m, floor_m, on_boundary)
        if found is not None:
            place, limit_m = found, found.thickness_m
    return place


def _narrowest_of(
    surface: _Surface,
    starts: _Starts,
    limit_m: float,
    least_m: float,
    floor_m: float,
    on_boundary: BoundaryTest | None,
) -> NarrowPlace | None:
    """The narrowest place that is thinner than the limit and found from some of the starts."""
    lines = _free(
        surface,
        _Lines.join(
            [
                _straight(surface, starts, limit_m, least_m),
                _shrinking(surface, starts.of(starts.pointed), limit_m, least_m),
            ]
        ),
        limit_m,
        max(least_m, floor_m),
    )
    order = np.argsort(lines.length, kind="stable")
    for first in range(0, len(order), _BOUNDARY_BATCH):
        batch = lines.of(order[first : first + _BOUNDARY_BATCH])
        if on_boundary is not None:
            batch = batch.of(
                on_boundary(
                    _off_the_edge(
                        batch.start, surface.triangles[batch.start_triangle], batch.length
                    ),
                    batch.start_triangle,
                )
                & on_boundary(
                    _off_the_edge(batch.end, surface.triangles[batch.end_triangle], batch.length),
                    batch.end_triangle,
                )
            )
        for length, center in zip(batch.length.tolist(), batch.center, strict=True):
            if surface.in_metal(center):
                x, y, z = center.tolist()
                return NarrowPlace(length, (x, y, z))
    return None


_THICKNESS_DIGITS: Final = 3
_PLACE_DECIMALS: Final = 1
_MESSAGE: Final = re.compile(r"only about \S+ mm thick at \((\S+), (\S+), (\S+)\) mm")


def _coordinate_mm(coordinate_m: float) -> str:
    text = f"{m_to_mm(coordinate_m):.{_PLACE_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _place_advice(thickness_m: float, spacing_m: float, min_voxels: float) -> str:
    """The end of the message of :func:`narrow_place_warning`, after its last semicolon."""
    count = thickness_m / spacing_m
    if count < min_voxels * (1.0 - DISTANCE_FIELD_RTOL):
        return f"if that place is relevant, {PLACE_WALL_ADVICE}"
    return (
        f"the voxels are small enough for about {format_significant(count, 2)} across that place "
        f"(at least {format_significant(min_voxels)} are needed), so {PLACE_RESOLVED}"
    )


def narrow_place_warning(
    place: NarrowPlace,
    estimate_m: float,
    spacing_m: float,
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
) -> RuleWarning:
    """The warning about a place thinner than the thinnest-wall estimate allows (rule 11).

    Args:
        place: The place.
        estimate_m: The estimate that is too large there.
        spacing_m: Largest voxel edge of the grid. With ``min_voxels`` of them across the place the
            message says that the grid is fine enough, instead of asking for the thickness.
        min_voxels: Required voxels across a wall.
    """
    where = ", ".join(_coordinate_mm(x) for x in place.center_m)
    thickness_text = format_significant(m_to_mm(place.thickness_m), _THICKNESS_DIGITS)
    estimate_text = format_significant(m_to_mm(estimate_m), _THICKNESS_DIGITS)
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=NARROW_PLACE_QUANTITY,
        value=place.thickness_m,
        valid_range=ValidityRange(min=estimate_m, max=math.inf, unit="m"),
        message=(
            f"the metal is only about {thickness_text} mm thick at ({where}) mm, a narrow place "
            "found on the surface of the model and not on the voxel grid, so the thinnest-wall "
            f"estimate ({estimate_text} mm) is too large there; "
            f"{_place_advice(place.thickness_m, spacing_m, min_voxels)}"
        ),
    )


def narrow_place_warning_on(
    warning: RuleWarning, spacing_m: float, *, min_voxels: float = MIN_VOXELS_ACROSS_WALL
) -> RuleWarning:
    """A warning of :func:`narrow_place_warning` for a grid with the largest voxel edge
    ``spacing_m``, other than that of the estimate. The place and the estimate stay the same.

    Raises:
        ValueError: For a warning about another quantity or without a thickness.
    """
    if warning.quantity != NARROW_PLACE_QUANTITY or warning.value is None:
        raise ValueError(f"not a warning about a narrow place: {warning.quantity!r}")
    finding, _, _ = warning.message.rpartition("; ")
    advice = _place_advice(warning.value, spacing_m, min_voxels)
    return warning.model_copy(update={"message": f"{finding}; {advice}"})


def read_narrow_place_message(message: str) -> tuple[str, str, str] | None:
    """The coordinates in mm in a message of :func:`narrow_place_warning`; ``None`` for any other
    text. A stored warning keeps only its message and one value."""
    found = _MESSAGE.search(message)
    return None if found is None else (found[1], found[2], found[3])
