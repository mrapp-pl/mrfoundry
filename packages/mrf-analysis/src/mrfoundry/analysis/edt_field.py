"""Euclidean distance transform (EDT) of a voxel grid, in meters.

The input is a :class:`~mrfoundry.mesh.VoxelGrid` from ``mrfoundry.mesh`` (ADR 0007): the
analysis never builds its own grid and never takes a raw array without its spacing.

The value at a voxel inside the solid is the distance from its center to the center of the
nearest voxel outside the solid. Voxels outside the solid are 0, and everything beyond the
grid border counts as outside. The ``edt`` package computes in single precision, so the
values carry a relative rounding error of about 1e-7; they are returned as float64.

Note: the maximum of this field over a region approximates the radius of the largest
inscribed sphere, not the modulus V/A (for example, a cube of edge a has an inscribed
radius a/2 but a modulus a/6). The conversion from the distance field to the modulus is
the subject of ADR 0005, which is not accepted yet, so it is deliberately not implemented
here.
"""

from __future__ import annotations

from dataclasses import dataclass

import edt
import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh import VoxelGrid

__all__ = ["DistanceField", "distance_field_m"]


@dataclass(frozen=True, eq=False)
class DistanceField:
    """A distance field together with the grid it was computed on.

    Attributes:
        grid: The voxel grid.
        values_m: Read-only float64 array of the grid's shape, distance in meters from each
            inside voxel center to the nearest outside voxel center, 0 outside.
    """

    grid: VoxelGrid
    values_m: NDArray[np.float64]

    def __post_init__(self) -> None:
        if self.values_m.shape != self.grid.shape:
            raise ValueError(
                f"field shape {self.values_m.shape} does not match grid shape {self.grid.shape}"
            )

    @property
    def max_m(self) -> float:
        """Largest distance in the field."""
        return float(self.values_m.max())


def distance_field_m(grid: VoxelGrid, *, parallel: int = 1) -> DistanceField:
    """Compute the Euclidean distance field of a voxel grid.

    Args:
        grid: Voxel grid from ``mrfoundry.mesh``; anisotropic spacing is supported.
        parallel: Number of threads used by the ``edt`` package.

    Returns:
        The distance field with its grid.

    Raises:
        TypeError: If ``grid`` is not a :class:`~mrfoundry.mesh.VoxelGrid`.
        ValueError: If ``parallel`` is below 1.
    """
    if not isinstance(grid, VoxelGrid):
        raise TypeError(f"distance_field_m takes a VoxelGrid, got {type(grid).__name__}")
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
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
    return DistanceField(grid=grid, values_m=values)
