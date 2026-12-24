"""Local ratio of the casting surface to its voxel faces (prototype for issue #2408).

The voxel faces between metal and mold form a staircase whose area is larger than an oblique
or curved surface (:mod:`mrfoundry.mesh.material_domain`, "Voxel interface and surface"). A
contact resistance on every voxel face then lets too much heat pass. This module gives each of
these faces a factor for its contact conductance::

    factor = sum of A_s * w(|x_s - x_f|) / sum of A_g * w(|x_g - x_f|)

``x_f`` is the center of the face. The upper sum runs over sample points ``s`` of the surface
towards the mold with the area ``A_s`` they stand for, the lower one over the voxel faces ``g``
between metal and mold, both within the radius ``r`` with the weight ``w(d) = 1 - (d / r)**2``.

A flat surface with the unit normal ``n`` has ``|n_x| + |n_y| + |n_z|`` times its area in voxel
faces, which lies between 1 and ``sqrt(3)``. Its factor therefore lies between ``1 / sqrt(3)``
and 1. A value outside comes from an edge, from the discrete sums or from a part the grid does
not resolve, and the factor is limited to this range. So the correction never makes the contact
better than the material data say.

Surface that does not face the mold gets no share: where metal bodies touch each other, and
where the domain ends at the metal, for example at a symmetry plane. A surface point counts as
the latter when the point half a voxel outside it lies beyond the domain.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.material_domain import MaterialDomain
from mrfoundry.mesh.surface_attribution import (
    SURFACE_SAMPLES_PER_VOXEL_EDGE,
    _MaterialBoundary,
    _SurfaceSamples,
    _TestedGroups,
)

__all__ = ["CONTACT_AREA_RADIUS_VOXELS", "ContactAreaFactors", "contact_area_factors"]

type FloatArray = NDArray[np.float64]

CONTACT_AREA_RADIUS_VOXELS: Final = 2.5
"""Radius of the neighborhood of a face, in longest voxel edges: a numerical choice, not a
physical value (measured in issue #2408)."""

LOWEST_FACTOR: Final = 1.0 / math.sqrt(3.0)
"""Derived: the factor of a flat surface equally inclined to all three axes."""

PARTS_PER_VOXEL_EDGE: Final = 2
"""Into how many parts per voxel edge the surface and the voxel faces are cut for the sums: a
numerical choice."""

_SAMPLE_BLOCK: Final = 200_000
_FACE_BLOCK: Final = 20_000
"""Block sizes that bound the memory; they do not change the result beyond rounding."""


@dataclass(frozen=True, eq=False)
class ContactAreaFactors:
    """Factor of the contact conductance of every face between two cells.

    Attributes:
        by_axis: per axis an array with one value per face between two cells along that axis;
            1 on every face that is not between metal and mold.
        radius_m: radius of the neighborhood.
        limited: whether the factors are limited to the range of a flat surface.
        surface_area_m2: surface towards the mold.
        voxel_area_m2: voxel faces between metal and mold.
        corrected_area_m2: the same faces, each times its factor.
    """

    by_axis: tuple[FloatArray, FloatArray, FloatArray]
    radius_m: float
    limited: bool
    surface_area_m2: float
    voxel_area_m2: float
    corrected_area_m2: float

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record."""
        return {
            "radius_m": self.radius_m,
            "limited": self.limited,
            "surface_area_m2": self.surface_area_m2,
            "voxel_area_m2": self.voxel_area_m2,
            "corrected_area_m2": self.corrected_area_m2,
        }


def contact_area_factors(
    domain: MaterialDomain,
    metal_surfaces: Sequence[SurfaceMesh],
    *,
    radius_voxels: float = CONTACT_AREA_RADIUS_VOXELS,
    limited: bool = True,
) -> ContactAreaFactors:
    """The factors of all faces of ``domain`` (module docstring).

    Args:
        domain: the cells.
        metal_surfaces: the closed surface of every metal body of the domain, with normals
            that point out of the metal.
        radius_voxels: radius of the neighborhood in longest voxel edges, at least 1.
        limited: ``False`` leaves the factors as the sums give them.
    """
    if not (math.isfinite(radius_voxels) and radius_voxels >= 1.0):
        raise ValueError(f"radius_voxels must be at least 1, not {radius_voxels}")
    spacing = np.asarray(domain.spacing_m)
    radius_m = float(radius_voxels * spacing.max())
    points, areas = _surface_towards_mold(domain, metal_surfaces)

    metal = np.isin(domain.material_ids, domain.table.metal_ids)
    mold = np.isin(domain.material_ids, domain.table.mold_ids)
    n = PARTS_PER_VOXEL_EDGE
    middles = (np.arange(n) + 0.5) / n - 0.5
    centers, face_areas, places, parts = [], [], [], []
    for axis in range(3):
        low = tuple(slice(None, -1) if a == axis else slice(None) for a in range(3))
        high = tuple(slice(1, None) if a == axis else slice(None) for a in range(3))
        found = np.nonzero((metal[low] & mold[high]) | (mold[low] & metal[high]))
        steps = np.stack(found, axis=1) + 0.5
        steps[:, axis] += 0.5
        places.append(found)
        centers.append(np.asarray(domain.origin_m) + steps * spacing)
        offsets = np.zeros((n * n, 3))
        across = [a for a in range(3) if a != axis]
        offsets[:, across] = np.stack(np.meshgrid(middles, middles), axis=-1).reshape(-1, 2)
        parts.append((centers[-1][:, None] + offsets * spacing).reshape(-1, 3))
        face_areas.append(np.full(len(steps), float(np.prod(spacing) / spacing[axis])))
    all_centers, all_areas = np.concatenate(centers), np.concatenate(face_areas)

    shown = _weighted_areas(all_centers, points, areas, radius_m)
    stepped = _weighted_areas(
        all_centers, np.concatenate(parts), np.repeat(all_areas / n**2, n**2), radius_m
    )
    # Without any surface near a face there is nothing to compare it with.
    factors = np.divide(shown, stepped, out=np.ones_like(shown), where=shown > 0.0)
    if limited:
        np.clip(factors, LOWEST_FACTOR, 1.0, out=factors)

    by_axis = []
    begin = 0
    for axis, found in enumerate(places):
        shape = [n - 1 if a == axis else n for a, n in enumerate(domain.shape)]
        values = np.ones(shape, dtype=np.float64)
        count = len(found[0])
        values[found] = factors[begin : begin + count]
        begin += count
        values.flags.writeable = False
        by_axis.append(values)
    return ContactAreaFactors(
        by_axis=(by_axis[0], by_axis[1], by_axis[2]),
        radius_m=radius_m,
        limited=limited,
        surface_area_m2=float(math.fsum(areas)),
        voxel_area_m2=float(math.fsum(all_areas)),
        corrected_area_m2=float(math.fsum(all_areas * factors)),
    )


def _surface_towards_mold(
    domain: MaterialDomain, surfaces: Sequence[SurfaceMesh]
) -> tuple[FloatArray, FloatArray]:
    """Centroid and area of the surface towards the mold in every cell it passes."""
    counts = [len(mesh.vertices_m) for mesh in surfaces]
    first = np.cumsum([0, *counts[:-1]])
    joined = SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh in surfaces]),
        np.concatenate([mesh.faces + n for mesh, n in zip(surfaces, first, strict=True)]),
        merge_vertices=False,
    )
    triangles = np.asarray(joined.triangles_m, dtype=np.float64)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    np.divide(normals, lengths, out=normals, where=lengths > 0.0)
    main = np.argmax(np.abs(normals), axis=1)
    facing = 2 * main + (normals[np.arange(len(main)), main] > 0.0)

    origin, spacing = np.asarray(domain.origin_m), np.asarray(domain.spacing_m)
    shape = np.asarray(domain.shape)
    samples = _SurfaceSamples.of(triangles, float(spacing.min()) / SURFACE_SAMPLES_PER_VOXEL_EDGE)
    boundary = _MaterialBoundary.of_mesh(joined)
    tested = _TestedGroups.none()
    keys, sums = [], []
    for begin, points, face in samples.blocks(_SAMPLE_BLOCK):
        area = samples.weights[begin : begin + len(points)]
        steps = (points - origin) / spacing
        # Half a voxel inside the surface, so that a wall on the grid has one part per voxel
        # face, and apart for each direction the surface can face.
        inner = np.floor((steps - 0.5 * normals[face]) * PARTS_PER_VOXEL_EDGE).astype(np.int64)
        fine = shape * PARTS_PER_VOXEL_EDGE
        cell = np.clip(inner, 0, fine - 1)
        key = np.ravel_multi_index((cell[:, 0], cell[:, 1], cell[:, 2]), tuple(fine)) * 6
        key += facing[face]
        beyond = steps + 0.5 * normals[face]
        kept = np.all((beyond > 0.0) & (beyond < shape), axis=1)
        if boundary is not None:
            voxel = np.clip(np.floor(steps).astype(np.int64), 0, shape - 1)
            group = face * int(np.prod(shape)) + np.ravel_multi_index(tuple(voxel.T), domain.shape)
            outside, tested = boundary.test(points, face, group, tested)
            kept &= outside
        # Moments per cell, so that memory follows the surface and not the samples.
        unique, inverse = np.unique(key[kept], return_inverse=True)
        moments = np.stack(
            [
                np.bincount(inverse, area[kept] * factor, len(unique))
                for factor in (1.0, *points[kept].T)
            ],
            axis=1,
        )
        keys.append(unique)
        sums.append(moments)
    unique, inverse = np.unique(np.concatenate(keys), return_inverse=True)
    totals = np.zeros((len(unique), 4), dtype=np.float64)
    np.add.at(totals, inverse, np.concatenate(sums))
    totals = totals[totals[:, 0] > 0.0]
    return totals[:, 1:] / totals[:, :1], totals[:, 0]


def _weighted_areas(
    centers: FloatArray, points: FloatArray, areas: FloatArray, radius_m: float
) -> FloatArray:
    """For each center the areas of the points within the radius, weighted (module docstring)."""
    result = np.zeros(len(centers), dtype=np.float64)
    if not len(points):
        return result
    tree = cKDTree(points)
    for start in range(0, len(centers), _FACE_BLOCK):
        block = centers[start : start + _FACE_BLOCK]
        pairs = cKDTree(block).sparse_distance_matrix(tree, radius_m, output_type="ndarray")
        weights = 1.0 - (pairs["v"] / radius_m) ** 2
        result[start : start + len(block)] = np.bincount(
            pairs["i"], areas[pairs["j"]] * weights, len(block)
        )
    return result
