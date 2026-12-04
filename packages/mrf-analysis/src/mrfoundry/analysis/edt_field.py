"""Euclidean distance transform (EDT) of a voxel mask, in meters.

The value at a voxel inside the solid is the distance from its center to the center of the
nearest voxel outside the solid. Voxels outside the solid are 0, and everything beyond the
array border counts as outside. The ``edt`` package computes in single precision, so the
values carry a relative rounding error of about 1e-7; they are returned as float64.

Note: the maximum of this field over a region approximates the radius of the largest
inscribed sphere, not the modulus V/A (for example, a cube of edge a has an inscribed
radius a/2 but a modulus a/6). The conversion from the distance field to the modulus is
the subject of ADR 0005, which is not accepted yet, so it is deliberately not implemented
here.
"""

from __future__ import annotations

import edt
import numpy as np
from numpy.typing import ArrayLike, NDArray


def distance_field_m(
    mask: ArrayLike,
    spacing_m: ArrayLike,
    *,
    parallel: int = 1,
) -> NDArray[np.float64]:
    """Compute the Euclidean distance field of a boolean mask.

    Args:
        mask: Boolean array (1-D to 3-D), ``True`` inside the solid.
        spacing_m: Voxel edge length, either one value or one per array axis; anisotropic
            spacing is supported.
        parallel: Number of threads used by the ``edt`` package.

    Returns:
        Float array of the same shape as ``mask``: distance in meters from each inside
        voxel center to the nearest outside voxel center, 0 outside.

    Raises:
        ValueError: If the mask has more than 3 dimensions or the spacing is invalid.
    """
    data = np.ascontiguousarray(np.asarray(mask, dtype=bool))
    if not 1 <= data.ndim <= 3:
        raise ValueError(f"mask must have 1 to 3 dimensions, got {data.ndim}")
    spacing = np.broadcast_to(np.asarray(spacing_m, dtype=np.float64), (data.ndim,))
    if not np.all(np.isfinite(spacing)) or np.any(spacing <= 0.0):
        raise ValueError(f"spacing_m must be positive and finite, got {spacing_m!r}")
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    # The edt package takes a scalar anisotropy for 1-D arrays and a tuple otherwise.
    anisotropy: float | tuple[float, ...] = (
        float(spacing[0]) if data.ndim == 1 else tuple(float(s) for s in spacing)
    )
    field = edt.edt(
        data,
        anisotropy=anisotropy,
        black_border=True,
        parallel=parallel,
    )
    return np.asarray(field, dtype=np.float64)
