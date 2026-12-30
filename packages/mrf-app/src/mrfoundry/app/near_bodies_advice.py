"""Which voxel spacings can be advised for a model whose bodies nearly touch (issue #3155).

A voxel spacing smaller than the gap between two bodies surely keeps them apart
(:mod:`mrfoundry.mesh.near_bodies`). For a narrow gap in a large model, such a grid needs more
cells than :data:`~mrfoundry.mesh.generate.MAX_CELLS`, and the analysis refuses it. The Distance
field panel and ``mrf analyze`` ask here before they advise it. The count itself is that of
:func:`~mrfoundry.mesh.near_bodies.gap_spacing_exceeds_limit`, as for the message of the warning.
The spacing that they propose for the flat walls (:mod:`mrfoundry.app.flat_walls_text`) must not
join such bodies either (issue #3197).

Where two bodies that the grid keeps apart face each other across less than one voxel diagonal,
the distances can be too large. A spacing smaller than the gap does not change that: the diagonal
must be smaller than the gap (issue #3252). This module does not import Qt.
"""

from __future__ import annotations

import math
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING, Final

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

__all__ = [
    "diagonal_spacing_exceeds_cell_limit",
    "diagonal_spacing_mm",
    "gap_spacing_exceeds_cell_limit",
    "surely_keeps_bodies_apart",
]

_SPACING_DIGITS: Final = 3
"""Significant digits of :func:`diagonal_spacing_mm`, as many as the gaps in the message have."""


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
    return _exceeds_cell_limit(min((pair.gap_mm for pair in read.listed), key=float), grid)


def diagonal_spacing_mm(message: str) -> str | None:
    """The largest voxel spacing whose voxel diagonal is surely smaller than the narrowest gap.

    With such a grid the gaps no longer make the distances too large, and it joins none of the
    bodies. No edge of a voxel is longer than the spacing asked for, so the diagonal is at most
    the square root of three times as long.

    Args:
        message: The message of the warning about near bodies, which lists the narrowest gaps.

    Returns:
        The spacing in millimeters, rounded down, with a decimal point and without an exponent.
        ``None`` for a message that lists no gaps, and for a gap of 0.
    """
    read = read_near_bodies_message(message)
    if read is None or not read.listed:
        return None
    gap_mm = min(float(pair.gap_mm) for pair in read.listed)
    if gap_mm <= 0.0:
        return None
    spacing_mm = Decimal(_BELOW_GAP * gap_mm / math.sqrt(3.0))
    last_digit = Decimal(1).scaleb(spacing_mm.adjusted() + 1 - _SPACING_DIGITS)
    text = f"{spacing_mm.quantize(last_digit, rounding=ROUND_DOWN):f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def diagonal_spacing_exceeds_cell_limit(message: str, grid: VoxelGrid) -> bool:
    """Whether the spacing of :func:`diagonal_spacing_mm` needs more cells than the limit.

    The arguments and the count are those of :func:`gap_spacing_exceeds_cell_limit`. The result is
    ``False`` also for a message for which there is no such spacing.
    """
    spacing_mm = diagonal_spacing_mm(message)
    if spacing_mm is None:
        return False
    # The count is for a spacing just below a gap: ask for the gap that gives this spacing.
    return _exceeds_cell_limit(repr(float(spacing_mm) / _BELOW_GAP), grid)


def _exceeds_cell_limit(gap_mm: str, grid: VoxelGrid) -> bool:
    """Whether a voxel spacing just below ``gap_mm`` needs more cells than the limit."""
    edges_m = np.asarray(grid.spacing_m)
    low_m = np.asarray(grid.origin_m) + grid.padding_voxels * edges_m
    high_m = low_m + (np.asarray(grid.shape) - 2 * grid.padding_voxels) * edges_m
    return gap_spacing_exceeds_limit(
        gap_mm,
        np.stack([low_m, high_m]),
        DEFAULT_ALIGNMENT,
        padding_voxels=grid.padding_voxels,
        max_cells=MAX_CELLS,
    )
