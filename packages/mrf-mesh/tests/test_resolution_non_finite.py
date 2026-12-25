"""A wall resolution check never returns a non-finite voxel count (issue #572).

The ``Result`` contract of mrf-core (#569) asks code outside mrf-core to wrap a value that
may be non-finite with ``check_range`` or to reject it. The voxel count across a wall is
rejected: a non-finite thickness is an invalid input in both branches, and a count that
overflows comes only from an absurd thickness or spacing, which the grid generator already
rejects the same way (``thinnest_wall_m / min_voxels_across_wall`` that overflows).
"""

import math
from typing import Literal, cast

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, generate_voxel_grid, voxels_across_wall
from mrfoundry.mesh.alignment import COUNT_RTOL
from mrfoundry.mesh.resolution import (
    DISTANCE_FIELD_RTOL,
    VOXELS_ACROSS_WALL_QUANTITY,
    model_extent_warnings,
    wall_resolution_check,
)

SOURCES: tuple[Literal["given", "estimated"], ...] = ("given", "estimated")


def test_an_overflowing_count_of_a_given_wall_is_rejected() -> None:
    with pytest.raises(ValueError, match="not a finite number of voxels"):
        voxels_across_wall(1e300, 1e-300)
    with pytest.raises(ValueError, match="not a finite number of voxels"):
        voxels_across_wall(1e300, (1e-300, 1e-300, 1e-301))


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("spacing_m", [1e-300, (1e-300, 1e-300, 1e-301)])
def test_an_overflowing_count_is_rejected_in_both_branches(
    source: Literal["given", "estimated"], spacing_m: float | tuple[float, float, float]
) -> None:
    with pytest.raises(ValueError, match="not a finite number of voxels"):
        wall_resolution_check(1e300, spacing_m, source)


@pytest.mark.parametrize("source", SOURCES)
def test_a_float32_thickness_is_counted_in_double_precision(
    source: Literal["given", "estimated"],
) -> None:
    # 1e20 / 1e-20 = 1e40 overflows float32 but not float64; the count is a Python float.
    thickness_m = cast(float, np.float32(1e20))

    result = wall_resolution_check(thickness_m, 1e-20, source)

    assert type(result.value) is float
    assert result.value == pytest.approx(float(np.float32(1e20)) / 1e-20)
    assert result.warnings == ()


@pytest.mark.parametrize("source", SOURCES)
def test_an_underflowing_count_is_zero_with_the_too_few_voxels_warning(
    source: Literal["given", "estimated"],
) -> None:
    result = wall_resolution_check(1e-300, 1e300, source)

    assert result.value == 0.0
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == VOXELS_ACROSS_WALL_QUANTITY


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("thickness_m", [math.inf, -math.inf, math.nan])
def test_a_non_finite_thickness_is_rejected_in_both_branches(
    source: Literal["given", "estimated"], thickness_m: float
) -> None:
    with pytest.raises(ValueError, match="thickness_m"):
        wall_resolution_check(thickness_m, 1e-3, source)


@pytest.mark.parametrize("edge_m", [0.0, -1e-3, math.inf, math.nan])
def test_one_invalid_voxel_edge_is_refused_by_every_check(edge_m: float) -> None:
    # The other two edges are valid, and the count uses the largest one only.
    spacing_m = (1e-3, edge_m, 1e-3)
    for source in SOURCES:
        with pytest.raises(ValueError, match="voxel spacing must be positive and finite"):
            wall_resolution_check(0.01, spacing_m, source)
    with pytest.raises(ValueError, match="voxel spacing must be positive and finite"):
        model_extent_warnings(0.01, spacing_m)


@pytest.mark.parametrize("min_voxels", [0.0, -1.0, math.inf, math.nan])
def test_an_invalid_minimum_is_refused_by_every_check(min_voxels: float) -> None:
    for source in SOURCES:
        with pytest.raises(ValueError, match="min_voxels must be positive and finite"):
            wall_resolution_check(0.01, 1e-3, source, min_voxels=min_voxels)
    with pytest.raises(ValueError, match="min_voxels must be positive and finite"):
        model_extent_warnings(0.01, 1e-3, min_voxels=min_voxels)


@pytest.mark.parametrize("band_voxels", [-1e-9, math.inf, math.nan])
def test_an_invalid_rounding_allowance_is_refused(band_voxels: float) -> None:
    # An infinite allowance would accept any wall without a warning.
    with pytest.raises(ValueError, match="band_voxels must be non-negative and finite"):
        voxels_across_wall(0.01, 1e-3, band_voxels=band_voxels)
    with pytest.raises(ValueError, match="band_voxels must be non-negative and finite"):
        model_extent_warnings(0.01, 1e-3, band_voxels=band_voxels)


def test_a_zero_or_negative_estimate_still_counts_as_zero_voxels() -> None:
    for thickness_m in (0.0, -1e-3, -1e300):
        result = wall_resolution_check(thickness_m, 1e-3, "estimated")
        assert result.value == 0.0
        assert [w.code for w in result.warnings] == [WarningCode.OUT_OF_RANGE]


@given(
    thickness_m=st.floats(),
    spacing_m=st.floats(min_value=0.0, exclude_min=True, allow_infinity=False),
    source=st.sampled_from(SOURCES),
)
def test_a_returned_count_is_finite_and_warned_below_the_minimum(
    thickness_m: float, spacing_m: float, source: Literal["given", "estimated"]
) -> None:
    invalid = (
        not math.isfinite(thickness_m)
        or (source == "given" and thickness_m <= 0.0)
        or not math.isfinite(max(thickness_m, 0.0) / spacing_m)
    )
    if invalid:
        with pytest.raises(ValueError, match="thickness_m"):
            wall_resolution_check(thickness_m, spacing_m, source)
        return

    result = wall_resolution_check(thickness_m, spacing_m, source)

    assert math.isfinite(result.value)
    rtol = COUNT_RTOL if source == "given" else DISTANCE_FIELD_RTOL
    if result.value < MIN_VOXELS_ACROSS_WALL * (1.0 - rtol):
        assert [w.code for w in result.warnings] == [WarningCode.OUT_OF_RANGE]
    else:
        assert result.warnings == ()


def test_the_grid_generator_rejects_a_given_wall_with_an_overflowing_count() -> None:
    # Before #572 this returned an infinite count with no warning on the wall.
    plate = t0.plate(0.01, 0.1, 0.1).mesh
    with pytest.raises(ValueError, match="not a finite number of voxels"):
        generate_voxel_grid(plate, 0.01, thinnest_wall_m=1e308)
