"""Whether separate bodies of a casting model touch on flat faces, and the kept answers.

The model panel withholds the surface area of such a model
(:mod:`mrfoundry.app.model_panel`). :func:`check_touching_faces` takes seconds for a million
triangles, so the import jobs of :mod:`mrfoundry.app.background_jobs` run it on the worker
thread through :func:`precompute_touching_faces`, and the panel reads the kept answer through
:func:`kept_touching_faces`. The module imports neither Qt nor PyVista, so a process that only
runs a job does not load them for this test.
"""

from __future__ import annotations

import weakref
from dataclasses import dataclass
from enum import Enum

import numpy as np

from mrfoundry.geometry import ImportWarningCode, SurfaceMesh
from mrfoundry.workflow import ImportResult

__all__ = [
    "TouchingFaces",
    "check_touching_faces",
    "contacts_cannot_be_checked",
    "kept_touching_faces",
    "precompute_touching_faces",
    "warnings_settle_the_area",
]

# Numerical tolerances of the touching-face test (:func:`check_touching_faces`), not physical
# constants. Two triangles count as lying in one plane when their unit normals fall in one
# cell of a grid of _SAME_PLANE_NORMAL per component, and their distances from the center of
# the bounding box in one cell of a grid of the contact tolerance of the mesh
# (``SurfaceMesh.contact_tolerance_m``). They touch when their outlines overlap by more than
# that tolerance across every edge, so faces that meet only along an edge or at a corner do not
# count. It is the offset of the material-boundary test of ``mrfoundry.geometry.shells``;
# both lie above the rounding of the coordinates (single precision in an STL file) and far
# below any wall of a casting model.
_SAME_PLANE_NORMAL = 2e-4
# Limits on the work of the touching-face test (software limits, not physical constants). A
# region of a plane is halved until comparing all its pairs costs at most _PAIRS_PER_TRIANGLE
# per triangle in it. Pairs are compared in chunks of about _PAIR_CHUNK (more only when one
# triangle alone has more partners), a limit on memory use. The whole search handles at most
# _BASE_WORK_LIMIT triangles and pairs, plus _WORK_PER_TRIANGLE for each triangle that shares
# a plane with an opposite one; then it gives up. The base is above the 1.5 million that a
# disc and a ring of 8000 sections in one plane need.
_PAIRS_PER_TRIANGLE = 16
_PAIR_CHUNK = 250_000
_BASE_WORK_LIMIT = 2_000_000
_WORK_PER_TRIANGLE = 10
# Bits of one integer that holds a cell of the plane grid: each normal component in units
# of _SAME_PLANE_NORMAL (at most 1 / 2e-4 = 5000 from zero, fits 14 bits with its sign
# offset) and the plane offset from the bounding-box center in units of
# the contact tolerance, at least 1e-6 of the diagonal (at most half a diagonal, 500000, fits
# 22 bits).
_NORMAL_BITS = 14
_OFFSET_BITS = 22


class TouchingFaces(Enum):
    """The answer of :func:`check_touching_faces`."""

    FOUND = "found"
    """Two faces touch."""
    NOT_FOUND = "not found"
    """The search ended and found no contact."""
    STOPPED = "stopped"
    """The search reached its work limit; it had found no contact, but there may be one."""


def check_touching_faces(mesh: SurfaceMesh) -> TouchingFaces:
    """Whether two triangles of ``mesh`` lie in one plane, face opposite ways and overlap.

    In a consistently oriented, closed surface every normal points away from the material,
    so two such triangles have material on both sides: two bodies touch there (or a body
    touches itself, or a core rests on the floor of a void), and neither triangle is surface
    the metal cools through. The triangles of one body never do this, nor do a body and the
    surface of a void in it, nor bodies that meet only along an edge or at a corner. The
    result means nothing for a surface whose normals are not consistently outwards (import
    warnings ``INCONSISTENT_WINDING`` and ``INVERTED``).

    The triangles are grouped by their plane, the normal and the distance from the center of
    the bounding box rounded on a grid (twice, the second grid shifted by half a cell, so
    that two planes that differ by rounding noise near a cell border of one grid share a cell
    of the other; a plane near a border in one component of each grid can be missed, and the
    area is then shown as before); only triangles of one group that face opposite ways are
    compared (:func:`_find_overlap`). It takes seconds for a million triangles, so the jobs
    that import a model run it on the worker thread (:func:`precompute_touching_faces`). The
    work is limited, so that no model holds up its import for long: if the limit is reached,
    the answer is ``STOPPED``, and the panel withholds an area it could not check instead of
    showing one that may be too large. That takes hundreds of long, thin triangles of both
    kinds that meet at one point or lie interleaved at a small distance.

    Curved faces that touch are found only where their triangles lie in one plane. A pin in a
    bore whose surface is divided into other facets is missed, and the area is then shown.
    """
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    kept = np.flatnonzero(lengths > 0.0)
    if len(kept) < 2:
        return TouchingFaces.NOT_FOUND
    corners = corners[kept]
    unit = normals[kept] / lengths[kept, None]
    center = mesh.bounds_m.mean(axis=0)
    offset = np.einsum("ij,ij->i", unit, corners.mean(axis=1) - center)
    tolerance = mesh.contact_tolerance_m
    count = len(corners)
    both_unit = np.concatenate([unit, -unit]) / _SAME_PLANE_NORMAL
    both_offset = np.concatenate([offset, -offset]) / tolerance
    for shift in (0.0, 0.5):
        # Each triangle once as itself and once flipped: a triangle and a flipped one in
        # the same cell lie in one plane and face opposite ways. A cell is one integer.
        normal_cells = np.floor(both_unit + shift).astype(np.int64) + (1 << (_NORMAL_BITS - 1))
        offset_cells = np.floor(both_offset + shift).astype(np.int64) + (1 << (_OFFSET_BITS - 1))
        cell = offset_cells.astype(np.uint64)
        for k in range(3):
            cell |= normal_cells[:, k].astype(np.uint64) << np.uint64(
                _OFFSET_BITS + k * _NORMAL_BITS
            )
        own, flipped = cell[:count], cell[count:]
        shared = np.intersect1d(own, flipped)
        if len(shared) == 0:
            continue
        own_order = np.argsort(own, kind="stable")
        flipped_order = np.argsort(flipped, kind="stable")
        own_start = np.searchsorted(own[own_order], shared)
        own_end = np.searchsorted(own[own_order], shared, side="right")
        flipped_start = np.searchsorted(flipped[flipped_order], shared)
        flipped_end = np.searchsorted(flipped[flipped_order], shared, side="right")
        first = own_order[_ranges(own_start, own_end)]
        second = flipped_order[_ranges(flipped_start, flipped_end)]
        groups = np.arange(len(shared))
        answer = _find_overlap(
            corners[np.concatenate([first, second])],
            unit[own_order[own_start]],
            np.concatenate(
                [
                    np.repeat(groups, own_end - own_start),
                    np.repeat(groups, flipped_end - flipped_start),
                ]
            ),
            len(first),
            tolerance,
        )
        if answer is not TouchingFaces.NOT_FOUND:
            return answer
    return TouchingFaces.NOT_FOUND


def _ranges(start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """The integers of every range ``start[k] <= i < end[k]``, one range after another."""
    sizes = end - start
    first = np.repeat(start - (np.cumsum(sizes) - sizes), sizes)
    result: np.ndarray = first + np.arange(sizes.sum())
    return result


@dataclass(frozen=True)
class _Outlines:
    """Triangles drawn in their plane: each array has one row per triangle.

    ``axes`` are the unit normals of the three edges; a triangle lies between ``axes_low``
    and ``axes_high`` along them, and between ``low`` and ``high`` along the plane's axes.
    """

    corners: np.ndarray  # (triangles, 3, 2)
    low: np.ndarray  # (triangles, 2)
    high: np.ndarray  # (triangles, 2)
    axes: np.ndarray  # (triangles, 3, 2)
    axes_low: np.ndarray  # (triangles, 3)
    axes_high: np.ndarray  # (triangles, 3)

    @classmethod
    def of(cls, corners: np.ndarray, normals: np.ndarray) -> _Outlines:
        """Draw each triangle (three points in space) in the plane with its ``normals`` row."""
        helper = np.eye(3)[np.argmin(np.abs(normals), axis=1)]
        axis_u = np.cross(normals, helper)
        axis_u /= np.linalg.norm(axis_u, axis=1, keepdims=True)
        axis_v = np.cross(normals, axis_u)
        flat = np.einsum("tcd,tkd->tck", corners, np.stack([axis_u, axis_v], axis=1))
        edges = np.roll(flat, -1, axis=1) - flat
        axes = np.stack([-edges[..., 1], edges[..., 0]], axis=-1)
        axes /= np.maximum(np.linalg.norm(axes, axis=-1, keepdims=True), np.finfo(float).tiny)
        along = np.einsum("tkd,tcd->tkc", axes, flat)
        return cls(
            flat, flat.min(axis=1), flat.max(axis=1), axes, along.min(axis=2), along.max(axis=2)
        )

    def meet_boxes(self, rows: np.ndarray, low: np.ndarray, high: np.ndarray) -> np.ndarray:
        """Whether triangle ``rows[k]`` meets the box from ``low[k]`` to ``high[k]``."""
        axes = self.axes[rows]
        center = np.einsum("tkd,td->tk", axes, (low + high) / 2)
        reach = np.einsum("tkd,td->tk", np.abs(axes), (high - low) / 2)
        meets: np.ndarray = (
            np.all((self.low[rows] <= high) & (self.high[rows] >= low), axis=1)
            & np.all(self.axes_low[rows] <= center + reach, axis=1)
            & np.all(self.axes_high[rows] >= center - reach, axis=1)
        )
        return meets

    def any_pair_overlaps(self, a: np.ndarray, b: np.ndarray, tolerance: float) -> bool:
        """Whether for some ``k`` triangles ``a[k]`` and ``b[k]`` overlap by more than
        ``tolerance`` across every edge of both (separating axis test)."""
        near = np.all(
            np.minimum(self.high[a], self.high[b]) - np.maximum(self.low[a], self.low[b])
            > tolerance,
            axis=1,
        )
        a, b = a[near], b[near]
        crossing = self._overlap_along_edges(a, b, tolerance)
        a, b = a[crossing], b[crossing]
        return bool(np.any(self._overlap_along_edges(b, a, tolerance)))

    def _overlap_along_edges(self, a: np.ndarray, b: np.ndarray, tolerance: float) -> np.ndarray:
        """Whether ``a[k]`` and ``b[k]`` overlap by more than ``tolerance`` across every edge
        of ``a[k]``."""
        along = np.einsum("pkd,pcd->pkc", self.axes[a], self.corners[b])
        overlap = np.minimum(self.axes_high[a], along.max(axis=2)) - np.maximum(
            self.axes_low[a], along.min(axis=2)
        )
        crossing: np.ndarray = np.all(overlap > tolerance, axis=1)
        return crossing


def _find_overlap(
    corners: np.ndarray,
    group_normals: np.ndarray,
    group: np.ndarray,
    first_count: int,
    tolerance: float,
) -> TouchingFaces:
    """Whether two triangles of one group that face opposite ways overlap in their plane.

    The first ``first_count`` triangles face along the normal of their ``group``, the others
    against it. Comparing every pair of a group would cost the square of its size, so each
    group starts with the region both kinds share, and a region is halved until it holds few
    pairs or only one kind. The halves are cut along the axis that leaves fewer pairs. A
    triangle goes to every half its outline meets, not only its bounding box, so the long
    triangles of a round face separate too. ``STOPPED`` when the work limit is reached
    (:func:`check_touching_faces`).
    """
    outlines = _Outlines.of(corners, group_normals[group])
    work_left = _BASE_WORK_LIMIT + _WORK_PER_TRIANGLE * len(corners)
    # One entry per triangle and region it meets; regions are numbered from zero.
    rows, region = np.arange(len(corners)), group
    region_low = np.full((len(group_normals), 2), -np.inf)
    region_high = np.full((len(group_normals), 2), np.inf)
    while len(rows):
        work_left -= len(rows)
        if work_left < 0:
            return TouchingFaces.STOPPED
        # Shrink each region to the part both kinds reach. A region where they share no more
        # than the tolerance holds no overlap: one kind is missing, or they meet at an edge.
        regions = len(region_low)
        kind = np.where(rows < first_count, 0, regions) + region
        low = np.full((2 * regions, 2), np.inf)
        high = np.full((2 * regions, 2), -np.inf)
        for d in range(2):
            np.minimum.at(low[:, d], kind, outlines.low[rows, d])
            np.maximum.at(high[:, d], kind, outlines.high[rows, d])
        low = np.maximum(low[:regions], low[regions:])
        high = np.minimum(high[:regions], high[regions:])
        alive = np.all(high - low > tolerance, axis=1)
        region_low = np.maximum(region_low, low)
        region_high = np.minimum(region_high, high)
        alive &= np.all(region_low <= region_high, axis=1)
        kept = alive[region]
        rows, region = rows[kept], region[kept]
        region_low[~alive] = region_high[~alive] = 0.0  # empty now, and maybe not finite
        # Compare the pairs of the regions that hold few, or that are too small to halve.
        counts = _kind_counts(rows < first_count, region, regions)
        pairs = counts[0] * counts[1]
        small = np.all(region_high - region_low <= tolerance, axis=1)
        compare = (pairs <= _PAIRS_PER_TRIANGLE * counts.sum(axis=0)) | small
        work_left -= int(pairs[compare].sum())
        if work_left < 0:
            return TouchingFaces.STOPPED
        chosen = compare[region]
        if _any_pair_in_regions(outlines, rows[chosen], region[chosen], first_count, tolerance):
            return TouchingFaces.FOUND
        rows, region = rows[~chosen], region[~chosen]
        if len(rows) == 0:
            return TouchingFaces.NOT_FOUND
        # Halve the others along the axis that leaves fewer pairs.
        middle = (region_low + region_high) / 2
        halves = []
        costs = []
        for d in range(2):
            lower_high, upper_low = region_high.copy(), region_low.copy()
            lower_high[:, d] = upper_low[:, d] = middle[:, d]
            in_lower = outlines.meet_boxes(rows, region_low[region], lower_high[region])
            in_upper = outlines.meet_boxes(rows, upper_low[region], region_high[region])
            halves.append((in_lower, in_upper, lower_high, upper_low))
            costs.append(
                sum(
                    np.prod(_kind_counts(rows[half] < first_count, region[half], regions), axis=0)
                    for half in (in_lower, in_upper)
                )
            )
        size = region_high - region_low
        along_v = (costs[1] < costs[0]) | ((costs[1] == costs[0]) & (size[:, 1] > size[:, 0]))
        # Never cut a side below the tolerance: where many triangles meet at one point, that
        # side can look cheaper at every step while the other one stays long.
        along_v = np.where(size[:, 0] <= tolerance, True, along_v)
        along_v = np.where(size[:, 1] <= tolerance, False, along_v)
        in_lower = np.where(along_v[region], halves[1][0], halves[0][0])
        in_upper = np.where(along_v[region], halves[1][1], halves[0][1])
        lower_high = np.where(along_v[:, None], halves[1][2], halves[0][2])
        upper_low = np.where(along_v[:, None], halves[1][3], halves[0][3])
        region_low = np.concatenate([region_low, upper_low])
        region_high = np.concatenate([lower_high, region_high])
        rows = np.concatenate([rows[in_lower], rows[in_upper]])
        region = np.concatenate([region[in_lower], region[in_upper] + regions])
        used, region = np.unique(region, return_inverse=True)
        region_low, region_high = region_low[used], region_high[used]
    return TouchingFaces.NOT_FOUND


def _kind_counts(is_first: np.ndarray, region: np.ndarray, regions: int) -> np.ndarray:
    """The entries of each region, shape ``(2, regions)``: the first kind, then the second."""
    return np.stack(
        [
            np.bincount(region[is_first], minlength=regions),
            np.bincount(region[~is_first], minlength=regions),
        ]
    )


def _any_pair_in_regions(
    outlines: _Outlines,
    rows: np.ndarray,
    region: np.ndarray,
    first_count: int,
    tolerance: float,
) -> bool:
    """Whether two triangles of different kinds in one region overlap; compares all pairs."""
    is_first = rows < first_count
    a_rows, a_region = rows[is_first], region[is_first]
    order = np.argsort(region[~is_first], kind="stable")
    b_rows, b_region = rows[~is_first][order], region[~is_first][order]
    start = np.searchsorted(b_region, a_region)
    end = np.searchsorted(b_region, a_region, side="right")
    before = np.cumsum(end - start)
    begin = 0
    while begin < len(a_rows):
        done = before[begin - 1] if begin else 0
        stop = max(begin + 1, int(np.searchsorted(before, done + _PAIR_CHUNK, side="right")))
        part = slice(begin, stop)
        a = np.repeat(a_rows[part], end[part] - start[part])
        b = b_rows[_ranges(start[part], end[part])]
        if outlines.any_pair_overlaps(a, b, tolerance):
            return True
        begin = stop
    return False


_touching_faces: weakref.WeakKeyDictionary[SurfaceMesh, TouchingFaces] = weakref.WeakKeyDictionary()
"""The answers of :func:`precompute_touching_faces`, kept as long as their surface.

A surface is immutable and is compared by identity, so an answer never goes stale.
"""


def precompute_touching_faces(result: ImportResult) -> None:
    """Run :func:`check_touching_faces` on ``result.mesh`` and keep the answer for the panel.

    The jobs that import a model call this on the worker thread, so that the panel on the GUI
    thread only reads the answer. Nothing is computed for a result whose area does not depend
    on it: a surface that is not watertight, or :func:`warnings_settle_the_area`. For a surface
    with wrong normals :func:`contacts_cannot_be_checked` is asked instead, which keeps its answer.
    """
    if not result.mesh.is_watertight or contacts_cannot_be_checked(result):
        return
    if not warnings_settle_the_area(result):
        _touching_faces[result.mesh] = check_touching_faces(result.mesh)


def warnings_settle_the_area(result: ImportResult) -> bool:
    """Whether the import warnings make :func:`check_touching_faces` needless or meaningless.

    A warning about bodies that overlap, or about a surface that runs through itself, withholds
    the area anyway, and the test means nothing for normals that are not consistently outwards:
    :func:`contacts_cannot_be_checked` then says whether the area is withheld.
    """
    return any(
        w.code
        in (
            ImportWarningCode.OVERLAPPING_SHELLS,
            ImportWarningCode.SELF_CROSSING,
            ImportWarningCode.INCONSISTENT_WINDING,
            ImportWarningCode.INVERTED,
        )
        for w in result.warnings
    )


def contacts_cannot_be_checked(result: ImportResult) -> bool:
    """Whether the closed surface has several bodies that may touch, but its normals are wrong.

    :func:`check_touching_faces` means nothing for such normals (import warnings
    ``INCONSISTENT_WINDING`` and ``INVERTED``), and after the first of them the import has not
    looked for overlaps either. So the area may count faces inside the metal, unless the bodies
    are clearly apart (:func:`_bodies_may_meet`). The area of a single body does not depend on
    the orientation of its triangles. Whether one body runs through itself is not known after
    ``INCONSISTENT_WINDING`` either, for a single body as for several.
    """
    codes = {w.code for w in result.warnings}
    if codes.isdisjoint({ImportWarningCode.INCONSISTENT_WINDING, ImportWarningCode.INVERTED}):
        return False
    mesh = result.mesh
    kept = _may_meet.get(mesh)
    if kept is None:
        kept = _may_meet[mesh] = _bodies_may_meet(mesh)
    return kept


_may_meet: weakref.WeakKeyDictionary[SurfaceMesh, bool] = weakref.WeakKeyDictionary()
"""The answers of :func:`_bodies_may_meet`, kept like those of :func:`check_touching_faces`."""


def _bodies_may_meet(mesh: SurfaceMesh) -> bool:
    """Whether a surface of several bodies has two closed shells whose bounding boxes nearly meet.

    Shells whose boxes are apart by more than the contact tolerance along one axis cannot touch or
    overlap, whatever their normals. Boxes that are not say nothing: the shells may be apart.

    A body with voids is a single body, but only consistently oriented shells tell a void from a
    body: in any other surface every closed shell counts as a body. Beside another body the voids
    are compared too, because a void can touch the outside of its body or another void. The box of
    a void meets that of its body, so the answer is then always yes. A flat shell of a consistently
    oriented surface is no body: it encloses nothing (as in
    :func:`mrfoundry.geometry.separate_bodies.metal_bodies`), and the import names it as overlapping
    when its faces lie on or in the metal.
    """
    from mrfoundry.geometry.shells import ShellRole, find_shells

    structure = find_shells(mesh)
    shells = structure.shells
    if sum(shell.role is ShellRole.BODY for shell in shells) < 2:
        return False
    corners = mesh.triangles_m
    tolerance_m = mesh.contact_tolerance_m
    if structure.oriented:
        a, b, c = np.moveaxis(corners, 1, 0)
        triangle_m2 = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
        shells = tuple(
            shell
            for shell in shells
            if abs(shell.volume_m3) > tolerance_m * float(triangle_m2[shell.face_indices].sum())
        )
        if sum(shell.role is ShellRole.BODY for shell in shells) < 2:
            return False
    low = np.array([corners[shell.face_indices].min(axis=(0, 1)) for shell in shells])
    high = np.array([corners[shell.face_indices].max(axis=(0, 1)) for shell in shells])
    for k in range(len(shells) - 1):
        gap_m = np.maximum(low[k + 1 :] - high[k], low[k] - high[k + 1 :]).max(axis=1)
        if np.any(gap_m <= tolerance_m):
            return True
    return False


def kept_touching_faces(mesh: SurfaceMesh) -> TouchingFaces:
    """The answer a job kept for ``mesh``, or computed here if no job prepared the mesh."""
    kept = _touching_faces.get(mesh)
    return check_touching_faces(mesh) if kept is None else kept
