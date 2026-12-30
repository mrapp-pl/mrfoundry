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

**The end of a taper.** Between two flat faces that open by an angle the rate is the same at every
point, so it does not tell the narrow end from a point halfway. From a point on such a taper the
depth falls by ``s`` per unit of the way against the direction of the fastest growth, until a
further face closes the taper; there it falls faster. :meth:`SurfaceContacts.taper_fall_m` goes to
that place. No step is longer than the depth, so without overlapping bodies each stays inside the
inscribed ball and cannot reach a part on the other side of a gap. Where bodies overlap the depth can
be taken too large (a triangle whose closest point is buried is left out); there the comparison of
the fall with the rate stops the walk. A taper that runs out to a sharp edge has no such place and is
not followed, except where an end face that leans over the edge stops the walk before it.

**Fewer boundary tests.** On a finely divided curved body most triangles are contacts, and
that boundary test would take most of the time. The generator only asks whether the rate is
above a limit, and fewer vectors never have a hull nearer to the origin. So the rate of some
contacts that are on the boundary is an upper bound, and the rate of all contacts, buried
ones included, a lower bound. Every contact is tested when neither bound decides.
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

_FIRST_TESTED = 64
"""Contacts tested at once for lying on the boundary of the material while the nearest one is
looked for; every next batch is 16 times as large. For speed only."""

_SAMPLE = 4096
"""Contacts tested for the upper bound of the growth rate; when there are no more than that, all
are tested. For speed only."""

_TAPER_TOLERANCE = 0.25
"""How far the fall of the depth along a taper may be off the growth rate, as a fraction of it, on
one step of :meth:`SurfaceContacts.taper_fall_m`. A numerical tolerance, not a physical constant."""

_BOUND_MARGIN = 10.0 * 10.0**-_DIRECTION_DECIMALS
"""Distance from the limit at which a bound of the growth rate decides: above the error from
taking one vector for all that agree to :data:`_DIRECTION_DECIMALS`. A numerical tolerance, not
a physical constant."""


def _growth(directions: NDArray[np.float64]) -> NDArray[np.float64]:
    """The point of the convex hull of unit vectors, shape ``(n, 3)``, nearest to the origin: its
    direction is that of the fastest growth of the depth, its length the rate.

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
    nearest: NDArray[np.float64] = directions.T @ weights / weights.sum()
    return nearest


def growth_rate(directions: NDArray[np.float64]) -> float:
    """Distance from the origin to the convex hull of unit vectors, shape ``(n, 3)``."""
    return float(np.linalg.norm(_growth(directions)))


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


@dataclass
class _Contacts:
    """The contacts of a voxel center, in the order in which they were found.

    Attributes:
        distance_m: Distance of the closest point of every triangle.
        direction: Unit vector along which it pushes the center.
        point_m: That closest point.
        triangle: Index of the triangle.
        tested: Whether the point is known to lie on the boundary of the material.
    """

    distance_m: NDArray[np.float64]
    direction: NDArray[np.float64]
    point_m: NDArray[np.float64]
    triangle: NDArray[np.int64]
    tested: NDArray[np.bool_]

    @classmethod
    def join(cls, parts: list[_Contacts]) -> _Contacts:
        return cls(
            np.concatenate([part.distance_m for part in parts]),
            np.concatenate([part.direction for part in parts]),
            np.concatenate([part.point_m for part in parts]),
            np.concatenate([part.triangle for part in parts]),
            np.concatenate([part.tested for part in parts]),
        )

    def of(self, keep: NDArray[np.bool_]) -> _Contacts:
        return _Contacts(
            self.distance_m[keep],
            self.direction[keep],
            self.point_m[keep],
            self.triangle[keep],
            self.tested[keep],
        )

    def buried(self, asked: NDArray[np.int64], on_boundary: BoundaryTest) -> NDArray[np.int64]:
        """Test the given contacts and return those that are not on the boundary."""
        flags = on_boundary(self.point_m[asked], self.triangle[asked])
        self.tested[asked[flags]] = True
        return asked[~flags]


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

    def _contacts(self, point_m: NDArray[np.float64], voxel_m: float) -> _Contacts | None:
        """The contacts of a voxel center (module docstring), ``None`` when it has none.

        The nearest one is on the boundary of the material. Of the others, those that were
        not tested may be buried.
        """
        reach = CONTACT_REACH_VOXELS * voxel_m
        low, high = self._boxes
        # No point of a triangle is nearer than its bounding box: the exact distance is
        # needed only for the triangles whose box is near enough.
        off = np.maximum(np.maximum(low - point_m, point_m - high), 0.0)
        at_least = np.sqrt(np.einsum("ij,ij->i", off, off))
        order = np.argsort(at_least, kind="stable")
        nearest = math.inf
        found: list[_Contacts] = []
        first, size = 0, _FIRST_BATCH
        while first < len(order) and at_least[order[first]] <= nearest + reach:
            index = self._with_area[order[first : first + size]]
            first, size = first + size, 2 * size
            normals = self.inward_normals[index]
            closest, height = _closest_points(point_m, self.triangles_m[index], normals)
            away = point_m - closest
            distance = np.linalg.norm(away, axis=1)
            by_normal = (height >= -_ON_PLANE_RTOL * reach) | (distance <= _ON_PLANE_RTOL * reach)
            length = np.where(by_normal, 1.0, distance)[:, None]
            batch = _Contacts(
                distance_m=distance,
                direction=np.where(by_normal[:, None], normals, away / length),
                point_m=closest,
                triangle=index,
                tested=np.zeros(len(index), dtype=bool),
            )
            nearest, buried = self._nearest(batch, nearest)
            keep = distance <= nearest + reach
            keep[buried] = False  # known already: saves testing them again
            if keep.any():
                found.append(batch.of(keep))
        if not math.isfinite(nearest):
            return None
        contacts = _Contacts.join(found)
        return contacts.of(contacts.distance_m <= nearest + reach)

    def _nearest(self, batch: _Contacts, nearest_m: float) -> tuple[float, NDArray[np.int64]]:
        """Smallest distance on the boundary of the material, and the contacts found buried.

        ``nearest_m`` is the smallest distance so far, returned when no contact is nearer.
        """
        nearer = np.flatnonzero(batch.distance_m < nearest_m)
        if self.on_boundary is None:
            distances = batch.distance_m[nearer]
            return float(distances.min(initial=nearest_m)), nearer[:0]
        nearer = nearer[np.argsort(batch.distance_m[nearer], kind="stable")]
        buried: list[NDArray[np.int64]] = [nearer[:0]]
        first, size = 0, _FIRST_TESTED
        while first < len(nearer):
            asked = nearer[first : first + size]
            first, size = first + size, 16 * size
            buried.append(batch.buried(asked, self.on_boundary))
            on_boundary = asked[batch.tested[asked]]
            if len(on_boundary):
                nearest_m = float(batch.distance_m[on_boundary[0]])
                break
        return nearest_m, np.concatenate(buried)

    def growth_rate(self, point_m: NDArray[np.float64], voxel_m: float) -> float | None:
        """Growth rate ``s`` of the depth along the medial surface near a voxel center.

        Args:
            point_m: The voxel center, inside the solid.
            voxel_m: The voxel edge.

        Returns:
            The rate, or ``None`` without a contact: when no triangle has a closest point on
            the boundary of the material.
        """
        contacts = self._contacts(point_m, voxel_m)
        return None if contacts is None else self._rate(contacts)

    def _on_boundary(self, contacts: _Contacts) -> _Contacts:
        """The contacts that are on the boundary of the material."""
        if self.on_boundary is None:
            return contacts
        contacts.buried(np.flatnonzero(~contacts.tested), self.on_boundary)
        return contacts.of(contacts.tested)

    def _rate(self, contacts: _Contacts) -> float:
        return growth_rate(self._on_boundary(contacts).direction)

    def taper_fall_m(
        self, point_m: NDArray[np.float64], voxel_m: float, limit: float
    ) -> float | None:
        """How much the depth falls from a voxel center to the narrow end of its taper.

        Args:
            point_m: The voxel center, inside the solid.
            voxel_m: The voxel edge.
            limit: The largest growth rate of a wall.

        Returns:
            The fall in meters ("The end of a taper" in the module docstring), zero at a wall that
            does not taper, at the narrow end itself, and where the taper has no end at least one
            voxel edge deep. ``None`` where the growth rate is above ``limit``, and without a
            contact.
        """
        contacts = self._contacts(point_m, voxel_m)
        if contacts is None:
            return None
        growth = _growth(self._on_boundary(contacts).direction)
        rate = float(np.linalg.norm(growth))
        if rate > limit:
            return None
        start = depth = step = float(contacts.distance_m.min())
        # The end is found within half a voxel edge, less than the uncertainty of the estimate.
        while rate > 0.0 and step >= 0.5 * voxel_m:
            closer = point_m - step / rate * growth
            contacts = self._contacts(closer, voxel_m)
            if contacts is not None:
                reached = float(contacts.distance_m.min())
                next_growth = _growth(self._on_boundary(contacts).direction)
                next_rate = float(np.linalg.norm(next_growth))
                off = abs(depth - reached - rate * step)
                if off <= _TAPER_TOLERANCE * rate * step and next_rate <= limit:
                    if reached < voxel_m:
                        return 0.0
                    point_m, depth, growth, rate = closer, reached, next_growth, next_rate
                    step = min(step, depth)
                    continue
            step *= 0.5  # past the end of the taper
        return start - depth

    def grows_faster(self, point_m: NDArray[np.float64], voxel_m: float, limit: float) -> bool:
        """Whether :meth:`growth_rate` is above a limit; ``False`` without a contact.

        Takes less time than the rate on a finely divided surface of several bodies ("Fewer
        boundary tests" in the module docstring).
        """
        contacts = self._contacts(point_m, voxel_m)
        if contacts is None:
            return False
        count = len(contacts.triangle)
        if self.on_boundary is not None and count > _SAMPLE:
            # Evenly spread over the contacts, from the nearest boxes to the farthest.
            sample = np.linspace(0, count - 1, _SAMPLE).astype(np.int64)
            contacts.buried(sample[~contacts.tested[sample]], self.on_boundary)
            if growth_rate(contacts.direction[contacts.tested]) < limit - _BOUND_MARGIN:
                return False
            if growth_rate(contacts.direction) > limit + _BOUND_MARGIN:
                return True
        return self._rate(contacts) > limit
