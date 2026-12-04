"""Voxel fill of a closed surface mesh on a given grid layout.

Fill method: **voxel-center sampling with z-ray parity.** A voxel belongs to the solid when
its center lies inside the closed surface mesh. For every (x, y) column of voxel centers a
ray is cast along +z; the crossings with the mesh triangles are found in a vectorized way,
and a center is inside when an odd number of crossings lie below it. This needs a
watertight mesh but no ray-tracing back end.

Ties are broken by sampling every voxel center a tiny, fixed fraction of a voxel off its
nominal position, in the +x, +y and +z directions (see ``_SAMPLE_SHIFT_FRACTION``). In x
and y this keeps the rays off mesh edges and vertices (which would count a crossing twice
or not at all). In z it decides a center that lies on a face plane, or within rounding
noise of one, always the same way: a face crossing at the height of a center counts as
below it. Together this is one half-open rule on all three axes: a center on a lower
(-x, -y, -z) face of the solid is inside, a center on an upper face is outside. So a face
on a voxel-center plane gives a whole layer, set or clear, never a layer decided by
rounding noise, and a box whose faces lie on voxel-center planes keeps its exact voxel
count. The shift is far above floating-point noise of the coordinates and far below any
geometric feature the grid resolves.

The grid layout (origin, spacing, cell counts, alignment) comes from
:func:`mrfoundry.mesh.alignment.layout_voxel_grid`; most callers use
:func:`mrfoundry.mesh.generate_voxel_grid`, which also chooses and checks the spacing.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh.alignment import GridLayout
from mrfoundry.mesh.voxel_grid import GENERATOR_NAME, VoxelGrid

__all__ = ["require_watertight", "voxelize", "voxelize_triangles"]

# Shift of the sampled voxel centers in x, y and z as a fraction of the voxel size (a
# numerical tie-breaking tolerance, not a physical constant). In x and y it moves the
# parity rays; in z it decides centers on (or within rounding noise of) a face plane.
# Irrational ratios keep the shifted samples off mesh edges, vertices and faces that lie on
# grid planes; 1e-7 voxel is far above the rounding noise of the coordinates (~1e-12 voxel
# for meter coordinates of typical parts) and far below anything the grid resolves.
_SAMPLE_SHIFT_FRACTION = (
    1e-7 * (math.sqrt(2.0) - 1.0),
    1e-7 * (math.sqrt(3.0) - 1.0),
    1e-7 * (math.sqrt(5.0) - 2.0),
)
# Upper bound on (triangle, column) candidate pairs processed at once.
_PAIR_CHUNK = 4_000_000


def require_watertight(surface_mesh: SurfaceMesh) -> None:
    """Raise ``ValueError`` unless the surface mesh encloses a volume.

    The import checks of ``mrfoundry.geometry.check_surface_mesh`` report an open surface as
    a warning; voxelization cannot proceed without a closed one.
    """
    if not surface_mesh.is_watertight:
        raise ValueError(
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
    return voxelize_triangles(surface_mesh.triangles_m, layout)


def voxelize_triangles(triangles_m: NDArray[np.float64], layout: GridLayout) -> VoxelGrid:
    """Fill a voxel grid from the triangles of a surface already known to be watertight.

    Args:
        triangles_m: Triangle corners in meters, shape ``(m, 3, 3)``, as given by
            :attr:`SurfaceMesh.triangles_m <mrfoundry.geometry.SurfaceMesh.triangles_m>`.
        layout: Grid layout.
    """
    origin = np.asarray(layout.origin_m, dtype=np.float64)
    spacing = np.asarray(layout.spacing_m, dtype=np.float64)
    first_center = origin + 0.5 * spacing
    triangles = np.asarray(triangles_m, dtype=np.float64)
    nx, ny, nz = layout.shape
    crossings = _z_crossing_counts(triangles, first_center, spacing, (nx, ny, nz))
    mask = (np.cumsum(crossings, axis=2)[:, :, :nz] & 1).astype(bool)
    return VoxelGrid.from_layout(layout, mask, generator=GENERATOR_NAME)


def _z_crossing_counts(
    triangles: NDArray[np.float64],
    first_center: NDArray[np.float64],
    spacing: NDArray[np.float64],
    shape: tuple[int, int, int],
) -> NDArray[np.int64]:
    """Count z-ray crossings per column, binned by the first voxel center above each one.

    Returns an array of shape ``(nx, ny, nz + 1)``; its cumulative sum along z gives the
    number of crossings below each voxel center.
    """
    nx, ny, nz = shape
    shift = np.array(_SAMPLE_SHIFT_FRACTION) * spacing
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

    result = np.zeros(nx * ny * (nz + 1), dtype=np.int64)
    candidates = np.flatnonzero(counts)
    cumulative = np.cumsum(counts[candidates])
    start = 0
    while start < len(candidates):
        offset = cumulative[start - 1] if start > 0 else 0
        stop = int(np.searchsorted(cumulative, offset + _PAIR_CHUNK, side="right"))
        stop = max(stop, start + 1)
        tri = candidates[start:stop]
        result += _crossings_chunk(tri, x, y, z, i0, j0, ni, counts, area2, (nx, ny, nz))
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
    # shift, a crossing at the nominal height of a center is below that center.
    k0 = np.clip(np.floor(z_hit).astype(np.int64) + 1, 0, nz)
    flat = (ci * ny + cj) * (nz + 1) + k0
    return np.bincount(flat, minlength=nx * ny * (nz + 1)).astype(np.int64)
