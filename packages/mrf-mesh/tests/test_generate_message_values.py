"""A value outside its limit never reads as the limit in a grid message (issue #1765)."""

import dataclasses

import numpy as np
import pytest

from mrfoundry.mesh.fill_check import FillCheck
from mrfoundry.mesh.generate import (
    EstimatePass,
    _cell_limit_warning,
    _Pass,
    _Refinement,
    _unsettled_warning,
)
from mrfoundry.mesh.resolution import WallEstimate
from mrfoundry.mesh.voxel_grid import VoxelGrid

H = 0.005


def _unsettled_message(change_voxels: float) -> str:
    """The warning of a refinement whose last pass changed the estimate by this much."""
    grid = VoxelGrid(
        mask=np.ones((4, 4, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    fill = FillCheck(1.0, 1.0, 0.0)
    estimate = WallEstimate(max_distance_m=2 * H, spacing_m=H, thickness_m=4 * H)
    last = _Pass(grid, estimate, fill, requested_m=H, used_m=H, limited=False, index=1)
    first_record = EstimatePass(2 * H, (2, 2, 2), 4 * H, None, None, fill)
    record = dataclasses.replace(
        first_record, spacing_m=H, shape=grid.shape, change_voxels=change_voxels, selected=True
    )
    warning = _unsettled_warning(
        _Refinement(selected=last, passes=(first_record, record), stable=False), 1000
    )
    assert warning.value == change_voxels
    return warning.message


@pytest.mark.parametrize(
    ("change_voxels", "text"),
    [(2.5, "2.50"), (1.01, "1.01"), (1.004, "1.004"), (1.0000001, "1.0000001")],
)
def test_a_change_above_the_stability_limit_reads_above_it(change_voxels: float, text: str) -> None:
    assert (
        f"it changed by {text} voxels in the last pass (at most 1 allowed)"
        in _unsettled_message(change_voxels)
    )


@pytest.mark.parametrize(("change_voxels", "text"), [(1.0, "1.00"), (0.996, "1.00"), (0.5, "0.50")])
def test_a_change_within_the_stability_limit_keeps_two_decimals(
    change_voxels: float, text: str
) -> None:
    # The estimate can be unreliable for another reason than its change.
    assert f"it changed by {text} voxels" in _unsettled_message(change_voxels)


@pytest.mark.parametrize(
    ("used_m", "target_m", "texts"),
    [
        (0.01, 0.005, ("0.01", "0.005")),
        (0.0050000004, 0.005, ("0.0050000004", "0.005")),
        # Six digits write this target above the spacing used.
        (0.0012345691, 0.0012345678, ("0.00123457", "0.001234568")),
    ],
)
def test_a_spacing_forced_by_the_cell_limit_reads_coarser_than_the_target(
    used_m: float, target_m: float, texts: tuple[str, str]
) -> None:
    message = _cell_limit_warning(used_m, target_m, 1000).message
    assert message.endswith(
        f"forces a voxel spacing of {texts[0]} m instead of {texts[1]} m; "
        "a finer one is not possible for this model"
    )
