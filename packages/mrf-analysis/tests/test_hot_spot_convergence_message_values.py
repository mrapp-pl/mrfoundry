"""A distance beyond its limit never reads as the limit in the comparison of two grids
(issue #1765)."""

import dataclasses

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spot_convergence import _position_warning, _unmatched
from mrfoundry.analysis.hot_spots import HotSpot, find_hot_spots
from mrfoundry.core.validity import WarningCode
from mrfoundry.mesh import VoxelGrid

CASES = [
    (0.006, 0.005, ("0.006", "0.005")),
    (0.0050000004, 0.005, ("0.0050000004", "0.005")),
    # Six digits write this limit above the distance.
    (0.0012345691, 0.0012345678, ("0.00123457", "0.001234568")),
]


def _spot() -> HotSpot:
    grid = VoxelGrid(
        mask=np.ones((9, 9, 9), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(0.005,) * 3
    )
    (spot,) = find_hot_spots(distance_field_m(grid)).hot_spots
    return spot


@pytest.mark.parametrize(("offset_m", "limit_m", "texts"), CASES)
def test_an_offset_beyond_its_limit_reads_beyond_it(
    offset_m: float, limit_m: float, texts: tuple[str, str]
) -> None:
    spot = _spot()
    warning = _position_warning(spot, spot, 0.007, offset_m, limit_m)
    assert warning is not None
    assert f"but lies {texts[0]} m from the position region" in warning.message
    assert f"beyond the {texts[1]} m that the two voxel sizes allow" in warning.message
    assert _position_warning(spot, spot, 0.007, limit_m, limit_m) is None


def test_a_moved_hot_spot_is_named_with_its_place_on_each_grid() -> None:
    coarse = dataclasses.replace(_spot(), zone=1, position_m=(0.01, 0.02, 0.03))
    fine = dataclasses.replace(coarse, zone=2, position_m=(0.01, 0.02, 0.037))
    warning = _position_warning(coarse, fine, 0.007, 0.006, 0.005)
    assert warning is not None
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == 0.006
    assert warning.valid_range is not None
    assert warning.valid_range.max == 0.005
    for part in (
        "hot spot 1 on the coarse grid at (0.01, 0.02, 0.03) m",
        "hot spot 2 on the fine grid at (0.01, 0.02, 0.037) m (0.007 m away)",
    ):
        assert part in warning.message


@pytest.mark.parametrize(("distance_m", "tolerance_m", "texts"), CASES)
def test_a_hot_spot_beyond_the_match_tolerance_reads_beyond_it(
    distance_m: float, tolerance_m: float, texts: tuple[str, str]
) -> None:
    # The whole tolerance is the reach of one of the two hot spots, so the sum is exact.
    unmatched = _unmatched("coarse", _spot(), 0.0, np.array([distance_m]), (tolerance_m,))
    assert unmatched.nearest_tolerance_m == tolerance_m
    assert (
        f"is {texts[0]} m away, beyond the match tolerance of {texts[1]} m"
        in unmatched.warning.message
    )


def test_the_nearest_hot_spot_of_the_other_grid_is_named_with_its_own_reach() -> None:
    # 10 mm to the second one, with reaches of 4 + 3 mm; the first one is farther away.
    unmatched = _unmatched("coarse", _spot(), 0.004, np.array([0.03, 0.01]), (0.002, 0.003))
    assert unmatched.nearest_zone == 2
    assert unmatched.nearest_distance_m == 0.01
    assert unmatched.nearest_tolerance_m == pytest.approx(0.007)
    message = unmatched.warning.message
    assert "hot spot 1 on the coarse grid" in message
    assert "the nearest hot spot on the fine grid (2) is 0.01 m away" in message
    message = _unmatched("fine", _spot(), 0.004, np.array([0.01]), (0.003,)).warning.message
    assert "hot spot 1 on the fine grid" in message
    assert "the nearest hot spot on the coarse grid (1) is 0.01 m away" in message


def test_a_nearest_hot_spot_at_exactly_the_tolerance_is_within_it() -> None:
    unmatched = _unmatched("fine", _spot(), 0.0, np.array([0.005]), (0.005,))
    assert "within the match tolerance" in unmatched.warning.message


def test_a_hot_spot_without_any_on_the_other_grid_says_so() -> None:
    unmatched = _unmatched("fine", _spot(), 0.004, np.array([]), ())
    assert unmatched.nearest_zone is None
    assert unmatched.nearest_distance_m is None
    assert unmatched.nearest_tolerance_m is None
    assert "the coarse grid has no hot spot" in unmatched.warning.message
