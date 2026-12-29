"""Which triangles of a surface mesh belong to the same connected body.

A casting can be exported as several closed shells (:mod:`mrfoundry.geometry.shells`): a riser
that stands on it, a rib that reaches into it, the wall of a cavity. :func:`separate_bodies`
puts the shells of one connected piece of metal together, so that two triangles have the same
label exactly when they bound the same piece:

1. **Shells that meet.** Two shells whose surfaces cross or touch, at a face, an edge or a
   point, are one body. Surfaces closer than the contact tolerance
   (:func:`~mrfoundry.geometry.surface_mesh.contact_tolerance_m`)
   count as touching, as in :mod:`.material_surface`. The caller can give a larger width, that of
   the gaps which the tessellation of a STEP file leaves between bodies that touch
   (:func:`~mrfoundry.geometry.surface_mesh.contact_gap_m`).
2. **Shells inside each other.** The groups of step 1 do not touch, so each lies wholly inside
   or wholly outside every shell of another group. A group with material around it belongs to
   the innermost group that encloses it: the wall of a cavity to the body it is a cavity of. A
   group with no material around it is a body of its own, also when it lies in the cavity of
   another body. The material is that of :mod:`.shells`: the material count, or the parity rule
   for a mesh that is not consistently oriented.

What follows from it: the surface point nearest to a point of the metal lies on the surface of
the body that holds the point, because a straight way into another body leaves the first one
through its own surface.

Not covered. A single shell that encloses two pieces of metal (they share an edge of the mesh),
and a cavity that cuts its body in two, count as one body.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import (
    ShellRole,
    ShellStructure,
    _box_pairs,
    _enclosures,
    _ShellGeometry,
    find_shells,
)
from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = ["MetalBody", "gap_between_m", "metal_bodies", "separate_bodies"]

_PAIR_BLOCK: Final = 50_000
"""Pairs of triangles tested at once: a software limit on memory use. It does not change the
result."""

_SIDES: Final = ((0, 1), (1, 2), (2, 0))
"""The sides of a triangle as pairs of corners."""


def separate_bodies(
    mesh: SurfaceMesh,
    structure: ShellStructure | None = None,
    *,
    contact_gap_m: float = 0.0,
    check_cancelled: Callable[[], None] | None = None,
) -> NDArray[np.int64]:
    """Label (0, 1, ...) of the connected body of every triangle (module docstring).

    Args:
        mesh: A watertight surface mesh. On an open one the result means nothing.
        structure: Its shells, from :func:`~mrfoundry.geometry.shells.find_shells`, when the
            caller has them already.
        contact_gap_m: Shells at most this far apart count as touching, when it is more than the
            contact tolerance.
        check_cancelled: Called before every shell, every pair of near shells and every block
            of triangle pairs; raises to stop. It does not change the result.

    Returns:
        One label per row of :attr:`~.SurfaceMesh.faces`, numbered in the order of the first
        triangle of each body.
    """
    check = _never_cancelled if check_cancelled is None else check_cancelled
    if structure is None:
        structure = find_shells(mesh)
    count = len(structure.shells)
    if count < 2:
        return np.zeros(len(mesh.faces), dtype=np.int64)
    triangles = mesh.triangles_m
    diagonal_m = mesh.diagonal_m
    contact_m = max(mesh.contact_tolerance_m, contact_gap_m)
    shells = [
        _ShellGeometry(
            mesh.vertices_m,
            mesh.faces[shell.face_indices],
            triangles[shell.face_indices],
            shell.volume_m3,
        )
        for shell in structure.shells
    ]
    bounds = np.array([shell.bounds for shell in shells])

    # 1. Shells that meet.
    boxes = _tight_boxes(triangles)
    members = [shell.face_indices for shell in structure.shells]
    group = np.arange(count)
    for i in range(count):
        near = np.all(
            (bounds[i, 0] <= bounds[:, 1] + contact_m) & (bounds[:, 0] <= bounds[i, 1] + contact_m),
            axis=1,
        )
        for j in np.flatnonzero(near[:i]).tolist():
            if group[i] != group[j] and _meet(
                triangles[members[i]],
                triangles[members[j]],
                boxes[members[i]],
                boxes[members[j]],
                contact_m,
                check,
            ):
                group[group == group[i]] = group[j]

    # 2. Groups with material around them. Any point of a group will do: its surface is
    # connected and meets no shell of another group.
    names = np.unique(group)
    points = np.array([shells[np.flatnonzero(group == g)[0]].triangles[0, 0] for g in names])
    crossings = []
    for shell in shells:
        check()
        crossings.append(_enclosures(points, shell, diagonal_m))
    enclosures = np.array(crossings).T
    enclosures[names[:, None] == group] = 0
    if structure.oriented:
        signs = np.array([shell.role_sign for shell in structure.shells])
        in_material = enclosures @ signs > 0
    else:
        # The sign of a crossing means nothing here, only whether their number is odd.
        enclosures %= 2
        in_material = np.count_nonzero(enclosures, axis=1) % 2 == 1
    around = [np.unique(group[row != 0]) for row in enclosures]
    depth = {int(g): len(a) for g, a in zip(names, around, strict=True)}
    parent = {
        int(g): max(a.tolist(), key=depth.__getitem__) if inside else int(g)
        for g, a, inside in zip(names, around, in_material, strict=True)
    }
    # From the outside in, so that the parent of a group has its final label.
    final: dict[int, int] = {}
    for g in sorted(parent, key=depth.__getitem__):
        final[g] = g if parent[g] == g else final[parent[g]]
    per_shell = np.array([final[g] for g in group.tolist()])
    # The shells are in the order of their first triangle, so their labels are too.
    _, first, inverse = np.unique(per_shell, return_index=True, return_inverse=True)
    label = np.argsort(np.argsort(first))[inverse]
    result: NDArray[np.int64] = label[structure.face_shell]
    return result


@dataclass(frozen=True)
class MetalBody:
    """One connected body of a surface mesh.

    Attributes:
        volume_m3: Volume of its shells, less that of its voids. Where its shells overlap, the
            overlap counts more than once: then only ``max_volume_m3`` says something.
        max_volume_m3: Volume of its shells without taking its voids away. It is never less than
            the volume of the metal, however the shells overlap.
        overlaps: Whether one of its shells is among those named as overlapping.
    """

    volume_m3: float
    max_volume_m3: float
    overlaps: bool


def metal_bodies(
    mesh: SurfaceMesh,
    *,
    overlapping: Collection[int] = (),
    contact_gap_m: float = 0.0,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[MetalBody, ...]:
    """The connected bodies of a surface mesh that holds more than one, else an empty tuple.

    A shell that is on average thinner than twice the contact tolerance (a stray sheet) holds no
    metal. It does not count, and it does not join two bodies that it touches.

    Args:
        mesh: A watertight surface mesh. For one that is not consistently oriented the result is
            empty, because its bodies cannot be told apart reliably.
        overlapping: Indices of the shells that overlap, from
            :func:`~mrfoundry.geometry.shells.overlapping_shells`, for :attr:`MetalBody.overlaps`.
        contact_gap_m: As for :func:`separate_bodies`.
        check_cancelled: As for :func:`separate_bodies`.

    Returns:
        The bodies, in the order of their first triangle.
    """
    structure = find_shells(mesh)
    if not structure.oriented or len(structure.shells) < 2:
        return ()
    a, b, c = np.moveaxis(mesh.triangles_m, 1, 0)
    triangle_m2 = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
    area_m2 = np.bincount(structure.face_shell, triangle_m2)
    volume_m3 = np.abs([shell.volume_m3 for shell in structure.shells])
    # The contact tolerance on each side: a plate as thin as twice that is a sheet.
    is_metal = volume_m3 > mesh.contact_tolerance_m * area_m2
    if np.count_nonzero(is_metal) < 2:
        return ()
    overlaps = np.isin(np.arange(len(structure.shells)), list(overlapping))
    if not np.all(is_metal):
        overlaps = overlaps[is_metal]
        mesh = SurfaceMesh(mesh.vertices_m, mesh.faces[is_metal[structure.face_shell]])
        structure = find_shells(mesh)
    label = separate_bodies(
        mesh, structure, contact_gap_m=contact_gap_m, check_cancelled=check_cancelled
    )
    count = int(label.max()) + 1
    if count < 2:
        return ()
    shells = structure.shells
    of_shell = np.array([label[shell.face_indices[0]] for shell in shells])
    signed_m3 = [shell.material_volume_m3 for shell in shells]
    bodies_m3 = [
        shell.material_volume_m3 if shell.role is ShellRole.BODY else 0.0 for shell in shells
    ]
    return tuple(
        MetalBody(float(volume), float(largest), bool(number))
        for volume, largest, number in zip(
            np.bincount(of_shell, signed_m3),
            np.bincount(of_shell, bodies_m3),
            np.bincount(of_shell, overlaps),
            strict=True,
        )
    )


def gap_between_m(
    first_m: NDArray[np.float64], second_m: NDArray[np.float64], limit_m: float
) -> float:
    """The smallest distance between two sets of triangles that do not meet.

    Args:
        first_m: Corners of the triangles of one body, shape ``(n, 3, 3)``.
        second_m: Corners of those of the other body, shape ``(m, 3, 3)``.
        limit_m: A length that the distance does not exceed. The closer it is, the fewer pairs
            are measured.

    Returns:
        The distance, at most ``limit_m``. For triangles that cross it means nothing.
    """
    gap_m = float(limit_m)
    boxes = _tight_boxes(np.concatenate([first_m, second_m]))
    for rows_a, rows_b in _box_pairs(boxes[: len(first_m)], boxes[len(first_m) :], gap_m):
        for start in range(0, len(rows_a), _PAIR_BLOCK):
            block = slice(start, start + _PAIR_BLOCK)
            a, b = first_m[rows_a[block]], second_m[rows_b[block]]
            near = _not_separated(a, b, gap_m)
            a, b = a[near], b[near]
            if len(a) == 0:
                continue
            for one, other in ((a, b), (b, a)):
                for corner in range(3):
                    gap_m = min(gap_m, float(_point_triangle_m(one[:, corner], other).min()))
            for p, q in _SIDES:
                for r, s in _SIDES:
                    between = _between_lines_m(a[:, p], a[:, q], b[:, r], b[:, s])
                    gap_m = min(gap_m, float(between.min()))
    return gap_m


def _never_cancelled() -> None:
    """The check of a caller that cannot cancel."""


def _tight_boxes(triangles: NDArray[np.float64]) -> NDArray[np.float64]:
    """A box around every triangle, shape ``(n, 2, 3)``, all along the same three axes.

    Long thin triangles that lie across the coordinate axes (a tilted cylinder) have large boxes
    that overlap many others. Along the principal axes of the sides of all triangles, weighted
    by length, they are thin. The axes with the smaller boxes are taken; they only decide how
    many pairs are tested.
    """
    sides = np.concatenate([triangles[:, q] - triangles[:, p] for p, q in _SIDES])
    lengths = np.sqrt(_dot(sides, sides))
    weights = np.divide(1.0, lengths, out=np.zeros(len(sides)), where=lengths > 0.0)
    axes = np.linalg.eigh((sides * weights[:, None]).T @ sides)[1]
    choices = []
    for corners in (triangles, triangles @ axes):
        boxes = np.stack([corners.min(axis=1), corners.max(axis=1)], axis=1)
        x, y, z = (boxes[:, 1] - boxes[:, 0]).T
        choices.append((float(np.sum(x * y + y * z + z * x)), boxes))
    result: NDArray[np.float64] = min(choices, key=lambda choice: choice[0])[1]
    return result


def _meet(
    a: NDArray[np.float64],
    b: NDArray[np.float64],
    boxes_a: NDArray[np.float64],
    boxes_b: NDArray[np.float64],
    contact_m: float,
    check_cancelled: Callable[[], None],
) -> bool:
    """Whether the triangles ``a`` and ``b`` of two shells cross or come within ``contact_m``.
    ``boxes_a`` and ``boxes_b`` are their :func:`_tight_boxes`."""
    check_cancelled()
    # Twice the tolerance: the coordinates along other axes are rounded.
    for rows_a, rows_b in _box_pairs(boxes_a, boxes_b, 2.0 * contact_m):
        for start in range(0, len(rows_a), _PAIR_BLOCK):
            check_cancelled()
            block = slice(start, start + _PAIR_BLOCK)
            if _any_pair_meets(a[rows_a[block]], b[rows_b[block]], contact_m):
                return True
    return False


def _any_pair_meets(
    first: NDArray[np.float64], second: NDArray[np.float64], contact_m: float
) -> bool:
    """Whether the triangles of any pair (shape ``(n, 3, 3)`` each) come within ``contact_m``.

    The closest points of two triangles that do not cross are a corner of one and a point of
    the other, or a point on a side of each. Triangles that cross have a side of one that
    passes through the other.
    """
    near = _not_separated(first, second, contact_m)
    first, second = first[near], second[near]
    if len(first) == 0:
        return False
    for one, other in ((first, second), (second, first)):
        for corner in range(3):
            if np.any(_point_triangle_m(one[:, corner], other) <= contact_m):
                return True
        for p, q in _SIDES:
            if np.any(_passes_through(one[:, p], one[:, q], other, contact_m)):
                return True
    for p, q in _SIDES:
        for r, s in _SIDES:
            gap_m = _between_lines_m(first[:, p], first[:, q], second[:, r], second[:, s])
            if np.any(gap_m <= contact_m):
                return True
    return False


def _not_separated(
    first: NDArray[np.float64], second: NDArray[np.float64], contact_m: float
) -> NDArray[np.intp]:
    """Rows of the pairs that the plane of neither triangle separates by more than twice
    ``contact_m``: a quick test that leaves few pairs for the exact ones.

    It compares the extents of both triangles along each normal. Triangles are at least as far
    apart as their extents along any direction, so a normal that is mostly rounding noise (a
    sliver) drops no pair that meets, and one of length 0 drops none. The factor 2 keeps the
    rounding of a gap of exactly ``contact_m`` out of the answer.
    """
    near: NDArray[np.intp] = np.arange(len(first))
    for one in (first, second):
        a, b, plane = first[near], second[near], one[near]
        origin = plane[:, :1]
        normal = np.cross(plane[:, 1] - plane[:, 0], plane[:, 2] - plane[:, 0])
        along_a = np.einsum("nkj,nj->nk", a - origin, normal)
        along_b = np.einsum("nkj,nj->nk", b - origin, normal)
        gap = np.maximum(
            along_b.min(axis=1) - along_a.max(axis=1), along_a.min(axis=1) - along_b.max(axis=1)
        )
        near = near[gap <= 2.0 * contact_m * np.sqrt(_dot(normal, normal))]
    return near


def _dot(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    product: NDArray[np.float64] = np.einsum("ij,ij->i", a, b)
    return product


def _ratio(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    """``a / b``, NaN where ``b`` is 0."""
    ratio: NDArray[np.float64] = np.divide(a, b, out=np.full(len(a), np.nan), where=b != 0.0)
    return ratio


def _point_triangle_m(
    point: NDArray[np.float64], triangle: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Distance from each point to its triangle."""
    distance = np.full(len(point), np.inf)
    for p, q in _SIDES:
        start, side = triangle[:, p], triangle[:, q] - triangle[:, p]
        along = np.clip(np.nan_to_num(_ratio(_dot(point - start, side), _dot(side, side))), 0, 1)
        off = point - start - along[:, None] * side
        distance = np.minimum(distance, np.sqrt(_dot(off, off)))
    over, off = _above(point, triangle)
    return np.where(over, np.minimum(distance, np.sqrt(_dot(off, off))), distance)


def _above(
    point: NDArray[np.float64], triangle: NDArray[np.float64]
) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
    """Whether the foot of the perpendicular from each point to the plane of its triangle lies
    in the triangle, and the way from there to the point (``False`` and NaN without an area).

    The foot is a point of the triangle also where the normal of a sliver is mostly rounding
    noise, so the way is never too short."""
    u, v = triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0]
    normal = np.cross(u, v)
    square = _dot(normal, normal)
    w = point - triangle[:, 0]
    s = _ratio(_dot(np.cross(w, v), normal), square)
    t = _ratio(_dot(np.cross(u, w), normal), square)
    # A comparison with NaN is False.
    return (s >= 0.0) & (t >= 0.0) & (s + t <= 1.0), w - s[:, None] * u - t[:, None] * v


def _passes_through(
    start: NDArray[np.float64],
    end: NDArray[np.float64],
    triangle: NDArray[np.float64],
    contact_m: float,
) -> NDArray[np.bool_]:
    """Whether each segment crosses its triangle, within ``contact_m``."""
    normal = np.cross(triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0])
    along = _ratio(-_dot(start - triangle[:, 0], normal), _dot(end - start, normal))
    over, off = _above(start + along[:, None] * (end - start), triangle)
    crosses: NDArray[np.bool_] = (
        (along >= 0.0) & (along <= 1.0) & over & (_dot(off, off) <= contact_m * contact_m)
    )
    return crosses


def _between_lines_m(
    p: NDArray[np.float64],
    q: NDArray[np.float64],
    r: NDArray[np.float64],
    s: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Distance of the segments ``pq`` and ``rs`` where the closest points of their lines lie on
    both; infinite elsewhere (then an end is closest)."""
    d, e, w = q - p, s - r, p - r
    a, b, c = _dot(d, d), _dot(d, e), _dot(e, e)
    f, g = _dot(d, w), _dot(e, w)
    square = a * c - b * b
    along_d = _ratio(b * g - c * f, square)
    along_e = _ratio(a * g - b * f, square)
    on = (along_d >= 0.0) & (along_d <= 1.0) & (along_e >= 0.0) & (along_e <= 1.0)
    off = w + np.nan_to_num(along_d)[:, None] * d - np.nan_to_num(along_e)[:, None] * e
    return np.where(on, np.sqrt(_dot(off, off)), np.inf)
