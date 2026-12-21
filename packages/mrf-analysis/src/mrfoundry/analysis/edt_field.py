"""Euclidean distance transform (EDT) of a voxel grid, in meters.

The input is a :class:`~mrfoundry.mesh.VoxelGrid` from ``mrfoundry.mesh`` (ADR 0007): the
analysis never builds its own grid and never takes a raw array without its spacing.

The value at a voxel inside the solid is the distance from its center to the center of the
nearest voxel outside the solid. Voxels outside the solid are 0, and everything beyond the
grid border counts as outside. The ``edt`` package computes in single precision; the values
are returned as float64, and the field records the type they were computed in
(:attr:`DistanceField.computed_dtype`). Their rounding error is not a fixed number of units
in the last place: it grows with the distance counted in voxels (see
:meth:`DistanceField.rounding_rtol`).

Note: the maximum of this field over a region approximates the radius of the largest
inscribed sphere, not the modulus V/A (for example, a cube of edge a has an inscribed
radius a/2 but a modulus a/6). The modulus is computed as V/A of a region of the voxel
grid in :mod:`mrfoundry.analysis.modulus` (ADR 0005, option 1), not from this field; the
shape-factor values r/k there use its maximum for comparison only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import edt
import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import VoxelGrid

__all__ = [
    "EDT_MAX_SQUARED_EXTENT_M2",
    "EDT_MIN_SQUARED_SPACING_M2",
    "EDT_ROUNDING_EPS_OFFSET",
    "EDT_ROUNDING_EPS_PER_VOXEL",
    "DistanceField",
    "distance_field_m",
]

EDT_ROUNDING_EPS_OFFSET = 1.0
"""Constant part of the bound on the relative rounding error of one distance, in machine
epsilons of the type the distances were computed in. A numerical tolerance, not a
physical constant (see :meth:`DistanceField.rounding_rtol`)."""

EDT_ROUNDING_EPS_PER_VOXEL = 0.25
"""Part of the bound on the relative rounding error of one distance that grows with the
distance counted in voxels of the smallest edge, in machine epsilons per voxel.

A numerical tolerance, not a physical constant. Measured against exact float64 distances
with ``edt`` 3.1.2 (float32): the worst relative error was about 0.4 eps at 1 voxel, 3.4 eps
at 32, 8.3 eps at 128, 49 eps at 512 and 157 eps at 2048 voxels, roughly 0.1 eps per voxel
for long distances. The bound ``eps * (1 + 0.25 * voxels)`` keeps a margin of at least 2.5
over those values; ``tests/test_edt_field.py`` checks it on lines of up to 4096
voxels (distances up to 2048 voxels)."""

_FLOAT64 = np.dtype(np.float64)

# The edt package works with squared distances in float32. The two limits below are derived
# from that type, not from physics, and are not data constants: outside them the squared
# distances underflow to subnormals or zero, or overflow to inf, and the field is silently
# wrong (issue #1608).
_EDT_FINFO = np.finfo(np.float32)

EDT_MIN_SQUARED_SPACING_M2 = float(_EDT_FINFO.tiny)
"""Smallest squared voxel edge, in square meters, that ``edt`` can compute with: the
smallest normal float32. Below it, the squared distances lose precision or become 0."""

EDT_MAX_SQUARED_EXTENT_M2 = float(_EDT_FINFO.max)
"""Largest sum of the squared grid extents along the three axes, in square meters, that
``edt`` can compute with: the largest finite float32. Above it, the squared distances can
overflow to inf."""


@dataclass(frozen=True, eq=False)
class DistanceField:
    """A distance field together with the grid it was computed on.

    Attributes:
        grid: The voxel grid.
        values_m: Read-only float64 array of the grid's shape, distance in meters from each
            inside voxel center to the nearest outside voxel center, 0 outside.
        computed_dtype: Floating-point type the distances were computed in. ``values_m`` is
            always float64 but carries only the precision of this type (float32 for the
            ``edt`` package).
    """

    grid: VoxelGrid
    values_m: NDArray[np.float64]
    computed_dtype: np.dtype[Any] = _FLOAT64

    def __post_init__(self) -> None:
        if self.values_m.shape != self.grid.shape:
            raise ValueError(
                f"field shape {self.values_m.shape} does not match grid shape {self.grid.shape}"
            )
        dtype = np.dtype(self.computed_dtype)
        if not np.issubdtype(dtype, np.floating):
            raise ValueError(f"computed_dtype must be a floating-point type, got {dtype}")
        object.__setattr__(self, "computed_dtype", dtype)

    @property
    def max_m(self) -> float:
        """Largest distance in the field."""
        return float(self.values_m.max())

    def rounding_rtol(self, distance_m: float) -> float:
        """Bound on the relative rounding error of a distance of this field.

        The bound is ``eps * (EDT_ROUNDING_EPS_OFFSET + EDT_ROUNDING_EPS_PER_VOXEL * n)``,
        where ``eps`` is the machine epsilon of :attr:`computed_dtype` and ``n`` the distance
        in voxels of the smallest edge. Two distances that differ by less than this are not
        distinguishable in the precision of the field.

        Args:
            distance_m: The distance, e.g. :attr:`max_m`.
        """
        voxels = abs(distance_m) / min(self.grid.spacing_m)
        eps = float(np.finfo(self.computed_dtype).eps)
        return eps * (EDT_ROUNDING_EPS_OFFSET + EDT_ROUNDING_EPS_PER_VOXEL * voxels)


def distance_field_m(grid: VoxelGrid, *, parallel: int = 1) -> DistanceField:
    """Compute the Euclidean distance field of a voxel grid.

    Args:
        grid: Voxel grid from ``mrfoundry.mesh``; anisotropic spacing is supported.
        parallel: Number of threads used by the ``edt`` package.

    Returns:
        The distance field with its grid.

    Raises:
        TypeError: If ``grid`` is not a :class:`~mrfoundry.mesh.VoxelGrid`.
        ValueError: If ``parallel`` is below 1, or if the squared distances of the grid
            leave the normal float32 range ``edt`` computes in: the squared smallest voxel
            edge is below :data:`EDT_MIN_SQUARED_SPACING_M2`, or the sum of the squared grid
            extents is above :data:`EDT_MAX_SQUARED_EXTENT_M2`.
    """
    if not isinstance(grid, VoxelGrid):
        raise TypeError(f"distance_field_m takes a VoxelGrid, got {type(grid).__name__}")
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    _check_float32_range(grid)
    # The edt package needs a writable buffer; the grid mask is read-only.
    data = np.array(grid.mask, order="C", copy=True)
    field = edt.edt(
        data,
        anisotropy=grid.spacing_m,
        black_border=True,
        parallel=parallel,
    )
    values = np.asarray(field, dtype=np.float64)
    values.flags.writeable = False
    return DistanceField(grid=grid, values_m=values, computed_dtype=np.dtype(field.dtype))


def _check_float32_range(grid: VoxelGrid) -> None:
    """Raise if the squared distances of ``grid`` leave the normal float32 range of ``edt``.

    The check only rejects grids; it does not change how a grid within the range is computed.
    """
    spacing_m = np.asarray(grid.spacing_m, dtype=np.float64)
    # Squares far outside the float32 range may under- or overflow float64 too; 0 and inf
    # are rejected below all the same.
    with np.errstate(under="ignore", over="ignore"):
        min_squared_spacing_m2 = float(spacing_m.min() ** 2)
        extent_m = np.asarray(grid.shape, dtype=np.float64) * spacing_m
        squared_extent_m2 = float(np.sum(extent_m**2))
    if min_squared_spacing_m2 < EDT_MIN_SQUARED_SPACING_M2:
        raise ValueError(
            f"spacing_m {grid.spacing_m} is too small for the float32 distance transform: "
            f"the smallest squared spacing {min_squared_spacing_m2!r} m^2 is below the "
            f"smallest normal float32 {EDT_MIN_SQUARED_SPACING_M2!r}"
        )
    if not squared_extent_m2 <= EDT_MAX_SQUARED_EXTENT_M2:
        raise ValueError(
            f"spacing_m {grid.spacing_m} on a grid of shape {grid.shape} is too large for the "
            f"float32 distance transform: the squared grid extent {squared_extent_m2!r} m^2 "
            f"is above the largest float32 {EDT_MAX_SQUARED_EXTENT_M2!r}"
        )
