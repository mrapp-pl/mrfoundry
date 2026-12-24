"""Where the grid shows two bodies of a domain otherwise than the model does.

Every body of a :mod:`mrfoundry.mesh.material_domain` is voxelized on its own. These checks look at
the bodies together:

**Gaps between two bodies.** A gap narrower than a voxel cannot be shown. Either no layer of voxel
centers lies in it and the bodies touch on the grid, or one does and a whole layer of mold lies
between them. For a chill the difference is large (issue #2500). :func:`check_contacts` spreads
points over the surface of one body of a pair, with the density of the fill check
(:data:`~mrfoundry.mesh.fill_check.SAMPLES_PER_VOXEL_FACE`), and looks for the nearest point of the
other body. The two face each other there when the distance is less than the smallest voxel edge,
the surfaces are opposite within :data:`~mrfoundry.mesh.fill_check.OPPOSITE_FACE_ANGLE_RAD` and
neither point lies inside the other body. The area of these points is compared with the voxel faces
that the two bodies share:

* The faces are missing on more than :data:`GAP_AREA_SHARE` of the area: the grid *opened* the gap.
  Bodies that touch in the model count here too.
* Otherwise, the gap is wider than :data:`MIN_GAP_VOXELS` on more than that share: the grid
  *closed* it. Narrower gaps are not reported, because two bodies that touch on a curved face have
  such slits between their facets.

The voxel faces of an oblique or curved contact have up to ``sqrt(3)`` times its area, so there a
part of a contact can be missing without a warning. Bodies whose triangles are not consistently
oriented are not checked; they have a warning of their own.

**Bodies without contact.** A chill or a sleeve that shares no voxel face with metal, also not
through another chill or sleeve, does nothing. A riser or gating that shares none with other metal
freezes on its own.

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
    "BodyPart",
    "PairGap",
    "check_contacts",
    "metal_above",
    "second_tops",
]

GAP_AREA_SHARE: Final = 0.25
"""Share of the area where two bodies face each other from which a gap is reported. A numerical
parameter, not a physical constant."""

MIN_GAP_VOXELS: Final = 0.1
"""Width, in the smallest voxel edge, below which a closed gap is not reported. A numerical
parameter, not a physical constant."""


@dataclass(frozen=True, eq=False)
class BodyPart:
    """A body as the domain holds it.

    Attributes:
        name: Its name.
        is_metal: Whether it holds the alloy.
        needs_metal: Whether it has to touch (other) metal: every body but the casting and sand.
        triangles_m: Its triangles with the normals away from the material; ``None`` where the
            orientation is not known.
        low: Lattice cell of ``cells[0, 0, 0]``.
        cells: The cells it got.
    """

    name: str
    is_metal: bool
    needs_metal: bool
    triangles_m: NDArray[np.float64] | None
    low: NDArray[np.int64]
    cells: NDArray[np.bool_]


@dataclass(frozen=True)
class PairGap:
    """Two bodies with a gap that the grid cannot show.

    Attributes:
        names: The names of the two.
        gap_m: The middle one of the distances found (0 where they touch).
        area_m2: Area where they face each other within a voxel edge.
        shared_area_m2: Area of the voxel faces they share.
        opened: Whether the grid has mold in the gap; otherwise it closed the gap.
    """

    names: tuple[str, str]
    gap_m: float
    area_m2: float
    shared_area_m2: float
    opened: bool


def check_contacts(
    parts: Sequence[BodyPart], spacing_m: tuple[float, float, float]
) -> tuple[list[PairGap], list[str]]:
    """The gaps between bodies, and the names of the bodies without contact with metal (module
    docstring). A body with a gap that the grid opened is not listed again as one without contact.
    """
    gaps: list[PairGap] = []
    reaches_metal: set[int] = set()
    joined: list[tuple[int, int]] = []  # mold bodies that share voxel faces
    listed: set[int] = set()
    for (i, one), (j, other) in itertools.combinations(enumerate(parts), 2):
        shared_m2 = _shared_area_m2(one, other, spacing_m)
        if not (one.is_metal or other.is_metal):
            if shared_m2:
                joined.append((i, j))
            continue
        if shared_m2:
            reaches_metal |= {k for k, partner in ((i, other), (j, one)) if partner.is_metal}
        found = _facing_distances(one, other, min(spacing_m))
        if found is None:
            continue
        distance_m, area_m2 = found
        facing_m2 = area_m2 * len(distance_m)
        opened = facing_m2 - shared_m2 > GAP_AREA_SHARE * facing_m2
        wide = np.count_nonzero(distance_m > MIN_GAP_VOXELS * min(spacing_m))
        if not opened and wide <= GAP_AREA_SHARE * len(distance_m):
            continue
        if opened:
            listed |= {i, j}
        names = (one.name, other.name)
        gaps.append(PairGap(names, float(np.median(distance_m)), facing_m2, shared_m2, opened))
    for _ in parts:  # a chill behind another chill reaches the metal through it
        reaches_metal |= {k for pair in joined if reaches_metal & {*pair} for k in pair}
    metal = [k for k, part in enumerate(parts) if part.is_metal and part.cells.any()]
    alone = [
        part.name
        for k, part in enumerate(parts)
        if part.needs_metal
        and part.cells.any()
        and k not in reaches_metal | listed
        and metal != [k]
    ]
    return gaps, alone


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


def _facing_distances(
    one: BodyPart, other: BodyPart, width_m: float
) -> tuple[NDArray[np.float64], float] | None:
    """Distances where two bodies face each other within ``width_m``, and the area of each."""
    if one.triangles_m is None or other.triangles_m is None:
        return None
    if not (one.cells.any() and other.cells.any()):
        return None
    near = [
        _near(mine, theirs, width_m)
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
    mine, theirs = near if areas[0] <= areas[1] else near[::-1]
    count = math.ceil(SAMPLES_PER_VOXEL_FACE * min(areas) / width_m**2)
    points, face = _surface_samples(mine, count)
    corners = theirs.reshape(-1, 3)
    bvh = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
    distance_m, nearest = bvh.nearest(points)
    normals, facing = _unit(_cross(mine))[face], _unit(_cross(theirs))[nearest]
    height_m = np.einsum("ij,ij->i", points - theirs[nearest, 0], facing)
    limit = math.cos(OPPOSITE_FACE_ANGLE_RAD)
    contact_m = CONTACT_FRACTION * float(np.linalg.norm(np.ptp(corners, axis=0)))
    # A gap of one voxel, up to rounding, is one that the grid shows.
    close = distance_m < width_m * (1.0 - 1e-6)
    hit = close & (np.einsum("ij,ij->i", normals, facing) <= -limit)
    hit &= (distance_m <= contact_m) | (height_m >= limit * distance_m)
    if not hit.any():
        return None
    return distance_m[hit], min(areas) / count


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
