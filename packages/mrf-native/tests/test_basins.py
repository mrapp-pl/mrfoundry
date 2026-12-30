"""Tests of the two neighbor loops of the basins: the same bits as the NumPy version."""

import itertools
import math
from collections.abc import Callable

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import basin_passes, basins_of_ways, steepest_ascent

OFFSETS = [
    (i, j, k) for i, j, k in itertools.product((-1, 0, 1), repeat=3) if (i, j, k) != (0, 0, 0)
]
HALF_OFFSETS = [o for o in OFFSETS if o > (0, 0, 0)]
FLAT = 255

SPACINGS_M = [(1e-3, 1e-3, 1e-3), (1e-3, 2e-3, 0.7e-3), (3e-3, 3e-3, 1e-3)]
# The last ones have more than two slabs of 8 planes, so that several threads have work.
SHAPES = [(1, 1, 1), (1, 1, 9), (1, 7, 1), (9, 1, 1), (2, 3, 4), (8, 5, 6), (9, 6, 5), (35, 7, 8)]
THREADS = [1, 2, 3, 8]


def distances_m(spacing_m: tuple[float, float, float]) -> NDArray[np.float64]:
    return np.array([float(np.linalg.norm(np.asarray(o) * np.asarray(spacing_m))) for o in OFFSETS])


# --- the NumPy version that the native code replaced, on the whole grid instead of blocks ----


def padded[T: np.generic](array: NDArray[T], fill: float | bool) -> NDArray[T]:
    return np.pad(array, 1, constant_values=fill)


def shifted[T: np.generic](block: NDArray[T], offset: tuple[int, int, int]) -> NDArray[T]:
    return block[tuple(slice(1 + o, n - 1 + o) for o, n in zip(offset, block.shape, strict=True))]


def reference_ascent(
    values_m: NDArray[np.float64],
    mask: NDArray[np.bool_],
    bodies: NDArray[np.int32] | None,
    lengths: NDArray[np.float64],
) -> NDArray[np.uint8]:
    codes = np.full(mask.shape, FLAT, dtype=np.uint8)
    block = padded(np.where(mask, values_m, 0.0), 0.0)
    center = shifted(block, (0, 0, 0))
    best = np.zeros(center.shape, dtype=np.float64)
    slope = np.empty(center.shape, dtype=np.float64)
    better = np.empty(center.shape, dtype=bool)
    body = None if bodies is None else padded(bodies, 0)
    for k, (offset, length) in enumerate(zip(OFFSETS, lengths.tolist(), strict=True)):
        np.subtract(shifted(block, offset), center, out=slope)
        slope /= length
        np.greater(slope, best, out=better)
        if body is not None:
            better &= shifted(body, offset) == shifted(body, (0, 0, 0))
        np.copyto(best, slope, where=better)
        np.copyto(codes, np.uint8(k), where=better)
    return codes[mask]


def reference_passes(
    basins: NDArray[np.int32], values_m: NDArray[np.float64]
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    n = int(basins.max(initial=0)) + 1
    basin, value = padded(basins, -1), padded(values_m, 0.0)
    here = shifted(basin, (0, 0, 0))
    keys, passes = [np.empty(0, dtype=np.int64)], [np.empty(0)]
    for offset in HALF_OFFSETS:
        there = shifted(basin, offset)
        cross = (here >= 0) & (there >= 0) & (there != here)
        a, b = here[cross].astype(np.int64), there[cross].astype(np.int64)
        keys.append(np.minimum(a, b) * n + np.maximum(a, b))
        passes.append(np.minimum(shifted(value, (0, 0, 0))[cross], shifted(value, offset)[cross]))
    key, row = np.unique(np.concatenate(keys), return_inverse=True)
    highest = np.full(key.size, -np.inf)
    np.maximum.at(highest, row, np.concatenate(passes))
    return key // n, key % n, highest


# --- fields -----------------------------------------------------------------------------------

type Field = Callable[[np.random.Generator, tuple[int, int, int]], NDArray[np.float64]]


def _smooth(rng: np.random.Generator, shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """Positive and different everywhere."""
    return rng.uniform(1e-4, 1e-2, shape)


def _few_values(rng: np.random.Generator, shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """Four values: plateaus, and many equal slopes."""
    return np.asarray(rng.integers(0, 4, shape) * 1e-3)


def _plane(rng: np.random.Generator, shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """Slopes that are equal up to their last bits."""
    step = rng.integers(-2, 3, 3) * 0.1e-3
    i, j, k = np.indices(shape)
    values = step[0] * i + step[1] * j + step[2] * k
    return np.asarray(values - values.min() + 1e-3)


def _single_precision(rng: np.random.Generator, shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """What a distance transform gives: roots of whole numbers, rounded to float32."""
    return np.sqrt(rng.integers(1, 30, shape).astype(np.float32)).astype(np.float64) * 1e-3


def _whole_edges(rng: np.random.Generator, shape: tuple[int, int, int]) -> NDArray[np.float64]:
    """Whole multiples of 3 mm, an edge in one of the spacings: a slope is equal to another only
    when the difference is divided by the distance, not multiplied by its inverse."""
    return np.asarray(rng.integers(1, 5, shape) * 3e-3)


FIELDS: list[Field] = [_smooth, _few_values, _plane, _single_precision, _whole_edges]


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("solid_share", [0.3, 0.9, 1.0])
def test_the_ascent_has_the_codes_of_the_numpy_version(
    field: Field,
    shape: tuple[int, int, int],
    spacing_m: tuple[float, float, float],
    solid_share: float,
) -> None:
    rng = np.random.default_rng([*shape, FIELDS.index(field), round(10 * solid_share)])
    lengths = distances_m(spacing_m)
    for _ in range(4):
        values, mask = field(rng, shape), rng.random(shape) < solid_share
        for bodies in (None, np.where(mask, rng.integers(1, 3, shape), 0).astype(np.int32)):
            expected = reference_ascent(values, mask, bodies, lengths)
            for threads in THREADS:
                codes = steepest_ascent(values, mask, bodies, lengths, threads=threads)
                assert codes.dtype == np.uint8
                assert np.array_equal(codes, expected)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("basin_count", [1, 2, 5, 400])
def test_the_passes_are_those_of_the_numpy_version(
    field: Field, shape: tuple[int, int, int], basin_count: int
) -> None:
    rng = np.random.default_rng([*shape, FIELDS.index(field), basin_count])
    for solid_share in (0.3, 0.9, 1.0):
        values = field(rng, shape)
        basins = rng.integers(0, basin_count, shape).astype(np.int32)
        basins[rng.random(shape) >= solid_share] = -1
        expected = reference_passes(basins, values)
        for threads in THREADS:
            passes = basin_passes(basins, values, threads=threads)
            assert [p.dtype for p in passes] == [np.int64, np.int64, np.float64]
            for got, wanted in zip(passes, expected, strict=True):
                assert np.array_equal(got, wanted)


def test_more_pairs_than_one_list_holds_give_the_same_passes() -> None:
    """Every voxel is a basin of its own: about 13 pairs per voxel, several times 65536."""
    rng = np.random.default_rng(5)
    shape = (40, 30, 30)
    basins = rng.permutation(math.prod(shape)).reshape(shape).astype(np.int32)
    values = _smooth(rng, shape)
    expected = reference_passes(basins, values)
    assert expected[0].size > 4 * 65536
    for threads in THREADS:
        for got, wanted in zip(
            basin_passes(basins, values, threads=threads), expected, strict=True
        ):
            assert np.array_equal(got, wanted)


def test_the_first_of_equal_slopes_wins() -> None:
    values = np.full((3, 3, 3), 2.0)
    values[1, 1, 1] = 1.0
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = mask[1, 1, 0] = mask[1, 1, 2] = True
    codes = steepest_ascent(values, mask, None, distances_m((1.0, 1.0, 1.0)))
    assert codes.tolist() == [FLAT, OFFSETS.index((0, 0, -1)), FLAT]


def test_a_voxel_outside_the_solid_counts_as_zero_whatever_it_holds() -> None:
    rng = np.random.default_rng(3)
    shape = (10, 6, 7)
    values, mask = _smooth(rng, shape), rng.random(shape) < 0.5
    lengths = distances_m((1e-3, 1e-3, 1e-3))
    expected = steepest_ascent(np.where(mask, values, 0.0), mask, None, lengths)
    for other in (np.nan, np.inf, 1.0):
        given = np.where(mask, values, other)
        assert np.array_equal(steepest_ascent(given, mask, None, lengths), expected)


@pytest.mark.parametrize("shape", [(0, 3, 3), (3, 0, 3), (3, 3, 0)])
def test_an_empty_grid_has_no_code_and_no_pass(shape: tuple[int, int, int]) -> None:
    values = np.zeros(shape)
    lengths = distances_m((1.0, 1.0, 1.0))
    assert steepest_ascent(values, np.zeros(shape, dtype=bool), None, lengths).size == 0
    assert [p.size for p in basin_passes(np.zeros(shape, dtype=np.int32), values)] == [0, 0, 0]


def test_a_bad_argument_is_an_error() -> None:
    values, mask = np.ones((3, 4, 5)), np.ones((3, 4, 5), dtype=bool)
    basins, lengths = np.zeros((3, 4, 5), dtype=np.int32), distances_m((1.0, 1.0, 1.0))
    for threads in (0, -1, 1025):
        with pytest.raises(ValueError, match="threads must be from 1 to 1024"):
            steepest_ascent(values, mask, None, lengths, threads=threads)
        with pytest.raises(ValueError, match="threads must be from 1 to 1024"):
            basin_passes(basins, values, threads=threads)
    with pytest.raises(TypeError, match="values_m must have the dtype float64"):
        steepest_ascent(values.astype(np.float32), mask, None, lengths)
    with pytest.raises(TypeError, match="mask must have the dtype bool"):
        steepest_ascent(values, basins, None, lengths)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="basins must have the dtype int32"):
        basin_passes(basins.astype(np.int64), values)
    with pytest.raises(ValueError, match="values_m has the wrong shape"):
        steepest_ascent(values[1:], mask, None, lengths)
    with pytest.raises(ValueError, match="bodies has the wrong shape"):
        steepest_ascent(values, mask, basins[1:], lengths)
    with pytest.raises(ValueError, match="distances_m has the wrong shape"):
        steepest_ascent(values, mask, None, lengths[1:])
    with pytest.raises(ValueError, match="mask must have three axes"):
        steepest_ascent(values, mask[0], None, lengths)
    with pytest.raises(ValueError, match="values_m must be C-contiguous"):
        steepest_ascent(np.asfortranarray(values), mask, None, lengths)


# --- the ends of the ways -------------------------------------------------------------------


@pytest.mark.parametrize("dtype", [np.int32, np.int64])
@pytest.mark.parametrize("count", [0, 1, 2, 50, 3000])
def test_every_voxel_gets_the_end_of_its_way(
    count: int, dtype: type[np.int32] | type[np.int64]
) -> None:
    rng = np.random.default_rng(count)
    for ends in {min(count, 1), min(count, 7), count}:
        # Each voxel points to one before it in a random order; the first ones point to themselves.
        order = rng.permutation(count)
        ways = np.empty(count, dtype=dtype)
        for place, voxel in enumerate(order):
            back = int(rng.integers(max(0, place - 3), place)) if place >= ends else place
            ways[voxel] = order[back]
        roots = np.flatnonzero(ways == np.arange(count))
        last = ways.copy()
        while not np.array_equal(last, ways[last]):
            last = ways[last]
        before = ways.copy()
        found = basins_of_ways(ways)
        assert found.dtype == np.int32
        np.testing.assert_array_equal(found, np.searchsorted(roots, last))
        np.testing.assert_array_equal(ways, before)


def test_a_long_way_is_followed_to_its_end() -> None:
    count = 1_000_000
    ways = np.minimum(np.arange(1, count + 1), count - 1)
    assert not basins_of_ways(ways).any()


@pytest.mark.parametrize(
    ("ways", "message"),
    [([1, 0], "back to itself"), ([0, 2, 3, 1], "back to itself"), ([0, 2], "out"), ([-1], "out")],
)
def test_ways_without_an_end_are_refused(ways: list[int], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        basins_of_ways(np.array(ways))


def test_ways_of_another_type_are_refused() -> None:
    call: Callable[..., object] = basins_of_ways
    with pytest.raises(TypeError, match="next"):
        call(np.zeros(3))
    with pytest.raises(ValueError, match="next"):
        call(np.zeros((2, 2), dtype=np.int64))
