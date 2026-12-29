"""Tests of the warning that the grid is too coarse for the model as a whole (issue #327)."""

from typing import Any

import numpy as np
import pytest

from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, generate_voxel_grid
from mrfoundry.mesh.alignment import MAX_COORDINATE_BAND_VOXELS
from mrfoundry.mesh.resolution import (
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    given_wall_exceeds_extent,
    model_extent_warnings,
)

BLOCK_M = (0.12, 0.08, 0.04)
"""The 120 x 80 x 40 mm block of issue #327 (thickness, the smallest extent, along z)."""

BLOCK_THICKNESS_M = BLOCK_M[2]
GIVEN_WALL_M = 0.4
"""The thinnest wall given in issue #327, ten times the smallest extent of the block."""

_EXTENT_QUANTITIES = {VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY, GIVEN_WALL_ABOVE_EXTENT_QUANTITY}


def _block() -> SurfaceMesh:
    return t0.plate(BLOCK_THICKNESS_M, BLOCK_M[0], BLOCK_M[1]).mesh


def _extent_warnings(warnings: tuple[RuleWarning, ...]) -> list[RuleWarning]:
    return [w for w in warnings if w.quantity in _EXTENT_QUANTITIES]


# --- model_extent_warnings -----------------------------------------------------------------


def test_too_few_voxels_across_the_model_with_a_given_wall_above_it() -> None:
    (warning,) = model_extent_warnings(0.04, (0.06, 0.08, 0.04), given_wall_m=0.4)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
    assert warning.value == pytest.approx(0.5)  # 0.04 m over the largest edge 0.08 m
    assert warning.valid_range is not None
    assert warning.valid_range.min == MIN_VOXELS_ACROSS_WALL
    # The message carries the given wall, the smallest extent and the voxels across it.
    assert "0.4 m" in warning.message
    assert "0.04 m" in warning.message
    assert "0.50 voxels" in warning.message
    assert "thicker than the model" in warning.message


def test_too_few_voxels_across_the_model_without_a_given_wall() -> None:
    (warning,) = model_extent_warnings(0.04, 0.02)
    assert warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
    assert warning.value == pytest.approx(2.0)
    assert "given" not in warning.message
    assert warning.message.endswith("give a finer voxel spacing")


def test_a_given_wall_above_the_model_on_a_fine_grid() -> None:
    # Enough voxels across the model: only condition (a) holds.
    (warning,) = model_extent_warnings(0.04, 0.005, given_wall_m=0.4)
    assert warning.quantity == GIVEN_WALL_ABOVE_EXTENT_QUANTITY
    assert warning.value == pytest.approx(0.4)
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(0.04)
    assert warning.valid_range.unit == "m"
    assert "8.00 voxels" in warning.message
    assert "0.04 m" in warning.message


def test_a_given_wall_within_the_model_on_a_fine_grid_passes() -> None:
    assert model_extent_warnings(0.04, 0.005, given_wall_m=0.04) == []
    assert model_extent_warnings(0.04, 0.01, given_wall_m=0.01) == []
    assert model_extent_warnings(0.04, 0.01) == []


def test_the_required_voxels_follow_min_voxels() -> None:
    assert model_extent_warnings(0.04, 0.01, min_voxels=4.0) == []
    (warning,) = model_extent_warnings(0.04, 0.01, min_voxels=8.0)
    assert warning.valid_range is not None
    assert warning.valid_range.min == 8.0


def test_the_largest_voxel_edge_counts() -> None:
    # 4 voxels along the thin axis, but 2 by the largest edge (the worst case, as for walls).
    (warning,) = model_extent_warnings(0.04, (0.02, 0.02, 0.01))
    assert warning.value == pytest.approx(2.0)


def test_rounding_alone_is_not_reported() -> None:
    # 0.024 / 0.006000000000000001 = 3.9999999999999996: exactly 4 voxels.
    assert model_extent_warnings(0.024, 0.006000000000000001) == []
    # A wall given exactly as thick as a float32 model: the extent is an ulp below it.
    extent = float(np.float32(0.04)) - 2e-9
    assert extent < 0.04
    assert model_extent_warnings(extent, 0.01, given_wall_m=0.04, band_voxels=1e-5) == []
    # A real excess is reported even with the widest band the layout uses.
    (warning,) = model_extent_warnings(
        0.04, 0.005, given_wall_m=0.0401, band_voxels=MAX_COORDINATE_BAND_VOXELS
    )
    assert warning.quantity == GIVEN_WALL_ABOVE_EXTENT_QUANTITY
    (short,) = model_extent_warnings(0.04, 0.04 / 3.98, band_voxels=MAX_COORDINATE_BAND_VOXELS)
    assert short.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY


def test_given_wall_exceeds_extent_allows_rounding_only() -> None:
    assert given_wall_exceeds_extent(0.4, 0.04, 0.005)
    assert given_wall_exceeds_extent(0.0401, 0.04, 0.005)
    assert not given_wall_exceeds_extent(0.04, 0.04, 0.005)
    # Within the coordinate band of the grid (here 1e-5 of the 0.01 m voxel, 1e-7 m).
    assert not given_wall_exceeds_extent(0.04 + 5e-8, 0.04, 0.01, band_voxels=1e-5)
    # The largest voxel edge sets the band.
    assert not given_wall_exceeds_extent(0.04 + 5e-8, 0.04, (0.001, 0.01, 0.001), band_voxels=1e-5)


@pytest.mark.parametrize(
    ("args", "kwargs", "match"),
    [
        ((0.0, 0.01), {}, "min_extent_m"),
        ((float("nan"), 0.01), {}, "min_extent_m"),
        ((0.04, 0.0), {}, "spacing"),
        ((0.04, (0.01, -0.01, 0.01)), {}, "spacing"),
        ((0.04, 0.01), {"given_wall_m": 0.0}, "given_wall_m"),
        ((0.04, 0.01), {"min_voxels": 0.0}, "min_voxels"),
        ((0.04, 0.01), {"band_voxels": -1e-6}, "band_voxels"),
    ],
)
def test_invalid_input_is_rejected(
    args: tuple[float, float | tuple[float, float, float]],
    kwargs: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        model_extent_warnings(*args, **kwargs)


# --- generate_voxel_grid ---------------------------------------------------------------------


def test_a_given_wall_above_the_model_warns_on_the_grid_built_for_it() -> None:
    # Issue #327: the grid built for a 400 mm wall has 4 x 3 x 3 voxels and the wall check
    # passes (5 voxels across the 400 mm wall), but the 40 mm block is half a voxel thick.
    generated = generate_voxel_grid(_block(), thinnest_wall_m=GIVEN_WALL_M)
    assert generated.grid.shape == (4, 3, 3)
    assert not [w for w in generated.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    (warning,) = _extent_warnings(generated.warnings)
    assert warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
    assert warning.value is not None
    assert warning.value == pytest.approx(BLOCK_THICKNESS_M / generated.grid.max_spacing_m)
    assert warning.value < MIN_VOXELS_ACROSS_WALL
    assert generated.to_provenance()["generation"]["warnings"]


def test_a_given_wall_slightly_above_the_model_warns() -> None:
    generated = generate_voxel_grid(_block(), thinnest_wall_m=0.05)
    (warning,) = _extent_warnings(generated.warnings)
    assert warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
    assert "thicker than the model" in warning.message


def test_a_given_wall_above_the_model_warns_on_a_fine_explicit_grid() -> None:
    generated = generate_voxel_grid(_block(), 0.005, thinnest_wall_m=GIVEN_WALL_M)
    (warning,) = _extent_warnings(generated.warnings)
    assert warning.quantity == GIVEN_WALL_ABOVE_EXTENT_QUANTITY
    assert warning.value == pytest.approx(GIVEN_WALL_M)


@pytest.mark.parametrize("wall_m", [BLOCK_THICKNESS_M, 0.01])
def test_a_given_wall_within_the_model_does_not_warn(wall_m: float) -> None:
    generated = generate_voxel_grid(_block(), thinnest_wall_m=wall_m)
    assert not _extent_warnings(generated.warnings)
    assert not generated.warnings


def test_a_coarse_grid_already_reported_by_the_wall_check_is_not_repeated() -> None:
    # The 40 mm wall (the block itself) with 2 voxels across: one warning, from the wall check.
    generated = generate_voxel_grid(_block(), 0.02, thinnest_wall_m=BLOCK_THICKNESS_M)
    assert [w.quantity for w in generated.warnings] == [VOXELS_ACROSS_WALL_QUANTITY]


def test_a_given_wall_above_the_model_is_named_when_the_wall_check_also_warns() -> None:
    # A 60 mm wall on a 20 mm grid: the wall check warns (3 voxels across the given wall),
    # but the 40 mm block has only 2 voxels across it, and the given wall cannot be its
    # thinnest wall. Both are reported; the extent warning carries the true count.
    generated = generate_voxel_grid(_block(), 0.02, thinnest_wall_m=0.06)
    quantities = [w.quantity for w in generated.warnings]
    assert VOXELS_ACROSS_WALL_QUANTITY in quantities
    (warning,) = _extent_warnings(generated.warnings)
    assert warning.quantity == VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY
    assert warning.value is not None
    assert generated.voxels_across_thinnest_wall is not None
    assert warning.value == pytest.approx(BLOCK_THICKNESS_M / generated.grid.max_spacing_m)
    assert warning.value < generated.voxels_across_thinnest_wall
    assert "thicker than the model" in warning.message
    assert "0.06 m" in warning.message
    assert "0.04 m" in warning.message


def test_a_coarse_explicit_grid_without_a_wall_warns_once() -> None:
    generated = generate_voxel_grid(_block(), 0.02)
    quantities = [w.quantity for w in generated.warnings]
    assert VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY not in quantities
    assert VOXELS_ACROSS_WALL_QUANTITY in quantities
