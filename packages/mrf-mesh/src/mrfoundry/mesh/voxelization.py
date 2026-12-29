"""Voxel fill of a closed surface mesh on a given grid layout.

Fill method: **voxel-center sampling along z-rays.** A voxel belongs to the solid when its
center lies inside the closed surface mesh. For every (x, y) column of voxel centers a ray
is cast along +z, and the crossings with the mesh triangles are found in a vectorized way.
This needs a watertight mesh but no ray-tracing back end.

A center is inside when its *material count* is positive (see
:mod:`mrfoundry.geometry.shells`): the number of body shells that enclose it minus the
number of void shells that enclose it. Every crossing below the center adds the weight of
its triangle (:attr:`ShellStructure.face_weights
<mrfoundry.geometry.shells.ShellStructure.face_weights>`) when the ray enters the shell and
subtracts it when it leaves. So overlapping bodies, for example a casting and a riser
exported as separate bodies, give their union, and a void inside a body stays empty. For a
single body the count is 0 or 1, the same as the parity of the crossings. When the
triangles are not consistently oriented the roles are unknown and the parity rule is used
(a center is inside when an odd number of crossings lie below it); it removes the overlap
of overlapping bodies. The import turns single triangles that face the wrong way
(:mod:`mrfoundry.geometry.triangle_orientation`), so this is left for surfaces it cannot
repair without a guess, which it reports, and for meshes built in code.

Ties are broken by sampling every voxel center a small, fixed distance off its nominal
position, in the +x, +y and +z directions. In x and y this moves the rays off the mesh edges
and vertices that lie on or near voxel center planes. In z it decides a center that
lies on a face plane, or near one, always the same way: a face crossing at the height of a
center counts as below it. Together this is one half-open ``[min, max)`` rule on all three
axes: a center on a lower (-x, -y, -z) face of the solid is inside, a center on an upper
face is outside. So a face on a voxel-center plane gives a whole layer, set or clear, never
a layer decided by rounding, and a box whose faces lie on voxel-center planes keeps its
exact voxel count.

**A ray through a mesh edge.** The shift slides a sample along an edge that runs in the
direction of the shift, so an edge through a voxel center can still meet its ray to within
rounding. The two triangles at the edge must then agree on the side the ray passes, or the
crossing counts twice or not at all and the whole column above it is wrong (issue #2245). So
a pair of a triangle and a column whose edge functions are not larger than their rounding
error is decided in exact rational arithmetic (:func:`_exact_crossing`), and a ray exactly on
an edge or a vertex counts as moved by an infinitesimal step in +x and a still smaller one in
+y, in line with the ``[min, max)`` rule. Every ray then crosses a closed mesh consistently.
Such pairs are rare; all others use float64 only.

**Float64 and float32 input give the same mask.** The same model may come with float64
coordinates (a STEP import, a T0 solid) or rounded to float32 (an STL file). Rounding moves
each coordinate by up to half a float32 ulp, which can carry a face that lies on a voxel
center plane to either side of it. The shift is therefore not a fixed fraction of a voxel
but the *coordinate band* of :mod:`mrfoundry.mesh.alignment`: ``COORDINATE_BAND_ULPS`` (32)
float32 ulps of the largest absolute vertex coordinate, times an irrational factor between
1 and 2 per axis (``_SAMPLE_SHIFT_FACTORS``), capped at ``MAX_COORDINATE_BAND_VOXELS``.
Every crossing (and, in x and y, every mesh edge) within that band of a voxel center plane
is then treated by the ``[min, max)`` rule as if it lay on the plane. The band is far wider
than the float32 rounding of the vertices plus the change of the grid layout it causes
(together at most 1.5 ulps), and the layout uses the same band to count cells, so the
float64 and the float32 version of a model get the same grid shape and the same mask
(``mask_sha256``). For a model of 0.1 m with 2 mm voxels the band is about 4e-7 m, 2e-4
voxel.

**Remaining limits.** The band only absorbs rounding. A face genuinely moved by more than
the band still changes the mask when it crosses a voxel center, as it should. The edge of
the band (a crossing about one band width above a center plane) is again a place where
rounding decides; designed geometry does not sit there, but a face that does, or a sloped
or curved face that a ray happens to cross within float32 rounding of a center (a
probability of the order of the band divided by the voxel per boundary cell), can still
differ between float64 and float32 input. A model whose coordinates exceed about 2600
voxels (band capped at ``MAX_COORDINATE_BAND_VOXELS``) is not covered;
:func:`mrfoundry.mesh.generate_voxel_grid` warns about it.

**Memory.** The crossings are counted in an int64 array of ``nx * ny * (nz + 1)`` cells,
which then holds their cumulative sum and parity in place. The candidate (triangle, column)
pairs, one per column of the bounding box of a triangle, are processed in chunks of at most
``_PAIR_CHUNK`` pairs; the columns of a large triangle (a face of a plate spans the whole
grid) are split over several chunks, and the crossings of a chunk are binned over the range
of cells it touches. The candidates are ordered by the first column of their bounding box,
so a chunk of many small triangles also touches a compact range whatever the face order of
the mesh. So the memory that grows with the grid is ``8 (nz + 1) / nz`` bytes per cell for
the crossings plus at most as much for the bins of a chunk, which can span the whole
crossing array (see :mod:`mrfoundry.mesh.generate`, "Memory").

The grid layout (origin, spacing, cell counts, alignment) comes from
:func:`mrfoundry.mesh.alignment.layout_voxel_grid`; most callers use
:func:`mrfoundry.mesh.generate_voxel_grid`, which also chooses and checks the spacing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import (
    AXES,
    GridLayout,
    coordinate_band_voxels,
    max_abs_coordinate_m,
)
from mrfoundry.mesh.errors import OpenSurfaceError, OverlappingVoidsError
from mrfoundry.mesh.voxel_grid import (
    GENERATOR_NAME,
    VoxelGrid,
    _checked_spacing,
    _triple,
    checked_total_volume_m3,
)

__all__ = [
    "MaterialFill",
    "fill_material",
    "require_watertight",
    "sample_shift_m",
    "voxelize",
    "voxelize_triangles",
]

# Shift of the sampled voxel centers in x, y and z in units of the coordinate band (see
# the module docstring; numerical tie-breaking factors, not physical constants). In x and
# y it moves the rays; in z it decides centers on (or within the band of) a face plane.
# Irrational ratios keep the shifted samples off mesh edges, vertices and faces that lie
# on grid planes; every factor is at least 1, so the shift exceeds the band. An edge that
# runs in the direction of the shift is left to _exact_crossing.
_SAMPLE_SHIFT_FACTORS = (math.sqrt(2.0), math.sqrt(3.0), math.sqrt(5.0) - 1.0)
# Upper bound on (triangle, column) candidate pairs processed at once. It bounds the working
# memory of the fill that does not grow with the grid (see the module docstring).
_PAIR_CHUNK = 262_144
# Bound on the rounding error of an edge function, in units of the area of the bounding box
# of the triangle in x and y. Each of the two products has at most that area, and four
# roundings (two differences, the product, the final difference) of at most eps / 2 each act
# on it: 2 * 4 * eps / 2 = 4 eps to first order. Twice that covers the higher orders and the
# rounding of the bound itself. A larger value only sends more pairs to the exact test.
_EDGE_FUNCTION_ERROR = 8.0 * float(np.finfo(np.float64).eps)


def require_watertight(surface_mesh: SurfaceMesh) -> None:
    """Raise :class:`~mrfoundry.mesh.errors.OpenSurfaceError` unless the mesh encloses a volume.

    The import checks of ``mrfoundry.geometry.check_surface_mesh`` report an open surface as
    a warning; voxelization cannot proceed without a closed one.
    """
    if not surface_mesh.is_watertight:
        raise OpenSurfaceError(
            "voxelization needs a watertight surface mesh; repair the model in CAD first"
        )


def voxelize(surface_mesh: SurfaceMesh, layout: GridLayout) -> VoxelGrid:
    """Fill a voxel grid of the given layout by voxel-center sampling.

    Args:
        surface_mesh: Watertight surface mesh in meters.
        layout: Grid layout, usually from ``layout_voxel_grid``.

    Returns:
        The voxel grid; its mask is ``True`` where the voxel center is inside the mesh.

    Raises:
        ValueError: If the layout spacing or origin is not valid (the checks and messages
            of :class:`~mrfoundry.mesh.voxel_grid.VoxelGrid`, made before any
            computation), if the mesh is not watertight, if the voxel coordinates of the
            triangle vertices are not finite, or if the edge functions of a triangle are
            not finite (see :func:`fill_material`).
    """
    # Before any computation: a spacing whose cell volume underflows or overflows, or an
    # origin that is not finite, would otherwise run the fill, with numpy overflow or
    # invalid-value warnings, and fail only when the voxel grid is built (issues #1596
    # and #1601).
    _checked_spacing(layout.spacing_m)
    _triple(layout.origin_m, "origin_m")
    require_watertight(surface_mesh)
    face_weights = find_shells(surface_mesh).face_weights
    return voxelize_triangles(surface_mesh.triangles_m, layout, face_weights)


@dataclass(frozen=True)
class MaterialFill:
    """A filled voxel grid and the volume of its voxels counted once per enclosing body.

    Attributes:
        grid: The voxel grid; its mask is ``True`` where the material count is positive.
        stacked_volume_m3: The sum of the material counts of all voxels times the cell
            volume. It equals the volume of the inside voxels unless bodies overlap; then a
            voxel counts once per body that covers it, as the body volumes of the surface
            mesh (:attr:`ShellStructure.material_volume_m3
            <mrfoundry.geometry.shells.ShellStructure.material_volume_m3>`) do.
            :func:`fill_material` raises where it is not finite (issue #1600).
    """

    grid: VoxelGrid
    stacked_volume_m3: float


def voxelize_triangles(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    face_weights: NDArray[np.int8] | None = None,
) -> VoxelGrid:
    """Fill a voxel grid from the triangles of a surface already known to be watertight.

    Args:
        triangles_m: Triangle corners in meters, shape ``(m, 3, 3)``, as given by
            :attr:`SurfaceMesh.triangles_m <mrfoundry.geometry.SurfaceMesh.triangles_m>`.
        layout: Grid layout.
        face_weights: Weight of every triangle for the material count, from
            :attr:`ShellStructure.face_weights
            <mrfoundry.geometry.shells.ShellStructure.face_weights>`; ``None`` for the
            parity rule.

    Raises:
        ValueError: If the layout spacing or origin is not valid, if ``triangles_m`` is
            empty, if a triangle coordinate is not finite, if the voxel coordinates of the
            triangle vertices are not finite, or if the edge functions of a triangle are
            not finite (see :func:`fill_material`).
    """
    grid, _, _ = _fill(triangles_m, layout, face_weights)
    return grid


def fill_material(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    face_weights: NDArray[np.int8] | None = None,
    *,
    largest_coordinate_m: float = 0.0,
) -> MaterialFill:
    """Fill a voxel grid as :func:`voxelize_triangles` does and add the stacked volume.

    The coordinate band of the fill (module docstring) comes from the largest absolute coordinate
    of the triangles, or from ``largest_coordinate_m`` where that is larger. Bodies that are filled
    one by one on the same lattice need the same value, the largest one of them all. Otherwise a
    voxel center near the plane where two of them touch can lie outside both (issue #2502).

    Raises:
        ValueError: If the layout spacing or origin is not valid; they are checked
            first, as :class:`~mrfoundry.mesh.voxel_grid.VoxelGrid` checks them, so an
            invalid spacing or an origin that is not finite does not run the fill (issues
            #1596 and #1601). Also if the stacked volume is not finite: a finite cell
            volume times the material counts can still overflow float64 (issue #1600);
            the message is the one of :attr:`VoxelGrid.volume_m3
            <mrfoundry.mesh.voxel_grid.VoxelGrid.volume_m3>`. Also if the voxel
            coordinates of the triangle vertices, ``(coordinate - origin) / spacing``, are
            not finite: a finite origin far from the triangles (such as 1e308 m) overflows
            them, which would otherwise give a grid built from infinities and NaNs, with
            numpy warnings and no error (issue #1605). Also if a triangle coordinate is
            not finite (``triangles_m must be finite``), or if ``triangles_m`` holds no
            triangle (issue #1656). Also if the edge functions of the crossing test of a
            triangle, products of its voxel coordinate differences in x and y, are not
            finite: a triangle whose x extent times y extent in voxels is past the
            float64 range (for example, one wider than about 1e154 voxels in both x and
            y, such as one with corners at +-1e300 m and 2 mm cells) overflows them, which
            would otherwise give a wrong grid with numpy warnings and no error (issue
            #1656).
        OverlappingVoidsError: If the material counts of all voxels add up to less than zero
            (issue #2966).
    """
    grid, stacked, cell_volume_m3 = _fill(triangles_m, layout, face_weights, largest_coordinate_m)
    if stacked < 0:
        raise OverlappingVoidsError(
            "the voids of the model take away more metal than its bodies have on this voxel grid: "
            "voids overlap, or a void reaches out of its body; join voids that overlap into one in "
            "CAD, keep every void inside its body, and import the model again"
        )
    stacked_volume_m3 = checked_total_volume_m3(stacked, cell_volume_m3, "stacked_volume_m3")
    return MaterialFill(grid=grid, stacked_volume_m3=stacked_volume_m3)


def _fill(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    face_weights: NDArray[np.int8] | None,
    largest_coordinate_m: float = 0.0,
) -> tuple[VoxelGrid, int, float]:
    """The filled grid, the sum of the material counts and the cell volume.

    The grid alone (:func:`voxelize_triangles`) does not need the stacked volume, so its
    total volume is checked only where it is read, as :attr:`VoxelGrid.volume_m3` is.
    """
    spacing = np.asarray(_checked_spacing(layout.spacing_m), dtype=np.float64)
    origin = np.asarray(_triple(layout.origin_m, "origin_m"), dtype=np.float64)
    first_center = origin + 0.5 * spacing
    triangles = np.asarray(triangles_m, dtype=np.float64)
    if triangles.size == 0:
        # Else the coordinate band below would reduce an empty array, and numpy would raise
        # its own error (issue #1656). A surface mesh always has a triangle.
        raise ValueError("triangles_m must hold at least one triangle")
    if not np.isfinite(triangles).all():
        # Else the band and the voxel coordinates below would turn NaN, and the check of
        # the voxel coordinates would blame the layout for the triangles.
        raise ValueError("triangles_m must be finite")
    nx, ny, nz = layout.shape
    weights = None if face_weights is None else np.asarray(face_weights, dtype=np.float64)
    if weights is not None and weights.shape != (len(triangles),):
        raise ValueError("face_weights must have one weight per triangle")
    shift = sample_shift_m(triangles, spacing, largest_coordinate_m)
    crossings = _z_crossing_counts(triangles, first_center, spacing, (nx, ny, nz), shift, weights)
    # In place: the cumulative sum and the parity reuse the crossing counts (memory, see
    # the module docstring). One x slab at a time, since an accumulation into its own
    # input works on a temporary copy of it.
    for slab in crossings:
        np.cumsum(slab, axis=1, out=slab)
    counts = crossings[:, :, :nz]
    if weights is not None:
        mask = counts > 0
        stacked = int(counts.sum())
    else:
        np.bitwise_and(counts, 1, out=counts)
        mask = counts != 0
        stacked = int(np.count_nonzero(mask))
    del crossings, counts
    grid = VoxelGrid.from_layout(layout, mask, generator=GENERATOR_NAME)
    return grid, stacked, float(np.prod(spacing))


def sample_shift_m(
    triangles_m: NDArray[np.float64],
    spacing_m: NDArray[np.float64],
    largest_coordinate_m: float = 0.0,
) -> NDArray[np.float64]:
    """How far from its center each voxel is sampled, per axis (module docstring).

    A voxel is solid when the point at its center plus this shift is in the solid; the center
    itself can lie outside it by as much. ``largest_coordinate_m`` is that of
    :func:`fill_material`.
    """
    largest_m = max(max_abs_coordinate_m(triangles_m), largest_coordinate_m)
    band = coordinate_band_voxels(largest_m, spacing_m)
    shift: NDArray[np.float64] = np.array(_SAMPLE_SHIFT_FACTORS) * band * spacing_m
    return shift


def _z_crossing_counts(
    triangles: NDArray[np.float64],
    first_center: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: tuple[int, int, int],
    shift: NDArray[np.float64],
    face_weights: NDArray[np.float64] | None = None,
) -> NDArray[np.int64]:
    """Count z-ray crossings per column, binned by the first voxel center above each one.

    Returns an array of shape ``(nx, ny, nz + 1)``; its cumulative sum along z gives the
    number of crossings below each voxel center. With ``face_weights``, a crossing adds
    the weight of its triangle where the triangle faces -z (the ray passes against its
    normal) and subtracts it where the triangle faces +z; the cumulative sum is then the
    material count. ``shift`` is the shift of the sampled centers in meters.

    The (triangle, column) candidate pairs are processed in chunks of at most
    :data:`_PAIR_CHUNK` pairs; the columns of one large triangle (a face of a flat part
    spans most of the grid) are split over as many chunks as they need.
    """
    nx, ny, nz = shape
    x, y, z = (
        _voxel_coordinates(triangles, axis, first_center, spacing, shift) for axis in range(3)
    )

    # Twice the signed area in the (x, y) projection: the edge function of each triangle
    # at its first corner. It overflows for a triangle whose x extent times y extent in
    # voxels is past the float64 range (for example, wider than about 1e154 voxels in both
    # x and y), which is checked here as the edge functions of the columns are below.
    with np.errstate(over="ignore", invalid="ignore"):
        area2 = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (y[:, 1] - y[:, 0]) * (
            x[:, 2] - x[:, 0]
        )
    _check_edge_functions(spacing, area2)
    x_min, x_max = x.min(axis=1), x.max(axis=1)
    i0 = np.clip(np.ceil(x_min), 0, nx).astype(np.int64)
    ni = np.maximum(np.clip(np.floor(x_max), -1, nx - 1).astype(np.int64) - i0 + 1, 0)
    y_min, y_max = y.min(axis=1), y.max(axis=1)
    j0 = np.clip(np.ceil(y_min), 0, ny).astype(np.int64)
    nj = np.maximum(np.clip(np.floor(y_max), -1, ny - 1).astype(np.int64) - j0 + 1, 0)
    counts = ni * nj
    del ni
    # Triangles seen exactly edge-on by the rays have no crossing: all corners on one line
    # along x or y, or two corners at one place in x and y. Any other zero may be a rounded
    # area; the pairs of such a triangle are tested as all others.
    flat = np.flatnonzero((area2 == 0.0) & (counts > 0))
    edge_on = (x_min[flat] == x_max[flat]) | (y_min[flat] == y_max[flat])
    xf, yf = x[flat], y[flat]
    for a, b in ((0, 1), (1, 2), (2, 0)):
        edge_on |= (xf[:, a] == xf[:, b]) & (yf[:, a] == yf[:, b])
    counts[flat[edge_on]] = 0
    del flat, xf, yf, edge_on
    # The factor goes in before the second extent, so the bound overflows only where the
    # edge functions do. The smallest normal number covers products that underflow.
    with np.errstate(over="ignore", invalid="ignore"):
        error = _EDGE_FUNCTION_ERROR * np.subtract(x_max, x_min, out=x_max)
        error *= np.subtract(y_max, y_min, out=y_max)
    error += np.finfo(np.float64).tiny
    del x_min, x_max, y_min, y_max
    corners = _Corners(x, y, z, i0, j0, nj, area2, error, face_weights, spacing)

    result = np.zeros((nx, ny, nz + 1), dtype=np.int64)
    flat_result = result.reshape(-1)
    candidates = np.flatnonzero(counts)
    # Order the candidates by the first column of their bounding box, so the triangles of
    # a chunk are neighbors and the chunk touches a compact range of the crossing array
    # whatever the face order of the mesh. The counts are integers (and the weighted sums
    # are rounded per chunk), so the order does not change the result.
    candidates = candidates[np.argsort(i0[candidates] * ny + j0[candidates], kind="stable")]
    pair_counts = counts[candidates]
    # Index of the first pair of every candidate triangle in the sequence of all pairs.
    first_pair = np.cumsum(pair_counts) - pair_counts
    total = int(pair_counts.sum())
    for low in range(0, total, _PAIR_CHUNK):
        high = min(low + _PAIR_CHUNK, total)
        # The candidates whose pairs meet [low, high): the last one starting at or before
        # low up to the last one starting before high.
        a = int(np.searchsorted(first_pair, low, side="right")) - 1
        b = int(np.searchsorted(first_pair, high, side="left"))
        first = first_pair[a:b]
        begin = np.maximum(first, low) - first
        end = np.minimum(first + pair_counts[a:b], high) - first
        _add_crossings(flat_result, candidates[a:b], begin, end, corners, (nx, ny, nz))
    return result


def _voxel_coordinates(
    triangles: NDArray[np.float64],
    axis: int,
    first_center: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shift: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Triangle corners on one axis in voxel units from the first (shifted) voxel center.

    Shifting the triangles by -shift is the same as shifting the sampled centers (the rays
    in x and y, the heights along each ray in z) by +shift.

    Raises:
        ValueError: If a voxel coordinate is not finite (issue #1605). A finite origin far
            from the triangles, such as 1e308 m, or a spacing far below their distance from
            it overflows the quotient; the fill would then run on infinities and NaNs, with
            numpy warnings, and return a grid without an error. The quotient is computed
            with those warnings silenced and checked here instead, as
            :func:`mrfoundry.mesh.alignment.layout_voxel_grid` checks its voxel counts.
    """
    with np.errstate(over="ignore", invalid="ignore"):
        coordinates: NDArray[np.float64] = (
            triangles[:, :, axis] - shift[axis] - first_center[axis]
        ) / spacing[axis]
    if not np.isfinite(coordinates).all():
        raise ValueError(
            f"the voxel coordinates of the triangle vertices on the {AXES[axis]} axis are "
            f"not finite: they lie too many voxels of {float(spacing[axis])!r} m from the "
            f"first voxel center at {float(first_center[axis])!r} m to count; use a layout "
            "around the triangles"
        )
    return coordinates


@dataclass(frozen=True)
class _Corners:
    """Triangle corners in voxel units and the per-triangle data of the crossing test."""

    x: NDArray[np.float64]
    y: NDArray[np.float64]
    z: NDArray[np.float64]
    i0: NDArray[np.int64]
    j0: NDArray[np.int64]
    nj: NDArray[np.int64]
    area2: NDArray[np.float64]
    # Bound on the rounding error of area2 and of the edge functions of the columns.
    error: NDArray[np.float64]
    weights: NDArray[np.float64] | None
    spacing: NDArray[np.float64]


def _check_edge_functions(
    spacing: NDArray[np.float64], *edge_functions: NDArray[np.float64]
) -> None:
    """Raise unless the edge functions of the crossing test are all finite (issue #1656).

    An edge function is a difference of two products of voxel coordinate differences of
    one triangle in x and y. For a triangle whose x extent times y extent in voxels is past
    the float64 range (for example, one wider than about 1e154 voxels in both x and y, such
    as one with corners at +-1e300 m and 2 mm cells), the products overflow even though its
    voxel coordinates are finite; the test of the columns would then run on infinities and
    NaNs, with numpy warnings, and return a wrong grid without an error. The edge functions are
    computed with those warnings silenced and checked here instead, as
    :func:`_voxel_coordinates` checks the voxel coordinates. This is no size limit: every
    triangle whose edge functions stay finite fills as before.
    """
    if all(np.isfinite(values).all() for values in edge_functions):
        return
    raise ValueError(
        f"the edge functions of a triangle in voxels of {float(spacing[0])!r} m by "
        f"{float(spacing[1])!r} m in x and y are not finite: the triangle is too wide in "
        "voxels to test the voxel columns against it; use a coarser spacing or split the "
        "triangle"
    )


def _exact_crossing(
    x: NDArray[np.float64], y: NDArray[np.float64], z: NDArray[np.float64], px: float, py: float
) -> tuple[int, float] | None:
    """Orientation and height of the crossing of one ray with one triangle, or ``None``.

    The signs of the edge functions are computed without rounding, so the triangles that
    share an edge or a vertex always agree on the side the ray passes. A ray exactly on the
    line of an edge counts as moved by an infinitesimal step in +x and a still smaller one
    in +y (see the module docstring).

    Args:
        x: Corners of the triangle on x in voxel units, shape ``(3,)``; ``y`` and ``z``
            likewise.
        px: Position of the ray on x in voxel units; ``py`` likewise.

    Returns:
        1 where the triangle is counterclockwise in the (x, y) projection and -1 where it
        is clockwise, and the height of the crossing in voxel units; ``None`` where the ray
        misses the triangle.
    """
    xs, ys, zs = ([Fraction(float(value)) for value in values] for values in (x, y, z))
    qx, qy = Fraction(px), Fraction(py)
    edge_functions = []
    orientation = 0
    for a, b in ((1, 2), (2, 0), (0, 1)):
        dx, dy = xs[b] - xs[a], ys[b] - ys[a]
        value = dx * (qy - ys[a]) - dy * (qx - xs[a])
        # On the line, the first derivative that is not zero decides: -dy in x, dx in y.
        side = value or -dy or dx
        sign = (side > 0) - (side < 0)
        if sign == 0 or sign == -orientation:
            return None
        orientation = sign
        edge_functions.append(value)
    # The ray, moved by a small enough step, is inside, so the area is not zero.
    height = sum((w * zc for w, zc in zip(edge_functions, zs, strict=True)), Fraction(0))
    return orientation, float(height / sum(edge_functions))


def _add_crossings(
    result: NDArray[np.int64],
    tri: NDArray[np.int64],
    begin: NDArray[np.int64],
    end: NDArray[np.int64],
    corners: _Corners,
    shape: tuple[int, int, int],
) -> None:
    """Add the crossings of pairs ``begin[k] <= p < end[k]`` of triangle ``tri[k]``.

    Pair ``p`` of a triangle is the column ``(i0 + p // nj, j0 + p % nj)`` of its bounding
    box, so consecutive pairs are neighboring cells of ``result``, the flat
    ``(nx, ny, nz + 1)`` crossing array, and the pairs of a chunk of one large triangle
    touch a compact range of it.
    """
    _, ny, nz = shape
    reps = end - begin
    t = np.repeat(tri, reps)
    local = np.arange(int(reps.sum()), dtype=np.int64)
    local += np.repeat(begin - (np.cumsum(reps) - reps), reps)
    del reps
    row, col = np.divmod(local, corners.nj[t])
    del local
    px = (corners.i0[t] + row).astype(np.float64)
    del row
    py = (corners.j0[t] + col).astype(np.float64)
    del col

    x, y = corners.x, corners.y
    xa, xb, xc = x[t, 0], x[t, 1], x[t, 2]
    ya, yb, yc = y[t, 0], y[t, 1], y[t, 2]
    # Edge functions: twice the signed areas of the sub-triangles opposite each vertex.
    # They overflow for a triangle whose x extent times y extent in voxels is past the
    # float64 range, for example wider than about 1e154 voxels in both x and y (#1656).
    with np.errstate(over="ignore", invalid="ignore"):
        wa = (xc - xb) * (py - yb) - (yc - yb) * (px - xb)
        wb = (xa - xc) * (py - yc) - (ya - yc) * (px - xc)
        wc = (xb - xa) * (py - ya) - (yb - ya) * (px - xa)
    del xa, xb, xc, ya, yb, yc
    _check_edge_functions(corners.spacing, wa, wb, wc)
    # Every pair that may be inside within the rounding error of its edge functions.
    error = corners.error[t]
    inside = (wa < error) & (wb < error) & (wc < error)
    np.negative(error, out=error)
    inside |= (wa > error) & (wb > error) & (wc > error)
    del error
    if not inside.any():
        return

    t = t[inside]
    px, py = px[inside], py[inside]
    z = corners.z
    wa, wb, wc = wa[inside], wb[inside], wc[inside]
    area2 = corners.area2[t]
    # The pairs whose signs (or the sign of the area) rounding could change.
    smallest = np.minimum(np.minimum(np.abs(wa), np.abs(wb)), np.abs(wc))
    np.minimum(smallest, np.abs(area2), out=smallest)
    unsure = np.flatnonzero(smallest <= corners.error[t])
    del smallest
    # The weighted sum overflows where the corner heights are near the float64 limit in
    # voxels (an origin far from the triangles in z, issue #1605): to +-inf, or to NaN
    # where weighted heights of both signs overflow. Those crossings are recomputed below
    # from the barycentric weights, whose combination of the heights cannot overflow; the
    # others keep the weighted sum, so every grid that did not overflow stays the same.
    # (The area is zero only in a pair that the exact test below decides.)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        z_hit = (wa * z[t, 0] + wb * z[t, 1] + wc * z[t, 2]) / area2
    # A triangle counterclockwise in the (x, y) projection faces +z: the ray leaves there.
    orientation = np.sign(wa)
    for n in unsure:
        crossing = _exact_crossing(x[t[n]], y[t[n]], z[t[n]], float(px[n]), float(py[n]))
        orientation[n], z_hit[n] = (0, 0.0) if crossing is None else crossing
    overflowed = ~np.isfinite(z_hit)
    if overflowed.any():
        o, to = overflowed, t[overflowed]
        z_hit[o] = (
            (wa[o] / area2[o]) * z[to, 0]
            + (wb[o] / area2[o]) * z[to, 1]
            + (wc[o] / area2[o]) * z[to, 2]
        )
    del wa, wb, wc, area2, overflowed
    if len(unsure) > 0:
        hit = orientation != 0
        t, px, py, z_hit, orientation = t[hit], px[hit], py[hit], z_hit[hit], orientation[hit]
        if len(t) == 0:
            return
    # Index of the first (shifted) voxel center strictly above the crossing. With the z
    # shift, a crossing at (or within the band of) a center height is below that center.
    # Clipped as a float before the cast: a crossing far outside the grid (beyond the
    # int64 range) would otherwise wrap in the cast, with a numpy warning (issue #1605).
    k0 = (np.clip(np.floor(z_hit), -1.0, float(nz - 1)) + 1.0).astype(np.int64)
    del z_hit
    flat = (px.astype(np.int64) * ny + py.astype(np.int64)) * (nz + 1) + k0
    del px, py, k0
    # Bin over the range of cells this chunk touches only, not the whole grid.
    low = int(flat.min())
    high = int(flat.max()) + 1
    flat -= low
    target = result[low:high]
    if corners.weights is None:
        target += np.bincount(flat, minlength=high - low)
        return
    # The weights are small integers: the float sums are exact.
    binned = np.bincount(flat, weights=-orientation * corners.weights[t], minlength=high - low)
    np.add(target, np.rint(binned, out=binned), out=target, casting="unsafe")
