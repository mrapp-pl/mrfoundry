"""The surface of a casting split among the regions of a voxel grid (ADR 0005).

A quantity of a region that depends on its surface (the cooling area of a solidification
modulus, the interface between the metal and the mold) needs the true area of that surface.
Counted from voxel faces it is too large: the faces of a voxel staircase overestimate the
area of an oblique or curved surface by up to a factor of ``sqrt(3)``, however fine the
grid. :func:`attribute_surface` takes the area from the surface mesh instead and gives every
part of it to the region of the nearest voxels.

It is used by :mod:`mrfoundry.analysis.modulus` (the cooling area of a region) and by
:mod:`mrfoundry.mesh.material_domain` (the ratio of the voxel interface to the surface of the
metal).

Surface attribution
-------------------

Every triangle of the surface mesh is split into ``s x s`` congruent sub-triangles, with
``s`` chosen so that a sub-triangle edge is at most the smallest voxel edge
(:data:`SURFACE_SAMPLES_PER_VOXEL_EDGE` per edge); the centroid of each sub-triangle carries
its area. The areas of all sub-triangles add up to the triangle area exactly, so a region
that owns the whole surface gets exactly the mesh area: the only discretization error of
``A`` is the attribution along the borders between regions, at most about one voxel wide.
A sample point is attributed to the region of the nearest voxel center with a nonzero
label among the 27 voxels around it. A point with no labeled voxel among them lies on a
part of the solid the grid does not resolve (a wall thinner than a voxel, compare
:mod:`mrfoundry.mesh.fill_check`); its area is left unattributed and reported.

A point in the layer of cells just beyond the grid (at most one voxel edge outside it along
each axis) counts as a point of the border voxel next to it: the faces of the casting can
lie on the border of the grid (the default bounding-box alignment) or a fraction of a voxel
beyond it. A point farther outside has no voxel of the grid among the 27 around it, so it is
left unattributed: a surface mesh that does not match the grid (another unit, a shifted or
transformed model) gives the unattributed-surface warning instead of a modulus that looks
valid.

Internal surface
----------------

The surface mesh of a model with several bodies holds the faces where two bodies touch
twice, once per body, and the faces of a body that reach into another body once. Neither
is casting surface. A sample point counts as cooling surface only when it lies on the
boundary of the material (:func:`mrfoundry.geometry.shells.on_material_boundary`, the test
the voxel grid generation uses for its unresolved-surface check); its area is otherwise
*internal* (``internal_area_m2``) and enters neither ``A`` nor the unattributed area. For
this the triangles are joined into a surface mesh again (equal vertices merged, touching
bodies separated as on import, :mod:`mrfoundry.geometry.mesh_cleanup`) and split into
closed shells. Two bodies that share a whole triangle cannot be told apart after that: the
surface then has no usable shells, and all of it counts as casting surface. A caller that
knows the bodies gives a surface mesh in which each of them has vertices of its own
(:func:`attribute_surface_mesh`); its shells are taken as they are.

A surface with one shell has no internal surface, and only the sample points of triangles
near another shell are tested. Example: a 100 mm cube with a riser of the same footprint,
50 mm high, as a second body: ``A`` is 800 cm2, as for the fused 100 x 100 x 150 mm block,
not the 1000 cm2 of both surfaces.

Where the faces of two overlapping bodies coincide with the material on the same side (a
riser flush with a side of the casting it reaches into), both copies lie on the boundary of
the material, but the metal cools through that surface once. Only the copy of the shell
that comes first in the rebuilt mesh counts; the other copy is internal surface. A sample
point is such a second copy when it lies on a triangle of an earlier shell whose material is
on the same side, within :data:`_COINCIDENT_FRACTION` of the bounding-box diagonal: below the
offset of the material-boundary test, so that the copy that stays passes that test too. The
triangles of earlier shells in the same plane as a triangle are found once, from the
triangles, allowing for the tilt that rounding gives the normal of a long, narrow triangle
(:data:`_COPLANAR_SEARCH_RADIUS`). Example:
the riser of the example above reaching 50 mm into the cube, its four sides flush with
those of the cube: ``A`` is again 800 cm2, not the 1000 cm2 of both outer surfaces.

Memory
------

The attribution keeps two numbers per surface sample: the area it carries and the region
it goes to (8 bytes each); while the areas are built, their parts and the joined array are
alive together (16 bytes). The sample points, their voxels, the labels around them and the
internal-surface test are computed for at most ``_CHUNK`` samples at a time, and the 27
voxels around a point are visited one after the other. The label array is used as given,
without a copy (a boolean mask as a ``uint8`` view); checking it takes a few one-byte arrays
of the grid. The measured memory is in :mod:`mrfoundry.analysis.modulus`, "Memory".

All quantities are SI. Nothing here is a physical constant; the numerical parameters are
named and marked as such.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.shells import ShellStructure, find_shells, on_material_boundary
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "MAX_SURFACE_SAMPLES",
    "SURFACE_SAMPLES_PER_VOXEL_EDGE",
    "SurfaceAttribution",
    "attribute_labels",
    "attribute_surface",
    "attribute_surface_mesh",
    "checked_labels",
    "checked_triangles",
]

SURFACE_SAMPLES_PER_VOXEL_EDGE: Final = 1.0
"""Sub-triangle edges per smallest voxel edge in the surface attribution. A numerical
parameter, not a physical constant."""

MAX_SURFACE_SAMPLES: Final = 4_000_000
"""Target number of surface sample points; above it the subdivision is made coarser (the
total area stays exact, only the attribution along region borders gets coarser). It is not
a hard bound: every subdivision is scaled by one common factor and rounded down, but every
triangle keeps at least one sample, so the samples are at most this many plus the number of
triangles kept at one sample. A mesh with more triangles than this gets at least one sample
per triangle, so its samples grow with the triangle count, up to the number of triangles
plus this many, because large triangles still keep a coarser subdivision. A software limit,
not a physical constant."""

# Number of surface sample points attributed at once: it bounds the working memory of the
# attribution that does not grow with the surface (module docstring, "Memory"). A software
# parameter.
_CHUNK: Final = 65_536
# Owner of a sample point on internal surface (module docstring, "Internal surface") while
# the attribution runs; region labels are never negative. A marker, not a number.
_INTERNAL: Final = -1
_NEIGHBOR_OFFSETS: Final = np.array(list(np.ndindex(3, 3, 3)), dtype=np.int64) - 1
# Distance, as a fraction of the bounding-box diagonal, within which a sample point must
# come to the bounding box of another shell to be tested for the material boundary. Far
# above the offset of that test (1e-6 of the diagonal), so the filter never skips a point
# the test could find internal; a software parameter for speed only.
_NEAR_OTHER_SHELL_FRACTION: Final = 1e-3
# Largest distance, as a fraction of the bounding-box diagonal, at which a sample point lies
# on a triangle of another shell (module docstring, "Internal surface"). It must stay below
# the offset of the material-boundary test (1e-6 of the diagonal): a point is dropped only
# when the copy it lies on passes that test too, and a copy farther inside than the offset
# fails it. Half the offset leaves a margin; a gap between half and the whole offset (below
# a micrometer on a casting) still counts both copies. Far above the rounding of
# single-precision coordinates (STL, about 6e-8 of a coordinate). A numerical tolerance,
# not a physical constant.
_COINCIDENT_FRACTION: Final = 5e-7
# Radius of the search for triangles of other shells in the same plane as a triangle, in the
# space of the unit normal and the distance of the plane from the center of the bounding box
# (as a fraction of its diagonal), and the tilt, in radians, by which the planes of two
# coplanar triangles may differ when they are paired. Rounding the corners tilts the normal
# of a triangle by about the rounding over its width: far less, unless a triangle with
# single-precision corners is narrower than about 1e-4 of its largest coordinate. The
# exact test on the points then decides. A software parameter.
_COPLANAR_SEARCH_RADIUS: Final = 1e-3


@dataclass(frozen=True)
class SurfaceAttribution:
    """The casting surface split among the regions of a label array.

    Attributes:
        area_by_label_m2: Cooling area of each label that owns part of the surface.
        unattributed_area_m2: Casting surface area with no labeled voxel among the 27
            voxels around it.
        total_area_m2: Area of the surface mesh (the sum of all the above and the
            internal area).
        internal_area_m2: Area of the surface mesh that is not on the boundary of the
            material (faces where separate bodies touch or overlap, and the second copy of
            a face that two overlapping bodies share, module docstring); not casting
            surface.
    """

    area_by_label_m2: dict[int, float]
    unattributed_area_m2: float
    total_area_m2: float
    internal_area_m2: float = 0.0

    @property
    def casting_area_m2(self) -> float:
        """Area of the casting surface: the surface mesh without its internal surface."""
        return self.total_area_m2 - self.internal_area_m2

    @property
    def unattributed_fraction(self) -> float:
        """Share of the casting surface left unattributed (0 for an empty surface)."""
        casting = self.casting_area_m2
        if casting <= 0.0:
            return 0.0
        return self.unattributed_area_m2 / casting


def checked_triangles(triangles_m: ArrayLike) -> NDArray[np.float64]:
    array = np.asarray(triangles_m, dtype=np.float64)
    if array.ndim != 3 or array.shape[1:] != (3, 3):
        raise ValueError(f"triangles must have shape (n, 3, 3), got {array.shape}")
    if not np.all(np.isfinite(array)):
        raise ValueError("triangle coordinates must be finite")
    return array


def checked_labels(grid: VoxelGrid, labels: ArrayLike) -> NDArray[np.integer[Any]]:
    """The label array, validated, without a copy where its type allows (see "Memory").

    A boolean array is read as 0 and 1 (an ``uint8`` view); an ``uint64`` array is
    converted to ``int64`` so that its labels mix with the ``int64`` results; any other
    integer type is kept as it is.
    """
    array = np.asarray(labels)
    if array.shape != grid.shape:
        raise ValueError(f"labels shape {array.shape} does not match the grid {grid.shape}")
    if array.dtype.kind not in "biu":
        raise ValueError(f"labels must be integers or booleans, got {array.dtype}")
    if array.dtype.kind == "b":
        array = array.view(np.uint8)
    elif array.dtype == np.uint64:
        if array.size and int(array.max()) > np.iinfo(np.int64).max:
            raise ValueError("labels must fit a 64-bit signed integer")
        array = array.astype(np.int64)
    if array.dtype.kind == "i" and np.any(array < 0):
        raise ValueError("labels must not be negative (0 means no region)")
    if np.any((array != 0) & ~grid.mask):
        raise ValueError("labeled voxels must lie inside the solid (grid.mask)")
    return array


def _barycentric_centroids(s: int, low: int, high: int) -> NDArray[np.float64]:
    """Barycentric ``(u, v)`` of the centroids of sub-triangles ``low`` to ``high - 1``.

    The ``s * s`` sub-triangles are ordered with the ``s (s + 1) / 2`` upward ones first,
    row by row (row ``i`` holds ``s - i`` of them), then the downward ones (row ``i`` holds
    ``s - 1 - i``). Only the requested range is built, so a finely split triangle never
    needs all of its centroids at once.
    """
    k = np.arange(low, high, dtype=np.int64)
    upward_count = s * (s + 1) // 2
    k_up = k[k < upward_count]
    k_down = k[k >= upward_count] - upward_count
    rows = np.arange(s, dtype=np.int64)
    first_up = rows * s - rows * (rows - 1) // 2
    i_up = np.searchsorted(first_up, k_up, side="right") - 1
    j_up = k_up - first_up[i_up]
    rows = rows[: s - 1]
    first_down = rows * (s - 1) - rows * (rows - 1) // 2
    i_down = np.searchsorted(first_down, k_down, side="right") - 1
    j_down = k_down - first_down[i_down]
    upward = np.stack([(i_up + 1.0 / 3.0) / s, (j_up + 1.0 / 3.0) / s], axis=1)
    downward = np.stack([(i_down + 2.0 / 3.0) / s, (j_down + 2.0 / 3.0) / s], axis=1)
    return np.concatenate([upward, downward])


@dataclass(frozen=True)
class _SurfaceSamples:
    """Sample points of the surface (module docstring), produced in bounded blocks.

    The points are ordered by subdivision, then by triangle, then by sub-triangle; the
    areas they carry (``weights``, in the same order) add up to the mesh area. The points of
    one triangle are therefore consecutive.
    """

    a: NDArray[np.float64]
    e1: NDArray[np.float64]
    e2: NDArray[np.float64]
    subdivision: NDArray[np.int64]
    weights: NDArray[np.float64]

    @classmethod
    def of(cls, triangles: NDArray[np.float64], edge_m: float) -> _SurfaceSamples:
        a = triangles[:, 0]
        e1 = triangles[:, 1] - a
        e2 = triangles[:, 2] - a
        areas = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
        longest = np.max(
            np.linalg.norm(np.stack([e1, e2, triangles[:, 2] - triangles[:, 1]]), axis=2), axis=0
        )
        subdivision = np.maximum(np.ceil(longest / edge_m), 1.0)
        total = float(np.sum(subdivision**2))
        if total > MAX_SURFACE_SAMPLES:
            subdivision = np.maximum(
                np.floor(subdivision * math.sqrt(MAX_SURFACE_SAMPLES / total)), 1.0
            )
        counts = subdivision.astype(np.int64)
        # Every sub-triangle carries an equal share of its triangle's area.
        weights = [
            np.repeat(areas[counts == s] / float(s * s), int(s * s)) for s in np.unique(counts)
        ]
        return cls(a, e1, e2, counts, np.concatenate(weights) if weights else np.zeros(0))

    def blocks(self, size: int) -> Iterator[tuple[int, NDArray[np.float64], NDArray[np.int64]]]:
        """``(index of the first point, points, triangle of each point)`` in blocks of at
        most ``size`` points.

        The sub-triangles of a triangle with more of them than ``size`` are split over
        several blocks.
        """
        begin = 0
        for s in np.unique(self.subdivision).tolist():
            index = np.flatnonzero(self.subdivision == s)
            count = s * s
            if count <= size:
                # Whole triangles, as many as fit in a block.
                parts = [
                    (index[f : f + size // count], 0, count)
                    for f in range(0, len(index), size // count)
                ]
            else:
                # One triangle at a time, its sub-triangles in several blocks.
                parts = [
                    (index[f : f + 1], low, min(low + size, count))
                    for f in range(len(index))
                    for low in range(0, count, size)
                ]
            for part, low, high in parts:
                uv = _barycentric_centroids(s, low, high)
                points = (
                    self.a[part, None, :]
                    + uv[None, :, :1] * self.e1[part, None, :]
                    + uv[None, :, 1:] * self.e2[part, None, :]
                ).reshape(-1, 3)
                yield begin, points, np.repeat(part, high - low)
                begin += len(points)


@dataclass(frozen=True)
class _MaterialBoundary:
    """The test whether sample points lie on the boundary of the material (module
    docstring, "Internal surface"), set up once for a surface with several shells.

    The setup (the surface mesh joined again, touching bodies separated, its shells and
    their bounding boxes) grows with the triangles; :meth:`test` then takes the sample
    points block by block.
    """

    mesh: SurfaceMesh
    structure: ShellStructure
    face_map: NDArray[np.int64]
    """Index into the rebuilt mesh of every input triangle, -1 for one without area."""
    boxes: NDArray[np.float64]
    """Bounding box of every shell, shape ``(shells, 2, 3)``."""
    meeting: NDArray[np.bool_]
    """Whether the boxes of two different shells come within ``reach`` of each other."""
    reach: float
    corners: NDArray[np.float64]
    """Corners of the triangles of the rebuilt mesh, shape ``(faces, 3, 3)``."""
    normals: NDArray[np.float64]
    """Unit normal of every triangle of the rebuilt mesh, zero for one without area."""
    partner_start: NDArray[np.int64]
    """Where the earlier coplanar triangles of each triangle begin in ``partner_faces``
    (one more entry than triangles)."""
    partner_faces: NDArray[np.int64]
    """For every triangle, the triangles of earlier shells in its plane with the material on
    the same side whose boxes meet its own (:func:`_coplanar_partners`)."""
    coincident: float
    """Distance within which a point lies on a triangle of another shell."""

    @classmethod
    def of_triangles(cls, triangles: NDArray[np.float64]) -> _MaterialBoundary | None:
        """The test for these triangles, joined where their corners are equal; ``None`` as
        in :meth:`of_mesh`."""
        if len(triangles) == 0:
            return None
        mesh = SurfaceMesh.from_arrays(
            triangles.reshape(-1, 3), np.arange(3 * len(triangles)).reshape(-1, 3)
        )
        return cls.of_mesh(mesh, separate=True)

    @classmethod
    def of_mesh(cls, mesh: SurfaceMesh, *, separate: bool = False) -> _MaterialBoundary | None:
        """The test for the triangles of a surface mesh; ``None`` when every point lies on
        the boundary (no triangle with area, one shell, or a mesh not consistently oriented).

        Triangles belong to one shell when they share the vertices of an edge, not only
        their coordinates. ``separate`` gives touching bodies vertices of their own first.
        """
        faces = mesh.faces
        face_count = len(faces)
        # Triangles whose corners coincide carry no area, and the separation needs them
        # gone.
        kept = (
            (faces[:, 0] != faces[:, 1])
            & (faces[:, 1] != faces[:, 2])
            & (faces[:, 0] != faces[:, 2])
        )
        if not kept.any():
            return None
        if not kept.all():
            mesh = SurfaceMesh.from_arrays(mesh.vertices_m, faces[kept], merge_vertices=False)
        if separate:
            mesh, _ = separate_touching_bodies(mesh)
        structure = find_shells(mesh)
        shells = structure.shells
        weights = structure.face_weights
        if len(shells) < 2 or weights is None:
            return None
        corners = mesh.triangles_m
        reach = _NEAR_OTHER_SHELL_FRACTION * mesh.diagonal_m
        boxes = np.array(
            [
                [
                    corners[shell.face_indices].min(axis=(0, 1)),
                    corners[shell.face_indices].max(axis=(0, 1)),
                ]
                for shell in shells
            ]
        )
        meeting = np.all(
            (boxes[:, None, 0] <= boxes[None, :, 1] + reach)
            & (boxes[None, :, 0] <= boxes[:, None, 1] + reach),
            axis=2,
        )
        np.fill_diagonal(meeting, False)
        face_map = np.full(face_count, -1, dtype=np.int64)
        face_map[np.flatnonzero(kept)] = np.arange(len(corners))
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        lengths = np.linalg.norm(normals, axis=1)
        with_area = lengths > 0.0
        normals[with_area] /= lengths[with_area, None]
        normals[~with_area] = 0.0
        coincident = _COINCIDENT_FRACTION * mesh.diagonal_m
        partner_start, partner_faces = _coplanar_partners(
            corners, normals, weights, structure.face_shell, meeting, coincident, mesh.diagonal_m
        )
        return cls(
            mesh,
            structure,
            face_map,
            boxes,
            meeting,
            reach,
            corners,
            normals,
            partner_start,
            partner_faces,
            coincident,
        )

    def test(
        self,
        points: NDArray[np.float64],
        face_of_point: NDArray[np.int64],
        group_of_point: NDArray[np.int64],
        earlier: _TestedGroups,
    ) -> tuple[NDArray[np.bool_], _TestedGroups]:
        """Whether each point of a block lies on the boundary of the material.

        The points of one group (the samples of one triangle in one voxel) share the answer
        for their first tested point, so the boundary between casting and internal surface
        is resolved to a voxel, as the attribution itself is. The points of a triangle are
        consecutive, so a group can reach into the next block only through the last
        triangle of a block: ``earlier`` holds the answers of the groups of the previous
        block's last triangle, and the second result those of this block's last triangle
        (with ``earlier`` when it is the same triangle). So the answers do not depend on
        where the blocks begin.
        """
        flags = np.ones(len(points), dtype=bool)
        mapped = self.face_map[face_of_point]
        known = np.flatnonzero(mapped >= 0)
        shell_of_point = self.structure.face_shell[mapped[known]]
        # Only a point near another shell can have material of another shell just off it.
        near = np.zeros(len(known), dtype=bool)
        for k in np.flatnonzero(self.meeting.any(axis=1)):
            own = np.flatnonzero(shell_of_point == k)
            own_points = points[known[own]]
            for j in np.flatnonzero(self.meeting[k]):
                near[own] |= np.all(
                    (own_points >= self.boxes[j, 0] - self.reach)
                    & (own_points <= self.boxes[j, 1] + self.reach),
                    axis=1,
                )
        tested = known[near]
        groups, first, inverse = np.unique(
            group_of_point[tested], return_index=True, return_inverse=True
        )
        answer = np.empty(len(groups), dtype=bool)
        # Groups already tested in the previous block keep their answer.
        found = np.zeros(len(groups), dtype=bool)
        if len(earlier.groups) and len(groups):
            position = np.minimum(np.searchsorted(earlier.groups, groups), len(earlier.groups) - 1)
            found = earlier.groups[position] == groups
            answer[found] = earlier.answers[position[found]]
        new = np.flatnonzero(~found)
        if len(new):
            chosen = tested[first[new]]
            boundary = on_material_boundary(
                self.mesh, self.structure, points[chosen], mapped[chosen]
            )
            on = np.flatnonzero(boundary)
            boundary[on[self._second_copy(points[chosen[on]], mapped[chosen[on]])]] = False
            answer[new] = boundary
        flags[tested] = answer[inverse.ravel()]
        if not len(points):
            return flags, earlier
        last_face = int(face_of_point[-1])
        of_last = face_of_point[tested[first]] == last_face
        groups, answer = groups[of_last], answer[of_last]
        if earlier.face == last_face:
            kept = ~np.isin(earlier.groups, groups)
            groups = np.concatenate([groups, earlier.groups[kept]])
            answer = np.concatenate([answer, earlier.answers[kept]])
            order = np.argsort(groups)
            groups, answer = groups[order], answer[order]
        return flags, _TestedGroups(last_face, groups, answer)

    def _second_copy(
        self, points: NDArray[np.float64], faces: NDArray[np.int64]
    ) -> NDArray[np.bool_]:
        """Whether each point lies on a triangle of an earlier shell that coincides with its
        own, the material on the same side (module docstring, "Internal surface").

        The pairs of a point and an earlier coplanar triangle are tested at most ``_CHUNK``
        at a time.
        """
        result = np.zeros(len(points), dtype=bool)
        counts = self.partner_start[faces + 1] - self.partner_start[faces]
        paired = np.flatnonzero(counts)
        cumulative = np.cumsum(counts[paired])
        start = 0
        while start < len(paired):
            before = int(cumulative[start - 1]) if start > 0 else 0
            stop = max(int(np.searchsorted(cumulative, before + _CHUNK, side="right")), start + 1)
            part = paired[start:stop]
            part_counts = counts[part]
            point = np.repeat(part, part_counts)
            # Position of each pair among the partners of its point's triangle.
            rank = np.arange(len(point)) - np.repeat(
                np.cumsum(part_counts) - part_counts, part_counts
            )
            partner = self.partner_faces[
                np.repeat(self.partner_start[faces[part]], part_counts) + rank
            ]
            corners = self.corners[partner]
            normal = self.normals[partner]
            relative = points[point, None, :] - corners
            hit = np.abs(np.einsum("ij,ij->i", relative[:, 0], normal)) <= self.coincident
            for edge in range(3):
                side = corners[:, (edge + 1) % 3] - corners[:, edge]
                inward = np.cross(normal, side)
                inward /= np.linalg.norm(inward, axis=1)[:, None]
                hit &= np.einsum("ij,ij->i", relative[:, edge], inward) >= -self.coincident
            result[point[hit]] = True
            start = stop
        return result


def _coplanar_partners(
    corners: NDArray[np.float64],
    normals: NDArray[np.float64],
    weights: NDArray[np.int8],
    face_shell: NDArray[np.int64],
    meeting: NDArray[np.bool_],
    coincident: float,
    diagonal: float,
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The triangles of earlier shells that a triangle can coincide with, as offsets per
    triangle and the partners (module docstring, "Internal surface").

    A partner lies in a shell with a lower index whose box meets the triangle's shell, has
    the material on the same side, the plane through each corner of the triangle parallel
    to the partner's plane lies within ``coincident`` of the partner's plane, give or take a
    tilt of :data:`_COPLANAR_SEARCH_RADIUS` over the distance from the partner's corner, and
    the boxes of both triangles meet. The exact test is left to the points
    (:meth:`_MaterialBoundary._second_copy`). Only the triangles with a triangle of the
    other shell nearly in their plane (:func:`_near_plane_candidates`, one search for all
    shells) are paired; the pairs come from k-d trees over the centroids, one per size
    class of the partners, so that a pair is found from the distance of the centroids, at
    most ``_CHUNK`` pairs at a time.
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    count = len(corners)
    # The direction away from the material of each triangle's shell, as in the boundary test.
    away = weights[:, None].astype(np.float64) * normals
    centroids = corners.mean(axis=1)
    center = 0.5 * (corners.min(axis=(0, 1)) + corners.max(axis=(0, 1)))
    planes = np.column_stack([away, np.einsum("ij,ij->i", away, centroids - center) / diagonal])
    # Two triangles that share a point have centroids no farther apart than the sum of
    # their radii (the largest distance of a corner from the centroid).
    radii = np.linalg.norm(corners - centroids[:, None, :], axis=2).max(axis=1)
    low = corners.min(axis=1) - coincident
    high = corners.max(axis=1) + coincident
    with_area = np.flatnonzero(np.any(normals != 0.0, axis=1))
    candidates = _near_plane_candidates(planes[with_area], face_shell[with_area], meeting)
    shell_count = len(meeting)
    # The triangles of shell k with a plane of shell j nearby, for every pair (k, j).
    keys = face_shell[with_area[candidates[:, 0]]] * shell_count + candidates[:, 1]
    order = np.argsort(keys, kind="stable")
    keys, candidate_faces = keys[order], with_area[candidates[order, 0]]

    def near_faces(k: int, j: int) -> NDArray[np.int64]:
        key = k * shell_count + j
        first, last = np.searchsorted(keys, [key, key + 1])
        selected: NDArray[np.int64] = candidate_faces[first:last]
        return selected

    found: list[tuple[NDArray[np.int64], NDArray[np.int64]]] = []
    for k, j in zip(*np.nonzero(np.tril(meeting, -1)), strict=True):
        own = near_faces(k, j)
        other = near_faces(j, k)
        if not len(own) or not len(other):
            continue
        # Size classes of the partners: radii within a factor of two.
        size_class = np.floor(np.log2(radii[other]))
        for size in np.unique(size_class):
            members = other[size_class == size]
            tree = cKDTree(centroids[members])
            reach = radii[own] + radii[members].max() + coincident
            counts = np.asarray(
                tree.query_ball_point(centroids[own], reach, return_length=True), dtype=np.int64
            )
            hit = counts > 0
            faces, reach, counts = own[hit], reach[hit], counts[hit]
            cumulative = np.cumsum(counts)
            start = 0
            while start < len(faces):
                before = int(cumulative[start - 1]) if start > 0 else 0
                stop = max(
                    int(np.searchsorted(cumulative, before + _CHUNK, side="right")), start + 1
                )
                near = tree.query_ball_point(centroids[faces[start:stop]], reach[start:stop])
                face = np.repeat(faces[start:stop], counts[start:stop])
                partner = members[np.concatenate([np.asarray(n, dtype=np.int64) for n in near])]
                relative = corners[face] - corners[partner, :1]
                offsets = np.einsum("ikj,ij->ik", relative, normals[partner])
                # Rounding the corners tilts the normal of a narrow triangle: over the
                # length of a long triangle, far more than ``coincident``.
                slack = coincident + _COPLANAR_SEARCH_RADIUS * np.linalg.norm(relative, axis=2)
                keep = (
                    (np.einsum("ij,ij->i", away[face], away[partner]) > 0.0)
                    & np.all(np.abs(offsets) <= slack, axis=1)
                    & np.all((low[face] <= high[partner]) & (low[partner] <= high[face]), axis=1)
                )
                found.append((face[keep], partner[keep]))
                start = stop
    faces = np.concatenate([f for f, _ in found]) if found else np.zeros(0, dtype=np.int64)
    partners = np.concatenate([p for _, p in found]) if found else np.zeros(0, dtype=np.int64)
    order = np.lexsort((partners, faces))
    start_of = np.zeros(count + 1, dtype=np.int64)
    np.cumsum(np.bincount(faces, minlength=count), out=start_of[1:])
    return start_of, partners[order]


def _near_plane_candidates(
    planes: NDArray[np.float64], face_shell: NDArray[np.int64], meeting: NDArray[np.bool_]
) -> NDArray[np.int64]:
    """Pairs of a triangle and a shell meeting its own with a triangle nearly in its plane,
    shape ``(pairs, 2)``: the row of the triangle in ``planes`` and the other shell.

    The oriented planes fall into cells of :data:`_COPLANAR_SEARCH_RADIUS`; two planes
    within that radius lie in the same or neighboring cells. The triangles of one flat face
    share a cell, so one k-d tree over the distinct cells of every shell stays small, and one
    search over it finds the neighboring cells of all shells at once (a superset of the
    planes within the radius; the pairs are tested exactly later).
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    if not len(planes):
        return np.zeros((0, 2), dtype=np.int64)
    cells = np.floor(planes / _COPLANAR_SEARCH_RADIUS).astype(np.int64)
    records, record_of = np.unique(
        np.column_stack([cells, face_shell]), axis=0, return_inverse=True
    )
    record_of = record_of.ravel()
    pairs = cKDTree(records[:, :4]).query_pairs(1.0, p=np.inf, output_type="ndarray")
    pairs = pairs[meeting[records[pairs[:, 0], 4], records[pairs[:, 1], 4]]]
    # Each record with the shell of the other, both ways, once.
    near = np.unique(
        np.concatenate(
            [
                np.column_stack([pairs[:, 0], records[pairs[:, 1], 4]]),
                np.column_stack([pairs[:, 1], records[pairs[:, 0], 4]]),
            ]
        ),
        axis=0,
    )
    # Every triangle of each record, with the other shell.
    by_record = np.argsort(record_of, kind="stable")
    counts = np.bincount(record_of, minlength=len(records))
    starts = np.cumsum(counts) - counts
    repeat = counts[near[:, 0]]
    rank = np.arange(int(repeat.sum())) - np.repeat(np.cumsum(repeat) - repeat, repeat)
    rows = by_record[np.repeat(starts[near[:, 0]], repeat) + rank]
    candidates: NDArray[np.int64] = np.column_stack([rows, np.repeat(near[:, 1], repeat)])
    return candidates


@dataclass(frozen=True)
class _TestedGroups:
    """Answers of the material-boundary test for the tested groups of one triangle, the
    groups sorted (see :meth:`_MaterialBoundary.test`)."""

    face: int
    groups: NDArray[np.int64]
    answers: NDArray[np.bool_]

    @classmethod
    def none(cls) -> _TestedGroups:
        """No group tested yet."""
        return cls(-1, np.zeros(0, dtype=np.int64), np.zeros(0, dtype=bool))


def attribute_surface(
    grid: VoxelGrid,
    labels: ArrayLike,
    triangles_m: ArrayLike,
) -> SurfaceAttribution:
    """Split the casting surface among the labeled regions (module docstring).

    Args:
        grid: The voxel grid the labels live on.
        labels: Integer array of the grid shape; 0 is no region, a positive value the
            region of the voxel. Labeled voxels must lie inside the solid.
        triangles_m: Triangles of the closed surface mesh of the casting, shape
            ``(n, 3, 3)``, in meters.
    """
    triangles = checked_triangles(triangles_m)
    return attribute_labels(grid, checked_labels(grid, labels), triangles)


def attribute_surface_mesh(
    grid: VoxelGrid, labels: ArrayLike, surface_mesh: SurfaceMesh
) -> SurfaceAttribution:
    """:func:`attribute_surface` of a surface mesh whose bodies are kept apart.

    Args:
        grid: The voxel grid the labels live on.
        labels: As in :func:`attribute_surface`.
        surface_mesh: The closed surface of the casting. Triangles belong to one shell when
            they share the vertices of an edge, so bodies that touch, or share whole
            triangles, need vertices of their own.
    """
    return _attribute(
        grid,
        checked_labels(grid, labels),
        checked_triangles(surface_mesh.triangles_m),
        _MaterialBoundary.of_mesh(surface_mesh),
    )


def attribute_labels(
    grid: VoxelGrid, label_array: NDArray[np.integer[Any]], triangles: NDArray[np.float64]
) -> SurfaceAttribution:
    """:func:`attribute_surface` of labels and triangles already validated."""
    return _attribute(grid, label_array, triangles, _MaterialBoundary.of_triangles(triangles))


def _attribute(
    grid: VoxelGrid,
    label_array: NDArray[np.integer[Any]],
    triangles: NDArray[np.float64],
    boundary: _MaterialBoundary | None,
) -> SurfaceAttribution:
    """The attribution, given the test for internal surface."""
    spacing = np.asarray(grid.spacing_m)
    origin = np.asarray(grid.origin_m)
    shape = np.asarray(grid.shape)
    samples = _SurfaceSamples.of(triangles, min(grid.spacing_m) / SURFACE_SAMPLES_PER_VOXEL_EDGE)
    weights = samples.weights
    total_area = float(math.fsum(weights)) if len(weights) else 0.0
    owner = np.zeros(len(weights), dtype=np.int64)
    # A group of points shares one boundary test: the points of one triangle in one voxel,
    # cells beyond the grid clipped to one layer around it.
    padded = shape + 2
    cells_padded = int(np.prod(padded))
    tested = _TestedGroups.none()
    for begin, points, face_of_point in samples.blocks(_CHUNK):
        block = owner[begin : begin + len(points)]
        if boundary is None:
            block[:] = _owners(label_array, points, origin, spacing, shape)
            continue
        cell = np.floor((points - origin) / spacing)
        clipped = np.clip(cell, -1.0, shape.astype(np.float64)).astype(np.int64) + 1
        del cell
        cell_key = np.ravel_multi_index((clipped[:, 0], clipped[:, 1], clipped[:, 2]), padded)
        del clipped
        group = face_of_point * cells_padded + cell_key
        on_boundary, tested = boundary.test(points, face_of_point, group, tested)
        block[on_boundary] = _owners(label_array, points[on_boundary], origin, spacing, shape)
        block[~on_boundary] = _INTERNAL
    internal_area = float(math.fsum(weights[owner == _INTERNAL]))
    unattributed = float(math.fsum(weights[owner == 0]))
    # The internal samples go to no region: to bin 0, which the sums below leave out.
    np.maximum(owner, 0, out=owner)
    sums: dict[int, float] = {}
    if len(owner) and int(owner.max()) <= len(owner):
        # Labels no larger than the number of samples (zone labels count from 1): binned by
        # the label itself, without sorting the samples. Each bin adds its samples in
        # their order, as the sorted path below does, so both give the same sums.
        present = np.flatnonzero(np.bincount(owner))
        partial = np.bincount(owner, weights=weights)
        sums = {int(k): float(partial[k]) for k in present.tolist() if k != 0}
    elif len(owner):
        attributed = owner != 0
        keys, inverse = np.unique(owner[attributed], return_inverse=True)
        partial = np.bincount(inverse, weights=weights[attributed])
        sums = {int(k): float(v) for k, v in zip(keys.tolist(), partial.tolist(), strict=True)}
    return SurfaceAttribution(
        area_by_label_m2=sums,
        unattributed_area_m2=unattributed,
        total_area_m2=total_area,
        internal_area_m2=internal_area,
    )


def _owners(
    labels: NDArray[np.integer[Any]],
    points: NDArray[np.float64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Region of each sample point, 0 for none (module docstring)."""
    owner = np.zeros(len(points), dtype=np.int64)
    cell = np.floor((points - origin) / spacing)
    # A point at most one cell beyond the grid counts as in the border voxel; a point
    # farther outside has no voxel of the grid around it and stays unattributed (module
    # docstring). The test runs on the floats, before a far point could overflow int64.
    near = np.flatnonzero(np.all((cell >= -1.0) & (cell <= shape), axis=1))
    if not len(near):
        return owner
    voxel = np.clip(cell[near].astype(np.int64), 0, shape - 1)
    del cell
    grid_shape = (int(shape[0]), int(shape[1]), int(shape[2]))
    linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid_shape)
    cells_linear, cell_of_point = np.unique(linear, return_inverse=True)
    cells = np.stack(np.unravel_index(cells_linear, grid_shape), axis=1)
    # The labels around each voxel that holds a sample point: one label decides all its
    # points at once; only voxels next to a region border need the distances.
    highest, lowest = _label_range_around(labels, cells, shape)
    near_owner = np.where(highest == 0, 0, lowest)[cell_of_point]
    border = np.flatnonzero(((highest != lowest) & (highest != 0))[cell_of_point])
    if len(border):
        near_owner[border] = _nearest_label(
            labels, points[near[border]], voxel[border], origin, spacing, shape
        )
    owner[near] = near_owner
    return owner


def _label_at(
    labels: NDArray[np.integer[Any]], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> NDArray[np.int64]:
    """Label of each cell, 0 beyond the grid."""
    valid = np.all((cells >= 0) & (cells < shape), axis=1)
    clipped = np.clip(cells, 0, shape - 1)
    found = labels[clipped[:, 0], clipped[:, 1], clipped[:, 2]].astype(np.int64)
    result: NDArray[np.int64] = np.where(valid, found, 0)
    return result


def _label_range_around(
    labels: NDArray[np.integer[Any]], cells: NDArray[np.int64], shape: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Highest label, and lowest nonzero label, among the 27 voxels around each cell.

    The highest is 0 when no voxel around the cell is labeled. The 27 neighbors are visited
    one after the other, so the memory is a few arrays of the cells (see "Memory").
    """
    highest = np.zeros(len(cells), dtype=np.int64)
    lowest = np.full(len(cells), np.iinfo(np.int64).max, dtype=np.int64)
    for offset in _NEIGHBOR_OFFSETS:
        label = _label_at(labels, cells + offset, shape)
        np.maximum(highest, label, out=highest)
        np.minimum(lowest, np.where(label != 0, label, lowest), out=lowest)
    return highest, lowest


def _nearest_label(
    labels: NDArray[np.integer[Any]],
    points: NDArray[np.float64],
    voxel: NDArray[np.int64],
    origin: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Label of the nearest labeled voxel center among the 27 around each point.

    Of equally near centers the first in the order of ``_NEIGHBOR_OFFSETS`` wins.
    """
    best = np.full(len(points), np.inf)
    result = np.zeros(len(points), dtype=np.int64)
    for offset in _NEIGHBOR_OFFSETS:
        neighbor = voxel + offset
        label = _label_at(labels, neighbor, shape)
        difference = origin + (neighbor + 0.5) * spacing - points
        distance2 = np.sum(difference**2, axis=1)
        closer = (label != 0) & (distance2 < best)
        best = np.where(closer, distance2, best)
        result = np.where(closer, label, result)
    return result
