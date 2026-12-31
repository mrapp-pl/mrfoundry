"""A place on the surface of the casting, and the points below it in the metal.

:func:`surface_place` finds how thick the metal is straight below a place, so that a thermocouple
goes no deeper than that (:class:`SurfacePlace`). It needs no 3D view and stores nothing. Lengths
are in meters.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh, contact_tolerance_m

__all__ = ["SurfacePlace", "surface_place"]

type _Point = tuple[float, float, float]


@dataclass(frozen=True)
class SurfacePlace:
    """A place on the casting with the metal below it."""

    point_m: _Point
    inward: _Point
    """Unit vector into the metal, against the normal of the triangle at the place."""
    thickness_m: float
    """How far the metal reaches from the place along :attr:`inward`; 0 if there is none."""
    tolerance_m: float
    """Distance below which two surfaces of the casting count as touching."""

    def holds(self, depth_m: float) -> bool:
        """Whether the point ``depth_m`` below the place is in the metal, or on the place itself."""
        return depth_m <= 0.0 or depth_m < self.thickness_m - self.tolerance_m

    def point_below_m(self, depth_m: float) -> _Point:
        """The point ``depth_m`` below the place."""
        x_m, y_m, z_m = (
            value_m + depth_m * part
            for value_m, part in zip(self.point_m, self.inward, strict=True)
        )
        return x_m, y_m, z_m


def surface_place(mesh: SurfaceMesh, point_m: _Point, outward: _Point) -> SurfacePlace:
    """Return the place ``point_m`` on ``mesh`` with the metal below it.

    Args:
        mesh: the casting.
        point_m: a point on its surface.
        outward: the normal of the triangle there, of any length. When the metal is on this side of
            the triangle and not on the other one, the place is one that was seen from inside the
            casting, and the metal is taken where it is.
    """
    normal = np.array(outward, dtype=np.float64)
    normal /= np.linalg.norm(normal)
    tolerance_m = contact_tolerance_m(mesh.vertices_m)
    inward = -normal
    thickness_m = _metal_below_m(mesh, np.array(point_m), inward, tolerance_m)
    if thickness_m == 0.0:
        other_m = _metal_below_m(mesh, np.array(point_m), normal, tolerance_m)
        if other_m > 0.0:
            inward, thickness_m = normal, other_m
    x, y, z = (float(part) for part in inward)
    return SurfacePlace(point_m, (x, y, z), thickness_m, tolerance_m)


def _metal_below_m(
    mesh: SurfaceMesh,
    point_m: NDArray[np.float64],
    direction: NDArray[np.float64],
    tolerance_m: float,
) -> float:
    """How far the metal reaches from ``point_m`` along the unit vector ``direction``.

    The metal is where the analysis has it, whichever way a body is oriented: where the material
    count of :mod:`mrfoundry.geometry.shells` is positive. It goes on through a gap below
    ``tolerance_m`` between two bodies that touch.
    """
    distances_m, steps = _crossings(mesh, point_m, direction)
    beyond = distances_m > tolerance_m  # not the surface at the point itself
    distances_m, steps = distances_m[beyond], steps[beyond]
    order = np.argsort(distances_m, kind="stable")
    # Far away the count is 0, so it begins with what the crossings take away from it.
    count = -int(steps.sum())
    if count <= 0:
        return 0.0
    end_m: float | None = None
    for distance_m, step in zip(distances_m[order], steps[order], strict=True):
        if end_m is not None and distance_m - end_m > tolerance_m:
            break
        count += int(step)
        if count > 0:
            end_m = None
        elif end_m is None:
            end_m = float(distance_m)
    assert end_m is not None  # the count ends at 0
    return end_m


def _crossings(
    mesh: SurfaceMesh, point_m: NDArray[np.float64], direction: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Where the line through ``point_m`` crosses ``mesh``, and the change of the material count.

    A line through an edge or a corner that triangles share crosses exactly as many of them as a
    line right beside it. For this it counts as moved sideways by an infinitely small step.
    """
    # Two axes across the direction: right-handed with it.
    across = np.zeros(3)
    across[np.argmin(np.abs(direction))] = 1.0
    first = np.cross(across, direction)
    first /= np.linalg.norm(first)
    second = np.cross(direction, first)
    from_point_m = mesh.vertices_m - point_m
    u, v, along = (from_point_m @ axis for axis in (first, second, direction))

    # Only the triangles around the line; the others need no further look.
    corners = mesh.faces
    near = np.ones(len(corners), dtype=np.bool_)
    for coordinate in (u, v):
        of_corners = coordinate[corners]
        near &= (of_corners.min(axis=1) <= 0.0) & (of_corners.max(axis=1) >= 0.0)
    corners = corners[near]
    weights = find_shells(mesh).face_weights  # None: not consistently oriented
    weight = np.ones(len(corners), np.int64) if weights is None else weights[near].astype(np.int64)

    sides, areas = [], []
    for start, end in ((1, 2), (2, 0), (0, 1)):
        a, b = corners[:, start], corners[:, end]
        # Twice the area of the line and the edge. Two triangles that share the edge get exactly
        # opposite numbers, so their sides agree.
        area = u[a] * v[b] - u[b] * v[a]
        du, dv = u[b] - u[a], v[b] - v[a]
        tie = np.where(dv != 0.0, -np.sign(dv), np.sign(du))
        sides.append(np.where(area != 0.0, np.sign(area), tie))
        areas.append(area)
    turn = sides[0]
    crossed = (turn != 0.0) & (sides[1] == turn) & (sides[2] == turn)
    total = areas[0] + areas[1] + areas[2]
    crossed &= total != 0.0
    weighted = sum(area * along[corners[:, i]] for i, area in enumerate(areas))
    distances_m = np.asarray(weighted)[crossed] / total[crossed]
    # A triangle is counterclockwise from outside, so from behind, where the line leaves, it is
    # clockwise. The line sees the plane of the two axes from behind as well.
    return distances_m, np.where(turn[crossed] > 0.0, -weight[crossed], weight[crossed])
