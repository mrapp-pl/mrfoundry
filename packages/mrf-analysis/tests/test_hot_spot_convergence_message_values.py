"""A distance beyond its limit never reads as the limit in the comparison of two grids
(issue #1765)."""

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spot_convergence import _position_warning, _unmatched
from mrfoundry.analysis.hot_spots import HotSpot, find_hot_spots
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
