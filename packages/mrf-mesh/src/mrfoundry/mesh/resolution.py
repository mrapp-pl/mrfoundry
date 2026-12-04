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
smallest such value over all ridge points of ``D``.

Ridge points. A plain local maximum in the 3 x 3 x 3 neighborhood is not enough: where a
surface is oblique to the grid axes, or at a sharp edge, the voxelized surface is a
staircase, and voxels on its steps can be local maxima with ``D`` of about one voxel even
inside a thick wall. Taking the smallest of those would report a wall of one or two voxels
whatever the spacing, and an automatic spacing built on it would refine without end. A
local maximum with value ``D`` therefore counts only when no voxel within ``D + m h`` (a box
window; ``m`` = :data:`RIDGE_WINDOW_MARGIN_VOXELS`) has a value above ``D + e h``
(``e`` = :data:`RIDGE_TOLERANCE_VOXELS`, the sampling noise of ``D`` along an oblique
ridge). A staircase point is about ``m`` voxels from deeper voxels whose ``D`` is larger by
about ``m`` voxels times the cosine of the surface slope; a true ridge point has no larger
values nearby except where the wall meets a thicker section, within about ``D + m h`` of
the junction. Both parameters were chosen from randomly rotated T0 plates and junctions.

Limitations: only ridges count as walls, so the thin tip of a tapered fin or a fillet is
not reported, nor is a wall shorter than about ``D + m h`` that ends in a thicker
section; walls thinner than about one voxel may not be seen at all.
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
    "RIDGE_TOLERANCE_VOXELS",
    "RIDGE_WINDOW_MARGIN_VOXELS",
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

RIDGE_WINDOW_MARGIN_VOXELS = 3.0
"""Window reach beyond ``D``, in voxels, of the ridge test (see the module docstring). A
numerical parameter, not a physical constant."""

_HALF_WIDTH_RTOL = 1e-9
"""Relative tolerance when converting a window reach to whole voxels."""

RIDGE_TOLERANCE_VOXELS = 1.0
"""Sampling tolerance, in voxels, of the ridge test (see the module docstring). A
numerical parameter, not a physical constant."""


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
        max_distance_m: Smallest ridge value ``D_max`` of the distance field.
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


def _window_half_widths(
    values_m: NDArray[np.float64], spacing_m: tuple[float, float, float], margin_m: float
) -> NDArray[np.int64]:
    """Half-widths in voxels, per axis, of a window that reaches ``value + margin``."""
    reach = values_m[:, np.newaxis] + margin_m
    voxels: NDArray[np.float64] = reach / np.asarray(spacing_m)[np.newaxis, :]
    # A reach of k voxels up to floating-point noise needs k voxels, not k + 1.
    half: NDArray[np.int64] = np.ceil(voxels - _HALF_WIDTH_RTOL * voxels).astype(np.int64)
    return half


def _smallest_ridge_value(field: NDArray[np.float64], grid: VoxelGrid) -> float:
    """Smallest distance value on a ridge of the distance field (see the module docstring).

    Candidates are the local maxima in the 3 x 3 x 3 neighborhood. A candidate with value
    ``D`` is a ridge point when no voxel within ``D + RIDGE_WINDOW_MARGIN_VOXELS h`` (a
    box window) exceeds ``D + RIDGE_TOLERANCE_VOXELS h``. Candidates are tested in
    increasing order of ``D``; windows are evaluated per group of equal window size and
    only over the sub-box that holds the group.
    """
    candidates = grid.mask & (ndimage.maximum_filter(field, size=3, mode="constant") <= field)
    index = np.nonzero(candidates)
    values = field[index]
    order = np.argsort(values, kind="stable")
    points = np.stack(index, axis=1)[order]
    values = values[order]
    h = grid.max_spacing_m
    half = _window_half_widths(values, grid.spacing_m, RIDGE_WINDOW_MARGIN_VOXELS * h)
    tolerance = RIDGE_TOLERANCE_VOXELS * h
    shape = np.asarray(field.shape)
    # Group boundaries: the half-widths are non-decreasing along the sorted candidates.
    change = np.flatnonzero(np.any(np.diff(half, axis=0) != 0, axis=1)) + 1
    for start, stop in zip(
        np.concatenate(([0], change)), np.concatenate((change, [len(values)])), strict=True
    ):
        k = half[start]
        group = points[start:stop]
        low = np.maximum(group.min(axis=0) - k, 0)
        high = np.minimum(group.max(axis=0) + k + 1, shape)
        box = tuple(slice(int(a), int(b)) for a, b in zip(low, high, strict=True))
        window_max = ndimage.maximum_filter(
            field[box], size=tuple(int(2 * v + 1) for v in k), mode="constant"
        )
        local = group - low
        peak = window_max[local[:, 0], local[:, 1], local[:, 2]]
        on_ridge = values[start:stop] + tolerance >= peak
        if on_ridge.any():
            return float(values[start:stop][on_ridge].min())
    # The global maximum of the field always passes; this is unreachable.
    raise AssertionError("no ridge point found")  # pragma: no cover


def estimate_thinnest_wall(
    grid: VoxelGrid, *, distance_m: NDArray[np.float64] | None = None
) -> WallEstimate | None:
    """Estimate the thinnest wall of the solid in a voxel grid.

    Args:
        grid: The voxel grid.
        distance_m: The Euclidean distance field of ``grid`` (distance from each inside
            voxel center to the nearest outside voxel center, grid border outside), when the
            caller has already computed it; ``None`` computes it here.

    Returns:
        The estimate, or ``None`` when the grid has no voxel inside the solid.

    Raises:
        ValueError: If ``distance_m`` does not have the shape of the grid.
    """
    if distance_m is not None and np.shape(distance_m) != grid.shape:
        raise ValueError(
            f"distance field shape {np.shape(distance_m)} does not match grid shape {grid.shape}"
        )
    if not grid.mask.any():
        return None
    field = _distance_field(grid) if distance_m is None else np.asarray(distance_m, np.float64)
    return WallEstimate(_smallest_ridge_value(field, grid), grid.max_spacing_m)
