"""Check that a voxel grid resolves the whole solid, not only its thicker sections.

Voxel-center sampling keeps a voxel when its center lies inside the solid. A wall thinner
than about one voxel can fall between two layers of voxel centers and vanish from the grid.
The thinnest-wall estimate (:mod:`mrfoundry.mesh.resolution`) only sees what is on the grid,
so it then settles on a thicker section and looks reliable. Two checks compare the grid
with the surface mesh it was filled from:

* **Volume.** The relative deviation ``(V_voxels - V_mesh) / V_mesh`` of the voxel volume
  (inside count times cell volume) from the volume enclosed by the surface mesh. It catches
  thin walls that carry a large share of the volume, such as an open housing. Where
  separate bodies overlap, both volumes count the overlap once per body (the stacked
  volume of :class:`~mrfoundry.mesh.voxelize.MaterialFill` and the body volumes of the
  surface mesh), so an overlap is not taken for a lost wall.
* **Surface.** The share of the surface area with no voxel inside the solid in the
  3 x 3 x 3 voxel neighborhood of the voxel that contains it. It catches thin walls that
  carry little volume, such as a fin on a block, whose loss is smaller than the
  discretization error of the volume. Where the solid near a surface point contains a flat
  wall of at least ``3 sqrt(3) / 2`` voxels (about 2.6), one of the 27 voxel centers lies
  inside it whatever the orientation, so a resolved wall never counts; a section thinner
  than a voxel counts unless it is within about one voxel of a resolved one. The surface is
  sampled deterministically: points spread over the triangles in proportion to their area
  (systematic sampling of the cumulative area) with barycentric coordinates from the
  two-dimensional R2 low-discrepancy sequence, about :data:`SAMPLES_PER_VOXEL_FACE` points
  per voxel face of surface.

A grid fails the check when either measure exceeds its tolerance. Both tolerances are
numerical acceptance criteria, not physical constants:

* :data:`VOLUME_DEVIATION_RTOL`: on the T0 solids at the minimum resolution (4 to 4.75
  voxels across the thinnest wall, axis-aligned and in the four oblique orientations of the
  ``mrf-mesh`` tests), the largest deviation measured is 24.0 % (the sphere, 4 voxels
  across its diameter); the L, T and X junctions reach 10 %, the cylinder 9.5 %. The
  tolerance leaves a margin of a quarter above that.
* :data:`UNRESOLVED_SURFACE_TOLERANCE`: the share measured on the same grids is zero. The
  tolerance leaves room for sharp edges and small details thinner than a voxel, which do
  not change the distance field of the casting.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "FINER_INPUT_ADVICE",
    "SAMPLES_PER_VOXEL_FACE",
    "UNRESOLVED_SURFACE_QUANTITY",
    "UNRESOLVED_SURFACE_TOLERANCE",
    "VOLUME_DEVIATION_QUANTITY",
    "VOLUME_DEVIATION_RTOL",
    "FillCheck",
    "check_fill",
    "fill_check_warnings",
]

VOLUME_DEVIATION_RTOL = 0.3
"""Largest relative deviation of the voxel volume from the mesh volume of a grid that
resolves the whole solid (see the module docstring). A numerical acceptance criterion, not
a physical constant."""

UNRESOLVED_SURFACE_TOLERANCE = 0.01
"""Largest share of the surface area with no inside voxel in its 3 x 3 x 3 neighborhood on a
grid that resolves the whole solid (see the module docstring). A numerical acceptance
criterion, not a physical constant."""

SAMPLES_PER_VOXEL_FACE = 2.0
"""Surface sample points per area of the smallest voxel face. A numerical parameter, not a
physical constant."""

VOLUME_DEVIATION_QUANTITY = "voxel_volume_deviation"
"""Quantity of the warning that the voxel volume deviates from the mesh volume."""

UNRESOLVED_SURFACE_QUANTITY = "unresolved_surface_fraction"
"""Quantity of the warning that part of the surface has no inside voxel near it."""

FINER_INPUT_ADVICE = "give a finer voxel spacing or the thinnest wall thickness explicitly"
"""Advice appended to the warnings that part of the solid is not resolved."""

# Bounds on the number of surface sample points: enough for a share of a fraction of the
# tolerance on any grid, and a bounded cost near the cell limit. Software limits.
_MIN_SAMPLES = 20_000
_MAX_SAMPLES = 2_000_000
# Generator of the R2 sequence: the plastic number, the real root of x**3 = x + 1 (a
# mathematical constant).
_PLASTIC_NUMBER = 1.324717957244746
_R2_STEP = np.array([1.0 / _PLASTIC_NUMBER, 1.0 / _PLASTIC_NUMBER**2])


@dataclass(frozen=True)
class FillCheck:
    """Comparison of a voxel grid with the surface mesh it was filled from.

    Attributes:
        voxel_volume_m3: Inside count times cell volume. Where bodies overlap, a voxel
            counts once per body that covers it, as in ``mesh_volume_m3``.
        mesh_volume_m3: Volume enclosed by the surface mesh: the sum of the body volumes,
            each minus its voids.
        unresolved_surface_fraction: Share of the surface area with no inside voxel in the
            3 x 3 x 3 neighborhood of its voxel.
    """

    voxel_volume_m3: float
    mesh_volume_m3: float
    unresolved_surface_fraction: float

    @property
    def volume_deviation(self) -> float:
        """``(V_voxels - V_mesh) / V_mesh``."""
        return (self.voxel_volume_m3 - self.mesh_volume_m3) / self.mesh_volume_m3

    @property
    def volume_resolved(self) -> bool:
        """Whether the volume deviation is within :data:`VOLUME_DEVIATION_RTOL`."""
        return abs(self.volume_deviation) <= VOLUME_DEVIATION_RTOL

    @property
    def surface_resolved(self) -> bool:
        """Whether the unresolved surface share is within the tolerance."""
        return self.unresolved_surface_fraction <= UNRESOLVED_SURFACE_TOLERANCE

    @property
    def resolved(self) -> bool:
        """Whether the grid resolves the whole solid by both measures."""
        return self.volume_resolved and self.surface_resolved

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the check."""
        return {
            "voxel_volume_m3": self.voxel_volume_m3,
            "mesh_volume_m3": self.mesh_volume_m3,
            "volume_deviation": self.volume_deviation,
            "unresolved_surface_fraction": self.unresolved_surface_fraction,
            "resolved": self.resolved,
        }


def _surface_samples(triangles_m: NDArray[np.float64], count: int) -> NDArray[np.float64]:
    """``count`` points spread over the triangles in proportion to their area."""
    a = triangles_m[:, 0]
    e1 = triangles_m[:, 1] - a
    e2 = triangles_m[:, 2] - a
    cumulative = np.cumsum(0.5 * np.linalg.norm(np.cross(e1, e2), axis=1))
    k = np.arange(count, dtype=np.float64)
    positions = (k + 0.5) / count * cumulative[-1]
    index = np.minimum(np.searchsorted(cumulative, positions, side="right"), len(a) - 1)
    uv = np.mod(0.5 + k[:, None] * _R2_STEP, 1.0)
    # Reflect the points of the unit square beyond the diagonal into the triangle.
    outside = uv.sum(axis=1) > 1.0
    uv[outside] = 1.0 - uv[outside]
    points: NDArray[np.float64] = a[index] + uv[:, :1] * e1[index] + uv[:, 1:] * e2[index]
    return points


def _unresolved_surface_fraction(grid: VoxelGrid, triangles_m: NDArray[np.float64]) -> float:
    spacing = np.asarray(grid.spacing_m)
    e1 = triangles_m[:, 1] - triangles_m[:, 0]
    e2 = triangles_m[:, 2] - triangles_m[:, 0]
    area = 0.5 * float(np.linalg.norm(np.cross(e1, e2), axis=1).sum())
    face = float(np.prod(np.sort(spacing)[:2]))
    count = min(max(math.ceil(SAMPLES_PER_VOXEL_FACE * area / face), _MIN_SAMPLES), _MAX_SAMPLES)
    points = _surface_samples(triangles_m, count)
    shape = np.asarray(grid.shape)
    voxel = np.floor((points - np.asarray(grid.origin_m)) / spacing).astype(np.int64)
    voxel = np.clip(voxel, 0, shape - 1)
    linear = np.ravel_multi_index((voxel[:, 0], voxel[:, 1], voxel[:, 2]), grid.shape)
    unique, inverse = np.unique(linear, return_inverse=True)
    cells = np.stack(np.unravel_index(unique, grid.shape), axis=1)
    covered = np.zeros(len(unique), dtype=bool)
    for offset in np.ndindex(3, 3, 3):
        neighbor = np.clip(cells + np.asarray(offset) - 1, 0, shape - 1)
        covered |= grid.mask[neighbor[:, 0], neighbor[:, 1], neighbor[:, 2]]
    return float(1.0 - covered[inverse].mean())


def check_fill(
    grid: VoxelGrid,
    triangles_m: NDArray[np.float64],
    mesh_volume_m3: float,
    *,
    voxel_volume_m3: float | None = None,
) -> FillCheck:
    """Compare a voxel grid with the closed surface mesh it was filled from.

    Args:
        grid: The filled voxel grid.
        triangles_m: The triangles of the surface mesh, shape ``(n, 3, 3)``, in meters.
        mesh_volume_m3: The volume enclosed by the surface mesh; positive. Where bodies
            overlap, the sum of the body volumes (each minus its voids).
        voxel_volume_m3: The voxel volume to compare, counted the same way as
            ``mesh_volume_m3`` (the stacked volume of
            :class:`~mrfoundry.mesh.voxelize.MaterialFill`); by default the volume of the
            inside voxels of ``grid``.

    Returns:
        Both measures of the module docstring.
    """
    if not (math.isfinite(mesh_volume_m3) and mesh_volume_m3 > 0.0):
        raise ValueError(f"the mesh volume must be positive and finite, got {mesh_volume_m3!r}")
    return FillCheck(
        voxel_volume_m3=grid.volume_m3 if voxel_volume_m3 is None else voxel_volume_m3,
        mesh_volume_m3=mesh_volume_m3,
        unresolved_surface_fraction=_unresolved_surface_fraction(grid, triangles_m),
    )


def fill_check_warnings(check: FillCheck) -> list[RuleWarning]:
    """Warnings (rule 11) that part of the solid is not resolved by the grid."""
    warnings: list[RuleWarning] = []
    prefix = "part of the solid is not resolved by the voxel grid"
    if not check.volume_resolved:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=VOLUME_DEVIATION_QUANTITY,
                value=check.volume_deviation,
                valid_range=ValidityRange(
                    min=-VOLUME_DEVIATION_RTOL, max=VOLUME_DEVIATION_RTOL, unit="1"
                ),
                message=(
                    f"{prefix}: the voxel volume differs from the volume enclosed by the "
                    f"surface mesh by {check.volume_deviation:+.1%} (at most "
                    f"{VOLUME_DEVIATION_RTOL:.0%} allowed), so walls thinner than a voxel "
                    f"may be missing; {FINER_INPUT_ADVICE}"
                ),
            )
        )
    if not check.surface_resolved:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=UNRESOLVED_SURFACE_QUANTITY,
                value=check.unresolved_surface_fraction,
                valid_range=ValidityRange(min=0.0, max=UNRESOLVED_SURFACE_TOLERANCE, unit="1"),
                message=(
                    f"{prefix}: {check.unresolved_surface_fraction:.1%} of its surface has no "
                    f"voxel inside the solid within one voxel (at most "
                    f"{UNRESOLVED_SURFACE_TOLERANCE:.0%} allowed), so walls thinner than a "
                    f"voxel are missing from the grid; {FINER_INPUT_ADVICE}"
                ),
            )
        )
    return warnings
