"""Whether separate bodies of a mesh face each other across a gap a voxel grid cannot show.

Bodies that touch on a curved face rarely touch in their surface meshes. A riser cut to the
round of a casting and the casting itself get different facets, and between the facets there are
slits as deep as the chords of the facets: far wider than rounding, so
:func:`~mrfoundry.geometry.material_surface.material_surface` keeps the faces on both sides, and
far narrower than a voxel. On the voxel grid the two bodies are one solid; measured to the
surface mesh, a slit runs through the middle of the metal. The mesh alone does not tell such a
slit from a real narrow gap.

:func:`shells_face_across_gap` finds both. ``mrfoundry.analysis.edt_field`` then measures to the
voxels outside the solid, as the grid sees the casting, and not to the surface mesh.

**The width.** A slab at least one voxel diagonal wide holds a voxel center near each of its
points, whatever its direction: every ball of half a diagonal holds one. Such a gap is open on
the grid. A narrower one can be closed, in whole or in part, so the caller passes the voxel
diagonal.

**The test.** Points are spread over the surface of the material as in the fill check
(:data:`~mrfoundry.mesh.fill_check.SAMPLES_PER_VOXEL_FACE` per voxel face), and the centroid of
every triangle is added. A point faces another shell when the nearest point of the other
shells is closer than the width, the point lies in front of the face there, and the two surfaces
are opposite within :data:`~mrfoundry.mesh.fill_check.OPPOSITE_FACE_ANGLE_RAD`, the
limit of the thin-section measure. So a riser that stands square on a flat face, or two bodies
side by side on one plane, have no such gap, but an acute notch between two bodies counts.
Shells that touch in a plane do not count either: their contact is not on the surface of the
material.

The nearest point is looked for on every face of the other shells, also on those that are not on
the surface of the material: a slit about as deep as the contact tolerance can have one side that
counts as touching and one that does not.

Where the triangles of the mesh are not consistently oriented the outside is not known, and the
contact faces are still there. Then opposite surfaces within the width count on either side, and
touching ones too.
"""

from __future__ import annotations

import itertools
import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.material_surface import CONTACT_FRACTION, MaterialSurface
from mrfoundry.mesh.fill_check import (
    OPPOSITE_FACE_ANGLE_RAD,
    SAMPLES_PER_VOXEL_FACE,
    _surface_samples,
)
from mrfoundry.mesh.surface_distance import _MAX_THREADS
from mrfoundry.native import TriangleBvh

if TYPE_CHECKING:
    from mrfoundry.geometry.shells import ShellStructure
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = ["shells_face_across_gap"]


def shells_face_across_gap(
    surface_mesh: SurfaceMesh,
    structure: ShellStructure,
    surface: MaterialSurface,
    width_m: float,
    sample_step_m: float,
    *,
    body_of_face: NDArray[np.int64] | None = None,
    threads: int = 1,
) -> bool:
    """Whether two shells of a mesh face each other across less than ``width_m`` (module
    docstring).

    Args:
        surface_mesh: The surface mesh.
        structure: Its shells, from :func:`~mrfoundry.geometry.shells.find_shells`.
        surface: The boundary of its material, from
            :func:`~mrfoundry.geometry.material_surface.material_surface`.
        width_m: Width below which a gap counts: the voxel diagonal of the grid.
        sample_step_m: Voxel edge that sets the density of the points on the surface.
        body_of_face: The body of every triangle, from
            :func:`~mrfoundry.geometry.separate_bodies.separate_bodies`, to look only at shells of
            the same body, such as those that touch or overlap; ``None`` for all shells.
        threads: Number of threads of the distance queries. It does not change the result.
    """
    if len(structure.shells) < 2:
        return False
    faces_m = surface_mesh.triangles_m
    normals = np.cross(faces_m[:, 1] - faces_m[:, 0], faces_m[:, 2] - faces_m[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals = normals / np.where(lengths == 0.0, 1.0, lengths)[:, None]
    oriented = structure.face_weights is not None
    if structure.face_weights is not None:  # away from the material
        normals = normals * structure.face_weights[:, None]
    face_low, face_high = faces_m.min(axis=1), faces_m.max(axis=1)
    members = [shell.face_indices for shell in structure.shells]
    shell_low = np.array([face_low[m].min(axis=0) for m in members])
    shell_high = np.array([face_high[m].max(axis=0) for m in members])
    body = None if body_of_face is None else body_of_face[[m[0] for m in members]]
    kept = _rows_by_shell(structure, surface)
    kept_low, kept_high = surface.triangles_m.min(axis=1), surface.triangles_m.max(axis=1)
    contact_m = CONTACT_FRACTION * surface_mesh.diagonal_m
    limit = math.cos(OPPOSITE_FACE_ANGLE_RAD)
    for label, mine in enumerate(kept):
        near = _meet(shell_low, shell_high, shell_low[label], shell_high[label], width_m)
        near[label] = False
        if body is not None:
            near &= body == body[label]
        if len(mine) == 0 or not near.any():
            continue
        others = np.concatenate([members[k] for k in np.flatnonzero(near)])
        others = others[
            _meet(face_low[others], face_high[others], shell_low[label], shell_high[label], width_m)
        ]
        if len(others) == 0:
            continue
        box_low, box_high = face_low[others].min(axis=0), face_high[others].max(axis=0)
        mine = mine[_meet(kept_low[mine], kept_high[mine], box_low, box_high, width_m)]
        points, row = _sample(surface.triangles_m[mine], sample_step_m)
        inside = _meet(points, points, box_low, box_high, width_m)
        points, face = points[inside], surface.face_index[mine[row[inside]]]
        if len(points) == 0:
            continue
        corners = faces_m[others].reshape(-1, 3)
        bvh = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
        distance_m, nearest = bvh.nearest(points, threads=min(threads, _MAX_THREADS))
        close = distance_m <= width_m
        points, face, distance_m = points[close], face[close], distance_m[close]
        opposite = others[nearest[close]]
        height_m = np.einsum("ij,ij->i", points - faces_m[opposite, 0], normals[opposite])
        cosine = np.einsum("ij,ij->i", normals[face], normals[opposite])
        if oriented:
            # The material test kept a triangle here, so the gap along the normal is at least the
            # contact tolerance, and the nearest point at most that angle off the normal.
            apart = distance_m > limit * contact_m
            hit = (cosine <= -limit) & apart & (height_m >= limit * distance_m)
        else:
            hit = (np.abs(cosine) >= limit) & (
                (distance_m <= contact_m) | (np.abs(height_m) >= limit * distance_m)
            )
        if hit.any():
            return True
    return False


def _rows_by_shell(structure: ShellStructure, surface: MaterialSurface) -> list[NDArray[np.int64]]:
    """The rows of the triangles of ``surface`` that belong to each shell."""
    shell_of_face = np.empty(sum(len(s.face_indices) for s in structure.shells), dtype=np.int64)
    for label, shell in enumerate(structure.shells):
        shell_of_face[shell.face_indices] = label
    shell_of = shell_of_face[surface.face_index]
    order = np.argsort(shell_of, kind="stable")
    starts = np.searchsorted(shell_of[order], np.arange(len(structure.shells) + 1))
    return [order[a:b] for a, b in itertools.pairwise(starts)]


def _meet(
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    box_low: NDArray[np.float64],
    box_high: NDArray[np.float64],
    width_m: float,
) -> NDArray[np.bool_]:
    """Which boxes come within ``width_m`` of one box."""
    meet: NDArray[np.bool_] = np.all(
        (low <= box_high + width_m) & (high >= box_low - width_m), axis=1
    )
    return meet


def _sample(
    triangles_m: NDArray[np.float64], step_m: float
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Points on the triangles, the centroid of each among them, and the triangle of each."""
    cross = np.cross(triangles_m[:, 1] - triangles_m[:, 0], triangles_m[:, 2] - triangles_m[:, 0])
    area_m2 = 0.5 * float(np.linalg.norm(cross, axis=1).sum())
    centers = triangles_m.mean(axis=1)
    rows = np.arange(len(triangles_m), dtype=np.int64)
    if not area_m2 > 0.0:
        return centers, rows
    spread, index = _surface_samples(
        triangles_m, math.ceil(SAMPLES_PER_VOXEL_FACE * area_m2 / step_m**2)
    )
    return np.concatenate([centers, spread]), np.concatenate([rows, index])
