"""How fast the depth of a solid grows along its medial surface, taken from the surface mesh.

The thinnest-wall estimate (:mod:`mrfoundry.mesh.resolution`) looks for ridge points on the
distance field of a voxel grid. Next to an acute edge that is oblique to the grid the
sampled field has local maxima that the solid does not have. This module tells them from
the ridge points of a wall by the exact geometry.

**Growth rate.** The depth of a point inside the solid is its distance to the surface. At a
point of the medial surface the largest inscribed ball touches the surface at two or more
contacts. With the unit vectors ``u_i`` from the contacts to the point, the depth changes
at the rate ``min_i(u_i . v)`` when the point moves in the direction ``v``. The largest such
rate over all unit vectors ``v`` is the distance ``s`` from the origin to the convex hull of
the ``u_i``. It is 0 between parallel faces, where the depth is constant along the
mid-plane, and ``sin(angle / 2)`` between two faces that meet at an edge of that angle,
where it is the same at any depth. At the end of an edge the end face is a further contact
and can lower ``s``: a 45 degree edge has ``s`` = 0.383, and 0.357 where it meets an end face
at right angles. An oblique end face can lower it further, to 0.286 where that face rises by
half a unit per unit toward the edge. Wider edges do not rule this out: at a sharp corner of
a right corner tetrahedron, where edges of 54.7, 54.7 and 90 degrees meet, ``s`` is 0.251.

**Contacts of a voxel center.** A voxel center lies up to ``sqrt(3) / 2`` voxel edges off
the medial surface, and there the distances to the faces that touch the ball differ by up to
twice that. Every triangle within the smallest distance plus ``sqrt(3)`` voxel edges
therefore counts as a contact. A contact pushes along the inward normal of the triangle when
the center is on the material side of its plane, and otherwise along the vector from the
closest point of the triangle to the center.

Where bodies overlap, a triangle counts only when its closest point is on the boundary of
the material. A triangle that is on the boundary elsewhere but buried at that point is left
out.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh.fill_check import BoundaryTest

__all__ = ["CONTACT_REACH_VOXELS", "SurfaceContacts", "growth_rate"]

CONTACT_REACH_VOXELS = math.sqrt(3.0)
"""Distance beyond the nearest triangle, in voxel edges, up to which a triangle counts as a
contact: the space diagonal of a voxel (module docstring). Geometry, not a tuned value."""

_ON_PLANE_RTOL = 1e-9
"""Distance from the plane of a triangle, as a fraction of the contact reach, that is
rounding noise. A numerical tolerance, not a physical constant."""

_DIRECTION_DECIMALS = 9
"""Unit vectors that agree to this many decimals count as one. A numerical tolerance, not a
physical constant."""

_FIRST_BATCH = 256
"""Triangles measured exactly in the first batch, nearest bounding boxes first; every next
batch is twice as large. For speed only."""


def growth_rate(directions: NDArray[np.float64]) -> float:
    """Distance from the origin to the convex hull of unit vectors, shape ``(n, 3)``.

    With ``U`` the matrix of the vectors, ``|U^T w|^2 + (sum(w) - 1)^2`` is smallest over
    the weights ``w >= 0`` when ``w`` is a multiple of the weights of the hull point nearest
    to the origin, so one non-negative least-squares problem gives the point exactly.
    """
    from scipy.optimize import nnls  # heavy: keep it off the import path of the CLI

    # A finely divided face gives the same vector many times; one of each is enough.
    _, first = np.unique(np.round(directions, _DIRECTION_DECIMALS), axis=0, return_index=True)
    directions = directions[first]
    system = np.vstack([directions.T, np.ones(len(directions))])
    weights, _ = nnls(system, np.array([0.0, 0.0, 0.0, 1.0]))
    return float(np.linalg.norm(directions.T @ weights) / weights.sum())


def _closest_points(
    point: NDArray[np.float64], triangles: NDArray[np.float64], normals: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Closest point of every triangle to ``point``, and the height of ``point`` over its plane."""
    height = np.einsum("ij,ij->i", point - triangles[:, 0], normals)
    foot = point - height[:, None] * normals
    inside = np.ones(len(triangles), dtype=bool)
    best = np.full(len(triangles), np.inf)
    closest = np.empty_like(foot)
    for corner in range(3):
        start, end = triangles[:, corner], triangles[:, (corner + 1) % 3]
        edge = end - start
        along = np.einsum("ij,ij->i", point - start, edge) / np.einsum("ij,ij->i", edge, edge)
        on_edge = start + np.clip(along, 0.0, 1.0)[:, None] * edge
        squared = np.einsum("ij,ij->i", point - on_edge, point - on_edge)
        nearer = squared < best
        best = np.where(nearer, squared, best)
        closest = np.where(nearer[:, None], on_edge, closest)
        toward_third = np.cross(np.cross(edge, triangles[:, (corner + 2) % 3] - start), edge)
        inside &= np.einsum("ij,ij->i", foot - start, toward_third) >= 0.0
    return np.where(inside[:, None], foot, closest), height


@dataclass(frozen=True)
class SurfaceContacts:
    """The surface mesh as the growth rate needs it.

    Attributes:
        triangles_m: Corners of the triangles, shape ``(n, 3, 3)``.
        inward_normals: Unit normal of every triangle toward the material, zero for a
            triangle without area.
        on_boundary: Tells which points on given triangles lie on the boundary of the
            material (overlapping bodies); ``None`` when all do.
    """

    triangles_m: NDArray[np.float64]
    inward_normals: NDArray[np.float64]
    on_boundary: BoundaryTest | None = None

    @cached_property
    def _with_area(self) -> NDArray[np.int64]:
        # A triangle without area has no normal; its points are on its neighbors too.
        return np.flatnonzero(np.any(self.inward_normals != 0.0, axis=1))

    @cached_property
    def _boxes(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        triangles = self.triangles_m[self._with_area]
        return triangles.min(axis=1), triangles.max(axis=1)

    def directions(self, point_m: NDArray[np.float64], voxel_m: float) -> NDArray[np.float64]:
        """Unit vectors along which the contacts push a voxel center, shape ``(n, 3)``.

        Args:
            point_m: The voxel center, inside the solid.
            voxel_m: The voxel edge.

        Returns:
            One vector per contact (module docstring); none when no triangle has a closest
            point on the boundary of the material.
        """
        reach = CONTACT_REACH_VOXELS * voxel_m
        low, high = self._boxes
        # No point of a triangle is nearer than its bounding box: the exact distance is
        # needed only for the triangles whose box is near enough.
        off = np.maximum(np.maximum(low - point_m, point_m - high), 0.0)
        at_least = np.sqrt(np.einsum("ij,ij->i", off, off))
        order = np.argsort(at_least, kind="stable")
        nearest = math.inf
        found: list[tuple[NDArray[np.float64], NDArray[np.float64]]] = []
        first, size = 0, _FIRST_BATCH
        while first < len(order) and at_least[order[first]] <= nearest + reach:
            index = self._with_area[order[first : first + size]]
            first, size = first + size, 2 * size
            normals = self.inward_normals[index]
            closest, height = _closest_points(point_m, self.triangles_m[index], normals)
            away = point_m - closest
            distance = np.linalg.norm(away, axis=1)
            taken = distance <= nearest + reach
            if self.on_boundary is not None and taken.any():
                taken[taken] = self.on_boundary(closest[taken], index[taken])
            if not taken.any():
                continue
            distance, away = distance[taken], away[taken]
            nearest = min(nearest, float(distance.min()))
            by_normal = (height[taken] >= -_ON_PLANE_RTOL * reach) | (
                distance <= _ON_PLANE_RTOL * reach
            )
            length = np.where(by_normal, 1.0, distance)[:, None]
            found.append((distance, np.where(by_normal[:, None], normals[taken], away / length)))
        if not found:
            return np.empty((0, 3))
        distance = np.concatenate([d for d, _ in found])
        directions = np.concatenate([u for _, u in found])
        contacts: NDArray[np.float64] = directions[distance <= nearest + reach]
        return contacts

    def growth_rate(self, point_m: NDArray[np.float64], voxel_m: float) -> float | None:
        """Growth rate ``s`` of the depth along the medial surface near a voxel center.

        Returns:
            The rate, or ``None`` without a contact. Arguments as in :meth:`directions`.
        """
        directions = self.directions(point_m, voxel_m)
        return growth_rate(directions) if len(directions) else None
