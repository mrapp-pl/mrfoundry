"""Grid resolution: voxels across a wall and an estimate of the thinnest wall.

The M0 acceptance criteria ask for at least 4 (4-8) voxels across the thinnest relevant
wall. Fewer voxels make the distance field and the modulus unreliable, so this is reported
as a :class:`~mrfoundry.core.validity.RuleWarning` (rule 11), never silently.

Thinnest-wall estimate. On a voxel grid with spacing ``h`` the Euclidean distance field
``D`` (distance from an inside voxel center to the nearest outside voxel center) has its
local maxima on the medial surface of the solid, and ``2 D`` there is the local wall
thickness. For a flat wall of thickness ``t`` the sampled value satisfies
``t - h < 2 D_max < t + 2 h`` for any grid placement (the number of voxel centers inside
the wall is ``t / h`` rounded up or down, and the distance is measured to the next outside
center). The estimate is therefore ``t_hat = 2 D_max - h / 2`` with an uncertainty of
about ``+-1.5 h``, and ``2 D_max - 2 h`` is a lower bound. The thinnest wall is the
smallest such value over all local maxima of ``D``.

Limitations: only local thickness maxima count as walls, so the thin tip of a tapered fin
or a fillet is not reported; walls thinner than about one voxel may not be seen at all.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import edt
import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = [
    "MIN_VOXELS_ACROSS_WALL",
    "WallEstimate",
    "estimate_thinnest_wall",
    "voxels_across_wall",
    "voxels_across_wall_range",
]

MIN_VOXELS_ACROSS_WALL = 4.0
"""Lower end of the 4-8 voxels across the thinnest relevant wall required by the M0
acceptance criteria (ADR 0007). A numerical resolution criterion, not a physical
constant."""

VOXELS_ACROSS_WALL_QUANTITY = "voxels_across_thinnest_wall"
"""Quantity name used in resolution warnings."""


def voxels_across_wall_range(min_voxels: float = MIN_VOXELS_ACROSS_WALL) -> ValidityRange:
    """Validity range of the number of voxels across a wall: ``[min_voxels, inf)``."""
    return ValidityRange(min=min_voxels, max=math.inf, unit="1")


def _positive(value: float, name: str) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return float(value)


def voxels_across_wall(
    thickness_m: float,
    spacing_m: float | tuple[float, float, float],
    *,
    min_voxels: float = MIN_VOXELS_ACROSS_WALL,
) -> Result[float]:
    """Number of voxels across a wall of the given thickness.

    For anisotropic voxels the largest edge is used (the worst case).

    Args:
        thickness_m: Thickness of the wall.
        spacing_m: Voxel edge length, one value or one per axis.
        min_voxels: Required minimum number of voxels across the wall.

    Returns:
        ``thickness_m`` divided by the largest voxel edge (unit ``"1"``), with an
        out-of-range warning when it is below ``min_voxels``.
    """
    _positive(thickness_m, "thickness_m")
    _positive(min_voxels, "min_voxels")
    edges = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (3,))
    if not np.all(np.isfinite(edges)) or np.any(edges <= 0.0):
        raise ValueError(f"voxel spacing must be positive and finite, got {spacing_m!r}")
    largest = float(edges.max())
    count = thickness_m / largest
    if count >= min_voxels:
        return Result[float](value=count, unit="1")
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=count,
        valid_range=voxels_across_wall_range(min_voxels),
        message=(
            f"only {count:.2f} voxels across a {thickness_m:.6g} m wall "
            f"(voxel {largest:.6g} m); at least {min_voxels:g} are needed "
            "for a reliable distance field"
        ),
    )
    return Result[float](value=count, unit="1", warnings=(warning,))


@dataclass(frozen=True)
class WallEstimate:
    """Thinnest-wall estimate from one voxel grid (see the module docstring).

    Attributes:
        max_distance_m: Smallest local maximum ``D_max`` of the distance field.
        spacing_m: Largest voxel edge ``h`` of the grid the estimate comes from.
    """

    max_distance_m: float
    spacing_m: float

    @property
    def thickness_m(self) -> float:
        """Central estimate ``2 D_max - h / 2`` (uncertainty about +-1.5 h)."""
        return 2.0 * self.max_distance_m - 0.5 * self.spacing_m

    @property
    def lower_bound_m(self) -> float:
        """Lower bound ``2 D_max - 2 h`` for axis-aligned flat walls."""
        return 2.0 * self.max_distance_m - 2.0 * self.spacing_m

    @property
    def upper_bound_m(self) -> float:
        """Upper bound ``2 D_max + h`` for axis-aligned flat walls."""
        return 2.0 * self.max_distance_m + self.spacing_m


def _distance_field(grid: VoxelGrid) -> NDArray[np.float64]:
    # The edt package needs a writable buffer; the grid mask is read-only.
    field = edt.edt(
        np.array(grid.mask, order="C", copy=True),
        anisotropy=grid.spacing_m,
        black_border=True,
        parallel=1,
    )
    return np.asarray(field, dtype=np.float64)


def estimate_thinnest_wall(grid: VoxelGrid) -> WallEstimate | None:
    """Estimate the thinnest wall of the solid in a voxel grid.

    Returns:
        The estimate, or ``None`` when the grid has no voxel inside the solid.
    """
    if not grid.mask.any():
        return None
    field = _distance_field(grid)
    # Plateaus (equal neighbors) count as maxima: the mid-plane of a wall with an even
    # number of voxels across has two equal layers.
    local_max = grid.mask & (ndimage.maximum_filter(field, size=3, mode="constant") <= field)
    return WallEstimate(float(field[local_max].min()), grid.max_spacing_m)
