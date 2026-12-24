"""Tests for the advice on the voxel size before a solidification run."""

from __future__ import annotations

import math

import pytest

from mrfoundry.workflow import MODULUS_VOXELS_QUANTITY, advise_voxel_size


@pytest.mark.parametrize(
    ("voxel_size_m", "voxels", "error"),
    [
        # A cube of 60 mm: V/A = 60 mm / 6 = 10 mm.
        (0.002, 5.0, 0.05),
        (0.0025, 4.0, 0.1),  # a limit itself does not pass
        (0.004, 2.5, 0.1),
        (0.005, 2.0, None),
        (0.02, 0.5, None),
    ],
)
def test_a_cube_of_60_mm(voxel_size_m: float, voxels: float, error: float | None) -> None:
    advice = advise_voxel_size(0.01, voxel_size_m)
    assert advice.modulus_voxels == pytest.approx(voxels)
    assert advice.measured_error == error
    assert advice.below_for_five_percent_m == pytest.approx(0.0025)  # 10 mm / 4
    assert advice.below_for_ten_percent_m == pytest.approx(0.004444, abs=1e-6)  # 10 mm / 2.25
    assert len(advice.warnings) == (error is None)


def test_the_warning_names_the_voxel_sizes_and_what_decides() -> None:
    (warning,) = advise_voxel_size(0.01, 0.005).warnings
    assert warning.quantity == MODULUS_VOXELS_QUANTITY
    assert warning.value == pytest.approx(2.0)
    assert warning.valid_range is not None
    assert not warning.valid_range.min <= 2.25
    for text in ("0.00444 m", "0.0025 m", "Thin walls", "The check of the finished run decides"):
        assert text in warning.message


def test_exactly_at_the_lower_limit_warns() -> None:
    (warning,) = advise_voxel_size(2.25, 1.0).warnings
    assert warning.valid_range is not None
    assert warning.value is not None
    assert warning.value < warning.valid_range.min


def test_the_suggested_sizes_pass_their_own_check() -> None:
    advice = advise_voxel_size(0.0137, 0.02)
    ten = advise_voxel_size(0.0137, 0.999 * advice.below_for_ten_percent_m)
    five = advise_voxel_size(0.0137, 0.999 * advice.below_for_five_percent_m)
    assert (ten.measured_error, five.measured_error) == (0.1, 0.05)


@pytest.mark.parametrize("bad", [0.0, -0.01, math.nan, math.inf])
def test_wrong_input_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="modulus_m"):
        advise_voxel_size(bad, 0.005)
    with pytest.raises(ValueError, match="voxel_size_m"):
        advise_voxel_size(0.01, bad)
