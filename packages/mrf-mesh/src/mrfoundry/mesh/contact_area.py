"""Local ratio of the metal surface to its staircase of voxel faces (issue #2408).

The voxel faces between metal and mold have more area than an oblique or curved surface
(:mod:`mrfoundry.mesh.material_domain`, "Voxel interface and surface"). A contact resistance on
every voxel face then lets too much heat pass. This module gives each of these faces a factor for
its contact conductance.

The factor
----------

A flat piece of surface with the unit normal ``n`` and the area ``A`` is shown by voxel faces with
the area ``A * L``, ``L = |n_x| + |n_y| + |n_z|``, whatever the voxel size. The factor of a voxel
face compares the two for the surface around it::

    factor = sum of w * A / sum of w * A * L

over the surface towards the mold near the face, near pieces weighted more. ``L`` lies between 1
(along the grid) and ``sqrt(3)``, so the factor lies between ``1 / sqrt(3)`` and 1: the correction
never makes a contact better than the material data say.

**A wall along the grid keeps the factor 1 exactly**, since both sums are the same numbers, unless
an oblique or curved surface lies within the neighborhood.

The sums
--------

The surface is sampled as in :mod:`mrfoundry.mesh.surface_attribution`, with the same rules for
bodies that overlap or touch, and each sample adds ``A`` and ``A * L`` to its cell. A sample counts
only where the cell half a voxel outside it belongs to the domain: not at an open top, and not at a
side where the model is cut. It does not count either where that cell and the one a whole voxel
outside are metal: two bodies that touch at a round joint leave slits between their triangles, and
these are no surface towards the mold. The two fields are smoothed along x, y and z with the weights
:data:`WEIGHTS`. A voxel face takes the sum of its two cells.

At a cut side the fields are mirrored, so that the faces of half a model get the factors of the
whole one.

Memory
------

Only the cells with surface in them are kept, and the faces with a factor below 1. The smoothing
works on about ``_SLAB_CELLS`` cells at a time.
"""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.surface_attribution import (
    _CHUNK,
    SURFACE_SAMPLES_PER_VOXEL_EDGE,
    _Bodies,
    _SurfaceSamples,
)

__all__ = [
    "ALONG_GRID_TOLERANCE",
    "CONTACT_AREA_VERSION",
    "WEIGHTS",
    "ContactAreaFactors",
    "contact_area_factors",
]

CONTACT_AREA_VERSION: Final = "1"
"""Version of the method. Bump it whenever the same input would give other factors."""

WEIGHTS: Final = (1.0, 4.0, 6.0, 4.0, 1.0)
"""Weights of the smoothing along each axis, by the distance in cells: the binomial ones, with a
standard deviation of 1 voxel. A numerical choice, not a physical value (measured in #2408)."""

ALONG_GRID_TOLERANCE: Final = 1e-5
"""A triangle with ``L - 1`` up to this counts as along the grid: it is the rounding of a model file
in single precision, not a slope. A software parameter."""

_SLAB_CELLS: Final = 2_000_000
"""Cells smoothed at a time. It changes the memory only, never a result."""

_REACH: Final = len(WEIGHTS) // 2


@dataclass(frozen=True, eq=False)
class ContactAreaFactors:
    """The factors of the contact conductance that differ from 1.

    Attributes:
        shape: cells of the domain along x, y and z.
        cells: for the faces across x, y and z the flat index, in the domain, of the cell on the
            lower side of the face; ascending.
        factors: the factor of each of these faces, above 0 and below 1.
    """

    shape: tuple[int, int, int]
    cells: tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]
    factors: tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]

    def __post_init__(self) -> None:
        count = math.prod(self.shape)
        for cells, factors in zip(self.cells, self.factors, strict=True):
            if cells.ndim != 1 or cells.shape != factors.shape:
                raise ValueError("every face needs one cell and one factor")
            if len(cells) and (cells[0] < 0 or cells[-1] >= count or np.any(np.diff(cells) <= 0)):
                raise ValueError("the cells of the faces must be ascending and in the domain")
            if not np.all((factors > 0.0) & (factors <= 1.0)):
                raise ValueError("a contact area factor must be above 0 and at most 1")
            cells.flags.writeable = False
            factors.flags.writeable = False

    def of_planes(self, begin: int, end: int) -> ContactAreaFactors:
        """The factors of the planes from ``begin`` to ``end`` - 1 along x, for a grid of these
        planes alone: without the faces across the two cuts."""
        _, height, depth = self.shape
        plane = height * depth
        low, high = begin * plane, end * plane
        cells, factors = [], []
        for axis in range(3):
            # A face belongs to the cell on its lower side, so one across x needs the next plane.
            last = high - plane if axis == 0 else high
            first, stop = np.searchsorted(self.cells[axis], [low, last])
            cells.append(self.cells[axis][first:stop] - low)
            factors.append(self.factors[axis][first:stop])
        (cx, cy, cz), (fx, fy, fz) = cells, factors
        return ContactAreaFactors((end - begin, height, depth), (cx, cy, cz), (fx, fy, fz))

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable summary."""
        return {
            "version": CONTACT_AREA_VERSION,
            "faces": sum(len(cells) for cells in self.cells),
            "smallest_factor": min(
                (float(factors.min()) for factors in self.factors if len(factors)), default=1.0
            ),
        }


def contact_area_factors(
    ids: NDArray[np.uint8],
    metal_ids: Collection[int],
    origin_m: ArrayLike,
    spacing_m: ArrayLike,
    surface: SurfaceMesh,
    *,
    mirrored: Collection[tuple[int, bool]] = (),
    deflection_m: float = 0.0,
) -> ContactAreaFactors:
    """The factors of the faces between metal and mold (module docstring).

    Args:
        ids: material ID of every cell, 0 outside the domain.
        metal_ids: the IDs that are metal.
        origin_m: lower corner of the cells.
        spacing_m: cell widths.
        surface: the closed surface of all metal bodies, consistently oriented.
        mirrored: the sides ``(axis, at the maximum)`` where the model is cut.
        deflection_m: as for :func:`~mrfoundry.mesh.surface_attribution.attribute_surface`.
    """
    shape = (ids.shape[0], ids.shape[1], ids.shape[2])
    is_metal = np.zeros(256, dtype=bool)
    is_metal[list(metal_ids)] = True
    cells, areas = _surface_in_cells(
        ids, is_metal, np.asarray(origin_m), np.asarray(spacing_m), surface, deflection_m
    )
    for axis, at_maximum in mirrored:
        distance = shape[axis] - 1 - cells[:, axis] if at_maximum else cells[:, axis]
        near = distance < _REACH
        copies = cells[near]
        copies[:, axis] = shape[axis] + distance[near] if at_maximum else -1 - distance[near]
        cells, areas = np.concatenate([cells, copies]), np.concatenate([areas, areas[near]])
    found: list[list[tuple[NDArray[np.int64], NDArray[np.float64]]]] = [[], [], []]
    if len(cells):
        order = np.argsort(cells[:, 0], kind="stable")
        cells, areas = cells[order], areas[order]
        low = np.maximum(cells.min(axis=0) - _REACH, 0)
        high = np.minimum(cells.max(axis=0) + _REACH + 1, shape)
        planes = max(1, _SLAB_CELLS // int(np.prod(high[1:] - low[1:])))
        for start in range(int(low[0]), int(high[0]), planes):
            first = np.array([start, low[1], low[2]])
            last = np.array([min(start + planes, int(high[0])), high[1], high[2]])
            _add_slab(found, ids, is_metal, cells, areas, first, last)
    joined = [
        (
            np.concatenate([np.zeros(0, dtype=np.int64), *(cells for cells, _ in parts)]),
            np.concatenate([np.zeros(0), *(factors for _, factors in parts)]),
        )
        for parts in found
    ]
    (x, fx), (y, fy), (z, fz) = joined
    return ContactAreaFactors(shape, (x, y, z), (fx, fy, fz))


def _surface_in_cells(
    ids: NDArray[np.uint8],
    is_metal: NDArray[np.bool_],
    origin_m: NDArray[np.float64],
    spacing_m: NDArray[np.float64],
    surface: SurfaceMesh,
    deflection_m: float,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """The cells with surface towards the mold, and ``A`` and ``A * L`` in each."""
    bodies, _ = _Bodies.of(surface, deflection_m)
    if bodies is None:
        triangles = np.asarray(surface.triangles_m, dtype=np.float64)
        normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        np.divide(normals, lengths, out=normals, where=lengths > 0.0)
    else:
        # The triangles that second_copy numbers, with the normals of those they are cut from.
        triangles, normals = bodies.sampled, bodies.normals[bodies.sampled_part_of]
    ratio = np.abs(normals).sum(axis=1)
    ratio[ratio <= 1.0 + ALONG_GRID_TOLERANCE] = 1.0
    shape = np.asarray(ids.shape)
    flat = np.zeros(0, dtype=np.int64)
    sums = np.zeros((0, 2), dtype=np.float64)
    samples = _SurfaceSamples.of(triangles, float(spacing_m.min()) / SURFACE_SAMPLES_PER_VOXEL_EDGE)
    for block in samples.blocks(_CHUNK):
        steps = (block.points - origin_m) / spacing_m
        # Half a voxel beyond the surface, on its outer side.
        beyond = np.floor(steps + 0.5 * normals[block.face])
        kept = np.flatnonzero(np.all((beyond >= 0) & (beyond < shape), axis=1))
        there = ids[tuple(beyond[kept].astype(np.int64).T)]
        # A whole voxel outside a flat wall no cell is metal, so its staircase loses no sample.
        further = np.floor(steps[kept] + normals[block.face[kept]]).astype(np.int64)
        further = ids[tuple(np.clip(further, 0, shape - 1).T)]
        kept = kept[(there != 0) & ~(is_metal[there] & is_metal[further])]
        if bodies is not None:
            kept = kept[~bodies.second_copy(block.points[kept], block.face[kept])]
        # The cell half a voxel into the metal: across the surface it does not depend on the
        # rounding of a point on the border of two cells.
        inner = np.floor(steps[kept] - 0.5 * normals[block.face[kept]]).astype(np.int64)
        inner = np.clip(inner, 0, shape - 1)
        here, position = np.unique(
            np.ravel_multi_index(tuple(inner.T), ids.shape), return_inverse=True
        )
        area = block.weights[kept]
        partial = np.column_stack(
            [
                np.bincount(position, weights=area, minlength=len(here)),
                np.bincount(position, weights=area * ratio[block.face[kept]], minlength=len(here)),
            ]
        )
        both, position = np.unique(np.concatenate([flat, here]), return_inverse=True)
        total = np.zeros((len(both), 2), dtype=np.float64)
        total[position[: len(flat)]] = sums
        total[position[len(flat) :]] += partial
        flat, sums = both, total
    return np.stack(np.unravel_index(flat, ids.shape), axis=1).astype(np.int64), sums


def _add_slab(
    found: list[list[tuple[NDArray[np.int64], NDArray[np.float64]]]],
    ids: NDArray[np.uint8],
    is_metal: NDArray[np.bool_],
    cells: NDArray[np.int64],
    areas: NDArray[np.float64],
    first: NDArray[np.int64],
    last: NDArray[np.int64],
) -> None:
    """Add the faces with a factor below 1 on the upper side of the cells from ``first`` to
    ``last`` (excluded). ``cells`` are in the order of x."""
    # One more layer for the cells beyond these faces.
    stop = np.minimum(last + 1, ids.shape)
    near = ids[tuple(slice(int(a), int(b)) for a, b in zip(first, stop, strict=True))]
    metal, mold = is_metal[near], (near != 0) & ~is_metal[near]
    faces = []
    for axis in range(3):
        lower = tuple(
            slice(0, min(int(last[a] - first[a]), near.shape[a] - (a == axis))) for a in range(3)
        )
        upper = tuple(
            slice(1, part.stop + 1) if a == axis else part for a, part in enumerate(lower)
        )
        faces.append(np.nonzero((metal[lower] & mold[upper]) | (mold[lower] & metal[upper])))
    if not any(len(at[0]) for at in faces):
        return
    begin, end = np.searchsorted(cells[:, 0], [first[0] - _REACH, stop[0] + _REACH])
    at = tuple((cells[begin:end] - (first - _REACH)).T)
    inside = np.all(
        [(i >= 0) & (i < n + 2 * _REACH) for i, n in zip(at, near.shape, strict=True)], axis=0
    )
    at = tuple(i[inside] for i in at)
    smoothed = []
    for part in areas[begin:end][inside].T:
        field = np.zeros([n + 2 * _REACH for n in near.shape], dtype=np.float64)
        field[at] = part
        smoothed.append(_smoothed(field))
    shown, stepped = smoothed
    for axis, here in enumerate(faces):
        beside = tuple(index + (a == axis) for a, index in enumerate(here))
        area = shown[here] + shown[beside]
        steps = stepped[here] + stepped[beside]
        below = steps > area
        lower_cell = tuple(index[below] + int(n) for index, n in zip(here, first, strict=True))
        found[axis].append(
            (
                np.ravel_multi_index(lower_cell, ids.shape).astype(np.int64),
                area[below] / steps[below],
            )
        )


def _smoothed(field: NDArray[np.float64]) -> NDArray[np.float64]:
    """``field`` smoothed along the three axes, without its ``_REACH`` outer layers."""
    for axis in range(3):
        layers = field.shape[axis] - 2 * _REACH
        total = np.zeros([layers if a == axis else n for a, n in enumerate(field.shape)])
        for offset, weight in enumerate(WEIGHTS):
            part = tuple(
                slice(offset, offset + layers) if a == axis else slice(None) for a in range(3)
            )
            total += weight * field[part]
        field = total
    return field
