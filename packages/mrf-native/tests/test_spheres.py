"""Tests of the two loops that find the thick part of a feeding zone."""

import itertools
import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import climb_to_covered, cover_with_spheres, steepest_ascent

OUTSIDE, IN_DOUBT, COVERED = 0, 2, 3
OFFSETS = [o for o in itertools.product((-1, 0, 1), repeat=3) if o != (0, 0, 0)]
SPACINGS_M = [(1e-3, 1e-3, 1e-3), (1e-3, 2e-3, 0.7e-3), (3e-3, 3e-3, 1e-3)]
SHAPES = [(1, 1, 1), (1, 1, 9), (1, 7, 1), (9, 1, 1), (2, 3, 4), (8, 5, 6), (9, 6, 5), (35, 7, 8)]
THREADS = [1, 2, 3, 8]


def distances_m(spacing_m: tuple[float, float, float]) -> NDArray[np.float64]:
    lengths: NDArray[np.float64] = np.linalg.norm(np.array(OFFSETS) * np.array(spacing_m), axis=1)
    return lengths


def covered_by_definition(
    level: NDArray[np.uint8],
    radii_m: NDArray[np.float64],
    spacing_m: tuple[float, float, float],
    doubt: float,
) -> NDArray[np.uint8]:
    """Every voxel against every sphere."""
    cells = np.argwhere(np.ones(level.shape, dtype=bool)) * np.asarray(spacing_m)
    held = level.ravel() > 0
    result = np.zeros(level.size, dtype=np.uint8)
    if held.any():
        away = ((cells[:, None, :] - cells[held][None, :, :]) ** 2).sum(axis=2)
        least = (away - radii_m[level.ravel()[held] - 1] ** 2).min(axis=1)
        limit = doubt * (radii_m**2).max()
        result = np.where(least < -limit, COVERED, np.where(least <= limit, IN_DOUBT, OUTSIDE))
    return result.astype(np.uint8)


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
@pytest.mark.parametrize("shape", [*SHAPES, (7, 35, 8), (6, 9, 40)])
def test_the_spheres_cover_what_the_definition_says(
    shape: tuple[int, int, int], spacing_m: tuple[float, float, float]
) -> None:
    rng = np.random.default_rng(3066)
    for share in (0.0, 0.01, 0.1, 1.0):
        level = np.where(rng.random(shape) < share, rng.integers(1, 4, shape), 0).astype(np.uint8)
        # No distance between voxels is within the rounding of these radii or of their band.
        radii_m = np.array([1.2345e-3, 2.71828e-3, 5.4321e-3])
        for doubt in (0.0, 0.0312345):
            expected = covered_by_definition(level, radii_m, spacing_m, doubt)
            for threads in THREADS:
                found = cover_with_spheres(
                    level, radii_m, np.array(spacing_m), doubt, threads=threads
                )
                np.testing.assert_array_equal(found, expected)


def test_a_voxel_on_a_sphere_is_in_doubt() -> None:
    level = np.zeros((7, 1, 1), dtype=np.uint8)
    level[0] = 1
    found = cover_with_spheres(level, np.array([3e-3]), np.array([1e-3] * 3), 1e-5)
    assert found.tolist() == [COVERED] * 3 + [IN_DOUBT] + [OUTSIDE] * 3


def climbed_by_definition(
    values_m: NDArray[np.float64],
    mask: NDArray[np.bool_],
    codes: NDArray[np.uint8],
    lengths: NDArray[np.float64],
    least_slope: float,
    covered: NDArray[np.uint8],
) -> NDArray[np.uint8]:
    """Every voxel on its own way."""
    code = np.full(mask.shape, 255)
    code[mask] = codes
    result = covered.copy()
    for start in np.argwhere(mask):
        cell = tuple(start)
        best = covered[cell]
        while best < COVERED and code[cell] != 255:
            target = tuple(np.add(cell, OFFSETS[code[cell]]))
            if (values_m[target] - values_m[cell]) / lengths[code[cell]] < least_slope:
                break
            cell = target
            best = max(best, covered[cell])
        result[tuple(start)] = best
    return result.ravel()


@pytest.mark.parametrize("spacing_m", SPACINGS_M)
@pytest.mark.parametrize("shape", SHAPES)
def test_the_climb_ends_where_the_definition_says(
    shape: tuple[int, int, int], spacing_m: tuple[float, float, float]
) -> None:
    rng = np.random.default_rng(2527)
    lengths = distances_m(spacing_m)
    for share in (0.02, 0.2):
        mask = rng.random(shape) < 0.9
        # Few different values, so that some neighbors are equal.
        values_m = np.where(mask, rng.integers(1, 12, shape) * 0.2e-3, 0.0)
        codes = steepest_ascent(values_m, mask, None, lengths)
        covered = np.where(rng.random(shape) < share, rng.choice([2, 3], shape), 0).astype(np.uint8)
        for least_slope in (1e-9, 0.25, 0.8):
            np.testing.assert_array_equal(
                climb_to_covered(values_m, mask, codes, lengths, least_slope, covered),
                climbed_by_definition(values_m, mask, codes, lengths, least_slope, covered),
            )


def test_the_climb_leaves_its_arguments_alone_and_keeps_the_voxels_outside() -> None:
    values_m = np.array([[[0.0, 1e-3, 2e-3, 3e-3]]])
    mask = values_m > 0.0
    lengths = distances_m((1e-3, 1e-3, 1e-3))
    covered = np.array([[[2, 0, 0, 3]]], dtype=np.uint8)
    codes = steepest_ascent(values_m, mask, None, lengths)
    assert climb_to_covered(values_m, mask, codes, lengths, 0.5, covered).tolist() == [2, 3, 3, 3]
    assert covered.ravel().tolist() == [2, 0, 0, 3]


LEVEL = np.ones((2, 2, 2), dtype=np.uint8)
RADII = np.array([1e-3])
EDGES = np.array([1e-3, 1e-3, 1e-3])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"level": LEVEL + 1}, "level"),
        ({"level": LEVEL[0]}, "three axes"),
        ({"level": LEVEL.transpose()[:, ::-1]}, "level"),
        ({"radii_m": np.array([0.0])}, "positive"),
        ({"radii_m": np.array([math.inf])}, "positive"),
        ({"spacing_m": np.array([1e-3, -1e-3, 1e-3])}, "positive"),
        ({"spacing_m": EDGES[:2]}, "spacing_m"),
        ({"doubt": -0.1}, "doubt"),
        ({"doubt": math.nan}, "doubt"),
        ({"threads": 0}, "threads"),
    ],
)
def test_spheres_that_make_no_sense_are_refused(change: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {
        "level": LEVEL,
        "radii_m": RADII,
        "spacing_m": EDGES,
        "doubt": 0.0,
    }
    call: Callable[..., Any] = cover_with_spheres
    with pytest.raises(ValueError, match=message):
        call(**(arguments | change))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"codes": np.full(7, 255, dtype=np.uint8)}, "codes"),
        ({"codes": np.full(8, 26, dtype=np.uint8)}, "codes"),
        ({"codes": np.full(8, 0, dtype=np.uint8)}, "out of the grid"),
        ({"least_slope": 0.0}, "least_slope"),
        ({"least_slope": math.nan}, "least_slope"),
        ({"distances_m": np.zeros(26)}, "distances_m"),
        ({"covered": np.zeros((2, 2, 3), dtype=np.uint8)}, "covered"),
    ],
)
def test_a_climb_that_makes_no_sense_is_refused(change: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {
        "values_m": np.ones((2, 2, 2)),
        "mask": np.ones((2, 2, 2), dtype=bool),
        "codes": np.full(8, 255, dtype=np.uint8),
        "distances_m": distances_m((1e-3, 1e-3, 1e-3)),
        "least_slope": 0.25,
        "covered": np.zeros((2, 2, 2), dtype=np.uint8),
    }
    call: Callable[..., Any] = climb_to_covered
    with pytest.raises(ValueError, match=message):
        call(**(arguments | change))


def test_a_climb_out_of_the_mask_is_refused() -> None:
    mask = np.array([[[True, False]]])
    codes = np.array([OFFSETS.index((0, 0, 1))], dtype=np.uint8)
    zeros = np.zeros((1, 1, 2), dtype=np.uint8)
    with pytest.raises(ValueError, match="out of the mask"):
        climb_to_covered(np.ones((1, 1, 2)), mask, codes, distances_m((1.0, 1.0, 1.0)), 0.25, zeros)


@pytest.mark.parametrize("name", ["level", "radii_m", "spacing_m"])
def test_an_array_of_another_type_is_refused(name: str) -> None:
    arguments: dict[str, Any] = {"level": LEVEL, "radii_m": RADII, "spacing_m": EDGES, "doubt": 0.0}
    arguments[name] = arguments[name].astype(np.float32)
    call: Callable[..., Any] = cover_with_spheres
    with pytest.raises(TypeError, match=name):
        call(**arguments)
