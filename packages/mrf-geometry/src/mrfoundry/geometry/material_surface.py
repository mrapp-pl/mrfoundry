"""The surface of the union of the bodies of a surface mesh.

A surface mesh with several closed shells (:mod:`mrfoundry.geometry.shells`) can hold
triangles, or parts of triangles, that do not bound the material: where two bodies touch, the
contact patch is there twice, once per body, and where bodies overlap, the part of each
surface inside the other body is there too. The metal goes through those faces, so a distance
to the surface of the casting must not see them.

:func:`material_surface` returns the triangles without these *internal faces*. A triangle that
lies partly inside, or partly against, another body is cut along the other surface and only
its outer pieces are kept, so the result is the surface of the union itself, not a selection
of whole triangles. Every returned triangle knows the triangle of the mesh it is a part of.

Method
------

1. **Cuts.** For every triangle ``T`` the triangles ``S`` of the other shells near it are found
   (broad phase of :mod:`.shells`), and those of its own shell if that crosses itself
   (:func:`~mrfoundry.geometry.shells.self_crossing_shells`, issue #2461, and
   :func:`~mrfoundry.geometry.self_crossing.crossed_shells`, issue #2519). ``S`` cuts ``T``
   along the segment in which it crosses the plane of ``T``, and along each of its edges that
   lies on that plane within the contact tolerance (the outline of a body that stands on ``T``).
   A triangle ``S`` that lies in the plane of ``T`` as a whole gives no cut: where such a patch
   ends, a neighbor of ``S`` leaves the plane and gives the edge.
2. **Pieces.** ``T`` is split into convex pieces by the lines through those segments, one after
   the other, each only in the pieces the segment itself crosses. An extra cut does no harm;
   no segment crosses the inside of a final piece. A segment closer than the contact tolerance
   to the border of a piece does not cut it: the strip would lie in the rounding gap between
   bodies that touch.
3. **Choice.** So a piece lies wholly on the boundary of the material or wholly off it, and
   its centroid decides (:func:`~mrfoundry.geometry.shells.on_material_boundary`, the test of
   the fill check of ``mrfoundry.mesh`` and of the cooling surface of the modulus).
   A triangle whose pieces are all kept is returned uncut, with its own corners.

Accuracy. The cut points carry rounding errors only, but a cut can be left out within the
contact tolerance of another one. Surfaces closer than the contact
tolerance (:data:`CONTACT_FRACTION` of the bounding-box diagonal, the offset of the material
test: 0.3 um for a casting of 0.3 m) count as touching, so the position of a cut between two
faces that meet at a very small angle is uncertain by that much across the faces.

Where two overlapping bodies have coinciding faces with the material on the same side (a riser
flush with a side of the casting), both copies bound the material and both are returned: a
distance does not change when a face is there twice.

Not covered. Bodies that touch on a curved face have facets that do not match, with slits between
them as deep as the chords of the facets, far above the contact tolerance. Both sides of such a
slit are returned, in the middle of the metal: the triangles alone do not tell it from a real gap.
:mod:`mrfoundry.mesh.shell_gaps` finds these cases for a voxel grid.

Where faces are cut or left out, the result is kept with the mesh (80 bytes per triangle of the
result) and given again when the same mesh object is asked for once more.

The shells of a mesh that is not consistently oriented have no known roles, so
such a mesh is returned as it is (its voxel fill uses the parity rule, for which every
triangle is a boundary), and so is a mesh with a single shell that does not run through itself.
Where a shell is turned inside out, its triangles are returned, although there is no metal behind
them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from weakref import WeakKeyDictionary

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.shells import (
    _INSIDE_OFFSET_FRACTION,
    ShellStructure,
    _box_pairs,
    find_shells,
    on_material_boundary,
    self_crossing_shells,
)
from mrfoundry.geometry.surface_mesh import SurfaceMesh, recorded_deflection_m
from mrfoundry.geometry.turned_boxes import near_pairs_of_one_shell

__all__ = ["CONTACT_FRACTION", "MaterialSurface", "material_surface"]

CONTACT_FRACTION: Final = _INSIDE_OFFSET_FRACTION
"""Distance, as a fraction of the bounding-box diagonal, below which two surfaces count as
touching: the offset of the material test, which cannot tell them apart either. A numerical
tolerance, not a physical constant."""

# Numerical tolerances, not physical constants. Lengths below this fraction of the diagonal, or
# below this many units in the last place of the largest coordinate, are rounding noise: a
# corner that close to a plane or a line lies on it, and a cut that short is no cut.
_NOISE_FRACTION: Final = 1e-12
_NOISE_ULPS: Final = 16.0

# The result per mesh and deflection, for as long as the mesh lives; ``None`` when nothing is cut.
# Cutting many bodies that lie in one place takes far longer than the rest of an analysis, and
# its steps (distance field, cooling surface of the casting and of the zones) each need the
# surface of the same mesh. The arrays of a mesh from ``from_arrays`` are read-only, and its shells
# follow from it. Do not write into those of an unpickled or copied one, which are not.
_KNOWN: WeakKeyDictionary[SurfaceMesh, dict[float, MaterialSurface | None]] = WeakKeyDictionary()

# With more segments than this in a piece, it is first cut in the middle of them: the time then
# grows as n log n with the segments of an outline, not as n^2. A software setting for speed.
_MEDIAN_CUT_SEGMENTS: Final = 16

# The edges of a triangle as pairs of corners.
_EDGES: Final = ((0, 1), (1, 2), (2, 0))


@dataclass(frozen=True, eq=False)
class MaterialSurface:
    """The boundary of the material of a surface mesh (:func:`material_surface`).

    Attributes:
        triangles_m: Corners of the triangles, shape ``(n, 3, 3)``, read-only, in meters.
        face_index: Row in :attr:`~.SurfaceMesh.faces` of the triangle each one is, or is a
            part of; shape ``(n,)``, never decreasing, read-only.
        cut_faces: Number of triangles of the mesh of which only a part is on the boundary.
        internal_faces: Number of triangles of the mesh with no part on the boundary.
    """

    triangles_m: NDArray[np.float64]
    face_index: NDArray[np.int64]
    cut_faces: int = 0
    internal_faces: int = 0

    def __post_init__(self) -> None:
        self.triangles_m.setflags(write=False)
        self.face_index.setflags(write=False)


def material_surface(
    mesh: SurfaceMesh,
    structure: ShellStructure | None = None,
    *,
    deflection_m: float | None = None,
) -> MaterialSurface:
    """The surface of the union of the bodies of ``mesh``, without their internal faces.

    Args:
        mesh: A watertight surface mesh.
        structure: Its shells, from :func:`~mrfoundry.geometry.shells.find_shells`, when the
            caller has them already.
        deflection_m: As in :func:`~mrfoundry.geometry.self_crossing.crossed_shells`; by default
            what the import of ``mesh`` recorded.

    Returns:
        The triangles on the boundary of the material (module docstring). For a mesh with one
        shell that does not run through itself, or one that is not consistently oriented, these are
        the triangles of the mesh.

    Raises:
        ValueError: The coordinates are so large that the test points overflow.
    """
    if deflection_m is None:
        deflection_m = recorded_deflection_m(mesh)
    known = _KNOWN.setdefault(mesh, {})
    if deflection_m in known:
        surface = known[deflection_m]
        return _whole(mesh) if surface is None else surface
    if structure is None:
        structure = find_shells(mesh)
    crossed = crossed_shells(mesh, structure, deflection_m=deflection_m)
    if structure.face_weights is None or (len(structure.shells) < 2 and not crossed.any()):
        return _whole(mesh)
    surface = _cut_surface(mesh, structure, crossed)
    known[deflection_m] = surface
    return _whole(mesh) if surface is None else surface


def _whole(mesh: SurfaceMesh) -> MaterialSurface:
    return MaterialSurface(mesh.triangles_m, np.arange(len(mesh.faces), dtype=np.int64))


def _cut_surface(
    mesh: SurfaceMesh, structure: ShellStructure, crossed: NDArray[np.bool_]
) -> MaterialSurface | None:
    """The surface without its internal faces, or ``None`` when that is the whole mesh.
    ``crossed`` are the shells that run through themselves."""
    triangles = mesh.triangles_m
    count = len(triangles)

    # The triangles without a cut first, as whole triangles; then the pieces.
    noise_m = _noise_m(mesh)
    self_crossing = crossed | self_crossing_shells(mesh, structure)
    cuts = _cuts(mesh, structure, triangles, noise_m, self_crossing)
    # A cut within the contact tolerance of a border would leave a strip that lies in the
    # rounding gap between two touching bodies, where the material test finds no metal.
    contact_m = max(CONTACT_FRACTION * mesh.diagonal_m, noise_m)
    pieces: list[NDArray[np.float64]] = []
    piece_face: list[int] = []
    for face, segments in cuts.items():
        for polygon in _split(triangles[face], segments, contact_m):
            pieces.append(polygon)
            piece_face.append(face)
    uncut = np.ones(count, dtype=bool)
    uncut[piece_face] = False
    uncut_index = np.flatnonzero(uncut)
    centers = np.concatenate(
        [
            triangles[uncut_index].mean(axis=1),
            np.array([polygon.mean(axis=0) for polygon in pieces]).reshape(-1, 3),
        ]
    )
    faces = np.concatenate([uncut_index, np.array(piece_face, dtype=np.int64)])
    on_boundary = on_material_boundary(mesh, structure, centers, faces, self_crossing=self_crossing)
    # A triangle without an area has no side to test. Its longest side is a side of a
    # neighbor, so it adds nothing to the surface.
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    on_boundary &= np.any(normals != 0.0, axis=1)[faces]
    if bool(on_boundary.all()):
        return None
    if not bool(on_boundary.any()):  # no material left (a void that fills its body)
        return None

    total = np.bincount(faces, minlength=count)
    kept = np.bincount(faces, weights=on_boundary, minlength=count).astype(np.int64)
    complete = np.flatnonzero(kept == total)
    partial = (kept > 0) & (kept < total)
    out = [triangles[complete]]
    out_face = [complete]
    for polygon, face, keep in zip(
        pieces, piece_face, on_boundary[len(uncut_index) :], strict=True
    ):
        if keep and partial[face]:
            fan = np.stack(
                [np.repeat(polygon[:1], len(polygon) - 2, axis=0), polygon[1:-1], polygon[2:]],
                axis=1,
            )
            out.append(fan)
            out_face.append(np.full(len(fan), face, dtype=np.int64))
    face_index = np.concatenate(out_face)
    order = np.argsort(face_index, kind="stable")
    return MaterialSurface(
        np.concatenate(out)[order],
        face_index[order],
        cut_faces=int(np.count_nonzero(partial)),
        internal_faces=int(np.count_nonzero(kept == 0)),
    )


def _noise_m(mesh: SurfaceMesh) -> float:
    largest = float(np.abs(mesh.bounds_m).max())
    return max(_NOISE_FRACTION * mesh.diagonal_m, _NOISE_ULPS * float(np.spacing(largest)))


def _cuts(
    mesh: SurfaceMesh,
    structure: ShellStructure,
    triangles: NDArray[np.float64],
    noise_m: float,
    self_crossing: NDArray[np.bool_],
) -> dict[int, NDArray[np.float64]]:
    """For every triangle that other shells, or its own self-crossing shell, cut, the segments
    of the cuts in its plane.

    Returns:
        Segments of shape ``(k, 2, 3)`` by triangle, in the order of the triangles. A segment
        can reach beyond its triangle.
    """
    contact_m = CONTACT_FRACTION * mesh.diagonal_m
    boxes = np.stack([triangles.min(axis=1), triangles.max(axis=1)], axis=1)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    flat = lengths == 0.0
    normals = normals / np.where(flat, 1.0, lengths)[:, None]
    members = [shell.face_indices for shell in structure.shells]
    shell_boxes = np.array([[boxes[m, 0].min(axis=0), boxes[m, 1].max(axis=0)] for m in members])
    segment_parts: list[NDArray[np.float64]] = []
    face_parts: list[NDArray[np.int64]] = []
    for i, mine in enumerate(members):
        for j, others in enumerate(members):
            if (i == j and not self_crossing[i]) or np.any(
                (shell_boxes[i, 0] > shell_boxes[j, 1] + contact_m)
                | (shell_boxes[j, 0] > shell_boxes[i, 1] + contact_m)
            ):
                continue
            pairs = (
                near_pairs_of_one_shell(triangles[mine], normals[mine], contact_m)
                if i == j
                else _box_pairs(boxes[mine], boxes[others], contact_m)
            )
            for a, b in pairs:
                target = mine[a]
                keep = ~flat[target]
                target, other = target[keep], others[b[keep]]
                if i == j:
                    apart = target != other
                    target, other = target[apart], other[apart]
                segments, row = _segments_in_plane(
                    triangles[target, 0], normals[target], triangles[other], contact_m, noise_m
                )
                target = target[row]
                meets = _meets_triangle(segments, triangles[target], normals[target], noise_m)
                segment_parts.append(segments[meets])
                face_parts.append(target[meets])
    if not segment_parts:
        return {}
    face = np.concatenate(face_parts)
    segments = np.concatenate(segment_parts)
    if len(face) == 0:
        return {}
    # The broad phase can give a pair twice, and two triangles share each edge: keep each
    # segment once, whichever way it runs.
    step = segments[:, 1] - segments[:, 0]
    leading = step[np.arange(len(step)), np.argmax(step != 0.0, axis=1)]
    segments = np.where((leading < 0.0)[:, None, None], segments[:, ::-1], segments)
    rows = np.unique(np.column_stack([face, segments.reshape(-1, 6)]), axis=0)
    face, segments = rows[:, 0].astype(np.int64), rows[:, 1:].reshape(-1, 2, 3)
    starts = np.flatnonzero(np.r_[True, face[1:] != face[:-1]])
    return {
        int(face[start]): part
        for start, part in zip(starts, np.split(segments, starts[1:]), strict=True)
    }


def _segments_in_plane(
    origin: NDArray[np.float64],
    normal: NDArray[np.float64],
    other: NDArray[np.float64],
    contact_m: float,
    noise_m: float,
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """The segments triangles leave in planes (module docstring, "Cuts"), one plane per row.

    Args:
        origin: A point of each plane, shape ``(n, 3)``.
        normal: Unit normal of each plane, shape ``(n, 3)``.
        other: The triangle paired with each plane, shape ``(n, 3, 3)``.
        contact_m: Height within which an edge lies on the plane.
        noise_m: Height within which a corner is exactly on the plane.

    Returns:
        The segments, shape ``(k, 2, 3)``, on the planes, and the row each comes from.
    """
    height = np.einsum("nkj,nj->nk", other - origin[:, None, :], normal)
    near = np.abs(height) <= contact_m
    height[np.abs(height) <= noise_m] = 0.0
    out: list[NDArray[np.float64]] = []
    rows: list[NDArray[np.int64]] = []
    # An edge on the plane, of a triangle that leaves it: the outline of a contact patch.
    leaves = ~near.all(axis=1)
    for a, b in _EDGES:
        row = np.flatnonzero(leaves & near[:, a] & near[:, b])
        ends = other[row][:, [a, b]]
        out.append(ends - height[row][:, [a, b], None] * normal[row][:, None, :])
        rows.append(row)
    # A triangle that passes through the plane: two of its three edges meet the plane between
    # their ends, or one does and the opposite corner lies on it.
    row = np.flatnonzero((height.min(axis=1) < 0.0) & (height.max(axis=1) > 0.0) & leaves)
    if len(row):
        h, corners = height[row], other[row]
        points = np.empty((len(row), 3, 3))
        valid = np.empty((len(row), 3), dtype=bool)
        for k, (a, b) in enumerate(_EDGES):
            ha, hb = h[:, a], h[:, b]
            valid[:, k] = ha * hb < 0.0
            fraction = np.divide(ha, ha - hb, out=np.zeros(len(row)), where=valid[:, k])
            points[:, k] = corners[:, a] + fraction[:, None] * (corners[:, b] - corners[:, a])
        corner = np.argmin(np.abs(h), axis=1)
        single = valid.sum(axis=1) == 1
        first = np.argmax(valid, axis=1)
        last = 2 - np.argmax(valid[:, ::-1], axis=1)
        at = np.arange(len(row))
        end = np.where(single[:, None], corners[at, corner], points[at, last])
        out.append(np.stack([points[at, first], end], axis=1))
        rows.append(row)
    return np.concatenate(out), np.concatenate(rows)


def _meets_triangle(
    segments: NDArray[np.float64],
    triangles: NDArray[np.float64],
    normals: NDArray[np.float64],
    noise_m: float,
) -> NDArray[np.bool_]:
    """Whether each segment can reach into its triangle: False when it lies wholly beyond one
    of the three sides. A quick test; :func:`_clip_to_convex` does the exact work."""
    meets = np.ones(len(segments), dtype=bool)
    for a, b in _EDGES:
        edge = triangles[:, b] - triangles[:, a]
        inward = np.cross(normals, edge)
        side = np.einsum("nkj,nj->nk", segments - triangles[:, a][:, None, :], inward)
        meets &= side.max(axis=1) > noise_m * np.linalg.norm(edge, axis=1)
    return meets


def _split(
    triangle: NDArray[np.float64], segments: NDArray[np.float64], tolerance_m: float
) -> list[NDArray[np.float64]]:
    """Split a triangle into convex pieces that no segment crosses (module docstring).

    The work is done in the plane of the triangle; every point of a piece is carried along in
    space, so the corners of the triangle stay as they are. A segment within ``tolerance_m`` of
    the border of a piece runs along that border and does not cut it.

    Returns:
        The corners of the pieces, each of shape ``(m, 3)``, in the order around the piece.
    """
    axis_u = triangle[1] - triangle[0]
    axis_u = axis_u / np.linalg.norm(axis_u)
    normal = np.cross(axis_u, triangle[2] - triangle[0])
    axis_v = np.cross(normal / np.linalg.norm(normal), axis_u)
    frame = np.stack([axis_u, axis_v], axis=1)
    flat_segments = (segments - triangle[0]) @ frame
    done: list[NDArray[np.float64]] = []
    # Corners as (u, v, x, y, z).
    corners = np.hstack([(triangle - triangle[0]) @ frame, triangle])
    todo = [(corners, _clip_to_convex(flat_segments, corners[:, :2], tolerance_m))]
    while todo:
        polygon, inside = todo.pop()
        if len(inside) > _MEDIAN_CUT_SEGMENTS:
            middles = inside.mean(axis=1)
            axis = int(np.argmax(np.ptp(middles, axis=0)))
            level = float(np.median(middles[:, axis]))
            halves = _halves(
                polygon, inside, polygon[:, axis] - level, inside[..., axis] - level, tolerance_m
            )
            # Only when it splits the segments well: many through one point cannot be.
            if halves and 4 * max(len(rest) for _, rest in halves) <= 3 * len(inside):
                todo.extend(halves)
                continue
        while len(inside):
            start, end = inside[0]
            along = (end - start) / np.linalg.norm(end - start)
            across = np.array([-along[1], along[0]])
            rest = inside[1:]
            halves = _halves(
                polygon,
                rest,
                (polygon[:, :2] - start) @ across,
                (rest - start) @ across,
                tolerance_m,
            )
            if halves:
                todo.extend(halves)
                break
            inside = rest  # it runs along the border of the piece
        else:
            done.append(polygon[:, 2:])
    return done


def _halves(
    polygon: NDArray[np.float64],
    segments: NDArray[np.float64],
    polygon_side: NDArray[np.float64],
    segments_side: NDArray[np.float64],
    tolerance_m: float,
) -> list[tuple[NDArray[np.float64], NDArray[np.float64]]]:
    """Both halves of a convex polygon with the segments in it, cut where the signed distance
    ``..._side`` is 0; none when that line does not cross the polygon."""
    if polygon_side.min() >= -tolerance_m or polygon_side.max() <= tolerance_m:
        return []
    return [
        (
            _half_polygon(polygon, sign * polygon_side),
            _half_segments(segments, sign * segments_side, tolerance_m),
        )
        for sign in (1.0, -1.0)
    ]


def _half_polygon(polygon: NDArray[np.float64], side: NDArray[np.float64]) -> NDArray[np.float64]:
    """The part of a convex polygon where ``side`` (linear, given at the corners) is >= 0."""
    points: list[NDArray[np.float64]] = []
    for k in range(len(polygon)):
        here, there = side[k - 1], side[k]
        if here * there < 0.0:
            points.append(polygon[k - 1] + here / (here - there) * (polygon[k] - polygon[k - 1]))
        if there >= 0.0:
            points.append(polygon[k])
    return np.array(points)


def _half_segments(
    segments: NDArray[np.float64], side: NDArray[np.float64], tolerance_m: float
) -> NDArray[np.float64]:
    """The parts of plane segments where ``side`` (given at the ends) is >= 0, without the
    parts shorter than ``tolerance_m`` and those that run along ``side = 0``."""
    keep = side.max(axis=1) > tolerance_m
    segments, side = segments[keep], side[keep]
    result = segments.copy()
    for k in (0, 1):
        out = side[:, k] < 0.0
        a, b = side[out, k], side[out, 1 - k]
        result[out, k] += (a / (a - b))[:, None] * (segments[out, 1 - k] - segments[out, k])
    length = np.linalg.norm(result[:, 1] - result[:, 0], axis=1)
    kept: NDArray[np.float64] = result[length > tolerance_m]
    return kept


def _clip_to_convex(
    segments: NDArray[np.float64], polygon: NDArray[np.float64], tolerance_m: float
) -> NDArray[np.float64]:
    """The parts of plane segments inside a convex polygon given counterclockwise."""
    for k in range(len(polygon)):
        edge = polygon[k] - polygon[k - 1]
        inward = np.array([-edge[1], edge[0]]) / np.linalg.norm(edge)
        segments = _half_segments(segments, (segments - polygon[k - 1]) @ inward, tolerance_m)
    return segments
