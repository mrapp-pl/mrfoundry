"""Exact distance from the voxel centers of a grid to its surface mesh (ADR 0015).

:func:`surface_distance` gives, for every voxel inside the solid, the Euclidean distance from
its center to the nearest point of the surface of the solid, and the triangle that point is
on. It asks the bounding-volume tree of ``mrfoundry.native`` for each center, so the values do
not depend on where the grid lies: they carry rounding errors only.

* **Which surface.** The surface of the *union* of the bodies
  (:func:`mrfoundry.geometry.material_surface.material_surface`): where bodies touch or
  overlap, the faces with metal on both sides are left out, whole or in part. The voxel fill
  counts the inside of such bodies as one solid, so the distance does too. Bodies that nearly
  touch are a case apart: see :mod:`mrfoundry.mesh.shell_gaps`.
* **Rounding.** The distance is computed in float64 and rounded once, to float32, when it is
  stored. The rounding keeps the order of two distances, but two that differ by less than one
  float32 step become equal.
* **Inside voxels are never 0.** A center can lie exactly on the surface: the voxel fill counts
  a center on a lower face as inside. Its distance is stored as :data:`MIN_INSIDE_DISTANCE_M`,
  so ``distance > 0`` is the mask of the solid.
* **Ties.** A center at the same float64 distance from several triangles gets the one with the
  lowest row in ``SurfaceMesh.faces``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.material_surface import MaterialSurface, material_surface
from mrfoundry.mesh.resolution import check_edt_float32_range
from mrfoundry.native import TriangleBvh

if TYPE_CHECKING:
    from mrfoundry.geometry.surface_mesh import SurfaceMesh
    from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "MIN_INSIDE_DISTANCE_M",
    "NO_TRIANGLE",
    "SurfaceDistance",
    "nearest_triangle",
    "surface_distance",
]

MIN_INSIDE_DISTANCE_M: Final = float(np.finfo(np.float32).tiny)
"""Stored distance of an inside voxel center that lies on the surface: the smallest normal
float32, about 1e-38 m, in place of 0. A marker, not a physical constant."""

NO_TRIANGLE: Final = -1
"""Triangle of a voxel outside the solid."""

_QUERY_POINTS: Final = 1 << 20
"""Voxel centers queried at once. It bounds the temporary memory (about 80 bytes per center)
and does not change any value."""

_MAX_THREADS: Final = 1024
"""Largest thread count ``TriangleBvh.nearest`` takes."""


@dataclass(frozen=True, eq=False)
class SurfaceDistance:
    """Distance of every voxel center to the surface (:func:`surface_distance`).

    Attributes:
        distance_m: Read-only float32 array of the grid's shape: distance in meters inside the
            solid, 0 outside.
        triangle: Read-only int32 array of the grid's shape: row in ``SurfaceMesh.faces`` of
            the nearest triangle inside the solid, :data:`NO_TRIANGLE` outside.
    """

    distance_m: NDArray[np.float32]
    triangle: NDArray[np.int32]


def surface_distance(
    grid: VoxelGrid,
    surface_mesh: SurfaceMesh,
    *,
    parallel: int = 1,
    surface: MaterialSurface | None = None,
) -> SurfaceDistance:
    """Exact distance from each inside voxel center to the surface of the solid.

    Args:
        grid: The voxel grid generated from ``surface_mesh``.
        surface_mesh: The watertight surface mesh. The voxels inside are those of
            ``grid.mask``; they are not checked against the mesh.
        parallel: Number of threads, at least 1; more than 1024 count as 1024. It does not
            change the result.
        surface: The boundary of the material of ``surface_mesh``, from
            :func:`~mrfoundry.geometry.material_surface.material_surface`, when the caller has
            it already.

    Returns:
        The distance and the nearest triangle of every voxel.

    Raises:
        ValueError: The mesh does not fit in the grid, so the grid was not generated from it,
            ``parallel`` is below 1, or the grid is outside the float32 range
            (:func:`~mrfoundry.mesh.resolution.check_edt_float32_range`).
    """
    check_edt_float32_range(grid)
    require_mesh_in_grid(surface_mesh, grid)
    if surface is None:
        surface = material_surface(surface_mesh)
    if surface.cut_faces == 0 and surface.internal_faces == 0:
        bvh = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces)
        rows = None
    else:
        corners = surface.triangles_m.reshape(-1, 3)
        bvh = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
        rows = surface.face_index.astype(np.int32)
    threads = min(parallel, _MAX_THREADS)
    distance = np.zeros(grid.shape, dtype=np.float32)
    triangle = np.full(grid.shape, NO_TRIANGLE, dtype=np.int32)
    flat_distance, flat_triangle = distance.reshape(-1), triangle.reshape(-1)
    x, y, z = (grid.centers_m(axis) for axis in range(3))
    mask = grid.mask.reshape(-1)
    for start in range(0, mask.size, _QUERY_POINTS):
        inside = start + np.flatnonzero(mask[start : start + _QUERY_POINTS])
        if len(inside) == 0:
            continue
        i, j, k = np.unravel_index(inside, grid.shape)
        found_m, found = bvh.nearest(np.column_stack([x[i], y[j], z[k]]), threads=threads)
        flat_distance[inside] = np.maximum(found_m.astype(np.float32), MIN_INSIDE_DISTANCE_M)
        flat_triangle[inside] = found if rows is None else rows[found]
    distance.flags.writeable = False
    triangle.flags.writeable = False
    return SurfaceDistance(distance_m=distance, triangle=triangle)


def nearest_triangle(
    surface_mesh: SurfaceMesh, points_m: NDArray[np.float64], *, parallel: int = 1
) -> NDArray[np.int32]:
    """The triangle of the mesh nearest to each point, internal faces included.

    :attr:`SurfaceDistance.triangle` leaves out the faces with metal on both sides, which takes
    far longer than this lookup. The two can differ where bodies touch or overlap, but for a
    point in the metal both triangles belong to the same body
    (:func:`~mrfoundry.geometry.separate_bodies.separate_bodies`): the way to the nearest face
    runs through metal only, so an internal face there is one of a shell that meets that body
    or lies in its metal.

    Args:
        surface_mesh: The surface mesh.
        points_m: The points, shape ``(n, 3)``.
        parallel: Number of threads, as in :func:`surface_distance`.

    Returns:
        Rows in ``SurfaceMesh.faces``, shape ``(n,)``.
    """
    tree = TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces)
    return tree.nearest(points_m, threads=min(parallel, _MAX_THREADS))[1]


def require_mesh_in_grid(surface_mesh: SurfaceMesh, grid: VoxelGrid) -> None:
    """Raise when the bounding box of the mesh is not inside the grid.

    Every generated grid has empty voxel layers around the bounding box of its mesh, so this
    catches a mesh of another model. It cannot catch every one.
    """
    low = np.asarray(grid.origin_m)
    high = low + np.asarray(grid.shape) * np.asarray(grid.spacing_m)
    bounds = surface_mesh.bounds_m
    if np.any(bounds[0] < low) or np.any(bounds[1] > high):
        raise ValueError(
            "the surface mesh does not fit in the voxel grid: the grid was not generated "
            f"from it (mesh bounds {bounds.tolist()}, grid from {low.tolist()} to "
            f"{high.tolist()} m)"
        )
