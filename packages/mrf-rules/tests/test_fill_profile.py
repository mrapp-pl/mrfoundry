"""Tests for mrfoundry.rules.fill_profile: the effective head from the shape of the casting.

The shapes are fictitious solids with a closed-form cross-section. The expected heads come
from the integral of ``S(z) / sqrt(H - z)`` over the height, solved by hand with
``u = sqrt(H - z)``, not from the layers the rule sums.
"""

import itertools
import math
import re
import sys
from collections.abc import Callable
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.core.validity import ValidityRange, WarningCode
from mrfoundry.rules.fill_profile import (
    MIN_LEVELS,
    FillProfileHead,
    effective_head_from_fill_profile,
)
from mrfoundry.rules.gating import HEAD_QUANTITY, MAX_COUNT, effective_head_m

DEFAULT_LAYERS = 400
"""The default of mrfoundry.analysis.fill_profile.fill_volume_profile."""

VolumeBelow = Callable[[float], float]


def _head(head_m: float, levels: list[float], volumes: list[float]) -> FillProfileHead:
    return effective_head_from_fill_profile(
        head_m, levels_above_gate_m=levels, cumulative_volumes_m3=volumes
    ).value


def _layers(volume_below: VolumeBelow, count: int) -> tuple[list[float], list[float]]:
    """A shape of height 1 on the gate level, in ``count`` even layers."""
    levels = [k / count for k in range(count + 1)]
    return levels, [volume_below(z) for z in levels]


@st.composite
def profiles(draw: st.DrawFn) -> tuple[float, list[float], list[float]]:
    count = draw(st.integers(1, 12))
    steps = draw(st.lists(st.floats(1e-3, 1.0), min_size=count, max_size=count))
    parts = draw(
        st.lists(st.one_of(st.just(0.0), st.floats(1e-6, 1.0)), min_size=count, max_size=count)
    )
    parts[draw(st.integers(0, count - 1))] = 0.5
    bottom = draw(st.floats(-3.0, 1.0).filter(lambda z: z == 0.0 or abs(z) > 1e-9))
    levels = [bottom, *(bottom + s for s in itertools.accumulate(steps))]
    levels = [z if abs(z) > 1e-9 else 0.0 for z in levels]
    first = next(z for z, part in zip(levels, parts, strict=False) if part > 0.0)
    head = max(first, 0.0) + draw(st.floats(1e-3, 5.0))
    return head, levels, [0.0, *itertools.accumulate(parts)]


# ---------------------------------------------------------------------------
# Closed forms: height 1, bottom gate, the volume as a fraction of the whole
# ---------------------------------------------------------------------------


def _box(z: float) -> float:
    return z


def _cone_point_down(z: float) -> float:
    return z**3


def _cone_point_up(z: float) -> float:
    return 1.0 - (1.0 - z) ** 3


def _sphere(z: float) -> float:
    return z * z * (3.0 - 2.0 * z)


def _box_primitive(u: float, head: float) -> float:
    return 2.0 * u


def _cone_point_down_primitive(u: float, head: float) -> float:
    # S = 3 z^2 with z = H - u^2.
    return 6.0 * (head**2 * u - 2.0 * head * u**3 / 3.0 + u**5 / 5.0)


def _cone_point_up_primitive(u: float, head: float) -> float:
    # S = 3 (1 - z)^2 with 1 - z = u^2 - (H - 1).
    d = head - 1.0
    return 6.0 * (u**5 / 5.0 - 2.0 * d * u**3 / 3.0 + d**2 * u)


def _sphere_primitive(u: float, head: float) -> float:
    # S = 6 z (1 - z) with z = H - u^2.
    d = head - 1.0
    return 12.0 * (-head * d * u + (head + d) * u**3 / 3.0 - u**5 / 5.0)


SHAPES = {
    "box": (_box, _box_primitive),
    "cone_point_down": (_cone_point_down, _cone_point_down_primitive),
    "cone_point_up": (_cone_point_up, _cone_point_up_primitive),
    "sphere": (_sphere, _sphere_primitive),
}


def _exact_head(shape: str, head: float) -> float:
    """``(V / integral of S dz / sqrt(H - z))^2`` over the part that fills."""
    volume_below, primitive = SHAPES[shape]
    reached = min(1.0, head)
    integral = primitive(math.sqrt(head), head) - primitive(math.sqrt(head - reached), head)
    return (volume_below(reached) / integral) ** 2


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("head", [0.5, 1.02, 1.1, 1.5, 3.0])
def test_the_primitives_match_a_numerical_integral(shape: str, head: float) -> None:
    # A check of the oracle itself, without the rule: the midpoint rule in u.
    volume_below, primitive = SHAPES[shape]
    low, high = math.sqrt(head - min(1.0, head)), math.sqrt(head)
    steps = 2000
    width = (high - low) / steps
    total = 0.0
    for k in range(steps):
        z = head - (low + (k + 0.5) * width) ** 2
        section = (volume_below(z + 1e-6) - volume_below(z - 1e-6)) / 2e-6
        total += 2.0 * section * width
    assert total == pytest.approx(primitive(high, head) - primitive(low, head), rel=1e-6)


@pytest.mark.parametrize("head", [0.25, 0.9, 1.0, 1.02, 1.1, 2.0, 100.0])
@pytest.mark.parametrize("count", [1, 7])
def test_a_box_is_exact_with_any_number_of_layers(head: float, count: int) -> None:
    levels, volumes = _layers(_box, count)
    assert _head(head, levels, volumes).effective_head_m == pytest.approx(
        _exact_head("box", head), rel=1e-13
    )


@pytest.mark.parametrize(
    ("head", "tolerance"),
    [(0.5, 6e-4), (0.75, 6e-4), (1.0, 6e-4), (1.02, 2e-5), (1.1, 2e-5), (1.5, 2e-5), (3.0, 2e-5)],
)
@pytest.mark.parametrize("shape", ["cone_point_down", "cone_point_up", "sphere"])
def test_other_shapes_at_the_default_number_of_layers(
    shape: str, head: float, tolerance: float
) -> None:
    # The error the docstring of mrfoundry.analysis.fill_profile states for the default.
    levels, volumes = _layers(SHAPES[shape][0], DEFAULT_LAYERS)
    assert _head(head, levels, volumes).effective_head_m == pytest.approx(
        _exact_head(shape, head), rel=tolerance
    )


@pytest.mark.parametrize("shape", ["cone_point_down", "cone_point_up", "sphere"])
def test_the_error_falls_with_the_square_of_the_number_of_layers(shape: str) -> None:
    exact = _exact_head(shape, 1.5)
    errors = [
        abs(_head(1.5, *_layers(SHAPES[shape][0], count)).effective_head_m / exact - 1.0)
        for count in (50, 100, 200)
    ]
    for coarse, fine in itertools.pairwise(errors):
        assert coarse / fine == pytest.approx(4.0, rel=0.05)


def test_the_literature_formula_errs_in_both_directions() -> None:
    # Issue #1693: a choke sized with G1 is too small for a cone point down, and too large
    # for a cone point up. The fill time goes with the square root of the head ratio.
    head = 1.1
    literature = effective_head_m(head, casting_height_above_gate_m=1.0, casting_height_m=1.0).value
    times = {
        shape: 10.0
        * math.sqrt(
            literature / _head(head, *_layers(SHAPES[shape][0], DEFAULT_LAYERS)).effective_head_m
        )
        for shape in SHAPES
    }
    assert times["box"] == pytest.approx(11.35, abs=0.005)
    assert times["sphere"] == pytest.approx(10.695, abs=0.005)
    assert times["cone_point_up"] == pytest.approx(8.63, abs=0.005)
    assert times["cone_point_down"] == pytest.approx(14.72, abs=0.01)


# ---------------------------------------------------------------------------
# Gate level
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("top_m", [0.0, -0.05])
def test_a_casting_at_or_below_the_gate_level_fills_at_the_full_head(top_m: float) -> None:
    result = effective_head_from_fill_profile(
        0.3, levels_above_gate_m=[top_m - 0.2, top_m - 0.1, top_m], cumulative_volumes_m3=[0, 1, 5]
    )
    literature = effective_head_m(0.3, casting_height_above_gate_m=0.0, casting_height_m=0.2)

    assert result.value.effective_head_m == literature.value == 0.3
    assert result.value.filled_volume_fraction == 1.0
    assert result.value.level_reached_above_gate_m == top_m
    assert result.value.peak_to_mean_flow_ratio == 1.0
    assert result.unit == "m"
    assert not result.warnings
    assert not result.source_keys


@pytest.mark.parametrize("above", [0.05, 0.1, 0.35])
def test_a_box_across_the_gate_level_matches_the_integral(above: float) -> None:
    # C / sqrt(H_eff) = (C - P) / sqrt(H) + 2 (sqrt(H) - sqrt(H - P)), with one layer.
    head, height = 0.4, 0.35
    value = _head(head, [above - height, above], [0.0, 0.014])

    expected = (height - above) / math.sqrt(head) + 2.0 * (
        math.sqrt(head) - math.sqrt(head - above)
    )
    assert value.effective_head_m == pytest.approx((height / expected) ** 2, rel=1e-13)
    assert value.peak_to_mean_flow_ratio == pytest.approx(
        math.sqrt(head / value.effective_head_m), rel=1e-13
    )


def test_a_casting_wholly_above_the_gate_level() -> None:
    # From 0.1 m to 0.3 m above the gate, H = 0.4 m: sqrt(H_eff) is the mean of the roots of
    # the heads 0.3 m and 0.1 m, and the flow is largest at the bottom, at the head 0.3 m.
    value = _head(0.4, [0.1, 0.3], [0.0, 0.002])

    assert math.sqrt(value.effective_head_m) == pytest.approx(
        (math.sqrt(0.3) + math.sqrt(0.1)) / 2.0, rel=1e-13
    )
    assert value.peak_to_mean_flow_ratio == pytest.approx(
        math.sqrt(0.3 / value.effective_head_m), rel=1e-13
    )


@pytest.mark.parametrize("head", [0.12, 0.2, 0.25])
def test_the_caller_need_not_add_the_gate_and_the_metal_level(head: float) -> None:
    # Constant cross-sections of 1 m2 below 0.1 m and 3 m2 above it.
    plain = _head(head, [-0.1, 0.1, 0.2], [0.0, 0.2, 0.5])
    cut = _head(
        head,
        sorted({-0.1, 0.0, 0.1, min(head, 0.2), 0.2}),
        [0.2 * k for k in (0, 0.5, 1)] + ([0.2 + 3.0 * (head - 0.1)] if head < 0.2 else []) + [0.5],
    )
    assert plain.effective_head_m == pytest.approx(cut.effective_head_m, rel=1e-13)
    assert plain.filled_volume_fraction == pytest.approx(cut.filled_volume_fraction, rel=1e-13)
    assert plain.peak_to_mean_flow_ratio == pytest.approx(cut.peak_to_mean_flow_ratio, rel=1e-13)


def test_layers_without_volume_take_no_time_and_do_not_set_the_top_or_the_bottom() -> None:
    # Two bodies with a gap, and empty layers below and above them.
    result = effective_head_from_fill_profile(
        0.25,
        levels_above_gate_m=[-0.3, -0.1, 0.0, 0.1, 0.2, 0.4],
        cumulative_volumes_m3=[0.0, 0.0, 0.001, 0.001, 0.002, 0.002],
    )
    # Half the volume at the full head, half between the heads 0.15 m and 0.05 m.
    expected = 0.5 / math.sqrt(0.25) + 0.5 * 2.0 / (math.sqrt(0.15) + math.sqrt(0.05))
    assert result.value.effective_head_m == pytest.approx(expected**-2, rel=1e-13)
    assert result.value.level_reached_above_gate_m == 0.2
    assert not result.warnings


# ---------------------------------------------------------------------------
# Low metal level
# ---------------------------------------------------------------------------


def test_a_metal_level_below_the_top_gives_the_part_that_fills_and_a_warning() -> None:
    result = effective_head_from_fill_profile(
        0.1, levels_above_gate_m=[0.0, 0.4], cumulative_volumes_m3=[0.0, 0.008]
    )
    # The box fills to a quarter; with the metal level at its own top H_eff is H / 4.
    assert result.value.filled_volume_fraction == pytest.approx(0.25, rel=1e-13)
    assert result.value.level_reached_above_gate_m == 0.1
    assert result.value.effective_head_m == pytest.approx(0.025, rel=1e-13)
    assert result.value.peak_to_mean_flow_ratio == pytest.approx(2.0, rel=1e-13)
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == HEAD_QUANTITY
    assert warning.value == 0.1
    assert warning.valid_range == ValidityRange(min=0.4, max=math.inf, unit="m")
    assert f"fills is {result.value.filled_volume_fraction}" in warning.message


def test_the_numbers_of_the_warning_are_rounded_but_differ_where_they_do() -> None:
    # Issue #2990: "0.07000000074505806 m" and "0.7999999955296517".
    def message(head_m: float, top_m: float) -> str:
        result = effective_head_from_fill_profile(
            head_m, levels_above_gate_m=[-0.03, top_m], cumulative_volumes_m3=[0.0, 0.001]
        )
        (warning,) = result.warnings
        assert warning.value == head_m
        return warning.message

    text = message(0.05, 0.07000000074505806)
    assert "H = 0.05 m is below the top of the casting, 0.07 m above" in text
    assert "volume that fills is 0.8, and" in text
    text = message(0.07, 0.07000000074505806)
    assert "H = 0.07 m is below the top of the casting, 0.070000001 m above" in text
    share = re.search(r"volume that fills is (\S+), and", text)
    assert share is not None
    assert 0.99 < float(share[1]) < 1.0

    with pytest.raises(ValueError, match=r"H = 0\.05 m does not reach .* 0\.07 m above the gate"):
        effective_head_from_fill_profile(
            0.05, levels_above_gate_m=[0.07000000074505806, 0.1], cumulative_volumes_m3=[0.0, 0.001]
        )


def test_a_metal_level_at_the_top_fills_the_casting() -> None:
    result = effective_head_from_fill_profile(
        0.2, levels_above_gate_m=[0.0, 0.2], cumulative_volumes_m3=[0.0, 0.008]
    )
    assert result.value.filled_volume_fraction == 1.0
    assert result.value.effective_head_m == pytest.approx(0.05, rel=1e-13)
    assert not result.warnings


@given(profiles())
def test_a_casting_that_fills_has_the_share_one_exactly(
    profile: tuple[float, list[float], list[float]],
) -> None:
    _, levels, volumes = profile
    result = effective_head_from_fill_profile(
        max(levels[-1], 0.0) + 0.1, levels_above_gate_m=levels, cumulative_volumes_m3=volumes
    )
    assert result.value.filled_volume_fraction == 1.0
    assert not result.warnings


def test_a_metal_level_just_below_the_top_still_warns() -> None:
    head = math.nextafter(0.2, 0.0)
    result = effective_head_from_fill_profile(
        head, levels_above_gate_m=[0.0, 0.2], cumulative_volumes_m3=[0.0, 0.008]
    )
    assert [warning.quantity for warning in result.warnings] == [HEAD_QUANTITY]
    assert result.value.level_reached_above_gate_m == head


@pytest.mark.parametrize("head", [0.05, 0.1])
def test_a_metal_level_that_does_not_reach_the_casting_is_an_error(head: float) -> None:
    # The profile starts at 0 m, but the casting only at 0.1 m.
    with pytest.raises(ValueError, match="no metal reaches the casting"):
        _head(head, [0.0, 0.1, 0.3], [0.0, 0.0, 0.001])


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------


@given(profiles())
def test_the_result_stays_in_its_bounds(profile: tuple[float, list[float], list[float]]) -> None:
    head, levels, volumes = profile
    value = _head(head, levels, volumes)
    assert 0.0 < value.effective_head_m <= head
    assert 0.0 < value.filled_volume_fraction <= 1.0
    assert (
        1.0
        <= value.peak_to_mean_flow_ratio
        <= math.sqrt(head / value.effective_head_m) * (1.0 + 1e-12)
    )
    assert value.level_reached_above_gate_m <= head


@given(profiles(), st.floats(1e-3, 1e3), st.floats(1e-6, 1e6))
def test_the_result_scales_with_the_length_and_not_with_the_volume(
    profile: tuple[float, list[float], list[float]], length: float, volume: float
) -> None:
    head, levels, volumes = profile
    value = _head(head, levels, volumes)
    scaled = _head(head * length, [z * length for z in levels], [v * volume for v in volumes])
    assert scaled.effective_head_m == pytest.approx(length * value.effective_head_m, rel=1e-6)
    assert scaled.filled_volume_fraction == pytest.approx(value.filled_volume_fraction, rel=1e-6)


# ---------------------------------------------------------------------------
# Input checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("levels", "volumes", "message"),
    [
        ([0.0, 0.2, 0.1], [0.0, 1.0, 2.0], r"must increase, but levels_above_gate_m\[2\]"),
        ([0.0, 0.1, 0.1], [0.0, 1.0, 2.0], "must increase"),
        (
            [0.0, 0.1, 0.2],
            [0.0, 2.0, 1.0],
            r"must not decrease, but cumulative_volumes_m3\[2\] = 1\.0",
        ),
        ([0.0, 0.1, 0.2], [0.0, -1.0, 1.0], "must not be negative"),
        ([0.0, 0.1], [0.5, 1.0], "must be 0"),
        ([0.0, 0.1], [0.0, 0.0], "has no volume"),
        ([0.0, 0.1, 0.2], [0.0, 1.0], "2 values for 3 levels"),
        ([0.0], [0.0], f"fewer than {MIN_LEVELS}"),
        ([], [], f"fewer than {MIN_LEVELS}"),
        ([0.0, math.nan], [0.0, 1.0], "not a finite number"),
        ([0.0, math.inf], [0.0, 1.0], "not a finite number"),
        ([0.0, 0.1], [0.0, math.nan], "not a finite number"),
        ([0.0, 0.1], [0.0, math.inf], "not a finite number"),
        ([0.0, 5e-324], [0.0, 1.0], "subnormal"),
        ([0.0, 0.1], [0.0, 5e-324], "subnormal"),
        # Two normal levels, 1e-309 m apart; the error names the upper one.
        ([3e-308, 3.1e-308], [0.0, 1.0], r"the layer below levels_above_gate_m\[1\]"),
        ([-sys.float_info.max, sys.float_info.max], [0.0, 1.0], "floating-point range"),
    ],
)
def test_an_invalid_profile_is_a_value_error(
    levels: list[float], volumes: list[float], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _head(0.3, levels, volumes)


@pytest.mark.parametrize("head", [0.0, -0.1, math.nan, math.inf, 5e-324])
def test_an_invalid_head_is_a_value_error(head: float) -> None:
    with pytest.raises(ValueError, match="head_m"):
        _head(head, [0.0, 0.1], [0.0, 1.0])


@pytest.mark.parametrize("bad", [True, "0.1", None, 1j])
def test_a_value_that_is_not_a_number_is_a_type_error(bad: object) -> None:
    with pytest.raises(TypeError, match=r"levels_above_gate_m\[1\] must be a number"):
        _head(0.3, [0.0, bad], [0.0, 1.0])  # type: ignore[list-item]
    with pytest.raises(TypeError, match=r"cumulative_volumes_m3\[1\] must be a number"):
        _head(0.3, [0.0, 0.1], [0.0, bad])  # type: ignore[list-item]
    with pytest.raises(TypeError, match="head_m must be a number"):
        _head(bad, [0.0, 0.1], [0.0, 1.0])  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["01", b"01", bytearray(b"01")])
def test_a_string_or_binary_sequence_is_a_type_error(bad: object) -> None:
    with pytest.raises(TypeError, match="levels_above_gate_m must be a sequence of numbers"):
        _head(0.3, bad, [0.0, 1.0])  # type: ignore[arg-type]


def test_the_number_of_levels_is_limited() -> None:
    levels, volumes = _layers(_box, MAX_COUNT - 1)
    assert len(levels) == MAX_COUNT
    assert _head(2.0, levels, volumes).effective_head_m > 0.0

    levels, volumes = _layers(_box, MAX_COUNT)
    with pytest.raises(ValueError, match=f"more than {MAX_COUNT} values"):
        _head(2.0, levels, volumes)


def test_other_number_types_and_sequences_are_accepted() -> None:
    expected = _head(0.5, [0.0, 0.25], [0.0, 2.0])
    result = effective_head_from_fill_profile(
        Fraction(1, 2),  # type: ignore[arg-type]
        levels_above_gate_m=np.array([0.0, 0.25], dtype=np.float32),  # type: ignore[arg-type]
        cumulative_volumes_m3=(0, 2),
    )
    assert result.value == expected
    assert type(result.value.effective_head_m) is float
