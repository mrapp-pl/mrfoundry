"""The voxels and the surface of every separate body of a casting (issue #2598).

A cut voxel, and a point of the surface, belong to the region of the nearest voxel of the mask
(:mod:`mrfoundry.mesh.volume_attribution`, :mod:`mrfoundry.mesh.surface_attribution`). Within one
body that only moves the border of two regions, which is a matter of choice anyway. Between two
bodies with a gap of less than about a voxel it gives metal and surface of one body to a region of
the other one, although it is known which body they belong to. :func:`body_parts` takes such a
casting apart, so that the nearest voxel is looked for **among the voxels of the same body**.

The bodies are those of :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`: bodies that
touch or overlap are one. A voxel belongs to the body that holds its center, by the fill that
made the mask, for one body at a time.

A body that is so thin that it holds no voxel center has no region. When the labels divide the
casting, its metal and surface are then unattributed instead of going to its neighbor.

There are no parts, and the casting is taken as a whole as before, when it has only one body, when
the bodies cannot be told apart (an open surface, triangles that are not consistently oriented),
and when the voxels of the bodies are not together those of the mask (the surface is not that of
the grid, or an inverted hollow body lies beside a correct one).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import GridLayout, max_abs_coordinate_m
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.mesh.voxelization import fill_material

__all__ = ["BodyPart", "body_parts", "divides_the_casting"]


@dataclass(frozen=True, eq=False)
class BodyPart:
    """One separate body of a casting.

    Attributes:
        cells: The box of cells around the body, as slices of the axes of the whole grid. In a rare
            case of rounding it is the whole grid (see :func:`body_parts`).
        grid: The voxels of the body in this box, on the same lattice as the whole grid.
        mesh: The surface of the whole casting.
        in_body: The triangles of ``mesh`` that belong to the body.
    """

    cells: tuple[slice, slice, slice]
    grid: VoxelGrid
    mesh: SurfaceMesh
    in_body: NDArray[np.bool_]

    @property
    def surface(self) -> SurfaceMesh:
        """The triangles of the body, with **all** vertices of the casting.

        The tolerances of the attribution follow the extent of the vertices. With those of the body
        alone, two shells that :func:`~mrfoundry.geometry.separate_bodies.separate_bodies` takes for
        touching could count as apart. Built on every access, so that many bodies need no memory.
        """
        return _surface_of(self.mesh, self.in_body)

    def labels(self, whole: NDArray[np.integer[Any]]) -> NDArray[np.integer[Any]]:
        """The labels of the voxels of the body, 0 in those of another one."""
        part: NDArray[np.integer[Any]] = whole[self.cells] * self.grid.mask.astype(whole.dtype)
        return part


def divides_the_casting(grid: VoxelGrid, labels: NDArray[np.integer[Any]]) -> bool:
    """Whether the labels divide the casting, so that its regions have a border."""
    top = labels.max(initial=0)
    in_top = int(np.count_nonzero(labels == top)) if top > 0 else 0
    return in_top != grid.inside_count or int(np.count_nonzero(labels)) != in_top


def body_parts(
    grid: VoxelGrid,
    label_arrays: Sequence[NDArray[np.integer[Any]]],
    mesh: SurfaceMesh,
    *,
    contact_gap_m: float = 0.0,
) -> tuple[BodyPart, ...]:
    """The separate bodies of the casting, or none when it is taken as a whole (module docstring).

    Args:
        grid: The voxel grid of the casting.
        label_arrays: The regions. Where none of them divides the casting, all metal has the
            same region and the bodies are not looked for.
        mesh: The surface, joined (:func:`~mrfoundry.mesh.surface_attribution.joined_surface`).
        contact_gap_m: As in :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`.
    """
    if not any(divides_the_casting(grid, labels) for labels in label_arrays):
        return ()
    if not mesh.is_watertight:
        return ()
    structure = find_shells(mesh)
    if len(structure.shells) < 2 or not structure.oriented:
        return ()
    body_of_face = separate_bodies(mesh, structure, contact_gap_m=contact_gap_m)
    if not body_of_face.any():
        return ()
    # The fill rounds the coordinates in its own box. An edge that runs exactly through a voxel
    # center along the direction in which the fill moves the centers can then fall on the other
    # side of it, and the voxels of the small boxes are not together the mask. Those of the whole
    # grid, which has the rounding of the mask, are.
    return _filled(grid, mesh, body_of_face, small_boxes=True) or _filled(
        grid, mesh, body_of_face, small_boxes=False
    )


def _filled(
    grid: VoxelGrid, mesh: SurfaceMesh, body_of_face: NDArray[np.integer[Any]], *, small_boxes: bool
) -> tuple[BodyPart, ...]:
    """The bodies, each filled in the box around it or in the whole grid; none when their voxels
    are not together those of the mask, or when two of them share one."""
    largest_m = max_abs_coordinate_m(mesh.triangles_m)
    seen = np.zeros(grid.shape, dtype=bool)
    parts = []
    for body in range(int(body_of_face.max()) + 1):
        in_body = body_of_face == body
        surface = _surface_of(mesh, in_body)
        triangles_m = surface.triangles_m
        cells = _box_of(grid, triangles_m)
        if cells is None:
            return ()
        if not small_boxes:
            x, y, z = (slice(0, count) for count in grid.shape)
            cells = (x, y, z)
        layout = GridLayout(
            origin_m=_corner_m(grid, cells),
            spacing_m=grid.spacing_m,
            shape=_shape(cells),
            alignment=grid.alignment,
            padding_voxels=0,
        )
        weights = find_shells(surface).face_weights
        filled = fill_material(triangles_m, layout, weights, largest_coordinate_m=largest_m).grid
        if np.any(seen[cells] & filled.mask):
            return ()
        seen[cells] |= filled.mask
        parts.append(BodyPart(cells, filled, mesh, in_body))
    if not np.array_equal(seen, grid.mask):
        return ()
    return tuple(parts)


def _surface_of(mesh: SurfaceMesh, in_body: NDArray[np.bool_]) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[in_body], merge_vertices=False)


def _box_of(grid: VoxelGrid, triangles_m: NDArray[np.float64]) -> tuple[slice, slice, slice] | None:
    """The cells of the grid that the body reaches into and one more on each side, or ``None``
    when it lies outside the grid."""
    points_m = triangles_m.reshape(-1, 3)
    bounds_m = np.stack([points_m.min(axis=0), points_m.max(axis=0)])
    low, high = (bounds_m - np.asarray(grid.origin_m)) / np.asarray(grid.spacing_m)
    shape = np.asarray(grid.shape)
    first = np.clip(np.floor(low) - 1, 0, shape).astype(np.int64)
    end = np.clip(np.ceil(high) + 1, 0, shape).astype(np.int64)
    if np.any(end <= first):
        return None
    x, y, z = (slice(int(a), int(b)) for a, b in zip(first, end, strict=True))
    return x, y, z


def _corner_m(grid: VoxelGrid, cells: tuple[slice, slice, slice]) -> tuple[float, float, float]:
    x, y, z = (
        origin + box.start * edge
        for origin, box, edge in zip(grid.origin_m, cells, grid.spacing_m, strict=True)
    )
    return x, y, z


def _shape(cells: tuple[slice, slice, slice]) -> tuple[int, int, int]:
    x, y, z = (box.stop - box.start for box in cells)
    return x, y, z
