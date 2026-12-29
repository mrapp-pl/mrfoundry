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
  facets there can leave (:func:`_facet_slit_m`): between flat faces that is nothing, so every gap
  above :data:`ROUNDING_GAP_VOXELS` voxels counts.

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

from mrfoundry.geometry.material_surface import CONTACT_FRACTION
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

_CURVED_ANGLE_RAD: Final = math.radians(50.0)
"""Neighboring facets with a smaller angle between their normals can approximate a curved surface: a
cylinder of 8 facets still does. A numerical parameter."""

_SLIT_FACTOR: Final = 2.0
"""Allowance on the depth of a slit for facets of unequal width. A numerical parameter."""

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
        triangles_m: The triangles near the contact: of the body with the points, and of the other.
        rows: For each point its triangle, and the nearest one of the other body.
    """

    swapped: bool
    points: NDArray[np.float64]
    normals: NDArray[np.float64]
    distance_m: NDArray[np.float64]
    area_m2: float
    triangles_m: tuple[NDArray[np.float64], NDArray[np.float64]]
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
        bodies = (parts[j], parts[i]) if found.swapped else (parts[i], parts[j])
        slit_m = np.zeros(len(points))
        for body, near, row in zip(bodies, found.triangles_m, rows, strict=True):
            assert body.triangles_m is not None
            slit_m += _facet_slit_m(near, body.triangles_m)[row]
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
    for step in range(steps + 1):
        along = start + (stop - start) * (step / steps)
        cells = np.floor((points + along[:, None] * normals - origin) / spacing).astype(np.int64)
        here = _owner(parts, cells)
        left |= here == first
        third |= ~arrived & (here >= 0) & (here != first) & (here != last)
        between |= left & ~arrived & (here == -1)
        arrived |= left & (here == last)
    return left & arrived & ~third, between


def _owner(parts: Sequence[BodyPart], cells: NDArray[np.int64]) -> NDArray[np.int64]:
    """The body that holds each cell, or -1."""
    owner = np.full(len(cells), -1, dtype=np.int64)
    low, high = cells.min(axis=0), cells.max(axis=0)
    for k, part in enumerate(parts):
        shape = np.array(part.cells.shape)
        if np.any(part.low > high) or np.any(part.low + shape <= low):
            continue
        at = cells - part.low
        inside = np.flatnonzero(np.all((at >= 0) & (at < shape), axis=1))
        a, b, c = at[inside].T
        owner[inside[part.cells[a, b, c]]] = k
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
    near = [
        _near(mine, theirs, diagonal_m)
        for mine, theirs in (
            (one.triangles_m, other.triangles_m),
            (other.triangles_m, one.triangles_m),
        )
    ]
    if not (len(near[0]) and len(near[1])):
        return None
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
    contact_m = CONTACT_FRACTION * float(np.linalg.norm(np.ptp(corners, axis=0)))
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
        triangles_m=(mine, theirs),
        rows=(face[hit], nearest[hit].astype(np.int64)),
    )


def _facet_slit_m(near: NDArray[np.float64], body: NDArray[np.float64]) -> NDArray[np.float64]:
    """How far the curved surface that each triangle of ``near`` stands for can lie from it.

    A facet of width ``w`` across a common edge, with the angle ``a`` between its normal and that of
    the next facet, is a chord of an arc of height ``w / 2 * tan(a / 4)``. The narrower of the two
    facets counts: a flat face beside a fillet is no part of the curve. :data:`_SLIT_FACTOR` allows
    for facets of unequal width. A triangle with no such neighbor is flat: 0.

    Args:
        near: The triangles asked for, some of those of ``body``.
        body: All triangles of the body, of which the neighbors are taken.
    """
    # The neighbors can lie outside the region of the contact: a large facet under a small riser.
    # The box around ``near`` holds them, and ``near`` itself a second time.
    around = _near(body, near, 0.0)
    _, corner = np.unique(
        np.concatenate([near, around]).reshape(-1, 3), axis=0, return_inverse=True
    )
    faces = corner.reshape(-1, 3)
    _, once, triangle = np.unique(faces, axis=0, return_index=True, return_inverse=True)
    around, faces = np.concatenate([near, around])[once], faces[once]
    cross = _cross(around)
    normals, double_area = _unit(cross), np.linalg.norm(cross, axis=1)
    ends = np.stack([faces, np.roll(faces, -1, axis=1)], axis=2)
    sides = np.linalg.norm(np.roll(around, -1, axis=1) - around, axis=2)
    width_m = double_area[:, None] / np.where(sides == 0.0, np.inf, sides)
    key = np.sort(ends.reshape(-1, 2), axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    same = np.flatnonzero(np.all(key[order[1:]] == key[order[:-1]], axis=1))
    a, b = order[same], order[same + 1]
    cosine = np.einsum("ij,ij->i", normals[a // 3], normals[b // 3])
    angle = np.arccos(np.clip(cosine, -1.0, 1.0))
    height_m = 0.5 * np.minimum(width_m.ravel()[a], width_m.ravel()[b]) * np.tan(0.25 * angle)
    height_m[angle > _CURVED_ANGLE_RAD] = 0.0
    slit_m = np.zeros(len(faces))
    np.maximum.at(slit_m, a // 3, height_m)
    np.maximum.at(slit_m, b // 3, height_m)
    result: NDArray[np.float64] = _SLIT_FACTOR * slit_m[triangle.reshape(-1)[: len(near)]]
    return result


def _near(
    mine: NDArray[np.float64], theirs: NDArray[np.float64], width_m: float
) -> NDArray[np.float64]:
    """The triangles of ``mine`` within ``width_m`` of the box of ``theirs``."""
    low, high = theirs.min(axis=(0, 1)) - width_m, theirs.max(axis=(0, 1)) + width_m
    meet = (mine.min(axis=1) <= high) & (mine.max(axis=1) >= low)
    return mine[meet.all(axis=1)]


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
