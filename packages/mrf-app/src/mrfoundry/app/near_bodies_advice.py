"""Whether a voxel spacing can be advised that keeps nearly touching bodies apart (issue #3155).

A voxel spacing smaller than the gap between two bodies surely keeps them apart
(:mod:`mrfoundry.mesh.near_bodies`). For a narrow gap in a large model, such a grid needs more
cells than :data:`~mrfoundry.mesh.generate.MAX_CELLS`, and the analysis refuses it. The Distance
field panel and ``mrf analyze`` ask here before they advise it. This module does not import Qt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import numpy as np

from mrfoundry.core.units import mm_to_m
from mrfoundry.mesh.alignment import layout_voxel_grid
from mrfoundry.mesh.generate import DEFAULT_ALIGNMENT, MAX_CELLS
from mrfoundry.mesh.near_bodies import read_near_bodies_message

if TYPE_CHECKING:
    from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = ["gap_spacing_exceeds_cell_limit"]

_BELOW_GAP: Final = 0.985
"""The spacing asked about, as a fraction of the narrowest gap in the message. A numerical
tolerance: the measured gap can be 1 % wider than the true one, and its three significant digits
can add 0.5 %, so a spacing this far below the number is below the true gap as well."""


def gap_spacing_exceeds_cell_limit(message: str, grid: VoxelGrid) -> bool:
    """Whether a voxel spacing just below the narrowest gap needs more cells than the limit.

    The cells are counted by the layout that the next analysis would use, with its empty layers
    around the model.

    Args:
        message: The message of the warning about near bodies, which lists the narrowest gaps.
        grid: The grid of the analysis. Without its padding it is the box of the model, or a
            little more, so the count is never too small.

    Returns:
        ``False`` also for a message that lists no gaps: then nothing is known about the spacing.
    """
    read = read_near_bodies_message(message)
    if read is None or not read.listed:
        return False
    spacing_m = _BELOW_GAP * mm_to_m(min(float(pair.gap_mm) for pair in read.listed))
    edges_m = np.asarray(grid.spacing_m)
    low_m = np.asarray(grid.origin_m) + grid.padding_voxels * edges_m
    high_m = low_m + (np.asarray(grid.shape) - 2 * grid.padding_voxels) * edges_m
    try:
        layout = layout_voxel_grid(np.stack([low_m, high_m]), spacing_m, DEFAULT_ALIGNMENT)
    except ValueError:  # a gap of 0, or too many cells to count
        return True
    return layout.cell_count > MAX_CELLS
