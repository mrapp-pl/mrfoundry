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
of overlapping bodies, and the import reports the inconsistent orientation.

Ties are broken by sampling every voxel center a small, fixed distance off its nominal
position, in the +x, +y and +z directions. In x and y this keeps the rays off mesh edges and
vertices (which would count a crossing twice or not at all). In z it decides a center that
lies on a face plane, or near one, always the same way: a face crossing at the height of a
center counts as below it. Together this is one half-open ``[min, max)`` rule on all three
axes: a center on a lower (-x, -y, -z) face of the solid is inside, a center on an upper
face is outside. So a face on a voxel-center plane gives a whole layer, set or clear, never
a layer decided by rounding, and a box whose faces lie on voxel-center planes keeps its
exact voxel count.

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

The grid layout (origin, spacing, cell counts, alignment) comes from
:func:`mrfoundry.mesh.alignment.layout_voxel_grid`; most callers use
:func:`mrfoundry.mesh.generate_voxel_grid`, which also chooses and checks the spacing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import GridLayout, coordinate_band_voxels, max_abs_coordinate_m
from mrfoundry.mesh.errors import OpenSurfaceError
from mrfoundry.mesh.voxel_grid import GENERATOR_NAME, VoxelGrid

__all__ = ["MaterialFill", "fill_material", "require_watertight", "voxelize", "voxelize_triangles"]

# Shift of the sampled voxel centers in x, y and z in units of the coordinate band (see
# the module docstring; numerical tie-breaking factors, not physical constants). In x and
# y it moves the parity rays; in z it decides centers on (or within the band of) a face
# plane. Irrational ratios keep the shifted samples off mesh edges, vertices and faces
# that lie on grid planes; every factor is at least 1, so the shift exceeds the band.
_SAMPLE_SHIFT_FACTORS = (math.sqrt(2.0), math.sqrt(3.0), math.sqrt(5.0) - 1.0)
# Upper bound on (triangle, column) candidate pairs processed at once.
_PAIR_CHUNK = 4_000_000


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
        ValueError: If the mesh is not watertight.
    """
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
    """
    return fill_material(triangles_m, layout, face_weights).grid


def fill_material(
    triangles_m: NDArray[np.float64],
    layout: GridLayout,
    face_weights: NDArray[np.int8] | None = None,
) -> MaterialFill:
    """Fill a voxel grid as :func:`voxelize_triangles` does and add the stacked volume."""
    origin = np.asarray(layout.origin_m, dtype=np.float64)
    spacing = np.asarray(layout.spacing_m, dtype=np.float64)
    first_center = origin + 0.5 * spacing
    triangles = np.asarray(triangles_m, dtype=np.float64)
    nx, ny, nz = layout.shape
    weights = None if face_weights is None else np.asarray(face_weights, dtype=np.float64)
    if weights is not None and weights.shape != (len(triangles),):
        raise ValueError("face_weights must have one weight per triangle")
    band = coordinate_band_voxels(max_abs_coordinate_m(triangles), spacing)
    shift = np.array(_SAMPLE_SHIFT_FACTORS) * band * spacing
    crossings = _z_crossing_counts(triangles, first_center, spacing, (nx, ny, nz), shift, weights)
    counts = np.cumsum(crossings, axis=2)[:, :, :nz]
    mask = counts > 0 if weights is not None else (counts & 1).astype(bool)
    grid = VoxelGrid.from_layout(layout, mask, generator=GENERATOR_NAME)
    stacked = int(counts.sum()) if weights is not None else int(np.count_nonzero(mask))
    return MaterialFill(grid=grid, stacked_volume_m3=stacked * float(np.prod(spacing)))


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
    """
    nx, ny, nz = shape
    # Shifting the triangles by -shift is the same as shifting the sampled centers (the
    # rays in x and y, the heights along each ray in z) by +shift.
    x = (triangles[:, :, 0] - shift[0] - first_center[0]) / spacing[0]
    y = (triangles[:, :, 1] - shift[1] - first_center[1]) / spacing[1]
    z = (triangles[:, :, 2] - shift[2] - first_center[2]) / spacing[2]

    area2 = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (y[:, 1] - y[:, 0]) * (x[:, 2] - x[:, 0])
    i0 = np.clip(np.ceil(x.min(axis=1)), 0, nx).astype(np.int64)
    i1 = np.clip(np.floor(x.max(axis=1)), -1, nx - 1).astype(np.int64)
    j0 = np.clip(np.ceil(y.min(axis=1)), 0, ny).astype(np.int64)
    j1 = np.clip(np.floor(y.max(axis=1)), -1, ny - 1).astype(np.int64)
    ni = np.maximum(i1 - i0 + 1, 0)
    nj = np.maximum(j1 - j0 + 1, 0)
    counts = ni * nj
    counts[area2 == 0.0] = 0  # triangles seen edge-on by the rays
    # A triangle counterclockwise in the (x, y) projection faces +z: the ray leaves there.
    signed = None if face_weights is None else -np.sign(area2) * face_weights

    result = np.zeros(nx * ny * (nz + 1), dtype=np.int64)
    candidates = np.flatnonzero(counts)
    cumulative = np.cumsum(counts[candidates])
    start = 0
    while start < len(candidates):
        offset = cumulative[start - 1] if start > 0 else 0
        stop = int(np.searchsorted(cumulative, offset + _PAIR_CHUNK, side="right"))
        stop = max(stop, start + 1)
        tri = candidates[start:stop]
        result += _crossings_chunk(tri, x, y, z, i0, j0, ni, counts, area2, (nx, ny, nz), signed)
        start = stop
    return result.reshape(nx, ny, nz + 1)


def _crossings_chunk(
    tri: NDArray[np.int64],
    x: NDArray[np.float64],
    y: NDArray[np.float64],
    z: NDArray[np.float64],
    i0: NDArray[np.int64],
    j0: NDArray[np.int64],
    ni: NDArray[np.int64],
    counts: NDArray[np.int64],
    area2: NDArray[np.float64],
    shape: tuple[int, int, int],
    signed: NDArray[np.float64] | None,
) -> NDArray[np.int64]:
    nx, ny, nz = shape
    reps = counts[tri]
    t = np.repeat(tri, reps)
    local = np.arange(int(reps.sum())) - np.repeat(np.cumsum(reps) - reps, reps)
    ci = i0[t] + local % ni[t]
    cj = j0[t] + local // ni[t]
    px = ci.astype(np.float64)
    py = cj.astype(np.float64)

    xa, xb, xc = x[t, 0], x[t, 1], x[t, 2]
    ya, yb, yc = y[t, 0], y[t, 1], y[t, 2]
    # Edge functions: twice the signed areas of the sub-triangles opposite each vertex.
    wa = (xc - xb) * (py - yb) - (yc - yb) * (px - xb)
    wb = (xa - xc) * (py - yc) - (ya - yc) * (px - xc)
    wc = (xb - xa) * (py - ya) - (yb - ya) * (px - xa)
    inside = ((wa > 0) & (wb > 0) & (wc > 0)) | ((wa < 0) & (wb < 0) & (wc < 0))

    t, ci, cj = t[inside], ci[inside], cj[inside]
    area = area2[t]
    z_hit = (wa[inside] * z[t, 0] + wb[inside] * z[t, 1] + wc[inside] * z[t, 2]) / area
    # Index of the first (shifted) voxel center strictly above the crossing. With the z
    # shift, a crossing at (or within the band of) a center height is below that center.
    k0 = np.clip(np.floor(z_hit).astype(np.int64) + 1, 0, nz)
    flat = (ci * ny + cj) * (nz + 1) + k0
    size = nx * ny * (nz + 1)
    if signed is None:
        return np.bincount(flat, minlength=size).astype(np.int64)
    # The weights are small integers: the float sums are exact.
    return np.rint(np.bincount(flat, weights=signed[t], minlength=size)).astype(np.int64)
