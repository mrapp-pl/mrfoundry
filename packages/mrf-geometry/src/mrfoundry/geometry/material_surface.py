"""The surface of the union of the bodies of a surface mesh.

A surface mesh with several closed shells (:mod:`mrfoundry.geometry.shells`) can hold
triangles, or parts of triangles, that do not bound the material: where two bodies touch, the
contact patch is there twice, once per body, and where bodies overlap, the part of each
surface inside the other body is there too. The metal goes through those faces, so a distance
to the surface of the casting must not see them. The faces of a void inside another void, or
where two voids touch, have no metal on either side (issue #2685): they are internal faces too.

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
contact tolerance of another one. Surfaces closer than the contact tolerance
(:func:`~mrfoundry.geometry.surface_mesh.contact_tolerance_m`, the offset of the material test:
0.3 um for a casting of 0.3 m near the origin) count as touching, so the position of a cut between
two faces that meet at a very small angle is uncertain by that much across the faces.

Where two overlapping bodies have coinciding faces with the material on the same side (a riser
flush with a side of the casting), both copies bound the material and both are returned: a
distance does not change when a face is there twice. An area has to count one of them. For that,
:meth:`MaterialSurface.cut_at_copies` also cuts the triangles that lie partly on such a copy.

Not covered. Bodies, or voids, that touch on a curved face have facets that do not match, with slits
between them as deep as the chords of the facets, far above the contact tolerance. Both sides of
such a slit are returned, in the middle of the metal or of the void: the triangles alone do not tell
it from a real gap. :mod:`mrfoundry.mesh.shell_gaps` finds these cases for a voxel grid.

Where faces are cut or left out, the result is kept with the mesh (80 bytes per triangle of the
result and per piece kept for :meth:`MaterialSurface.cut_at_copies`) and given again when the same
mesh object is asked for once more.

The shells of a mesh that is not consistently oriented have no known roles, so
such a mesh is returned as it is (its voxel fill uses the parity rule, for which every
triangle is a boundary), and so is a mesh with a single shell that does not run through itself.
Where a shell is turned inside out, its triangles are returned, although there is no metal behind
them.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final
from weakref import WeakKeyDictionary

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.self_crossing import crossed_shells
from mrfoundry.geometry.shells import (
    ShellStructure,
    _box_pairs,
    find_shells,
    on_material_boundary,
    self_crossing_shells,
)
from mrfoundry.geometry.surface_mesh import SurfaceMesh, recorded_deflection_m
from mrfoundry.geometry.turned_boxes import near_pairs_of_one_shell

__all__ = ["MaterialSurface", "material_surface"]

# Numerical tolerances, not physical constants. Lengths below this fraction of the diagonal, or
# below this many units in the last place of the largest coordinate, are rounding noise: a
# corner that close to a plane or a line lies on it, and a cut that short is no cut.
_NOISE_FRACTION: Final = 1e-12
_NOISE_ULPS: Final = 16.0

# The result per mesh and deflection, for as long as the mesh lives; ``None`` when nothing is cut.
# Cutting many bodies that lie in one place takes far longer than the rest of an analysis, and
# its steps (distance field, cooling surface of the casting and of the zones) each need the
# surface of the same mesh. The arrays of a mesh are read-only, and its shells follow from it.
_KNOWN: WeakKeyDictionary[SurfaceMesh, dict[float, MaterialSurface | None]] = WeakKeyDictionary()

# With more segments than this in a piece, it is first cut in the middle of them: the time then
# grows as n log n with the segments of an outline, not as n^2. A software setting for speed.
_MEDIAN_CUT_SEGMENTS: Final = 16

# The edges of a triangle as pairs of corners.
_EDGES: Final = ((0, 1), (1, 2), (2, 0))

# Largest angle, in radians, between two triangles in one plane, one of which can be a copy of a
# part of the other: the largest tilt from rounding that the attribution of the surface to the
# regions of a grid allows for near the origin. The facets of two curved surfaces that do not line
# up are not in one plane. Far from the origin, cuts between them would leave slivers narrower than
# the contact tolerance. A numerical tolerance, not a physical constant.
_COPY_ANGLE_RAD: Final = 0.01

# A corner of a piece as (u, v, x, y, z), and a segment as its two ends (u, v), as plain numbers.
type _Corner = list[float]
type _Segment = list[list[float]]


@dataclass(frozen=True, eq=False)
class MaterialSurface:
    """The boundary of the material of a surface mesh (:func:`material_surface`).

    Attributes:
        triangles_m: Corners of the triangles, shape ``(n, 3, 3)``, read-only, in meters.
        face_index: Row in :attr:`~.SurfaceMesh.faces` of the triangle each one is, or is a
            part of; shape ``(n,)``, never decreasing, read-only.
        cut_faces: Number of triangles of the mesh of which only a part is on the boundary.
        internal_faces: Number of triangles of the mesh with no part on the boundary.
        pieces_m: The pieces of those triangles that are returned whole, although another surface
            cuts them, and that can lie partly on a copy; shape ``(m, 3, 3)``, read-only
            (:meth:`cut_at_copies`).
        piece_face_index: As ``face_index``, for ``pieces_m``.
    """

    triangles_m: NDArray[np.float64]
    face_index: NDArray[np.int64]
    cut_faces: int = 0
    internal_faces: int = 0
    pieces_m: NDArray[np.float64] = field(default_factory=lambda: np.zeros((0, 3, 3)))
    piece_face_index: NDArray[np.int64] = field(default_factory=lambda: np.zeros(0, dtype=np.int64))

    def __post_init__(self) -> None:
        self.triangles_m.setflags(write=False)
        self.face_index.setflags(write=False)
        self.pieces_m.setflags(write=False)
        self.piece_face_index.setflags(write=False)

    def cut_at_copies(self) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
        """The same surface with every triangle also cut where a copy of a part of it ends.

        Where two overlapping bodies have coinciding faces with the material on the same side, both
        copies are returned (module docstring). Here no triangle lies partly on such a copy, within
        the contact tolerance and for copies tilted by less than :data:`_COPY_ANGLE_RAD`, so an area
        can count each of them once.

        Returns:
            The corners of the triangles, shape ``(k, 3, 3)``, and the row in :attr:`triangles_m` of
            the triangle each is a part of, never decreasing.
        """
        if not len(self.pieces_m):
            return self.triangles_m, np.arange(len(self.triangles_m))
        whole = np.flatnonzero(~np.isin(self.face_index, self.piece_face_index))
        # A triangle with pieces here was returned whole, so it has one row.
        row = np.concatenate([whole, np.searchsorted(self.face_index, self.piece_face_index)])
        order = np.argsort(row, kind="stable")
        triangles = np.concatenate([self.triangles_m[whole], self.pieces_m])
        return triangles[order], row[order]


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
    cuts, beside_copy = _cuts(mesh, structure, triangles, noise_m, self_crossing)
    # A cut within the contact tolerance of a border would leave a strip that lies in the
    # rounding gap between two touching bodies, where the material test finds no metal.
    contact_m = max(mesh.contact_tolerance_m, noise_m)
    pieces: list[NDArray[np.float64]] = []
    piece_face: list[int] = []
    for face, segments in cuts.items():
        for polygon in _split(triangles[face], segments, contact_m):
            pieces.append(polygon)
            piece_face.append(face)
    uncut = np.ones(count, dtype=bool)
    uncut[piece_face] = False
    uncut_index = np.flatnonzero(uncut)
    piece_centers = np.empty((len(pieces), 3))
    for index, polygons in _by_corner_count(pieces, np.arange(len(pieces))):
        piece_centers[index] = polygons.mean(axis=1)
    centers = np.concatenate([triangles[uncut_index].mean(axis=1), piece_centers])
    faces = np.concatenate([uncut_index, np.array(piece_face, dtype=np.int64)])
    on_boundary = on_material_boundary(mesh, structure, centers, faces, self_crossing=self_crossing)
    # A triangle without an area has no side to test. Its longest side is a side of a
    # neighbor, so it adds nothing to the surface.
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    on_boundary &= np.any(normals != 0.0, axis=1)[faces]
    cut_copy = np.bincount(faces, minlength=count) > 1
    cut_copy &= beside_copy
    if bool(on_boundary.all()) and not bool(cut_copy.any()):
        return None
    if not bool(on_boundary.any()):  # no material left (a void that fills its body)
        return None

    total = np.bincount(faces, minlength=count)
    kept = np.bincount(faces, weights=on_boundary, minlength=count).astype(np.int64)
    complete = np.flatnonzero(kept == total)
    partial = (kept > 0) & (kept < total)
    face_of_piece = faces[len(uncut_index) :]
    chosen = np.flatnonzero(on_boundary[len(uncut_index) :] & partial[face_of_piece])
    parts, part_face = _fans(pieces, face_of_piece, chosen)
    face_index = np.concatenate([complete, part_face])
    order = np.argsort(face_index, kind="stable")
    cut_copy &= kept == total
    pieces_m, piece_face_index = _fans(
        pieces, face_of_piece, np.flatnonzero(cut_copy[face_of_piece])
    )
    return MaterialSurface(
        np.concatenate([triangles[complete], parts])[order],
        face_index[order],
        cut_faces=int(np.count_nonzero(partial)),
        internal_faces=int(np.count_nonzero(kept == 0)),
        pieces_m=pieces_m,
        piece_face_index=piece_face_index,
    )


def _fans(
    pieces: list[NDArray[np.float64]], face_of_piece: NDArray[np.int64], chosen: NDArray[np.int64]
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """The chosen pieces, in their order, as triangles, and the triangle of the mesh of each."""
    fans: list[NDArray[np.float64]] = []
    fan_piece: list[NDArray[np.int64]] = []
    for index, polygons in _by_corner_count(pieces, chosen):
        parts = polygons.shape[1] - 2
        fan = np.stack(
            [np.repeat(polygons[:, :1], parts, axis=1), polygons[:, 1:-1], polygons[:, 2:]], axis=2
        )
        fans.append(fan.reshape(-1, 3, 3))
        fan_piece.append(np.repeat(index, parts))
    if not fans:
        return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.int64)
    piece = np.concatenate(fan_piece)
    by_piece = np.argsort(piece, kind="stable")
    return np.concatenate(fans)[by_piece], face_of_piece[piece[by_piece]]


def _by_corner_count(
    pieces: list[NDArray[np.float64]], chosen: NDArray[np.int64]
) -> Iterator[tuple[NDArray[np.int64], NDArray[np.float64]]]:
    """The chosen pieces in groups with the same number of corners: their indices, and the corners,
    shape ``(pieces, corners, 3)``."""
    counts = np.array([len(pieces[k]) for k in chosen.tolist()], dtype=np.int64)
    for count in np.unique(counts).tolist():
        index = chosen[counts == count]
        yield index, np.array([pieces[k] for k in index.tolist()])


def _noise_m(mesh: SurfaceMesh) -> float:
    largest = float(np.abs(mesh.bounds_m).max())
    return max(_NOISE_FRACTION * mesh.diagonal_m, _NOISE_ULPS * float(np.spacing(largest)))


def _cuts(
    mesh: SurfaceMesh,
    structure: ShellStructure,
    triangles: NDArray[np.float64],
    noise_m: float,
    self_crossing: NDArray[np.bool_],
) -> tuple[dict[int, NDArray[np.float64]], NDArray[np.bool_]]:
    """For every triangle that other shells, or its own self-crossing shell, cut, the segments
    of the cuts in its plane.

    Returns:
        Segments of shape ``(k, 2, 3)`` by triangle, in the order of the triangles. A segment
        can reach beyond its triangle. And whether a triangle of these shells near each triangle
        can be a copy of a part of it (:data:`_COPY_ANGLE_RAD`).
    """
    assert structure.face_weights is not None
    contact_m = mesh.contact_tolerance_m
    boxes = np.stack([triangles.min(axis=1), triangles.max(axis=1)], axis=1)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    flat = lengths == 0.0
    normals = normals / np.where(flat, 1.0, lengths)[:, None]
    members = [shell.face_indices for shell in structure.shells]
    shell_boxes = np.array([[boxes[m, 0].min(axis=0), boxes[m, 1].max(axis=0)] for m in members])
    outward = structure.face_weights[:, None] * normals
    beside_copy = np.zeros(len(triangles), dtype=bool)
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
                near_pairs_of_one_shell(triangles[mine], normals[mine], contact_m)[1]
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
                cosine = np.einsum("ij,ij->i", outward[target], outward[other])
                beside_copy[target[cosine > math.cos(_COPY_ANGLE_RAD)]] = True
                segments, row = _segments_in_plane(
                    triangles[target, 0], normals[target], triangles[other], contact_m, noise_m
                )
                target = target[row]
                meets = _meets_triangle(segments, triangles[target], normals[target], noise_m)
                segment_parts.append(segments[meets])
                face_parts.append(target[meets])
    if not segment_parts:
        return {}, beside_copy
    face = np.concatenate(face_parts)
    segments = np.concatenate(segment_parts)
    if len(face) == 0:
        return {}, beside_copy
    # The broad phase can give a pair twice, and two triangles share each edge: keep each
    # segment once, whichever way it runs.
    step = segments[:, 1] - segments[:, 0]
    leading = step[np.arange(len(step)), np.argmax(step != 0.0, axis=1)]
    segments = np.where((leading < 0.0)[:, None, None], segments[:, ::-1], segments)
    rows = np.unique(np.column_stack([face, segments.reshape(-1, 6)]), axis=0)
    face, segments = rows[:, 0].astype(np.int64), rows[:, 1:].reshape(-1, 2, 3)
    starts = np.flatnonzero(np.r_[True, face[1:] != face[:-1]])
    by_face = {
        int(face[start]): part
        for start, part in zip(starts, np.split(segments, starts[1:]), strict=True)
    }
    return by_face, beside_copy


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
    normal = _cross(axis_u, triangle[2] - triangle[0])
    axis_v = _cross(normal / np.linalg.norm(normal), axis_u)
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
        if len(inside) <= _MEDIAN_CUT_SEGMENTS:
            done.extend(_split_few(polygon.tolist(), inside.tolist(), tolerance_m))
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


def _cross(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    """``numpy.cross`` of two single vectors, whose fixed cost is many times the arithmetic."""
    (ax, ay, az), (bx, by, bz) = a.tolist(), b.tolist()
    return np.array([ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx])


def _split_few(
    corners: list[_Corner], segments: list[_Segment], tolerance_m: float
) -> list[NDArray[np.float64]]:
    """The loop of :func:`_split` for a piece with few segments, with plain numbers.

    Nearly every piece has only a few segments, and a NumPy call on so few numbers costs many times
    the arithmetic. The operations are those of the array version, whose last digits depend on the
    processor: the library behind NumPy fuses a multiplication and an addition on some of them.
    Here every operation is rounded, so the same numbers give the same pieces on every processor.
    """
    done: list[NDArray[np.float64]] = []
    todo = [(corners, segments)]
    while todo:
        polygon, inside = todo.pop()
        first = 0
        while first < len(inside):
            (start_u, start_v), (end_u, end_v) = inside[first]
            first += 1
            u, v = end_u - start_u, end_v - start_v
            length = math.sqrt(v * v + u * u)
            across_u, across_v = -(v / length), u / length
            side = [
                (corner[0] - start_u) * across_u + (corner[1] - start_v) * across_v
                for corner in polygon
            ]
            if min(side) >= -tolerance_m or max(side) <= tolerance_m:
                continue  # it runs along the border of the piece
            rest = inside[first:]
            ends = [
                (
                    (a_u - start_u) * across_u + (a_v - start_v) * across_v,
                    (b_u - start_u) * across_u + (b_v - start_v) * across_v,
                )
                for (a_u, a_v), (b_u, b_v) in rest
            ]
            todo.append((_few_corners(polygon, side), _few_segments(rest, ends, tolerance_m)))
            todo.append(
                (
                    _few_corners(polygon, [-x for x in side]),
                    _few_segments(rest, [(-a, -b) for a, b in ends], tolerance_m),
                )
            )
            break
        else:
            done.append(np.array([corner[2:] for corner in polygon]))
    return done


def _few_corners(polygon: list[_Corner], side: list[float]) -> list[_Corner]:
    """:func:`_half_polygon` with plain numbers."""
    points: list[_Corner] = []
    here, before = side[-1], polygon[-1]
    for there, corner in zip(side, polygon, strict=True):
        if here * there < 0.0:
            part = here / (here - there)
            points.append([p + part * (q - p) for p, q in zip(before, corner, strict=True)])
        if there >= 0.0:
            points.append(corner)
        here, before = there, corner
    return points


def _few_segments(
    segments: list[_Segment], side: list[tuple[float, float]], tolerance_m: float
) -> list[_Segment]:
    """:func:`_half_segments` with plain numbers."""
    kept: list[_Segment] = []
    for segment, (a, b) in zip(segments, side, strict=True):
        if not (a > tolerance_m or b > tolerance_m):
            continue
        (a_u, a_v), (b_u, b_v) = start, end = segment
        if a < 0.0:
            part = a / (a - b)
            start = [a_u + part * (b_u - a_u), a_v + part * (b_v - a_v)]
        if b < 0.0:
            part = b / (b - a)
            end = [b_u + part * (a_u - b_u), b_v + part * (a_v - b_v)]
        u, v = end[0] - start[0], end[1] - start[1]
        if math.sqrt(u * u + v * v) > tolerance_m:
            kept.append([start, end])
    return kept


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
    if len(segments) <= _MEDIAN_CUT_SEGMENTS:
        return _clip_few_to_convex(segments, polygon.tolist(), tolerance_m)
    for k in range(len(polygon)):
        edge = polygon[k] - polygon[k - 1]
        inward = np.array([-edge[1], edge[0]]) / np.linalg.norm(edge)
        segments = _half_segments(segments, (segments - polygon[k - 1]) @ inward, tolerance_m)
    return segments


def _clip_few_to_convex(
    segments: NDArray[np.float64], polygon: list[list[float]], tolerance_m: float
) -> NDArray[np.float64]:
    """:func:`_clip_to_convex` with plain numbers, like :func:`_split_few`."""
    kept: list[_Segment] = segments.tolist()
    before_u, before_v = polygon[-1]
    for u, v in polygon:
        edge_u, edge_v = u - before_u, v - before_v
        length = math.sqrt(edge_v * edge_v + edge_u * edge_u)
        if length == 0.0:
            # Two corners of a needle fell on one point: the array version divides 0 by 0 here,
            # and no comparison with the result keeps a segment.
            return np.empty((0, 2, 2))
        inward_u, inward_v = -edge_v / length, edge_u / length
        side = [
            (
                (a_u - before_u) * inward_u + (a_v - before_v) * inward_v,
                (b_u - before_u) * inward_u + (b_v - before_v) * inward_v,
            )
            for (a_u, a_v), (b_u, b_v) in kept
        ]
        kept = _few_segments(kept, side, tolerance_m)
        before_u, before_v = u, v
    return np.array(kept, dtype=np.float64).reshape(-1, 2, 2)
