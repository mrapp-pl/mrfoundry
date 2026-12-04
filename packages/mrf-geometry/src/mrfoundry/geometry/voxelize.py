"""Mesh loading and voxelization on a regular grid.

Fill method: **voxel-center sampling with z-ray parity.** A voxel belongs to the solid when
its center lies inside the closed mesh. For every (x, y) column of voxel centers a ray is
cast along +z; the crossings with the mesh triangles are found in a vectorized way, and a
center is inside when an odd number of crossings lie below it. This needs a watertight
mesh but no ray-tracing back end. The rays are shifted by a tiny fraction of a voxel in
x and y, so they never pass exactly through a mesh edge or vertex (which would count a
crossing twice or not at all).

STEP and other B-rep formats are not loaded here; ``mrf-cad`` owns Open CASCADE.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from numpy.typing import ArrayLike, NDArray

MESH_SUFFIXES = frozenset({".stl", ".obj", ".ply", ".off"})
"""File suffixes that :func:`load_mesh` reads through trimesh."""

MIN_VOXELS_ACROSS_WALL = 4.0
"""Lower end of the 4-8 voxels across the thinnest relevant wall required by the M0
acceptance criteria. A numerical resolution criterion, not a physical constant."""

# Relative tolerance for counting voxels along an axis, so that an extent of exactly
# N voxels does not become N + 1 through floating-point rounding.
_COUNT_RTOL = 1e-9
# Shift of the parity rays in x and y as a fraction of the voxel size. Irrational
# ratios keep the rays off mesh edges and vertices that lie on grid lines.
_RAY_SHIFT_FRACTION = (1e-7 * (math.sqrt(2.0) - 1.0), 1e-7 * (math.sqrt(3.0) - 1.0))
# Upper bound on (triangle, column) candidate pairs processed at once.
_PAIR_CHUNK = 4_000_000


class CoarseVoxelWarning(UserWarning):
    """The voxel grid is too coarse for the wall thickness (fewer than 4 voxels across)."""


@dataclass(frozen=True)
class VoxelGrid:
    """A boolean voxel grid.

    Attributes:
        mask: Array of shape ``(nx, ny, nz)``, ``True`` inside the solid.
        origin_m: Minimum corner of voxel ``(0, 0, 0)``, shape ``(3,)``.
        spacing_m: Voxel edge lengths along x, y and z, shape ``(3,)``.

    The center of voxel ``(i, j, k)`` is ``origin_m + (np.array([i, j, k]) + 0.5) * spacing_m``.
    """

    mask: NDArray[np.bool_]
    origin_m: NDArray[np.float64]
    spacing_m: NDArray[np.float64]

    @property
    def voxel_volume_m3(self) -> float:
        """Volume of one voxel."""
        return float(np.prod(self.spacing_m))

    @property
    def volume_m3(self) -> float:
        """Volume of all voxels inside the solid."""
        return int(np.count_nonzero(self.mask)) * self.voxel_volume_m3

    def centers_m(self, axis: int) -> NDArray[np.float64]:
        """Coordinates of the voxel centers along one axis (0 = x, 1 = y, 2 = z)."""
        n = self.mask.shape[axis]
        start = float(self.origin_m[axis])
        step = float(self.spacing_m[axis])
        return np.asarray(start + (np.arange(n) + 0.5) * step, dtype=np.float64)


def _spacing_vector(voxel_size_m: ArrayLike) -> NDArray[np.float64]:
    spacing = np.broadcast_to(np.asarray(voxel_size_m, dtype=np.float64), (3,)).copy()
    if not np.all(np.isfinite(spacing)) or np.any(spacing <= 0.0):
        raise ValueError(f"voxel size must be positive and finite, got {voxel_size_m!r}")
    return spacing


def voxelize(
    mesh: trimesh.Trimesh,
    voxel_size_m: ArrayLike,
    *,
    padding_voxels: int = 1,
    grid_anchor_m: ArrayLike | None = None,
) -> VoxelGrid:
    """Voxelize a closed mesh by voxel-center sampling (see the module docstring).

    By default the grid starts with a voxel boundary at the minimum corner of the mesh
    bounding box; with this placement a box-shaped extent of ``x`` voxels gets ``round(x)``
    voxel centers inside, so the voxel count is not biased upward. ``grid_anchor_m`` instead
    fixes a point that lies on voxel boundaries, for example to share one grid between
    several meshes or to test different grid placements. The grid covers the whole bounding
    box and has ``padding_voxels`` empty layers on every side, so the solid never touches
    the grid border.

    Args:
        mesh: Watertight triangle mesh in meters.
        voxel_size_m: Voxel edge length, either one value or one per axis (x, y, z).
        padding_voxels: Number of empty voxel layers added on each side.
        grid_anchor_m: A point on voxel boundaries (x, y, z), or ``None`` for the minimum
            corner of the bounding box.

    Returns:
        The voxel grid.

    Raises:
        ValueError: If the mesh is not watertight or the voxel size is invalid.
    """
    spacing = _spacing_vector(voxel_size_m)
    if padding_voxels < 0:
        raise ValueError("padding_voxels must not be negative")
    if len(mesh.faces) == 0 or not mesh.is_watertight:
        raise ValueError("voxelize needs a non-empty watertight mesh")

    bounds = np.asarray(mesh.bounds, dtype=np.float64)
    start = bounds[0]
    if grid_anchor_m is not None:
        anchor = np.broadcast_to(np.asarray(grid_anchor_m, dtype=np.float64), (3,))
        if not np.all(np.isfinite(anchor)):
            raise ValueError(f"grid_anchor_m must be finite, got {grid_anchor_m!r}")
        steps = np.floor((bounds[0] - anchor) / spacing * (1.0 + _COUNT_RTOL))
        start = anchor + steps * spacing
    extent = bounds[1] - start
    inner = np.maximum(np.ceil(extent / spacing * (1.0 - _COUNT_RTOL)), 1.0).astype(np.int64)
    shape = inner + 2 * padding_voxels
    origin = start - padding_voxels * spacing
    first_center = origin + 0.5 * spacing

    triangles = np.asarray(mesh.triangles, dtype=np.float64)
    nx, ny, nz = (int(v) for v in shape)
    crossings = _z_crossing_counts(triangles, first_center, spacing, (nx, ny, nz))
    mask = (np.cumsum(crossings, axis=2)[:, :, :nz] & 1).astype(bool)
    return VoxelGrid(mask=mask, origin_m=origin, spacing_m=spacing)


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
    shift = np.array(_RAY_SHIFT_FRACTION) * spacing[:2]
    # Shifting the triangles by -shift is the same as shifting the rays by +shift.
    x = (triangles[:, :, 0] - shift[0] - first_center[0]) / spacing[0]
    y = (triangles[:, :, 1] - shift[1] - first_center[1]) / spacing[1]
    z = (triangles[:, :, 2] - first_center[2]) / spacing[2]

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
    # Index of the first voxel center strictly above the crossing.
    k0 = np.clip(np.floor(z_hit).astype(np.int64) + 1, 0, nz)
    flat = (ci * ny + cj) * (nz + 1) + k0
    return np.bincount(flat, minlength=nx * ny * (nz + 1)).astype(np.int64)


def load_mesh(path: str | Path, *, unit_m: float) -> trimesh.Trimesh:
    """Load a triangle mesh file and convert its coordinates to meters.

    Mesh files carry no reliable length unit, so the caller states it explicitly, for
    example ``unit_m=1e-3`` for a file in millimeters.

    Args:
        path: Path to an STL, OBJ, PLY or OFF file.
        unit_m: Length of one file unit in meters.

    Returns:
        The mesh, scaled to meters.

    Raises:
        ValueError: For an unsupported suffix (STEP goes through ``mrf-cad``), an invalid
            unit or a file without triangles.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in MESH_SUFFIXES:
        raise ValueError(
            f"unsupported mesh format {suffix!r}; supported: {sorted(MESH_SUFFIXES)}. "
            "STEP and other CAD formats are loaded by mrf-cad."
        )
    if not (math.isfinite(unit_m) and unit_m > 0.0):
        raise ValueError(f"unit_m must be positive and finite, got {unit_m!r}")
    loaded = trimesh.load(path, force="mesh")
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise ValueError(f"{path} contains no triangle mesh")
    return trimesh.Trimesh(
        vertices=np.asarray(loaded.vertices, dtype=np.float64) * unit_m,
        faces=np.asarray(loaded.faces),
        process=False,
    )


def min_voxels_across(thickness_m: float, voxel_m: ArrayLike) -> float:
    """Number of voxels across a wall of the given thickness.

    For anisotropic voxels the largest edge is used (the worst case). Emits a
    :class:`CoarseVoxelWarning` when the result is below :data:`MIN_VOXELS_ACROSS_WALL`,
    because the distance field and the modulus are then unreliable.

    Args:
        thickness_m: Thickness of the thinnest relevant wall.
        voxel_m: Voxel edge length, either one value or one per axis.

    Returns:
        ``thickness_m`` divided by the largest voxel edge.
    """
    if not (math.isfinite(thickness_m) and thickness_m > 0.0):
        raise ValueError(f"thickness_m must be positive and finite, got {thickness_m!r}")
    largest = float(np.max(_spacing_vector(voxel_m)))
    count = thickness_m / largest
    if count < MIN_VOXELS_ACROSS_WALL:
        warnings.warn(
            f"only {count:.2f} voxels across a {thickness_m:.6g} m wall "
            f"(voxel {largest:.6g} m); at least {MIN_VOXELS_ACROSS_WALL:g} are needed "
            "for a reliable distance field",
            CoarseVoxelWarning,
            stacklevel=2,
        )
    return count
