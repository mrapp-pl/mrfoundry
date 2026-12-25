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
    "CellDistance",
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

_CELL_VOXELS: Final = 1 << 15
"""Voxels whose cells are searched at once (:class:`CellDistance`). It bounds the memory only."""

_CUT_VOXELS: Final = 1 << 12
"""Voxels whose cells are cut into parts at once (:class:`CellDistance`). It bounds the memory
only."""

_CELL_CUTS: Final = 6
"""How often a cell is halved at most (:meth:`CellDistance.compared_m`). A numerical setting: the
parts are then 1/64 of a voxel edge long, and half their diagonal is 1/128 of that of the voxel."""

_CELL_CORNERS: Final = np.stack(np.meshgrid(*[[-1.0, 1.0]] * 3, indexing="ij"), axis=-1).reshape(
    -1, 3
)
"""Directions of the eight parts of a cell."""

_CELL_STEPS: Final = 9
"""Steps of the search in a cell. A numerical setting: with :data:`_CELL_SHRINK` the last step is
0.8 % of a voxel edge long."""

_CELL_SHRINK: Final = 0.6
"""How much shorter each step of the search in a cell is than the one before. More than 0.5, so
that the search can come back from a step in a wrong direction."""

_CELL_SAMPLES: Final = np.stack(
    np.meshgrid(*[[-1.0, 0.0, 1.0]] * 3, indexing="ij"), axis=-1
).reshape(-1, 3)
"""Directions of the 27 points of one step."""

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
    bvh, rows = _surface_tree(surface_mesh, surface)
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


def _surface_tree(
    surface_mesh: SurfaceMesh, surface: MaterialSurface
) -> tuple[TriangleBvh, NDArray[np.int32] | None]:
    """The tree of the boundary of the material, and the face of each of its triangles (``None``
    when they are the faces of the mesh)."""
    if surface.cut_faces == 0 and surface.internal_faces == 0:
        return TriangleBvh(surface_mesh.vertices_m, surface_mesh.faces), None
    corners = surface.triangles_m.reshape(-1, 3)
    tree = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
    return tree, surface.face_index.astype(np.int32)


class CellDistance:
    """Largest distance to the surface of the solid anywhere in the cell of a voxel.

    The distance at a voxel center misses the ridge of the field by up to half a voxel diagonal,
    so along a bar of constant section it goes up and down with the grid. The largest distance in
    the cell does not: on the ridge it is the radius of the bar.

    Args:
        surface_mesh: The watertight surface mesh.
        spacing_m: Edges of the voxels.
    """

    def __init__(self, surface_mesh: SurfaceMesh, spacing_m: tuple[float, float, float]) -> None:
        self._tree, _ = _surface_tree(surface_mesh, material_surface(surface_mesh))
        self._half_m = np.asarray(spacing_m, dtype=np.float64) / 2.0

    def _inside_or_zero(
        self,
        points_m: NDArray[np.float64],
        centers_m: NDArray[np.float64],
        distance_m: NDArray[np.float64],
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """The distance of the points to the surface, and the same with 0 where a point may lie
        outside the solid.

        The surface is then on the way from the center to the point, so the distances of the two
        together are not longer than the way.
        """
        found = self._tree.nearest(points_m)[0]
        way = np.linalg.norm(points_m - centers_m, axis=1)
        return found, np.where(found + distance_m <= way, 0.0, found)

    def search_m(
        self, centers_m: NDArray[np.float64], distance_m: NDArray[np.float64]
    ) -> NDArray[np.float64]:
        """The largest distance in the cell of each voxel, found by a search.

        It can be too small, never too large. On bars of 21 mm with 2 mm voxels the error was up
        to 0.006 mm; next to a concave edge the search can stop early, 0.2 mm too low.

        Args:
            centers_m: Centers of voxels inside the solid, shape ``(n, 3)``.
            distance_m: Their distance to the surface, shape ``(n,)``.

        Returns:
            The largest distances found, shape ``(n,)``, none below ``distance_m``.
        """
        best = np.array(distance_m, dtype=np.float64)
        at = np.array(centers_m, dtype=np.float64)
        samples = len(_CELL_SAMPLES)
        for start in range(0, best.size, _CELL_VOXELS):
            own = np.arange(start, min(best.size, start + _CELL_VOXELS))
            low, high = centers_m[own] - self._half_m, centers_m[own] + self._half_m
            for step in range(_CELL_STEPS):
                reach = self._half_m * _CELL_SHRINK**step
                points = np.clip(
                    at[own][:, None] + _CELL_SAMPLES * reach, low[:, None], high[:, None]
                )
                _, value = self._inside_or_zero(
                    points.reshape(-1, 3),
                    np.repeat(centers_m[own], samples, axis=0),
                    np.repeat(distance_m[own], samples),
                )
                value = value.reshape(own.size, samples)
                pick = value.argmax(axis=1)
                highest = value[np.arange(own.size), pick]
                better = np.flatnonzero(highest > best[own])
                best[own[better]] = highest[better]
                at[own[better]] = points[better, pick[better]]
        return best

    def compared_m(
        self,
        centers_m: NDArray[np.float64],
        distance_m: NDArray[np.float64],
        limits_m: NDArray[np.float64],
    ) -> NDArray[np.float64]:
        """A distance in the cell of each voxel that is above the same limits as the largest one.

        The cell is cut into eight parts again and again. No distance changes by more than the way
        to the point, so a part whose center is too low is left out. A largest distance above a
        limit by less than 1/128 of a voxel diagonal can count as below it.

        Args:
            centers_m: As in :meth:`search_m`.
            distance_m: As in :meth:`search_m`.
            limits_m: The limits, in ascending order.

        Returns:
            The distances, shape ``(n,)``, none below ``distance_m``.
        """
        best = np.array(distance_m, dtype=np.float64)
        diagonal_m = 2.0 * float(np.linalg.norm(self._half_m))
        for start in range(0, best.size, _CUT_VOXELS):
            owner = np.arange(start, min(best.size, start + _CUT_VOXELS))
            part = centers_m[owner]
            for cut in range(1, _CELL_CUTS + 1):
                part = (part[:, None] + _CELL_CORNERS * self._half_m / 2.0**cut).reshape(-1, 3)
                owner = np.repeat(owner, len(_CELL_CORNERS))
                found, value = self._inside_or_zero(part, centers_m[owner], distance_m[owner])
                np.maximum.at(best, owner, value)
                bound = found + 0.5 * diagonal_m / 2.0**cut
                open_ = np.searchsorted(limits_m, bound, side="right") > np.searchsorted(
                    limits_m, best[owner], side="right"
                )
                part, owner = part[open_], owner[open_]
                if not owner.size:
                    break
        return best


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
