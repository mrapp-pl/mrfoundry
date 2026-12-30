"""The labels around the voxels of the surface samples, against one lookup per neighbor."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.mesh.surface_attribution import _label_ranges_around

Ranges = tuple[list[int], list[int]]


def by_definition(labels: NDArray[np.integer[Any]], cells: NDArray[np.int64]) -> Ranges:
    """The highest label and the lowest nonzero one of the 27 voxels, cell by cell."""
    highest, lowest = [], []
    for cell in cells:
        low, high = np.maximum(cell - 1, 0), cell + 2
        around = labels[low[0] : high[0], low[1] : high[1], low[2] : high[2]].astype(np.int64)
        found = around[around != 0]
        highest.append(int(found.max(initial=0)))
        lowest.append(int(found.min(initial=np.iinfo(np.int64).max)))
    return highest, lowest


def check(arrays: Sequence[NDArray[np.integer[Any]]], cells: NDArray[np.int64]) -> None:
    cells.flags.writeable = False
    ranges = _label_ranges_around(arrays, cells, np.array(arrays[0].shape, dtype=np.int64))
    assert len(ranges) == len(arrays)
    for labels, (highest, lowest) in zip(arrays, ranges, strict=True):
        assert highest.dtype == lowest.dtype == np.int64
        assert (highest.tolist(), lowest.tolist()) == by_definition(labels, cells)


@pytest.mark.parametrize("kind", ["u1", "i1", "u2", "i2", "u4", "i4", "i8", ">i4", ">u2"])
def test_every_integer_type_up_to_its_largest_label(kind: str) -> None:
    rng = np.random.default_rng(7)
    largest = np.iinfo(kind).max
    for filled in (0.0, 0.05, 0.5, 1.0):
        shape = tuple(rng.integers(1, 8, 3).tolist())
        labels = rng.choice(np.array([1, 2, largest - 1, largest], dtype=kind), shape)
        labels[rng.random(shape) >= filled] = 0
        check([labels], np.argwhere(np.ones(shape, dtype=bool)))


def test_several_arrays_of_different_types_and_memory_orders() -> None:
    rng = np.random.default_rng(8)
    shape = (6, 5, 7)
    first = rng.integers(0, 3, shape, dtype=np.uint8)
    second = np.asfortranarray(rng.integers(0, 40_000, shape, dtype=np.int32))
    second[rng.random(shape) < 0.9] = 0
    before = first.copy(), second.copy()
    check([first, second], np.argwhere(np.ones(shape, dtype=bool)))
    np.testing.assert_array_equal(first, before[0])
    np.testing.assert_array_equal(second, before[1])


def test_a_grid_of_one_voxel_and_no_cells() -> None:
    one = np.array([[[3]]], dtype=np.uint8)
    check([one], np.zeros((1, 3), dtype=np.int64))
    check([one], np.zeros((0, 3), dtype=np.int64))
