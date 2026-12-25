"""The thinnest-wall estimate follows its definition, voxel by voxel.

The ridge search sorts the candidates, groups them by window size and works in batches. The
oracle here does none of that: it tests every voxel on its own, by the definition in the
docstring of ``mrfoundry.mesh.resolution``, on a distance field that SciPy computes.
"""

import itertools
import math

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy import ndimage

from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall, resolution
from mrfoundry.mesh.resolution import _across_ridge_values

Spacing = tuple[float, float, float]
SPACINGS: list[Spacing] = [(0.001, 0.001, 0.001), (0.001, 0.0015, 0.002), (0.02, 0.01, 0.01)]
RTOL = 1e-6
"""Far below any difference between two distances of these grids, far above rounding."""


def _random_solid(seed: int) -> NDArray[np.bool_]:
    """Some boxes of 5 to 15 voxels in a grid whose border they may touch."""
    rng = np.random.default_rng(seed)
    mask = np.zeros((26, 22, 20), dtype=bool)
    for _ in range(4):
        size = rng.integers(5, 16, size=3)
        low = [int(rng.integers(0, n - s + 1)) for n, s in zip(mask.shape, size, strict=True)]
        mask[tuple(slice(a, a + int(s)) for a, s in zip(low, size, strict=True))] = True
    return mask


def _across(padded: NDArray[np.float64], voxel: tuple[int, ...], spacing_m: Spacing) -> float:
    """The higher neighbor on the axis with the steepest fall; the first such axis."""
    drops, higher = [], []
    for axis in range(3):
        step = np.eye(3, dtype=int)[axis]
        pair = [float(padded[tuple(np.array(voxel) + 1 + sign * step)]) for sign in (1, -1)]
        value = float(padded[tuple(np.array(voxel) + 1)])
        drops.append((value - min(pair)) / spacing_m[axis])
        higher.append(max(pair))
    steepest = next(a for a in range(3) if drops[a] >= max(drops) - RTOL * abs(max(drops)))
    return higher[steepest]


def _by_definition(
    field: NDArray[np.float64], spacing_m: Spacing
) -> tuple[float, float, float | None, float | None]:
    """Ridge value, thickness, and the value and thickness of the shallowest hidden ridge."""
    h = max(spacing_m)
    padded = np.pad(field, 1)
    ridges: list[tuple[float, float]] = []
    rejected: list[tuple[float, float]] = []
    for voxel in itertools.product(*map(range, field.shape)):
        value = float(field[voxel])
        if value == 0.0:
            continue

        def highest(half: list[int], voxel: tuple[int, ...] = voxel) -> float:
            box = tuple(slice(max(c - k, 0), c + k + 1) for c, k in zip(voxel, half, strict=True))
            return float(field[box].max())

        if highest([1, 1, 1]) > value * (1.0 + RTOL):
            continue  # not a local maximum
        half = [math.ceil((value + 3.0 * h) / edge_m * (1.0 - RTOL)) for edge_m in spacing_m]
        kind = ridges if highest(half) <= (value + h) * (1.0 + RTOL) else rejected
        kind.append((value, value + _across(padded, voxel, spacing_m)))
    ridge = min(value for value, _ in ridges)
    band = [t for value, t in ridges if value <= ridge + 0.5 * h]
    hidden = [
        (value, t)
        for value, t in rejected
        if value >= 1.5 * h * (1.0 - RTOL) and value + h < ridge * (1.0 - RTOL)
    ]
    # The first voxel of the shallowest ones, in the order of the grid.
    shallowest = min(hidden, key=lambda section: section[0], default=(None, None))
    return ridge, min(band), *shallowest


@pytest.mark.parametrize("batch", [262_144, 3])
@pytest.mark.parametrize("spacing_m", SPACINGS)
@pytest.mark.parametrize("seed", range(12))
def test_the_estimate_of_a_random_solid_follows_the_definition(
    seed: int, spacing_m: Spacing, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolution, "_CANDIDATE_BATCH", batch)
    mask = _random_solid(seed)
    # A voxel beside the grid counts as outside, as with an empty layer around it.
    padded = ndimage.distance_transform_edt(np.pad(mask, 1), sampling=spacing_m)
    field = np.asarray(padded, dtype=np.float64)[1:-1, 1:-1, 1:-1]
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)
    estimate = estimate_thinnest_wall(grid, distance_m=field)
    assert estimate is not None
    ridge, thickness, hidden, hidden_thickness = _by_definition(field, spacing_m)
    assert estimate.max_distance_m == pytest.approx(ridge, rel=RTOL)
    assert estimate.thickness_m == pytest.approx(thickness, rel=RTOL)
    assert (estimate.hidden_max_distance_m is None) == (hidden is None)
    if hidden is not None:
        assert estimate.hidden_max_distance_m == pytest.approx(hidden, rel=RTOL)
        assert estimate.hidden_thickness_m == pytest.approx(hidden_thickness, rel=RTOL)


@pytest.mark.parametrize("spacing_m", SPACINGS)
def test_the_value_across_the_ridge_is_that_of_the_steepest_axis(spacing_m: Spacing) -> None:
    # Every voxel of a random field, those at the six sides of the grid included.
    field = np.random.default_rng(7).uniform(0.001, 0.01, size=(4, 5, 3))
    padded = np.pad(field, 1)
    expected = [_across(padded, voxel, spacing_m) for voxel in np.ndindex(field.shape)]
    points = np.arange(field.size, dtype=np.int64)
    assert _across_ridge_values(field, points, spacing_m).tolist() == expected
