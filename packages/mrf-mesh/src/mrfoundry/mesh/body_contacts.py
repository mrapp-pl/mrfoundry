"""Where the grid shows two bodies of a domain otherwise than the model does.

Every body of a :mod:`mrfoundry.mesh.material_domain` is voxelized on its own. These checks look at
the bodies together:

**Gaps between two bodies.** A gap narrower than a voxel cannot be shown. Either no layer of voxel
centers lies in it and the bodies touch on the grid, or one does and a whole layer of mold lies
between them. For a chill the difference is large (issue #2500). :func:`check_contacts` spreads
points over the surface of one body of a pair, with the density of the fill check
(:data:`~mrfoundry.mesh.fill_check.SAMPLES_PER_VOXEL_FACE`), and looks for the nearest point of the
other body. The two face each other there when the surfaces are opposite within
:data:`~mrfoundry.mesh.fill_check.OPPOSITE_FACE_ANGLE_RAD`, neither point lies inside the other body
and the distance is less than the *width of a voxel* across the gap, ``sum(|n_i| h_i)`` with the
normal ``n`` and the edges ``h``: every wider gap has voxel centers in it.

The cells on the line across each such point tell what the grid shows: from a cell of the one body
to a cell of the other. Points where a third body holds a cell on that line do not count, nor do
points where one of the two has no cell. Then the grid

* *opened* the gap where the line crosses mold. Bodies that touch in the model count here too;
* *closed* it where the line does not, and the gap is one of the model. Two bodies that touch on a
  curved face have slits between their facets, which are none. A gap wider than
  :data:`MIN_GAP_VOXELS` voxels always counts. A narrower one counts where it is wider than the
  facets there can leave (:func:`_facet_slit_m`): between flat faces that is nothing, so a gap
  above :data:`ROUNDING_GAP_VOXELS` voxels counts. A flat face counts as a facet of a curve when it
  meets one of similar size at a small angle, and a narrow gap beside it is then not reported.

The gap is reported when both together hold for more than :data:`GAP_AREA_SHARE` of the area where
the bodies face each other, and of the voxel faces they share: as the larger of the two, and as the
other one too if that alone exceeds the share. The second condition leaves out the acute notch
beside a riser that is sunk into the casting; one that is sunk by less than about three voxels can
still be reported, because the grid does not show the size of its contact.

Bodies whose triangles are not consistently oriented are not checked; they have a warning of their
own. A body that got no cells because it is too thin does not count as being in the gap.

**Bodies without contact.** A chill or a sleeve that shares no voxel face with metal, also not
through another chill or sleeve, does nothing. A riser or gating that is not connected to a casting
through metal freezes on its own.

**A second top.** One body has one open level. :func:`second_tops` finds the other tops of an open
body: connected cells of one layer with no metal above any of them. A shoulder beside a neck is not
one, because its layer goes on into the neck.

**Metal above an open level.** Liquid metal would run out of the open top. :func:`metal_above`
finds metal above the level that is connected to the open body.

The parameters are numerical; none of them is a physical constant.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.surface_mesh import contact_tolerance_m
from mrfoundry.mesh.fill_check import (
    OPPOSITE_FACE_ANGLE_RAD,
    SAMPLES_PER_VOXEL_FACE,
    _surface_samples,
)
from mrfoundry.native import TriangleBvh

__all__ = [
    "GAP_AREA_SHARE",
    "MIN_GAP_VOXELS",
    "ROUNDING_GAP_VOXELS",
    "BodyPart",
    "PairGap",
    "check_contacts",
    "metal_above",
    "second_tops",
]

GAP_AREA_SHARE: Final = 0.25
"""Share of the contact area of two bodies from which a gap is reported. A numerical parameter, not
a physical constant."""

MIN_GAP_VOXELS: Final = 0.1
"""Width, in voxels across the gap, below which a closed gap can be a slit between the facets of a
curved contact. A numerical parameter, not a physical constant."""

ROUNDING_GAP_VOXELS: Final = 0.002
"""Width, in voxels across the gap, below which a closed gap is never reported: 0.01 mm for voxels
of 5 mm. Files with coordinates rounded to 0.001 mm have such gaps between bodies that touch. A
numerical parameter, not a physical constant."""

_ROUNDED_ANGLE_RAD: Final = 0.05
"""Neighboring triangles with a smaller angle between their normals are parts of one flat facet,
where the rounding of their corners can explain the angle. A numerical parameter."""

_CURVED_ANGLE_RAD: Final = math.radians(41.0)
"""Neighboring facets with a smaller angle between their normals can stand for a curved surface: a
cylinder of 9 facets or more. It leaves out a chamfer of 45 degrees, and with it a cylinder of 8
facets. A numerical parameter."""

_CURVED_AREA_RATIO: Final = 5.0
"""Neighboring facets of one curved surface have areas within this ratio. A flat face beside a
fillet or a narrow bevel is larger. A numerical parameter."""

_MAX_LINES: Final = 50_000
"""Lines across the gap of one pair of bodies that are followed through the grid: more change the
share of the area by less than a percent."""

_STEPS_PER_VOXEL: Final = 16
"""Points per voxel on such a line."""


@dataclass(frozen=True, eq=False)
class BodyPart:
    """A body as the domain holds it.

    Attributes:
        name: Its name.
        is_metal: Whether it holds the alloy.
        is_casting: Whether it is a casting, which needs no contact.
        triangles_m: Its triangles with the normals away from the material; ``None`` where the
            orientation is not known.
        low: Lattice cell of ``cells[0, 0, 0]``.
        cells: The cells it got.
    """

    name: str
    is_metal: bool
    is_casting: bool
    triangles_m: NDArray[np.float64] | None
    low: NDArray[np.int64]
    cells: NDArray[np.bool_]


@dataclass(frozen=True, eq=False)
class _Facing:
    """Where two bodies face each other within a voxel.

    Attributes:
        swapped: Whether the points lie on the second body.
        points: The points.
        normals: The normal of the body they do not lie on, at its nearest point.
        distance_m: The distance to it.
        area_m2: The area of each point.
        rows: For each point its triangle, and the nearest one of the other body.
    """

    swapped: bool
    points: NDArray[np.float64]
    normals: NDArray[np.float64]
    distance_m: NDArray[np.float64]
    area_m2: float
    rows: tuple[NDArray[np.int64], NDArray[np.int64]]


@dataclass(frozen=True)
class PairGap:
    """Two bodies with a gap that the grid cannot show.

    Attributes:
        names: The names of the two.
        gap_m: The middle one of the distances where the grid opened, or closed, the gap; 0 where
            the bodies touch.
        area_m2: Area where it did so.
        facing_area_m2: Area where the bodies face each other within a voxel.
        opened: Whether the grid has mold in the gap; otherwise it closed the gap.
    """

    names: tuple[str, str]
    gap_m: float
    area_m2: float
    facing_area_m2: float
    opened: bool


def check_contacts(
    parts: Sequence[BodyPart],
    origin_m: tuple[float, float, float],
    spacing_m: tuple[float, float, float],
) -> tuple[list[PairGap], list[str]]:
    """The gaps between bodies, and the names of the bodies without contact with metal (module
    docstring). A body is not listed again as one without contact if the grid opened its gap to
    metal (chill, sleeve) or to a body that has contact.

    ``origin_m`` is the corner of the lattice cell (0, 0, 0).
    """
    gaps: list[PairGap] = []
    joined: list[tuple[int, int]] = []  # pairs that share voxel faces
    opened: list[tuple[int, int]] = []  # pairs with a gap that the grid opened
    lattice = np.array(origin_m), np.array(spacing_m)
    for i, j in itertools.combinations(range(len(parts)), 2):
        one, other = parts[i], parts[j]
        shared_m2 = _shared_area_m2(one, other, spacing_m)
        if shared_m2:
            joined.append((i, j))
        if not (one.is_metal or other.is_metal):
            continue
        for gap in _pair_gaps(parts, i, j, shared_m2, lattice):
            gaps.append(gap)
            if gap.opened:
                opened.append((i, j))
    alone = _without_metal(parts, joined)
    explained = {
        k
        for pair in opened
        for k, partner in (pair, pair[::-1])
        if (
            (partner not in alone and parts[partner].is_metal)
            if parts[k].is_metal
            else (partner not in alone or parts[partner].is_metal)
        )
    }
    return gaps, [parts[k].name for k in alone if k not in explained]


def _without_metal(parts: Sequence[BodyPart], joined: Sequence[tuple[int, int]]) -> list[int]:
    """The bodies that do not reach a casting (metal) or metal (chill, sleeve)."""
    metal = [k for k, part in enumerate(parts) if part.is_metal and part.cells.any()]
    castings = {k for k in metal if parts[k].is_casting}
    # Without a casting the first metal body stands for it.
    fed = _reached(castings or set(metal[:1]), [p for p in joined if {*p} <= set(metal)])
    cooled = _reached(set(metal), joined)
    return [
        k
        for k, part in enumerate(parts)
        if part.cells.any() and k not in (fed if part.is_metal else cooled)
    ]


def _reached(start: set[int], pairs: Sequence[tuple[int, int]]) -> set[int]:
    reached = set(start)
    while True:
        more = {k for pair in pairs if reached & {*pair} for k in pair} - reached
        if not more:
            return reached
        reached |= more


def _pair_gaps(
    parts: Sequence[BodyPart],
    i: int,
    j: int,
    shared_m2: float,
    lattice: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> list[PairGap]:
    spacing = lattice[1]
    found = _facing(parts[i], parts[j], spacing)
    if found is None:
        return []
    points, normals, distance_m = found.points, found.normals, found.distance_m
    area_m2, rows = found.area_m2, found.rows
    if len(points) > _MAX_LINES:
        every = np.linspace(0, len(points) - 1, _MAX_LINES).astype(np.int64)
        area_m2 *= len(points) / _MAX_LINES
        points, normals, distance_m = points[every], normals[every], distance_m[every]
        rows = rows[0][every], rows[1][every]
    # From the point on the one body along the normal of the other one, which points to it.
    ends = (j, i) if found.swapped else (i, j)
    counts, mold = _across(parts, ends, points, normals, distance_m, lattice)
    if not counts.any():
        return []
    facing_m2 = area_m2 * int(np.count_nonzero(counts))
    across_m = np.abs(normals) @ spacing
    wide = distance_m > MIN_GAP_VOXELS * across_m
    narrow = ~wide & (distance_m > ROUNDING_GAP_VOXELS * across_m) & counts & ~mold
    if narrow.any():
        slit_m = np.zeros(len(points))
        for k, row in zip(ends, rows, strict=True):
            triangles_m = parts[k].triangles_m
            assert triangles_m is not None
            slit_m += _facet_slit_m(triangles_m, ROUNDING_GAP_VOXELS * float(spacing.min()))[row]
        wide |= narrow & (distance_m > slit_m)
    names = (parts[i].name, parts[j].name)
    kinds: list[tuple[float, bool, NDArray[np.bool_]]] = [
        (area_m2 * int(np.count_nonzero(where)), opened, where)
        for opened, where in ((True, counts & mold), (False, counts & ~mold & wide))
    ]
    limit_m2 = GAP_AREA_SHARE * max(facing_m2, shared_m2)
    if sum(gap_area_m2 for gap_area_m2, _, _ in kinds) <= limit_m2:
        return []
    largest_m2 = max(gap_area_m2 for gap_area_m2, _, _ in kinds)
    return [
        PairGap(names, float(np.median(distance_m[where])), gap_area_m2, facing_m2, opened)
        for gap_area_m2, opened, where in kinds
        if gap_area_m2 > limit_m2 or gap_area_m2 == largest_m2
    ]


def _across(
    parts: Sequence[BodyPart],
    ends: tuple[int, int],
    points: NDArray[np.float64],
    normals: NDArray[np.float64],
    distance_m: NDArray[np.float64],
    lattice: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    """Follow the lines across a gap through the grid.

    Args:
        parts: All bodies.
        ends: The body the points lie on, and the other one.
        points: Points on the first body.
        normals: The normal of the other body there, towards the points.
        distance_m: The distance to the other body.
        lattice: Origin and spacing of the cells.

    Returns:
        Which lines go from the one body to the other without a third one, and which cross mold.
    """
    origin, spacing = lattice
    # A cell whose center lies in a body holds every point at least half a voxel deep in it.
    deep = 0.51 * (np.abs(normals) @ spacing)
    start, stop = deep, -(distance_m + deep)
    steps = math.ceil(_STEPS_PER_VOXEL * float((start - stop).max() / spacing.min()))
    left = np.zeros(len(points), dtype=bool)
    arrived = np.zeros(len(points), dtype=bool)
    third = np.zeros(len(points), dtype=bool)
    between = np.zeros(len(points), dtype=bool)
    first, last = ends
    # The lines are straight: only the bodies near the box of their ends can hold a cell of them.
    # The spare cell is for the rounding of the points between.
    both = np.concatenate([points + along[:, None] * normals for along in (start, stop)])
    ends_at = np.floor((both - origin) / spacing).astype(np.int64)
    near = _meeting(parts, ends_at.min(axis=0) - 1, ends_at.max(axis=0) + 1)
    for step in range(steps + 1):
        along = start + (stop - start) * (step / steps)
        cells = np.floor((points + along[:, None] * normals - origin) / spacing).astype(np.int64)
        here = _owner(parts, near, cells)
        left |= here == first
        third |= ~arrived & (here >= 0) & (here != first) & (here != last)
        between |= left & ~arrived & (here == -1)
        arrived |= left & (here == last)
    return left & arrived & ~third, between


def _meeting(
    parts: Sequence[BodyPart], low: NDArray[np.int64], high: NDArray[np.int64]
) -> list[int]:
    """The bodies whose box meets the box of cells from ``low`` to ``high``, both included."""
    return [
        k
        for k, part in enumerate(parts)
        if np.all(part.low <= high) and np.all(part.low + part.cells.shape > low)
    ]


def _owner(
    parts: Sequence[BodyPart], near: Sequence[int], cells: NDArray[np.int64]
) -> NDArray[np.int64]:
    """The body among those with the numbers ``near`` that holds each cell, or -1."""
    owner = np.full(len(cells), -1, dtype=np.int64)
    for k in _meeting([parts[n] for n in near], cells.min(axis=0), cells.max(axis=0)):
        part = parts[near[k]]
        at = cells - part.low
        inside = np.flatnonzero(np.all((at >= 0) & (at < part.cells.shape), axis=1))
        a, b, c = at[inside].T
        owner[inside[part.cells[a, b, c]]] = near[k]
    return owner


def _shared_area_m2(one: BodyPart, other: BodyPart, spacing_m: tuple[float, float, float]) -> float:
    """Area of the voxel faces between the cells of two bodies."""
    total = 0.0
    for axis in range(3):
        face_m2 = math.prod(h for a, h in enumerate(spacing_m) if a != axis)
        for step in (-1, 1):
            low = one.low.copy()
            low[axis] += step
            start = np.maximum(low, other.low)
            stop = np.minimum(low + one.cells.shape, other.low + other.cells.shape)
            if np.any(stop <= start):
                continue
            a, b = (
                cells[
                    tuple(slice(int(p), int(q)) for p, q in zip(start - at, stop - at, strict=True))
                ]
                for cells, at in ((one.cells, low), (other.cells, other.low))
            )
            total += face_m2 * int(np.count_nonzero(a & b))
    return total


def _facing(one: BodyPart, other: BodyPart, spacing: NDArray[np.float64]) -> _Facing | None:
    """Where two bodies face each other within a voxel; ``None`` if they do not."""
    if one.triangles_m is None or other.triangles_m is None:
        return None
    if not (one.cells.any() and other.cells.any()):
        return None
    diagonal_m = float(np.linalg.norm(spacing))
    near_rows = [
        np.flatnonzero(_near(mine, theirs, diagonal_m))
        for mine, theirs in (
            (one.triangles_m, other.triangles_m),
            (other.triangles_m, one.triangles_m),
        )
    ]
    if not (len(near_rows[0]) and len(near_rows[1])):
        return None
    near = [one.triangles_m[near_rows[0]], other.triangles_m[near_rows[1]]]
    areas = [0.5 * float(np.linalg.norm(_cross(t), axis=1).sum()) for t in near]
    if min(areas) <= 0.0:
        return None
    # The points lie on the smaller one: a chill, not the casting.
    swapped = areas[1] < areas[0]
    mine, theirs = near[::-1] if swapped else near
    count = math.ceil(SAMPLES_PER_VOXEL_FACE * min(areas) / float(spacing.min()) ** 2)
    points, face = _surface_samples(mine, count)
    corners = theirs.reshape(-1, 3)
    bvh = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
    distance_m, nearest = bvh.nearest(points)
    normals, facing = _unit(_cross(mine))[face], _unit(_cross(theirs))[nearest]
    height_m = np.einsum("ij,ij->i", points - theirs[nearest, 0], facing)
    limit = math.cos(OPPOSITE_FACE_ANGLE_RAD)
    contact_m = contact_tolerance_m(corners)
    # A gap of one voxel, up to rounding, is one that the grid shows.
    hit = distance_m < (np.abs(facing) @ spacing) * (1.0 - 1e-6)
    hit &= np.einsum("ij,ij->i", normals, facing) <= -limit
    hit &= (distance_m <= contact_m) | (height_m >= limit * distance_m)
    if not hit.any():
        return None
    # Below the contact tolerance the distance is rounding.
    distance_m = np.where(distance_m <= contact_m, 0.0, distance_m)
    return _Facing(
        swapped=swapped,
        points=points[hit],
        normals=facing[hit],
        distance_m=distance_m[hit],
        area_m2=min(areas) / count,
        rows=(near_rows[swapped][face[hit]], near_rows[not swapped][nearest[hit]]),
    )


def _facet_slit_m(triangles_m: NDArray[np.float64], rounding_m: float) -> NDArray[np.float64]:
    """How far the curved surface that each triangle of a body stands for can lie from it.

    Triangles in one plane, up to a rounding of the corners by ``rounding_m``, are first put
    together to a facet, and slivers no deeper than that to the facet across their longest side.
    Two facets stand for a curved surface when the angle ``a`` between them is below
    :data:`_CURVED_ANGLE_RAD` and their areas ``A`` and ``B`` are within
    :data:`_CURVED_AREA_RATIO`. With the length ``l`` of their common edge, the width of the first
    is at most ``w = 2 A / l`` (a triangle; a strip is half as wide). It is the chord of an arc of
    ``2 a A / (A + B)``, whose height is ``w / 2 * tan(arc / 4)``. A facet without such a neighbor
    is flat: 0. So is a wide facet of a curve between two that are narrower by more than the ratio.

    Staying silent beside every curved facet would need no width and no arc, but it would hide the
    real gaps there: around a round neck, or under a chill on a crowned face.
    """
    from scipy import sparse  # heavy: keep it off the import path of the CLI

    count = len(triangles_m)
    # Adding 0 makes -0 equal to 0 for the comparison by bytes.
    corners = np.ascontiguousarray(triangles_m.reshape(-1, 3) + 0.0)
    _, corner = np.unique(corners.view(np.dtype((np.void, 24))).ravel(), return_inverse=True)
    faces = corner.reshape(-1, 3).astype(np.int64)
    cross = _cross(triangles_m)
    normals, double_area = _unit(cross), np.linalg.norm(cross, axis=1)
    sides_m = np.linalg.norm(np.roll(triangles_m, -1, axis=1) - triangles_m, axis=2)
    longest = np.argmax(sides_m, axis=1)
    contact_m = contact_tolerance_m(corners)
    longest_m = sides_m.max(axis=1)
    height_m = double_area / np.where(longest_m == 0.0, 1.0, longest_m)
    sliver = height_m <= max(contact_m, rounding_m)

    # Pairs of triangles that share an edge.
    ends = np.sort(np.stack([faces, np.roll(faces, -1, axis=1)], axis=2).reshape(-1, 2), axis=1)
    key = ends[:, 0] * (int(faces.max()) + 1) + ends[:, 1]
    order = np.argsort(key, kind="stable")
    same = np.flatnonzero(key[order[1:]] == key[order[:-1]])
    a, b = order[same], order[same + 1]
    one, other, length_m = a // 3, b // 3, sides_m.ravel()[a]

    in_plane = np.einsum("ij,ij->i", normals[one], normals[other])
    between = np.arccos(np.clip(in_plane, -1.0, 1.0))
    # Rounding tilts each of the two by up to its depth over its height. This can also join a curve
    # of large radius cut into layers thinner than about 0.4 mm: its slits are then reported.
    joined = (between <= _ROUNDED_ANGLE_RAD) & (
        between * np.minimum(height_m[one], height_m[other]) <= 2.0 * rounding_m
    )
    joined &= ~(sliver[one] | sliver[other])
    joined |= sliver[one] & (longest[one] == a % 3)
    joined |= sliver[other] & (longest[other] == b % 3)
    graph = sparse.coo_array(
        (np.ones(np.count_nonzero(joined)), (one[joined], other[joined])), shape=(count, count)
    )
    facets, facet = sparse.csgraph.connected_components(graph, directed=False)
    normal = np.column_stack([np.bincount(facet, cross[:, k], facets) for k in range(3)])
    area_m2 = 0.5 * np.linalg.norm(normal, axis=1)
    normal = _unit(normal)

    # Pairs of facets, with the length of their common edge.
    low = np.minimum(facet[one], facet[other]).astype(np.int64)
    high = np.maximum(facet[one], facet[other]).astype(np.int64)
    apart = low != high
    pairs, pair = np.unique(low[apart] * facets + high[apart], return_inverse=True)
    edge_m = np.bincount(pair, length_m[apart], len(pairs))
    low, high = pairs // facets, pairs % facets
    angle = np.arccos(np.clip(np.einsum("ij,ij->i", normal[low], normal[high]), -1.0, 1.0))
    small, large = np.minimum(area_m2[low], area_m2[high]), np.maximum(area_m2[low], area_m2[high])
    curved = (angle < _CURVED_ANGLE_RAD) & (large <= _CURVED_AREA_RATIO * small) & (edge_m > 0.0)
    low, high, angle, edge_m = low[curved], high[curved], angle[curved], edge_m[curved]
    slit_m = np.zeros(facets)
    for mine, theirs in ((low, high), (high, low)):
        arc = 2.0 * angle * area_m2[mine] / (area_m2[mine] + area_m2[theirs])
        np.maximum.at(slit_m, mine, area_m2[mine] / edge_m * np.tan(0.25 * arc))
    result: NDArray[np.float64] = slit_m[facet]
    return result


def _near(
    mine: NDArray[np.float64], theirs: NDArray[np.float64], width_m: float
) -> NDArray[np.bool_]:
    """Which triangles of ``mine`` lie within ``width_m`` of the box of ``theirs``."""
    low, high = theirs.min(axis=(0, 1)) - width_m, theirs.max(axis=(0, 1)) + width_m
    meet = (mine.min(axis=1) <= high) & (mine.max(axis=1) >= low)
    near: NDArray[np.bool_] = meet.all(axis=1)
    return near


def _cross(triangles_m: NDArray[np.float64]) -> NDArray[np.float64]:
    a = triangles_m[:, 0]
    return np.cross(triangles_m[:, 1] - a, triangles_m[:, 2] - a)


def _unit(vectors: NDArray[np.float64]) -> NDArray[np.float64]:
    lengths = np.linalg.norm(vectors, axis=1)
    unit: NDArray[np.float64] = vectors / np.where(lengths == 0.0, 1.0, lengths)[:, None]
    return unit


def second_tops(
    cells: NDArray[np.bool_], metal_after: NDArray[np.bool_], axis: int, upwards: bool
) -> list[tuple[int, int]]:
    """The tops of a body below its highest layer (module docstring).

    Args:
        cells: The cells of the body, in its box.
        metal_after: Which of the cells of that box have metal in the next cell upwards.
        axis: The axis of the open top.
        upwards: Whether up is the positive direction.

    Returns:
        For each: the number of layers it lies below the highest one, and its cells.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the CLI

    up = np.moveaxis(cells, axis, 0)
    after = np.moveaxis(metal_after, axis, 0)
    if upwards:
        up, after = up[::-1], after[::-1]
    found: list[tuple[int, int]] = []
    for depth in range(1, up.shape[0]):
        layer = up[depth]
        if not np.any(layer & ~after[depth]):
            continue
        labels, count = ndimage.label(layer, structure=np.ones((3, 3), dtype=int))
        sizes = np.bincount(labels.ravel(), minlength=count + 1)
        goes_on = np.bincount(labels[after[depth]], minlength=count + 1)
        found += [(depth, int(sizes[k])) for k in range(1, count + 1) if not goes_on[k]]
    return found


def metal_above(
    metal: NDArray[np.bool_], seed: Iterable[int], axis: int, upwards: bool, level: int
) -> int:
    """Layers that connected metal reaches above an open top.

    Args:
        metal: The metal cells of the domain.
        seed: A cell of the open top.
        axis: The axis of the open top.
        upwards: Whether up is the positive direction.
        level: Index of the layer of the open top along the axis.
    """
    from scipy import ndimage

    beyond = slice(level + 1, None) if upwards else slice(None, level)
    if not metal[tuple(beyond if a == axis else slice(None) for a in range(3))].any():
        return 0
    labels, _ = ndimage.label(metal)
    connected = labels == labels[tuple(seed)]
    used = np.flatnonzero(connected.any(axis=tuple({0, 1, 2} - {axis})))
    return int(used[-1]) - level if upwards else level - int(used[0])
