"""Radius of the largest sphere inside the casting, with a proven bound of its error.

The largest value of the distance field is the radius of a sphere around a voxel center. The
largest sphere inside the solid is seldom centered there, so that value is too small by up to
half a voxel diagonal. :func:`inscribed_radius` searches between the voxel centers. It returns

* ``r``, the exact distance from a point in the solid to its surface, so never more than the
  radius of the largest sphere, and
* an upper bound of that radius: the error of ``r`` is at most the difference.

Both are for the surface *mesh*; how well the mesh follows a curved surface is another matter.

**Search.** The voxels whose center is inside are cubes that could hold the center of a larger
sphere. A cube is discarded when a bound of the distance everywhere in it is not above ``r`` by
more than the tolerance. Blocks of voxels are tried before single voxels, which settles large flat
walls quickly. Then the cubes with the largest bounds are halved in every direction first, and a
climb from the most promising of them raises ``r``. The search ends when no cube is left, or when
a number of cubes has needed a linear program (below). The limit counts cubes, not time, so the
result does not depend on the computer. A search that ends at the limit gives a warning when the
error can be above :data:`INSCRIBED_RADIUS_WARNING_VOXELS`; the bound is known in every case.

**Two bounds**, for a cube with center ``c`` and half diagonal ``e``. Both are derived here, not
taken from the literature.

1. The distance to the surface changes by at most the length of a step, so it is at most
   ``d(c) + e`` in the cube.
2. The distance ``d_i`` to one triangle is a convex function of the point, because a triangle is
   a convex set. For weights ``w_i >= 0`` that add up to 1, the smallest of the ``d_i`` is at
   most their weighted mean. The mean is convex as well, so in the cube it is largest at a
   corner. The largest corner value of the mean therefore bounds the distance in the cube, for
   *any* triangles and *any* weights. A linear program looks for good weights, and the bound is
   evaluated with the weights it gives, so an inexact solution can only make the bound larger.

The second bound does the work on flat walls: between two parallel faces, equal weights give
half the wall thickness at once.

**Voxels cut by the surface.** The voxel fill does not test the center ``c`` of a voxel but a
point ``p`` a tiny step beside it (:mod:`mrfoundry.mesh.voxelization`). Two things follow.

* Let ``x`` be the center of the largest sphere, and its voxel not counted as inside. Then
  ``p`` is outside the solid and the segment from ``x`` to ``p`` crosses the surface, so the
  radius is at most half a voxel diagonal plus that step. Such voxels are not searched; the
  upper bound is never below this length instead. It matters only for a solid that is less
  than about two voxels thick everywhere.
* The center of a voxel that counts as inside can lie just outside. It is known to be inside
  only when it is farther from the surface than the step, and only then its distance counts
  for ``r`` and a climb can start there.

**Rounding.** The distances to triangles at the corners are those to points *on* the triangles,
so their errors are a few roundings of a coordinate, however thin the triangle is. The upper
bound contains :data:`ROUNDING_EPS64` for them.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh.alignment import coordinate_band_voxels
from mrfoundry.native import TriangleBvh

if TYPE_CHECKING:
    from mrfoundry.geometry.material_surface import MaterialSurface
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "INSCRIBED_RADIUS_ERROR_QUANTITY",
    "INSCRIBED_RADIUS_TOLERANCE_VOXELS",
    "INSCRIBED_RADIUS_WARNING_VOXELS",
    "MAX_PROGRAM_CUBES",
    "ROUNDING_EPS64",
    "InscribedRadius",
    "inscribed_radius",
]

type _Floats = NDArray[np.float64]

INSCRIBED_RADIUS_TOLERANCE_VOXELS: Final = 1e-3
"""Error of the radius, in voxels, at which the search ends (ADR 0015, test 1b). A numerical
tolerance, not a physical constant."""

INSCRIBED_RADIUS_WARNING_VOXELS: Final = 0.05
"""Possible error of the radius, in voxels, above which there is a warning (rule 11). Our own
choice, not a physical constant and not from the literature: at the work limit two sleeves, a pipe
and two plates split into small triangles had 0.002 to 0.042 voxels
(``docs/measurements/largest-sphere.md``; a longer pipe with more sides can pass the limit), far
below the error of up to half a voxel diagonal of the largest value at a voxel center."""

MAX_PROGRAM_CUBES: Final = 40_000
"""Number of cubes after which the search ends that needed a linear program for the second
bound. A software limit, not a physical constant: such a cube takes 0.2 to 0.4 ms, and every
other cube is decided in much less time. Curved walls of constant thickness reach it, and flat
ones whose faces are split into triangles only a few voxels large. The first pass over the voxels
comes before the limit; it takes about 14 us for each voxel that no block settles. Halving a whole
voxel needs no program and does not count either."""

INSCRIBED_RADIUS_ERROR_QUANTITY: Final = "inscribed_radius_error_voxels"
"""Quantity of the warning about a radius whose error can be above
:data:`INSCRIBED_RADIUS_WARNING_VOXELS`."""

ROUNDING_EPS64: Final = 256.0
"""Allowance for rounding in the upper bound, in float64 epsilons of the largest coordinate.

A numerical tolerance, not a physical constant. The center and corners of a cube, the closest
point of a triangle, its distance and the weighted mean of up to 15 of them take some 60
roundings of numbers up to about four times that coordinate, each of half an epsilon."""

_MASK_STEP_BANDS: Final = 3.0
"""Upper limit of the step from a voxel center to the point the voxel fill tests, in coordinate
bands of the grid: its three components are at most 1.42, 1.74 and 1.24 bands."""

_BATCH_CUBES: Final = 2048
"""Cubes examined between two climbs."""

_BLOCK_VOXELS: Final = (8, 3)
"""Edges of the blocks of voxels in the first pass."""

_CLIMBS: Final = 2
"""Climbs of a batch: from the cubes with the largest distances at the center."""

_PROGRAM_CUBES: Final = 256
"""Cubes in one linear program (their weights do not depend on each other)."""

_PROGRAM_NOT_SOLVED: Final = 4
"""Status of :func:`scipy.optimize.linprog` when the solver reports difficulties, also when it
refuses an option."""

_CLIMB_STEPS: Final = 60

_CORNERS: Final = np.array(
    [[i, j, k] for i in (-1.0, 1.0) for j in (-1.0, 1.0) for k in (-1.0, 1.0)]
)
_PROBES: Final = np.concatenate([_CORNERS, np.zeros((1, 3)), np.eye(3), -np.eye(3)])
"""Points of a cube whose nearest triangles go into the second bound, in half edges: the
corners, the center and the centers of the faces."""


@dataclass(frozen=True)
class InscribedRadius:
    """Radius of the largest sphere inside the solid (:func:`inscribed_radius`).

    Attributes:
        radius_m: Distance from :attr:`center_m` to the surface, never above the radius of the
            largest sphere (up to float64 rounding).
        center_m: Center of the sphere found; ``None`` when no voxel center is known to be
            inside the solid.
        upper_bound_m: No sphere inside the solid is larger. ``None`` when it is not known,
            because the field is not measured to the surface: then :attr:`radius_m` is the
            largest value of the field.
        tolerance_m: Error at which the search ended early or would have ended.
        examined_cubes: Number of cubes examined; a voxel left by the first pass counts twice, and
            a block of voxels once.
        program_cubes: Number of them that needed a linear program.
        warnings: Warning when the error can be above :data:`INSCRIBED_RADIUS_WARNING_VOXELS`, or
            above the tolerance where that is larger (rule 11).
    """

    radius_m: float
    center_m: tuple[float, float, float] | None
    upper_bound_m: float | None
    tolerance_m: float
    examined_cubes: int
    program_cubes: int
    warnings: tuple[RuleWarning, ...]

    @property
    def max_error_m(self) -> float | None:
        """How much larger than :attr:`radius_m` the radius can be at most."""
        return None if self.upper_bound_m is None else self.upper_bound_m - self.radius_m

    @property
    def within_tolerance(self) -> bool:
        """Whether the error is proven to be at most :attr:`tolerance_m`. A search that ended early
        can miss it without a warning."""
        return (
            self.upper_bound_m is not None
            and self.upper_bound_m <= self.radius_m + self.tolerance_m
        )


def inscribed_radius(
    field: DistanceField,
    surface_mesh: SurfaceMesh,
    *,
    surface: MaterialSurface | None = None,
    tolerance_voxels: float = INSCRIBED_RADIUS_TOLERANCE_VOXELS,
    max_program_cubes: int = MAX_PROGRAM_CUBES,
) -> InscribedRadius:
    """Radius of the largest sphere inside the solid, with an upper bound (module docstring).

    Args:
        field: The distance field of the grid generated from ``surface_mesh``. For a field that
            is not measured to the surface (bodies that nearly touch, see
            :mod:`mrfoundry.analysis.edt_field`) the result is its largest value, without a
            bound.
        surface_mesh: The watertight surface mesh.
        surface: The surface the field is measured to, from
            :func:`~mrfoundry.geometry.material_surface.material_surface`, when the caller has it.
        tolerance_voxels: Error at which the search ends, in largest voxel edges.
        max_program_cubes: The search ends when this many cubes have needed a linear program. It
            can pass the limit by one batch.

    Raises:
        ValueError: ``tolerance_voxels`` is not positive and finite, or ``max_program_cubes``
            is negative.
    """
    if not (math.isfinite(tolerance_voxels) and tolerance_voxels > 0.0):
        raise ValueError(f"tolerance_voxels must be positive and finite, got {tolerance_voxels!r}")
    if max_program_cubes < 0:
        raise ValueError(f"max_program_cubes must not be negative, got {max_program_cubes!r}")
    grid = field.grid
    tolerance_m = tolerance_voxels * grid.max_spacing_m
    values = field.values_m
    if field.reference is not DistanceReference.SURFACE:
        peak_m = _centers_m(field, np.array([np.argmax(values)]))[0]
        center = _point(peak_m) if grid.mask.any() else None
        return InscribedRadius(field.max_m, center, None, tolerance_m, 0, 0, ())
    if surface is None:
        surface = material_surface(surface_mesh, find_shells(surface_mesh))

    low = np.asarray(grid.origin_m)
    high = low + np.asarray(grid.shape) * np.asarray(grid.spacing_m)
    largest_m = float(np.maximum(np.abs(low), np.abs(high)).max())
    rounding_m = ROUNDING_EPS64 * float(np.finfo(np.float64).eps) * largest_m
    band_m = float((coordinate_band_voxels(largest_m, grid.spacing_m) * grid.spacing_m).max())
    mask_step_m = _MASK_STEP_BANDS * band_m + rounding_m
    solid = _Solid(np.asarray(surface.triangles_m, dtype=np.float64))

    half_edges = 0.5 * np.asarray(grid.spacing_m)
    radius_m = 0.0
    center_m: _Floats | None = None
    if field.max_m > 2.0 * mask_step_m:
        center_m = _centers_m(field, np.array([np.argmax(values)]))[0]
        # A larger radius settles more voxels in the passes below.
        radius_m, center_m = solid.climb(center_m, half_edges)
    # The voxels that can hold a larger sphere by the first bound.
    reach_m = float(np.linalg.norm(half_edges))
    stored_scale = 1.0 + field.rounding_rtol(field.max_m)
    # Compared with the values as they are stored: a float64 copy of a large field would take as
    # much memory as the field.
    lowest_m = (radius_m + tolerance_m - reach_m - rounding_m) / stored_scale
    index = np.nonzero(grid.mask & (values > math.nextafter(lowest_m, -math.inf)))
    cubes = _Cubes(
        center_m=_centers_m(field, np.ravel_multi_index(index, grid.shape)),
        level=np.zeros(len(index[0]), dtype=np.int64),
        distance_m=values[index],
        bound_m=values[index] * stored_scale + rounding_m + reach_m,
        inside=values[index] > 2.0 * mask_step_m,
    )
    examined = programs = 0
    # Blocks of voxels before single ones: a block settles a large flat wall at once.
    voxels = np.column_stack(index)
    for block_edge in _BLOCK_VOXELS:
        if len(voxels) == 0:
            break
        block = np.ravel_multi_index(tuple((voxels // block_edge).T), grid.shape)
        order = np.argsort(block, kind="stable")
        starts = np.flatnonzero(np.diff(block[order], prepend=-1))
        lowest = np.minimum.reduceat(voxels[order], starts, axis=0)
        highest = np.maximum.reduceat(voxels[order], starts, axis=0)
        middle_m = np.asarray(grid.origin_m) + (lowest + highest + 1) * half_edges
        halves = (highest - lowest + 1) * half_edges
        settled = np.zeros(len(starts), dtype=bool)
        for first in range(0, len(starts), _BATCH_CUBES):
            part = slice(first, first + _BATCH_CUBES)
            bound_m, _ = solid.weighted_bound(middle_m[part], halves[part], math.inf)
            settled[part] = bound_m + rounding_m <= radius_m + tolerance_m
        examined += len(starts)
        left = np.empty(len(voxels), dtype=bool)
        left[order] = ~np.repeat(settled, np.diff(starts, append=len(voxels)))
        rows = np.flatnonzero(left)
        voxels, cubes = voxels[rows], cubes.take(rows)
    # The second bound with equal weights of two triangles is cheap and decides most voxels of
    # a flat wall, so every voxel gets it before the first linear program.
    for first in range(0, len(cubes.level), _BATCH_CUBES):
        part = slice(first, first + _BATCH_CUBES)
        halves = np.broadcast_to(half_edges, cubes.center_m[part].shape)
        bound_m, _ = solid.weighted_bound(cubes.center_m[part], halves, math.inf)
        cubes.bound_m[part] = np.minimum(cubes.bound_m[part], bound_m + rounding_m)
        examined += len(bound_m)
    cubes = cubes.take(np.flatnonzero(cubes.bound_m > radius_m + tolerance_m))
    while len(cubes.level) > 0 and programs < max_program_cubes:
        count = min(_BATCH_CUBES, len(cubes.level))
        order = np.argsort(-cubes.bound_m, kind="stable")
        batch, cubes = cubes.take(order[:count]), cubes.take(order[count:])
        examined += count
        # A climb must start in the solid.
        starts = np.flatnonzero(batch.inside)
        starts = starts[np.argsort(-batch.distance_m[starts], kind="stable")][:_CLIMBS]
        for start in starts:
            half = half_edges * 0.5 ** float(batch.level[start])
            found_m, at_m = solid.climb(batch.center_m[start], half)
            if found_m > radius_m:
                radius_m, center_m = found_m, at_m
        target_m = radius_m + tolerance_m
        batch = batch.take(np.flatnonzero(batch.bound_m > target_m))
        # A whole voxel has had the second bound with simple weights, and a linear program seldom
        # discards it: it is halved at once.
        parts = np.flatnonzero(batch.level > 0)
        halves = half_edges * 0.5 ** batch.level[parts, None]
        bound_m, hard = solid.weighted_bound(batch.center_m[parts], halves, target_m - rounding_m)
        programs += hard
        batch.bound_m[parts] = np.minimum(batch.bound_m[parts], bound_m + rounding_m)
        batch = batch.take(np.flatnonzero(batch.bound_m > target_m))
        cubes = cubes.take(np.flatnonzero(cubes.bound_m > target_m))
        cubes = cubes.joined(solid.halved(batch, half_edges, rounding_m))
        inside_m = np.where(cubes.inside, cubes.distance_m, 0.0)
        if inside_m.max(initial=0.0) > radius_m:
            # Asked again, because the distance of a voxel is a stored float32 value.
            best_m = cubes.center_m[int(np.argmax(inside_m))]
            found_m, _ = solid.nearest(best_m)
            if found_m > radius_m:
                radius_m, center_m = found_m, best_m
        cubes = cubes.take(np.flatnonzero(cubes.bound_m > radius_m + tolerance_m))

    upper_m = float(cubes.bound_m.max()) if len(cubes.level) > 0 else radius_m + tolerance_m
    # The voxels that do not count as inside.
    upper_m = max(upper_m, reach_m + mask_step_m)
    warnings: tuple[RuleWarning, ...] = ()
    error_voxels = (upper_m - radius_m) / grid.max_spacing_m
    limit_voxels = max(tolerance_voxels, INSCRIBED_RADIUS_WARNING_VOXELS)
    if upper_m > radius_m + limit_voxels * grid.max_spacing_m:
        warnings = (_error_warning(radius_m, upper_m, error_voxels, limit_voxels),)
    return InscribedRadius(
        radius_m,
        None if center_m is None else _point(center_m),
        upper_m,
        tolerance_m,
        examined,
        programs,
        warnings,
    )


def _centers_m(field: DistanceField, voxels: NDArray[np.intp]) -> _Floats:
    """Centers of the voxels with these positions in the flat grid."""
    index = np.unravel_index(voxels, field.grid.shape)
    return np.column_stack([field.grid.centers_m(axis)[index[axis]] for axis in range(3)])


def _error_warning(
    radius_m: float, upper_m: float, error_voxels: float, limit_voxels: float
) -> RuleWarning:
    # No advice for a finer voxel spacing: on a curved wall of constant thickness it would not end
    # the warning.
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=INSCRIBED_RADIUS_ERROR_QUANTITY,
        value=error_voxels,
        valid_range=ValidityRange(min=0.0, max=limit_voxels, unit="1"),
        message=(
            f"the radius of the largest sphere inside the casting, {radius_m * 1e3:.6g} mm, can "
            f"be too small by up to {(upper_m - radius_m) * 1e3:.3g} mm ({error_voxels:.2g} "
            f"voxels): no sphere there is larger than {upper_m * 1e3:.6g} mm"
        ),
    )


def _point(point_m: _Floats) -> tuple[float, float, float]:
    return (float(point_m[0]), float(point_m[1]), float(point_m[2]))


@dataclass(frozen=True)
class _Cubes:
    """Cubes that can hold the center of a larger sphere."""

    center_m: _Floats
    level: NDArray[np.int64]
    """How often the voxel was halved."""
    distance_m: _Floats
    """Distance from the center to the surface, on either side of it."""
    bound_m: _Floats
    """Upper bound of the distance in the part of the cube inside the solid."""
    inside: NDArray[np.bool_]
    """Whether the center is known to be inside the solid."""

    def take(self, rows: NDArray[np.intp]) -> _Cubes:
        return _Cubes(
            self.center_m[rows],
            self.level[rows],
            self.distance_m[rows],
            self.bound_m[rows],
            self.inside[rows],
        )

    def joined(self, other: _Cubes) -> _Cubes:
        return _Cubes(
            np.concatenate([self.center_m, other.center_m]),
            np.concatenate([self.level, other.level]),
            np.concatenate([self.distance_m, other.distance_m]),
            np.concatenate([self.bound_m, other.bound_m]),
            np.concatenate([self.inside, other.inside]),
        )


class _Solid:
    """The surface triangles with their search tree."""

    def __init__(self, triangles_m: _Floats) -> None:
        self.triangles_m = triangles_m
        corners = triangles_m.reshape(-1, 3)
        self.tree = TriangleBvh(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))

    def nearest(self, point_m: _Floats) -> tuple[float, int]:
        distance, triangle = self.tree.nearest(point_m[None])
        return float(distance[0]), int(triangle[0])

    def halved(self, cubes: _Cubes, half_edges: _Floats, rounding_m: float) -> _Cubes:
        """The eight halves of every cube, with the first bound."""
        level = np.repeat(cubes.level + 1, 8)
        half = half_edges * 0.5 ** level[:, None]
        center_m = (
            np.repeat(cubes.center_m, 8, axis=0) + np.tile(_CORNERS, (len(cubes.level), 1)) * half
        )
        distance_m = np.asarray(self.tree.nearest(center_m)[0], dtype=np.float64)
        step_m = np.linalg.norm(half, axis=1)
        bound_m = np.minimum(np.repeat(cubes.bound_m, 8), distance_m + step_m + rounding_m)
        # The sphere around a center in the solid lies in the solid.
        inside = np.repeat(cubes.inside, 8) & (step_m < np.repeat(cubes.distance_m, 8))
        return _Cubes(center_m, level, distance_m, bound_m, inside)

    def weighted_bound(
        self, center_m: _Floats, half_m: _Floats, target_m: float
    ) -> tuple[_Floats, int]:
        """The second bound of every cube, without the allowance for rounding.

        A cube whose bound is already at most ``target_m`` with simple weights keeps it; the
        others get the weights of a linear program, and the second result is their number.
        """
        count = len(center_m)
        if count == 0:
            return np.zeros(0), 0
        probes = center_m[:, None] + _PROBES * half_m[:, None]
        nearest = np.asarray(self.tree.nearest(probes.reshape(-1, 3))[1]).reshape(count, -1)
        nearest = np.sort(nearest, axis=1)
        used = np.ones(nearest.shape, dtype=bool)
        used[:, 1:] = nearest[:, 1:] != nearest[:, :-1]
        # The different triangles of each cube first.
        order = np.argsort(~used, axis=1, kind="stable")[:, : int(used.sum(axis=1).max())]
        nearest = np.take_along_axis(nearest, order, axis=1)
        used = np.take_along_axis(used, order, axis=1)
        corners = probes[:, : len(_CORNERS), None]
        points = closest_points(corners, self.triangles_m[nearest][:, None])
        # Cube, corner, triangle. A repeated triangle keeps its true distance: it does no harm.
        distance_m = np.linalg.norm(corners - points, axis=3)
        pair = 0.5 * (distance_m[:, :, :, None] + distance_m[:, :, None, :]).max(axis=1)
        bound_m: _Floats = pair.reshape(count, -1).min(axis=1)
        left = np.flatnonzero(bound_m > target_m)
        for start in range(0, len(left), _PROGRAM_CUBES):
            rows = left[start : start + _PROGRAM_CUBES]
            weights = _weights(distance_m[rows], used[rows])
            if weights is not None:
                mean = np.einsum("cvt,ct->cv", distance_m[rows], weights).max(axis=1)
                bound_m[rows] = np.minimum(bound_m[rows], mean)
        return bound_m, len(left)

    def climb(self, start_m: _Floats, half_m: _Floats) -> tuple[float, _Floats]:
        """A sphere at least as large as the one around ``start_m``, a point in the solid.

        Each step maximizes the smallest distance to the planes that touch the triangles at
        their points nearest to the current center, within a trust region, and adds the
        triangle found nearest at the new center. A step stays within the current sphere, so
        the center stays in the solid. The result needs no proof of its own: it is an exact
        distance.
        """
        near = set(np.asarray(self.tree.nearest(start_m + _PROBES * half_m)[1]).tolist())
        point_m = start_m
        radius_m, triangle = self.nearest(point_m)
        near.add(triangle)
        unit_m = float(half_m.max())
        trust_m = 2.0 * unit_m
        for _ in range(_CLIMB_STEPS):
            rows = np.array(sorted(near))
            away = point_m - closest_points(point_m, self.triangles_m[rows])
            distance_m = np.linalg.norm(away, axis=1)
            step_m = min(trust_m, 0.5 * radius_m)
            matters = (distance_m > 0.0) & (distance_m < radius_m + 4.0 * step_m)
            if step_m <= 1e-9 * unit_m or not matters.any():
                break
            normal = away[matters] / distance_m[matters, None]
            # Unknown: the step and the gain, in units of the step length.
            solution = _solve_program(
                [0.0, 0.0, 0.0, -1.0],
                A_ub=np.column_stack([-normal, np.ones(len(normal))]),
                b_ub=(distance_m[matters] - radius_m) / step_m,
                bounds=[(-1.0, 1.0)] * 3 + [(None, None)],
                method="highs",
            )
            if solution.x is None or solution.x[3] * step_m <= 1e-7 * unit_m:
                break
            moved_m = point_m + step_m * solution.x[:3]
            moved_radius_m, triangle = self.nearest(moved_m)
            known = triangle in near
            near.add(triangle)
            if moved_radius_m > radius_m:
                point_m, radius_m = moved_m, moved_radius_m
                trust_m = min(1.5 * trust_m, 2.0 * unit_m)
            elif known:
                trust_m = 0.4 * step_m
        return radius_m, point_m


def _solve_program(cost: Any, **program: Any) -> Any:
    """:func:`scipy.optimize.linprog` without the worker threads of its solver.

    By default HiGHS starts native threads for each thread that calls it and ends them shortly
    after that thread. On Windows a process can crash with an access violation when this happens
    (SciPy 1.18.1, measured for PR #3393), and the app runs each analysis in a thread of its own.
    The programs here are too small to gain from the threads.

    HiGHS refuses the option when the same thread has already solved a program with the default
    threads. The program is then solved with them.
    """
    # Imported here, because the panels of the app import this module.
    from scipy.optimize import OptimizeWarning, linprog

    # SciPy passes the option on, but warns each time that it does not know it. The filter stays:
    # ``warnings.catch_warnings`` in this thread could lose the warnings of other threads.
    if not any(
        action == "ignore" and category is OptimizeWarning
        for action, _message, category, *_ in warnings.filters
    ):
        warnings.filterwarnings("ignore", "Unrecognized options", OptimizeWarning)
    solution: Any = linprog(cost, **program, options={"threads": 1})
    if solution.status == _PROGRAM_NOT_SOLVED:
        solution = linprog(cost, **program)
    return solution


def _weights(distance_m: _Floats, used: NDArray[np.bool_]) -> _Floats | None:
    """Weights that make the largest corner value of the mean distance small, for each cube.

    The result is not relied on: any weights give a valid bound.

    Args:
        distance_m: Distance of each cube (first axis) at each corner to each triangle.
        used: Which triangles of each cube to use.
    """
    from scipy import sparse

    cubes, corners, triangles = distance_m.shape
    size = triangles + 1
    # For each cube its weights and the largest mean, which is not below any corner's.
    rows, columns = np.indices((cubes * corners, size))
    columns = columns + np.repeat(np.arange(cubes) * size, corners)[:, None]
    values = np.concatenate(
        [distance_m / distance_m.max(), np.full((cubes, corners, 1), -1.0)], axis=2
    )
    below = sparse.csr_array(
        (values.ravel(), (rows.ravel(), columns.ravel())), shape=(cubes * corners, cubes * size)
    )
    weight_columns = (np.arange(cubes * size).reshape(cubes, size)[:, :-1]).ravel()
    total = sparse.csr_array(
        (np.ones(cubes * triangles), (np.repeat(np.arange(cubes), triangles), weight_columns)),
        shape=(cubes, cubes * size),
    )
    cost = np.zeros((cubes, size))
    cost[:, -1] = 1.0
    upper = np.concatenate([used.astype(np.float64), np.full((cubes, 1), np.inf)], axis=1)
    solution = _solve_program(
        cost.ravel(),
        A_ub=below,
        b_ub=np.zeros(cubes * corners),
        A_eq=total,
        b_eq=np.ones(cubes),
        bounds=np.column_stack([np.zeros(cubes * size), upper.ravel()]),
        method="highs-ds",
    )
    if solution.x is None:
        return None
    weights = np.clip(solution.x.reshape(cubes, size)[:, :-1], 0.0, None)
    sums = weights.sum(axis=1, keepdims=True)
    if not np.all(sums > 0.0):
        return None
    result: _Floats = weights / sums
    return result


def closest_points(points_m: _Floats, triangles_m: _Floats) -> _Floats:
    """A point of each triangle close to each point: the closest one up to rounding.

    The points and the triangles broadcast against each other. The result is formed from
    weights of the corners that are not negative and add up to 1, so it is on the triangle up
    to the rounding of a coordinate also for a very thin triangle, where rounding can choose
    another point than the closest: its distance is then too large, never too small.
    """
    a, b, c = triangles_m[..., 0, :], triangles_m[..., 1, :], triangles_m[..., 2, :]
    ab, ac, ap = b - a, c - a, points_m - a
    normal = np.cross(ab, ac)
    square = np.einsum("...i,...i->...", normal, normal)
    safe = np.where(square > 0.0, square, 1.0)
    along_b = np.einsum("...i,...i->...", np.cross(ap, ac), normal) / safe
    along_c = np.einsum("...i,...i->...", np.cross(ab, ap), normal) / safe
    within = (square > 0.0) & (along_b >= 0.0) & (along_c >= 0.0) & (along_b + along_c <= 1.0)
    best = a + along_b[..., None] * ab + along_c[..., None] * ac
    best_square = np.where(within, _square(points_m - best), np.inf)
    for start, edge in ((a, ab), (b, c - b), (a, ac)):
        length = _square(edge)
        part = np.einsum("...i,...i->...", points_m - start, edge)
        part = np.clip(part / np.where(length > 0.0, length, 1.0), 0.0, 1.0)
        candidate = start + part[..., None] * edge
        candidate_square = _square(points_m - candidate)
        closer = candidate_square < best_square
        best = np.where(closer[..., None], candidate, best)
        best_square = np.where(closer, candidate_square, best_square)
    result: _Floats = best
    return result


def _square(vectors: _Floats) -> _Floats:
    result: _Floats = np.einsum("...i,...i->...", vectors, vectors)
    return result
