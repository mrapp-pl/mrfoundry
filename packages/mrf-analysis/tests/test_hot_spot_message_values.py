"""A value outside its limit never reads as the limit in a hot spot message (issue #1765)."""

import math
import re

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    HotSpotAnalysis,
    _prominence_texts_mm,
    find_hot_spots,
)
from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY, wall_resolution_check

H = 0.005


def _plate_analysis(voxels_across: float) -> HotSpotAnalysis:
    """A plate of 4 voxels of ``H``, counted in a larger voxel edge along the plate."""
    mask = np.zeros((20, 20, 8), dtype=bool)
    mask[2:18, 2:18, 2:6] = True
    edge_m = 4 * H / voxels_across
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(edge_m, edge_m, H))
    return find_hot_spots(distance_field_m(grid))


def _warning(analysis: HotSpotAnalysis, quantity: str) -> RuleWarning:
    (warning,) = (w for w in analysis.warnings if w.quantity == quantity)
    return warning


@pytest.mark.parametrize(
    ("voxels", "text"), [(3.996, "3.996"), (3.9996, "3.9996"), (3.99, "3.99"), (3.5, "3.50")]
)
def test_a_count_below_the_minimum_reads_below_it(voxels: float, text: str) -> None:
    analysis = _plate_analysis(voxels)
    wall = _warning(analysis, VOXELS_ACROSS_WALL_QUANTITY)
    assert wall.value == pytest.approx(voxels)
    assert wall.message.startswith(f"only about {text} voxels across the thinnest wall of the")
    assert "at least 4 are needed" in wall.message
    spot = _warning(analysis, HOT_SPOT_VOXELS_ACROSS_QUANTITY)
    assert f"inscribed diameter of only {text} voxels (fewer than 4)" in spot.message


@pytest.mark.parametrize(
    ("voxels", "text"), [(0.0002, "0.0002"), (0.00346, "0.00346"), (0.02, "0.02")]
)
def test_a_small_count_never_reads_as_zero(voxels: float, text: str) -> None:
    # Issue #1997: a voxel edge far above the wall.
    analysis = _plate_analysis(voxels)
    wall = _warning(analysis, VOXELS_ACROSS_WALL_QUANTITY)
    assert wall.value == pytest.approx(voxels)
    assert wall.message.startswith(f"only about {text} voxels across the thinnest wall of the")
    spot = _warning(analysis, HOT_SPOT_VOXELS_ACROSS_QUANTITY)
    assert spot.value == pytest.approx(voxels)
    assert f"inscribed diameter of only {text} voxels (fewer than 4)" in spot.message


def test_the_wall_message_has_the_count_of_the_wall_resolution_check() -> None:
    wall = _warning(_plate_analysis(3.996), VOXELS_ACROSS_WALL_QUANTITY)
    (check,) = wall_resolution_check(0.003996, 0.001, "estimated").warnings
    count = re.compile(r"only about (\S+) voxels")
    assert count.findall(wall.message) == count.findall(check.message) == ["3.996"]


def test_a_count_on_the_minimum_does_not_warn() -> None:
    assert not _plate_analysis(4.0).has_warnings


def _two_peaks(prominence_m: float, min_prominence_m: float) -> str:
    """The message on a second peak of the given prominence in a bar."""
    mask = np.zeros((15, 9, 9), dtype=bool)
    mask[1:14, 1:8, 1:8] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    values = np.where(mask, H, 0.0)
    values[4, 4, 4] = 3 * H
    values[10, 4, 4] = H + prominence_m
    field = DistanceField(grid=grid, values_m=values)
    analysis = find_hot_spots(field, min_prominence_m=min_prominence_m)
    warning = _warning(analysis, HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY)
    assert warning.value == pytest.approx(prominence_m)
    return warning.message


@pytest.mark.parametrize(
    ("prominence_m", "min_prominence_m", "texts"),
    [
        (0.004, 0.005, ("2.50", "5.00", "4.00")),
        (0.005, 0.005, ("2.50", "5.00", "5.00")),
        (0.0025004, 0.005, ("2.50", "5.00", "2.5004")),
        # Two decimals write the lower end above the prominence.
        (0.002498, 0.004992, ("2.496", "4.99", "2.50")),
    ],
)
def test_a_prominence_above_its_limit_reads_above_it(
    prominence_m: float, min_prominence_m: float, texts: tuple[str, str, str]
) -> None:
    above, threshold, largest = texts
    assert (
        f"prominence between {above} mm and the threshold {threshold} mm (the largest, {largest} mm"
    ) in _two_peaks(prominence_m, min_prominence_m)


@pytest.mark.parametrize("min_prominence_m", [1e-7, 2.4e-6, 1.2e-5, 0.00499, 0.005, 0.1])
@pytest.mark.parametrize("part", [0.0, 1e-9, 1e-3, 0.3, 0.7, 1.0])
def test_the_prominence_texts_are_in_order(min_prominence_m: float, part: float) -> None:
    above_m = 0.5 * min_prominence_m
    prominence_m = max(math.nextafter(above_m, 1.0), above_m * (1.0 + part))
    largest, above, threshold = _prominence_texts_mm(prominence_m, above_m, min_prominence_m)
    assert float(above) < float(largest) <= float(threshold)


def test_a_field_just_above_the_grid_diagonal_reads_above_it() -> None:
    grid = VoxelGrid(
        mask=np.ones((3, 4, 12), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(0.01,) * 3
    )
    values = np.full(grid.shape, 0.01)
    values[1, 1, 1] = 0.13 * (1.0 + 1e-8)
    with pytest.raises(ValueError, match=r"\(0\.130000001 m > 0\.13 m\)"):
        find_hot_spots(DistanceField(grid=grid, values_m=values))
    values[1, 1, 1] = 0.2
    with pytest.raises(ValueError, match=r"\(0\.2 m > 0\.13 m\)"):
        find_hot_spots(DistanceField(grid=grid, values_m=values))
