"""A value outside its limit never reads as the limit in a warning (issues #965 and #1765)."""

import re
from decimal import Decimal

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from mrfoundry.core.validity import RuleWarning
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, voxels_across_wall
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    SECTION_RESOLVED,
    WallEstimate,
    hidden_section_warning_on,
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
    assert warning.message.startswith("only 3.996 voxels across a wall of 3.996 mm")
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
    wall = re.search(r"given thinnest wall of (\S+) mm is thicker than the model", warning.message)
    extent = re.search(r"smallest bounding-box extent is (\S+) mm", warning.message)
    assert wall is not None, warning.message
    assert extent is not None, warning.message
    return wall[1], extent[1]


@pytest.mark.parametrize("voxels", [8.0, 2.0])  # enough voxels, too few voxels
@pytest.mark.parametrize(
    ("given_wall_m", "min_extent_m", "texts"),
    [
        (0.4, 0.04, ("400", "40")),
        (0.0400001, 0.04, ("40.0001", "40")),
        (0.04000004, 0.04, ("40.00004", "40")),
        # Six digits write this extent above the given wall.
        (0.12345691, 0.12345678, ("123.457", "123.4568")),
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
    assert "the given thinnest wall is 40 mm" in warning.message
    assert "extent is 40 mm" in warning.message


@pytest.mark.parametrize(
    ("section_m", "thickness_m", "texts"),
    [
        (0.008, 0.02, ("8", "20")),
        (0.01999996, 0.02, ("19.99996", "20")),
        # Six digits write this estimate below the section.
        (0.12345725, 0.12345749, ("123.457", "123.4575")),
        # Not thinner than the estimate: the usual digits.
        (0.02, 0.02, ("20", "20")),
        (0.02000004, 0.02, ("20", "20")),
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
    assert f"a section of about {texts[0]} mm next to a thicker one" in warning.message
    assert f"thinnest-wall estimate ({texts[1]} mm) may be" in warning.message


@pytest.mark.parametrize(
    ("voxels", "resolved"), [(3.9, False), (3.9999998, True), (4.0, True), (24.4, True)]
)
def test_a_section_with_enough_voxels_asks_for_nothing(voxels: float, resolved: bool) -> None:
    # Issue #3044: the grid is fine enough there, so only the estimate is concerned.
    estimate = WallEstimate(
        max_distance_m=0.03,
        spacing_m=0.002,
        thickness_m=0.06,
        hidden_max_distance_m=0.001 * voxels,
        hidden_thickness_m=0.002 * voxels,
    )
    (warning,) = hidden_section_warnings(estimate)
    assert warning.message.endswith(SECTION_RESOLVED) == resolved
    assert (EXPLICIT_INPUT_ADVICE in warning.message) == (not resolved)
    if voxels == 24.4:
        assert "the grid has about 24 voxels across that section (at least 4 are" in warning.message
    # A caller that asks for more voxels gets the advice again.
    (stricter,) = hidden_section_warnings(estimate, min_voxels=25.0)
    assert EXPLICIT_INPUT_ADVICE in stricter.message


@pytest.mark.parametrize("share_text", ["", "at 3.1 % of the surface; more than 1 %"])
def test_the_warning_for_another_grid_counts_its_voxels(share_text: str) -> None:
    def warning(spacing_m: float, finer_possible: bool = True) -> RuleWarning:
        estimate = WallEstimate(max_distance_m=0.02, spacing_m=spacing_m, thickness_m=0.04)
        return thinner_section_warning(
            0.02, estimate, share_text=share_text, finer_possible=finer_possible
        )

    first = warning(0.002)
    assert "about 10 voxels across that section" in first.message
    # The largest edge counts: 5 voxels, then 2.
    assert hidden_section_warning_on(first, (0.004, 0.002, 0.002)) == warning(0.004)
    coarse = hidden_section_warning_on(first, 0.01, finer_possible=False)
    assert coarse == warning(0.01, finer_possible=False)
    assert coarse.message.endswith(EXPLICIT_WALL_ADVICE)
    assert SECTION_RESOLVED not in coarse.message
    # And back from the advice to the note.
    assert hidden_section_warning_on(coarse, 0.002) == first


def test_only_a_warning_about_a_hidden_section_is_told_for_another_grid() -> None:
    (other,) = voxels_across_wall(0.002, VOXEL_M).warnings
    with pytest.raises(ValueError, match="not a warning about a hidden section"):
        hidden_section_warning_on(other, VOXEL_M)
