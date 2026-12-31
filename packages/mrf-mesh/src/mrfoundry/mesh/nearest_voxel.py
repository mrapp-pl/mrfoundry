"""The voxel of the mask nearest to a voxel far from all of them (issues #1070, #2528).

A wall thinner than a voxel can lie between the voxel centers, so that neither its metal nor its
surface has a voxel of the mask next to it. :mod:`mrfoundry.mesh.volume_attribution` and
:mod:`mrfoundry.mesh.surface_attribution` give both to the region of the nearest voxel of the
mask, with the one search here, so that they go to the same region.

Nothing here is a physical constant.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.mesh.voxel_grid import VoxelGrid

__all__ = ["FAR_VOXELS", "nearest_labels", "slabs"]

# Grid cells per slab when the voxels of the mask at its border are looked for. A software
# parameter for memory.
_SLAB_CELLS: Final = 1 << 20
# Voxels of the mask in one search tree. A software parameter for memory.
_TREE_VOXELS: Final = 1 << 20
# Voxels far from the mask that are collected before their regions are looked up. A software
# parameter for memory: each lookup builds the search trees again.
FAR_VOXELS: Final = 1 << 18


def nearest_labels(
    grid: VoxelGrid, labels: NDArray[np.integer[Any]], voxels: NDArray[np.int64]
) -> NDArray[np.integer[Any]]:
    """Label of the voxel of the mask nearest to each of ``voxels``, at any distance.

    0 when the mask is empty. Only the voxels of the mask with a neighbor outside it are
    searched: from any other one, a step towards the point ends in a nearer voxel of the mask.
    They are searched ``_TREE_VOXELS`` at a time, so that the search trees stay small on a large
    grid with thin walls, where most voxels of the mask lie at its border.
    """
    from scipy.spatial import cKDTree  # heavy: keep it off the import path of the CLI

    found = np.zeros(len(voxels), dtype=labels.dtype)
    nearest = np.full(len(voxels), np.inf)
    edges = np.asarray(grid.spacing_m) / max(grid.spacing_m)
    points = voxels * edges
    for planes in slabs(grid.shape):
        border = _border_voxels(grid.mask, planes)
        for start in range(0, len(border), _TREE_VOXELS):
            part = border[start : start + _TREE_VOXELS]
            # Neither balanced nor compact: faster to build, and there are few points to look up.
            tree = cKDTree(part * edges, compact_nodes=False, balanced_tree=False)
            distances, index = tree.query(points)
            nearer = distances < nearest
            nearest[nearer] = distances[nearer]
            found[nearer] = labels[tuple(part[index[nearer]].T)]
    return found


def _border_voxels(mask: NDArray[np.bool_], planes: slice) -> NDArray[np.int64]:
    """The voxels of the mask in ``planes`` with a voxel of the grid outside it next to them."""
    low = max(planes.start - 1, 0)
    block = mask[low : planes.stop + 1]
    border = np.zeros(block.shape, dtype=bool)
    for axis in range(3):
        differs = np.diff(block, axis=axis)
        first = tuple(slice(None, -1) if a == axis else slice(None) for a in range(3))
        second = tuple(slice(1, None) if a == axis else slice(None) for a in range(3))
        border[first] |= differs
        border[second] |= differs
    border &= block
    own = border[planes.start - low : planes.stop - low]
    voxels = np.stack(np.nonzero(own), axis=1).astype(np.int64)
    voxels[:, 0] += planes.start
    return voxels


def slabs(shape: tuple[int, int, int]) -> Iterator[slice]:
    """Consecutive x planes of about ``_SLAB_CELLS`` cells, at least one plane each."""
    step = max(_SLAB_CELLS // (shape[1] * shape[2]), 1)
    for start in range(0, shape[0], step):
        yield slice(start, min(start + step, shape[0]))
