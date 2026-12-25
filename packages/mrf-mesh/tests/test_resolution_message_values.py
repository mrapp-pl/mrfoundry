"""A value outside its limit never reads as the limit in a warning (issues #965 and #1765)."""

import math
import re
from decimal import Decimal

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, voxels_across_wall
from mrfoundry.mesh.resolution import (
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    HIDDEN_SECTION_QUANTITY,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
    hidden_section_warnings,
    model_extent_warnings,
    thinner_section_warning,
    wall_resolution_check,
)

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


@pytest.mark.parametrize(
    ("thickness_m", "count"), [(2e-7, "0.0002"), (3.46e-6, "0.00346"), (2e-5, "0.02")]
)
def test_a_small_count_never_reads_as_zero(thickness_m: float, count: str) -> None:
    # Issue #1997: a voxel edge far above the wall.
    messages = _messages(thickness_m, MIN_VOXELS_ACROSS_WALL)
    assert len(messages) == 3
    assert {_count_and_minimum(message) for message in messages} == {(count, "4")}


def test_an_estimate_of_zero_reads_as_zero() -> None:
    (warning,) = wall_resolution_check(0.0, VOXEL_M, "estimated").warnings
    assert _count_and_minimum(warning.message) == ("0.00", "4")


@pytest.mark.parametrize(
    ("thickness_m", "min_voxels", "texts"),
    [
        # The usual texts already tell these counts from the minimum, so they stay.
        (0.0033, 10 / 3, ("3.30", "3.33333")),
        (1.0, 1234567, ("1000.00", "1.23457e+06")),
        # More decimals of the count are enough: the minimum stays short.
        (0.003996, 4.0000049, ("3.996", "4")),
        # Six digits write this minimum below the count of 4.0000001.
        (0.0040000001, 4.0000049, ("4.00", "4.0000049")),
    ],
)
def test_a_minimum_has_all_digits_only_where_six_put_it_at_or_below_the_count(
    thickness_m: float, min_voxels: float, texts: tuple[str, str]
) -> None:
    messages = _messages(thickness_m, min_voxels)
    assert len(messages) == 3
    assert {_count_and_minimum(message) for message in messages} == {texts}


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


def _wall_and_extent(given_wall_m: float, min_extent_m: float, spacing_m: float) -> tuple[str, str]:
    """The given wall and the smaller model extent as the message writes them."""
    (warning,) = model_extent_warnings(min_extent_m, spacing_m, given_wall_m=given_wall_m)
    wall = re.search(r"given thinnest wall of (\S+) m is thicker than the model", warning.message)
    extent = re.search(r"smallest bounding-box extent is (\S+) m", warning.message)
    assert wall is not None, warning.message
    assert extent is not None, warning.message
    return wall[1], extent[1]


@pytest.mark.parametrize("voxels", [8.0, 2.0])  # enough voxels, too few voxels
@pytest.mark.parametrize(
    ("given_wall_m", "min_extent_m", "texts"),
    [
        (0.4, 0.04, ("0.4", "0.04")),
        (0.0400001, 0.04, ("0.0400001", "0.04")),
        (0.04000004, 0.04, ("0.04000004", "0.04")),
        # Six digits write this extent above the given wall.
        (0.12345691, 0.12345678, ("0.123457", "0.1234568")),
    ],
)
def test_a_given_wall_above_the_extent_reads_above_it(
    given_wall_m: float, min_extent_m: float, voxels: float, texts: tuple[str, str]
) -> None:
    assert _wall_and_extent(given_wall_m, min_extent_m, min_extent_m / voxels) == texts


@given(
    min_extent_m=st.floats(min_value=1e-3, max_value=10.0),
    excess=st.floats(min_value=1.1e-9, max_value=1.0),
)
def test_the_given_wall_always_reads_above_the_extent(min_extent_m: float, excess: float) -> None:
    wall, extent = _wall_and_extent(min_extent_m * (1.0 + excess), min_extent_m, min_extent_m / 8.0)
    assert Decimal(wall) > Decimal(extent)


def test_a_given_wall_within_the_rounding_of_the_extent_keeps_its_text() -> None:
    # The wall is not reported as thicker, only the voxel count is.
    (warning,) = model_extent_warnings(0.04, 0.02, given_wall_m=0.04 * (1.0 + 1e-12))
    assert "the given thinnest wall is 0.04 m" in warning.message
    assert "extent is 0.04 m" in warning.message


@pytest.mark.parametrize(
    ("section_m", "thickness_m", "texts"),
    [
        (0.008, 0.02, ("0.008", "0.02")),
        (0.01999996, 0.02, ("0.01999996", "0.02")),
        # Six digits write this estimate below the section.
        (0.12345725, 0.12345749, ("0.123457", "0.1234575")),
        # Not thinner than the estimate: the usual digits.
        (0.02, 0.02, ("0.02", "0.02")),
        (0.02000004, 0.02, ("0.02", "0.02")),
    ],
)
def test_a_section_thinner_than_the_estimate_reads_thinner(
    section_m: float, thickness_m: float, texts: tuple[str, str]
) -> None:
    estimate = WallEstimate(
        max_distance_m=thickness_m / 2.0,
        spacing_m=0.002,
        thickness_m=thickness_m,
        hidden_max_distance_m=section_m / 2.0,
        hidden_thickness_m=section_m,
    )
    warning = thinner_section_warning(section_m, estimate)
    assert warning.value == section_m
    assert hidden_section_warnings(estimate) == [warning]
    assert f"a section of about {texts[0]} m next to a thicker one" in warning.message
    assert f"thinnest-wall estimate ({texts[1]} m) may be" in warning.message


def _content(warning: RuleWarning) -> tuple[str, float | None, float, float, str]:
    limits = warning.valid_range
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert limits is not None
    return warning.quantity, warning.value, limits.min, limits.max, limits.unit


def test_each_warning_carries_the_value_and_the_limits_of_its_own_check() -> None:
    # 6 mm on edges of up to 2 mm: 3 voxels, where 5 are asked for.
    edges_m = (0.001, 0.002, 0.001)
    (given,) = voxels_across_wall(0.006, edges_m, min_voxels=5.0).warnings
    assert _content(given) == (VOXELS_ACROSS_WALL_QUANTITY, 3.0, 5.0, math.inf, "1")
    assert "across a 0.006 m wall (voxel 0.002 m)" in given.message
    (estimated,) = wall_resolution_check(0.006, edges_m, "estimated", min_voxels=5.0).warnings
    assert _content(estimated) == (VOXELS_ACROSS_WALL_QUANTITY, 3.0, 5.0, math.inf, "1")
    assert "(estimated 0.006 m, voxel 0.002 m)" in estimated.message
    (extent,) = model_extent_warnings(0.006, edges_m, min_voxels=5.0)
    assert _content(extent) == (VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY, 3.0, 5.0, math.inf, "1")
    assert "extent is 0.006 m (voxel 0.002 m)" in extent.message
    (above,) = model_extent_warnings(0.02, edges_m, given_wall_m=0.03)
    assert _content(above) == (GIVEN_WALL_ABOVE_EXTENT_QUANTITY, 0.03, 0.0, 0.02, "m")
    hidden = thinner_section_warning(0.008, WallEstimate(0.01, 0.002, 0.02))
    assert _content(hidden) == (HIDDEN_SECTION_QUANTITY, 0.008, 0.02, math.inf, "m")


def test_a_too_thick_given_wall_is_the_first_thing_to_correct() -> None:
    (enough,) = model_extent_warnings(0.02, 0.002, given_wall_m=0.03)
    assert enough.message.endswith("; give the thinnest wall of the model itself")
    assert "are needed" not in enough.message
    assert "only" not in enough.message
    (both,) = model_extent_warnings(0.004, 0.002, given_wall_m=0.03)
    assert both.message.endswith(
        "; give the thinnest wall of the model itself, or a finer voxel spacing"
    )
    (too_few,) = model_extent_warnings(0.004, 0.002, given_wall_m=0.003)
    assert too_few.message.endswith("; give a finer voxel spacing")


def test_the_derived_values_of_an_estimate() -> None:
    estimate = WallEstimate(
        max_distance_m=0.011,
        spacing_m=0.002,
        thickness_m=0.02,
        hidden_max_distance_m=0.003,
        hidden_thickness_m=0.005,
    )
    assert estimate.voxels_across == pytest.approx(10.0)
    assert estimate.hidden_voxels_deep == pytest.approx(1.5)
    # The shallowest hidden ridge there is, and still a warning.
    (hidden,) = hidden_section_warnings(estimate)
    assert hidden.value == 0.005
    assert estimate.lower_bound_m == pytest.approx(0.018)
    assert estimate.upper_bound_m == pytest.approx(0.022)
    assert estimate.uncertainty_m == pytest.approx(0.004)  # two voxels
    # Four voxels across are the fewest with a stated uncertainty.
    assert WallEstimate(0.004, 0.002, 0.008).uncertainty_m == pytest.approx(0.004)
    assert WallEstimate(0.004, 0.002, 0.0079).uncertainty_m is None
    assert WallEstimate(0.004, 0.002, 0.008).hidden_voxels_deep is None
