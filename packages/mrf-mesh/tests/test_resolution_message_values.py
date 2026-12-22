"""A voxel count below the minimum never reads as the minimum in a warning (issue #965)."""

import re

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, voxels_across_wall
from mrfoundry.mesh.resolution import model_extent_warnings, wall_resolution_check

VOXEL_M = 0.001


def _count_and_minimum(message: str) -> tuple[str, str]:
    """The voxel count and the minimum as the message writes them."""
    count = re.search(r"only (?:about )?(\S+) voxels", message)
    minimum = re.search(r"at least (\S+) (?:voxels )?are needed", message)
    assert count is not None, message
    assert minimum is not None, message
    return count[1], minimum[1]


def _messages(thickness_m: float, min_voxels: float) -> list[str]:
    """The messages of the three checks that compare a voxel count with a minimum."""
    warnings = [
        *voxels_across_wall(thickness_m, VOXEL_M, min_voxels=min_voxels).warnings,
        *wall_resolution_check(thickness_m, VOXEL_M, "estimated", min_voxels=min_voxels).warnings,
        *model_extent_warnings(thickness_m, VOXEL_M, min_voxels=min_voxels),
    ]
    return [warning.message for warning in warnings]


def test_a_given_wall_just_below_the_minimum_reads_below_it() -> None:
    (warning,) = voxels_across_wall(0.003996, VOXEL_M).warnings
    assert warning.message.startswith("only 3.996 voxels across a 0.003996 m wall")
    assert "at least 4 are needed" in warning.message


def test_an_estimated_wall_just_below_the_minimum_reads_below_it() -> None:
    (warning,) = wall_resolution_check(0.003996, VOXEL_M, "estimated").warnings
    assert warning.message.startswith("only about 3.996 voxels across the thinnest wall")


def test_a_model_extent_just_below_the_minimum_reads_below_it() -> None:
    (warning,) = model_extent_warnings(0.003996, VOXEL_M)
    assert warning.message.startswith("only 3.996 voxels across the model")


@pytest.mark.parametrize(
    ("thickness_m", "count"), [(0.003, "3.00"), (0.00399, "3.99"), (0.003994, "3.99")]
)
def test_a_count_that_two_decimals_tell_from_the_minimum_keeps_two(
    thickness_m: float, count: str
) -> None:
    messages = _messages(thickness_m, MIN_VOXELS_ACROSS_WALL)
    assert len(messages) == 3
    assert {_count_and_minimum(message) for message in messages} == {(count, "4")}


@given(
    min_voxels=st.floats(min_value=0.5, max_value=100.0),
    shortfall=st.floats(min_value=1.1e-6, max_value=0.9),
)
@example(min_voxels=4.0, shortfall=1.1e-6)
# Six significant digits write this minimum as 4, below the count.
@example(min_voxels=4.0000049, shortfall=1.1e-6)
def test_the_count_always_reads_below_the_minimum(min_voxels: float, shortfall: float) -> None:
    messages = _messages(min_voxels * (1.0 - shortfall) * VOXEL_M, min_voxels)
    assert len(messages) == 3
    for message in messages:
        count, minimum = _count_and_minimum(message)
        assert float(count) < float(minimum)
