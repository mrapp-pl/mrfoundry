"""Surface in gaps between two bodies that are narrow enough to count as contact (issue #2673).

Two bodies that touch along a curved surface, a round neck in its hole for example, leave slits
between their facets, and both sides of a slit are surface of the material. Where the import
recorded the error of its tessellation, gaps no wider than it are taken for contact
(:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`).

A point of one shell lies in such a gap when the nearest point of any other shell is at most the
width away and in front of the face there, and the two faces are opposite within
:data:`~mrfoundry.mesh.fill_check.OPPOSITE_FACE_ANGLE_RAD`, as in :mod:`mrfoundry.mesh.shell_gaps`.
Every near shell is asked on its own: the nearest of all can be a copy of the face of the point, or
a void behind it, with the gap to a third shell in front.

A real gap that narrow is found too, and so is the strip beside a contact where the two surfaces
part at a small angle. Metal between two voids, or a void and the outside, is no gap: the other
surface lies behind the face there. Only where a void, the metal over it and a gap to another body
are together no wider than the width does the far side of the void count as well. A slot in one
shell is not found.

**Gaps that a grid leaves open.** A gap narrower than a voxel is open on the grid where voxel
centers happen to lie in it. A caller that compares the surface with the faces of the voxels gives
the grid: a point then counts only where the grid closes the gap, that is where the voxel around the
middle of the gap belongs to the solid (issue #3046).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import ShellStructure, find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.fill_check import OPPOSITE_FACE_ANGLE_RAD
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.native import TriangleBvh

__all__ = ["ContactGaps"]


@dataclass(frozen=True, eq=False)
class ContactGaps:
    """The shells of a casting, set up once to find the points in contact gaps between them."""

    width_m: float
    """Width up to which a gap counts as contact."""
    structure: ShellStructure
    corners_m: NDArray[np.float64]
    """Corners of the triangles, shape ``(n, 3, 3)``."""
    outward: NDArray[np.float64]
    """Unit normal of every triangle that points away from the material, zero without area."""
    low_m: NDArray[np.float64]
    """Lowest corner of the box around every shell."""
    high_m: NDArray[np.float64]
    """Highest corner of it."""
    closed_on: VoxelGrid | None = None
    """The grid that has to close a gap for it to count; ``None`` when no grid matters."""
    _trees: dict[int, TriangleBvh] = field(default_factory=dict)
    """The search trees of single shells made so far."""

    @classmethod
    def of(
        cls, mesh: SurfaceMesh, width_m: float, closed_on: VoxelGrid | None = None
    ) -> ContactGaps | None:
        """The gaps of a mesh, or ``None`` when there can be none, or when the material cannot be
        told from the outside (an open surface, triangles not consistently oriented)."""
        if width_m <= 0.0 or not mesh.is_watertight:
            return None
        structure = find_shells(mesh)
        weights = structure.face_weights
        if len(structure.shells) < 2 or weights is None:
            return None
        corners = mesh.triangles_m
        low = np.array([corners[s.face_indices].min(axis=(0, 1)) for s in structure.shells])
        high = np.array([corners[s.face_indices].max(axis=(0, 1)) for s in structure.shells])
        near = np.all(
            (low[:, None] <= high[None] + width_m) & (low[None] <= high[:, None] + width_m), axis=2
        )
        if np.count_nonzero(near) == len(near):  # each shell is near itself only
            return None
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        lengths = np.linalg.norm(normals, axis=1)[:, None]
        unit = np.divide(normals, lengths, out=np.zeros_like(normals), where=lengths > 0.0)
        return cls(width_m, structure, corners, unit * weights[:, None], low, high, closed_on)

    def holds(self, points_m: NDArray[np.float64], faces: NDArray[np.int64]) -> NDArray[np.bool_]:
        """Whether each point, on the triangle ``faces`` of the mesh, lies in a contact gap."""
        result = np.zeros(len(points_m), dtype=bool)
        if not len(points_m):
            return result
        shells = self.structure.face_shell[faces]
        order = np.argsort(shells, kind="stable")
        labels, starts = np.unique(shells[order], return_index=True)
        for label, mine in zip(labels.tolist(), np.split(order, starts[1:]), strict=True):
            here = points_m[mine]
            near = np.all(
                (self.low_m <= here.max(axis=0) + self.width_m)
                & (self.high_m >= here.min(axis=0) - self.width_m),
                axis=1,
            )
            near[label] = False
            for other in np.flatnonzero(near).tolist():
                in_box = np.all(
                    (here >= self.low_m[other] - self.width_m)
                    & (here <= self.high_m[other] + self.width_m),
                    axis=1,
                )
                asked = mine[in_box & ~result[mine]]
                if len(asked):
                    result[asked] = self._faces(points_m[asked], faces[asked], other)
        return result

    def _faces(
        self, points_m: NDArray[np.float64], faces: NDArray[np.int64], other: int
    ) -> NDArray[np.bool_]:
        """Whether each point faces the shell ``other`` across a gap that counts as contact."""
        members = self.structure.shells[other].face_indices
        if other not in self._trees:
            corners = self.corners_m[members].reshape(-1, 3)
            rows = np.arange(len(corners), dtype=np.int64).reshape(-1, 3)
            self._trees[other] = TriangleBvh(corners, rows)
        distance_m, nearest = self._trees[other].nearest(points_m)
        opposite = members[nearest]
        normals = self.outward[opposite]
        height_m = np.einsum("ij,ij->i", points_m - self.corners_m[opposite, 0], normals)
        cosine = np.einsum("ij,ij->i", self.outward[faces], normals)
        limit = math.cos(OPPOSITE_FACE_ANGLE_RAD)
        result: NDArray[np.bool_] = (
            (distance_m <= self.width_m) & (cosine <= -limit) & (height_m >= limit * distance_m)
        )
        if self.closed_on is not None:
            found = np.flatnonzero(result)
            middle_m = points_m[found] - 0.5 * height_m[found, None] * normals[found]
            result[found] = _in_solid(self.closed_on, middle_m)
        return result


def _in_solid(grid: VoxelGrid, points_m: NDArray[np.float64]) -> NDArray[np.bool_]:
    """Whether the voxel around each point belongs to the solid."""
    cells = np.floor((points_m - np.asarray(grid.origin_m)) / np.asarray(grid.spacing_m))
    inside = np.all((cells >= 0) & (cells < np.asarray(grid.shape)), axis=1)
    i, j, k = cells[inside].astype(np.int64).T
    solid = np.zeros(len(points_m), dtype=bool)
    solid[inside] = grid.mask[i, j, k]
    return solid
