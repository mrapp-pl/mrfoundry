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
from mrfoundry.mesh.resolution import _across_ridge_values, _true_indices, _window_groups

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
) -> tuple[float, float, float | None, list[float]]:
    """Ridge value, thickness, value of the shallowest hidden ridge, and its thickness.

    Several hidden ridges can be equally deep. The definition leaves open which of them gives
    the thickness, so the thickness of each one is returned.
    """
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
    if not hidden:
        return ridge, min(band), None, []
    depth = min(value for value, _ in hidden)
    return ridge, min(band), depth, [t for value, t in hidden if value <= depth * (1.0 + RTOL)]


@pytest.mark.parametrize("batch", [resolution._CANDIDATE_BATCH, 3])
@pytest.mark.parametrize("spacing_m", SPACINGS)
# In the last two solids the deciding voxel is on the last layer of a window.
@pytest.mark.parametrize("seed", [*range(12), 952, 1278])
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
    ridge, thickness, hidden, hidden_thicknesses = _by_definition(field, spacing_m)
    assert estimate.max_distance_m == pytest.approx(ridge, rel=RTOL)
    assert estimate.thickness_m == pytest.approx(thickness, rel=RTOL)
    assert (estimate.hidden_max_distance_m is None) == (hidden is None)
    if hidden is not None:
        assert estimate.hidden_max_distance_m == pytest.approx(hidden, rel=RTOL)
        assert any(
            estimate.hidden_thickness_m == pytest.approx(t, rel=RTOL) for t in hidden_thicknesses
        )


@pytest.mark.parametrize("spacing_m", SPACINGS)
def test_the_value_across_the_ridge_is_that_of_the_steepest_axis(spacing_m: Spacing) -> None:
    # Every voxel of a random field, those at the six sides of the grid included.
    field = np.random.default_rng(7).uniform(0.001, 0.01, size=(4, 5, 3))
    padded = np.pad(field, 1)
    expected = [_across(padded, voxel, spacing_m) for voxel in np.ndindex(field.shape)]
    points = np.arange(field.size, dtype=np.int64)
    assert _across_ridge_values(field, points, spacing_m).tolist() == expected


@pytest.mark.parametrize(
    ("drop_m", "expected_m"),
    [(0.001 + 1e-9, 0.005), (0.001 + 1e-7, 0.0045)],
    ids=["equal-up-to-rounding", "steeper"],
)
def test_the_first_axis_wins_only_between_equal_falls(drop_m: float, expected_m: float) -> None:
    # The middle value is 5 mm, so its rounding is 5e-9 m. It falls by 1 mm along x, where
    # the other neighbor is as high as the middle, and by the given drop along y.
    field = np.full((3, 3, 3), 0.005)
    field[0, 1, 1] = 0.004
    field[1, 0, 1], field[1, 2, 1] = 0.005 - drop_m, 0.0045
    middle = np.array([13], dtype=np.int64)
    assert _across_ridge_values(field, middle, (0.001,) * 3).tolist() == [expected_m]


@pytest.mark.parametrize("batch", [1, 4, 1000])
def test_every_candidate_is_in_one_group_with_its_own_window(
    batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolution, "_CANDIDATE_BATCH", batch)
    spacing_m = (0.001, 0.0015, 0.002)
    values = np.sort(np.random.default_rng(3).uniform(0.001, 0.012, size=30))
    stops = [0]
    for start, stop, half in _window_groups(values, spacing_m, 0.006):
        assert start == stops[-1]
        stops.append(stop)
        for value in values[start:stop]:
            assert half.tolist() == [math.ceil((value + 0.006) / edge_m) for edge_m in spacing_m]
    assert stops[-1] == len(values)


def test_every_true_flag_is_found_once_and_in_order() -> None:
    for flags in itertools.product([False, True], repeat=5):
        assert list(_true_indices(np.array(flags))) == [i for i, flag in enumerate(flags) if flag]


def _boxes(*boxes: tuple[tuple[int, int, int], tuple[int, int, int]]) -> VoxelGrid:
    mask = np.zeros((44, 22, 24), dtype=bool)
    for low, high in boxes:
        mask[tuple(slice(a + 1, b + 1) for a, b in zip(low, high, strict=True))] = True
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1.0, 1.0, 1.0))


BLOCK = ((0, 0, 0), (40, 20, 12))
SMALL_BOSS = ((3, 3, 12), (5, 5, 14))
"""2 voxels square: 1 voxel deep, less than the 1.5 voxels of a hidden section."""
ODD_BOSS = ((12, 8, 12), (17, 13, 16))
"""5 voxels square: 3 deep and 5 thick."""
EVEN_BOSS = ((26, 8, 12), (32, 14, 16))
"""6 voxels square: 3 deep and 6 thick."""


def test_a_boss_of_one_voxel_depth_is_no_hidden_section() -> None:
    estimate = estimate_thinnest_wall(_boxes(BLOCK, SMALL_BOSS))
    assert estimate is not None
    assert (estimate.thickness_m, estimate.hidden_thickness_m) == (12.0, None)


def test_the_hidden_section_is_found_behind_a_shallower_boss() -> None:
    estimate = estimate_thinnest_wall(_boxes(BLOCK, SMALL_BOSS, ODD_BOSS))
    assert estimate is not None
    assert estimate.thickness_m == 12.0
    assert (estimate.hidden_max_distance_m, estimate.hidden_thickness_m) == (3.0, 5.0)


def test_the_flank_of_an_edge_is_no_hidden_section() -> None:
    grid = _boxes(BLOCK, SMALL_BOSS, ODD_BOSS, EVEN_BOSS)
    estimate = estimate_thinnest_wall(grid, is_edge=lambda voxel: voxel[2] > 12 and voxel[0] < 20)
    assert estimate is not None
    assert (estimate.hidden_max_distance_m, estimate.hidden_thickness_m) == (3.0, 6.0)


@pytest.mark.parametrize(
    ("excluded_below", "depth_m", "thickness_m"), [(0, 2.0, 3.0), (6, 3.0, 5.0), (16, 3.0, 6.0)]
)
def test_the_flank_of_an_edge_does_not_set_the_thickness(
    excluded_below: int, depth_m: float, thickness_m: float
) -> None:
    # Three separate plates, 3, 5 and 6 voxels thick: 2, 3 and 3 voxels deep. The block
    # beside them holds the global maximum, which always counts.
    plates = [((0, 0, low), (20, 20, high)) for low, high in ((0, 3), (8, 13), (17, 23))]
    grid = _boxes(*plates, ((24, 0, 0), (40, 20, 23)))
    estimate = estimate_thinnest_wall(grid, is_edge=lambda voxel: voxel[2] < excluded_below)
    assert estimate is not None
    assert (estimate.max_distance_m, estimate.thickness_m) == (depth_m, thickness_m)
