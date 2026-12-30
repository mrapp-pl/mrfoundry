"""Which voxel spacings can be advised for a model whose bodies nearly touch (issue #3155).

A voxel spacing smaller than the gap between two bodies surely keeps them apart
(:mod:`mrfoundry.mesh.near_bodies`). For a narrow gap in a large model, such a grid needs more
cells than :data:`~mrfoundry.mesh.generate.MAX_CELLS`, and the analysis refuses it. The Distance
field panel and ``mrf analyze`` ask here before they advise it. The count itself is that of
:func:`~mrfoundry.mesh.near_bodies.gap_spacing_exceeds_limit`, as for the message of the warning.
The spacing that they propose for the flat walls (:mod:`mrfoundry.app.flat_walls_text`) must not
join such bodies either (issue #3197). This module does not import Qt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from mrfoundry.core.units import mm_to_m
from mrfoundry.mesh.generate import DEFAULT_ALIGNMENT, MAX_CELLS
from mrfoundry.mesh.near_bodies import (
    _BELOW_GAP,
    gap_spacing_exceeds_limit,
    read_near_bodies_message,
)

if TYPE_CHECKING:
    from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = ["gap_spacing_exceeds_cell_limit", "surely_keeps_bodies_apart"]


def surely_keeps_bodies_apart(spacing_m: float, message: str) -> bool:
    """Whether a grid of this voxel spacing surely joins none of the bodies that nearly touch.

    Args:
        spacing_m: The voxel spacing.
        message: The message of the warning about near bodies, which lists the narrowest gaps.

    Returns:
        ``False`` also for a spacing that only may join them, and for a message that lists no gaps.
    """
    read = read_near_bodies_message(message)
    if read is None or not read.listed:
        return False
    return spacing_m <= _BELOW_GAP * mm_to_m(min(float(pair.gap_mm) for pair in read.listed))


def gap_spacing_exceeds_cell_limit(message: str, grid: VoxelGrid) -> bool:
    """Whether a voxel spacing just below the narrowest gap needs more cells than the limit.

    The cells are counted by the layout that the next analysis would use, with its empty layers
    around the model.

    Args:
        message: The message of the warning about near bodies, which lists the narrowest gaps.
        grid: The grid of the analysis. Without its padding it is the box of the model.

    Returns:
        ``False`` also for a message that lists no gaps: then nothing is known about the spacing.
    """
    read = read_near_bodies_message(message)
    if read is None or not read.listed:
        return False
    edges_m = np.asarray(grid.spacing_m)
    low_m = np.asarray(grid.origin_m) + grid.padding_voxels * edges_m
    high_m = low_m + (np.asarray(grid.shape) - 2 * grid.padding_voxels) * edges_m
    return gap_spacing_exceeds_limit(
        min((pair.gap_mm for pair in read.listed), key=float),
        np.stack([low_m, high_m]),
        DEFAULT_ALIGNMENT,
        padding_voxels=grid.padding_voxels,
        max_cells=MAX_CELLS,
    )
