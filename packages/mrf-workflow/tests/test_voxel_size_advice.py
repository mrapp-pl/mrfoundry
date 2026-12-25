"""Tests for the advice on the voxel size before a solidification run."""

from __future__ import annotations

import json
import math
import random

import pytest

from mrfoundry.core.validity import WarningCode
from mrfoundry.workflow import ADVICE_SCOPE, MODULUS_VOXELS_QUANTITY, advise_voxel_size


@pytest.mark.parametrize(
    ("spacing_m", "voxels", "error_limit"),
    [
        # A cube of 72 mm: V/A = 72 mm / 6 = 12 mm.
        (0.0015, 8.0, 0.05),
        (0.002, 6.0, 0.1),  # a limit itself does not pass
        (0.0025, 4.8, 0.1),
        (0.003, 4.0, None),
        (0.012, 1.0, None),
    ],
)
def test_a_cube_of_72_mm(spacing_m: float, voxels: float, error_limit: float | None) -> None:
    advice = advise_voxel_size(0.012, spacing_m)
    assert (advice.modulus_m, advice.spacing_m) == (0.012, spacing_m)
    assert advice.modulus_voxels == pytest.approx(voxels)
    assert advice.error_limit == error_limit
    # 12 mm / 4 = 3 mm and 12 mm / 6 = 2 mm are the limits; the next size below is given.
    assert advice.spacing_for_ten_percent_m == 0.00299
    assert advice.spacing_for_five_percent_m == 0.00199
    assert len(advice.warnings) == (error_limit is None)


def test_every_result_says_what_it_leaves_out() -> None:
    fine, coarse = advise_voxel_size(0.012, 0.001), advise_voxel_size(0.012, 0.01)
    assert fine.scope == coarse.scope == ADVICE_SCOPE
    assert "Thin walls" in ADVICE_SCOPE
    assert "check of the finished run decides" in ADVICE_SCOPE


def test_the_warning() -> None:
    (warning,) = advise_voxel_size(0.012, 0.004).warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == MODULUS_VOXELS_QUANTITY
    assert warning.value == pytest.approx(3.0)
    assert warning.valid_range is not None
    assert warning.valid_range.unit == "1"
    assert warning.valid_range.min == pytest.approx(4.0)
    for text in ("is 3 voxels", "above 4", "too long", "0.00299 m", "0.00199 m", ADVICE_SCOPE):
        assert text in warning.message


def test_the_sizes_to_try_pass_and_are_close_to_the_limit() -> None:
    draw = random.Random(1)
    for _ in range(2000):
        modulus_m = 10.0 ** draw.uniform(-4.0, 0.0)
        advice = advise_voxel_size(modulus_m, modulus_m)
        ten_m, five_m = advice.spacing_for_ten_percent_m, advice.spacing_for_five_percent_m
        assert advise_voxel_size(modulus_m, ten_m).error_limit == 0.1
        assert advise_voxel_size(modulus_m, five_m).error_limit == 0.05
        assert ten_m == pytest.approx(modulus_m / 4.0, rel=0.011)
        assert five_m == pytest.approx(modulus_m / 6.0, rel=0.011)
        for size_m in (ten_m, five_m):
            assert float(f"{size_m:.3g}") == size_m  # the text of the warning loses nothing


def test_the_rounding_of_a_division_does_not_decide_at_a_limit() -> None:
    for step in range(1, 400):
        spacing_m = step / 10_000.0
        (warning,) = advise_voxel_size(4 * step / 10_000.0, spacing_m).warnings
        assert warning.value is not None
        assert warning.valid_range is not None
        assert warning.value < warning.valid_range.min
        assert advise_voxel_size(6 * step / 10_000.0, spacing_m).error_limit == 0.1


@pytest.mark.parametrize("bad", [0.0, -0.01, math.nan, math.inf])
def test_wrong_input_is_refused(bad: float) -> None:
    with pytest.raises(ValueError, match="modulus_m"):
        advise_voxel_size(bad, 0.005)
    with pytest.raises(ValueError, match="spacing_m"):
        advise_voxel_size(0.01, bad)


def test_a_casting_without_a_modulus_is_refused() -> None:
    with pytest.raises(ValueError, match="no modulus"):
        advise_voxel_size(None, 0.005)


def test_the_provenance_is_json() -> None:
    advice = advise_voxel_size(0.012, 0.004)
    record = json.loads(json.dumps(advice.to_provenance(), allow_nan=False))
    assert record["method"] == "mrfoundry.workflow.voxel_size_advice.modulus_in_voxels"
    assert record["version"] == "1"
    assert (record["modulus_m"], record["spacing_m"]) == (0.012, 0.004)
    assert record["error_limit"] is None
    (warning,) = record["warnings"]
    assert warning["code"] == "out_of_range"
    assert warning["message"] == advice.warnings[0].message
