"""Tests of the calibration statistics for ``mu`` and ``s`` (ADR 0017 section 6).

All pours are fictitious (rule 7 in AGENTS.md). The forward formulas are written out here
rather than imported from ``mrfoundry.rules``, which ``mrf-analysis`` does not depend on.
"""

from __future__ import annotations

import math
import sys
from typing import get_args

import pytest

from mrfoundry.analysis.calibration import (
    LOSS_COEFFICIENT_BOUNDS,
    LOSS_COEFFICIENT_QUANTITY,
    MIN_SAMPLE_COUNT,
    POUR_TIME_COEFFICIENT_UNIT,
    ExcludedPour,
    InputDomain,
    calibrate_loss_coefficient,
    calibrate_pour_time_coefficient,
    summarize_sample,
)
from mrfoundry.core.profile import (
    INPUT_QUANTITIES,
    SQRT_MASS_COEFFICIENT_UNIT,
    EffectiveHeadMethod,
    MassBasis,
)
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import ValidityRange, WarningCode

GRAVITY_M_PER_S2 = 10.0
"""Fictitious acceleration of the round trips; any positive value inverts exactly."""

DENSITY_KG_PER_M3 = 7000.0
"""Fictitious liquid density of the round trips."""

CHOKE_AREA_M2 = 1.0e-3
"""Fictitious choke area of the round trips."""


def _pour_time_s(mass_kg: float, *, coefficient_s_per_sqrt_kg: float) -> float:
    """Square-root pour time form ``t = s * sqrt(m)``."""
    return coefficient_s_per_sqrt_kg * math.sqrt(mass_kg)


def _choke_pour_time_s(mass_kg: float, *, loss_coefficient: float, head_m: float) -> float:
    """Choke formula solved for the time: ``t = m / (rho * mu * A * sqrt(2 g H_eff))``."""
    speed_m_per_s = math.sqrt(2.0 * GRAVITY_M_PER_S2 * head_m)
    return mass_kg / (DENSITY_KG_PER_M3 * loss_coefficient * CHOKE_AREA_M2 * speed_m_per_s)


def _loss_coefficient(mass_kg: float, *, pour_time_s: float, head_m: float) -> float:
    """Choke formula solved for ``mu``, as the per-pour inversion does it."""
    speed_m_per_s = math.sqrt(2.0 * GRAVITY_M_PER_S2 * head_m)
    return mass_kg / (DENSITY_KG_PER_M3 * CHOKE_AREA_M2 * pour_time_s * speed_m_per_s)


# ---------------------------------------------------------------------------
# summarize_sample
# ---------------------------------------------------------------------------


def test_the_summary_matches_hand_computed_values() -> None:
    # Mean 0.8; deviations 0, 0.1, -0.1; sample variance 0.02 / 2 = 0.01.
    summary = summarize_sample([0.8, 0.9, 0.7], name="mu")
    assert summary.count == 3
    assert summary.mean == pytest.approx(0.8, rel=1e-15)
    assert summary.sample_std == pytest.approx(0.1, rel=1e-14)
    assert (summary.min, summary.max) == (0.7, 0.9)


def test_the_summary_of_equal_values_has_no_spread() -> None:
    summary = summarize_sample([2.5, 2.5], name="s")
    assert (summary.count, summary.mean, summary.sample_std) == (2, 2.5, 0.0)


@pytest.mark.parametrize("values", [[], [0.5]])
def test_the_summary_needs_two_values(values: list[float]) -> None:
    assert MIN_SAMPLE_COUNT == 2
    with pytest.raises(ValueError, match="at least 2"):
        summarize_sample(values, name="mu")


@pytest.mark.parametrize("buffer", [bytearray(b"\x05\x06\x07"), memoryview(b"\x05\x06\x07")])
def test_byte_buffers_are_not_sequences_of_numbers(buffer: bytearray | memoryview) -> None:
    # Issue #1610: a byte buffer was read as its bytes (a mean of 6.0 for b"\x05\x06\x07").
    with pytest.raises(TypeError, match="x must be a sequence of numbers"):
        summarize_sample(buffer, name="x")
    with pytest.raises(TypeError, match="poured_masses_kg must be a sequence of numbers"):
        calibrate_loss_coefficient(
            [0.5, 0.6, 0.7],
            poured_masses_kg=buffer,
            effective_heads_m=[0.1, 0.2, 0.3],
        )


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 0.0, -0.5])
def test_the_summary_rejects_non_finite_and_non_positive_values(bad: float) -> None:
    with pytest.raises(ValueError, match=r"mu\[1\]"):
        summarize_sample([0.5, bad, 0.6], name="mu")


def test_the_summary_rejects_non_numbers() -> None:
    with pytest.raises(TypeError):
        summarize_sample([0.5, True, 0.6], name="mu")
    with pytest.raises(TypeError):
        summarize_sample("0.5", name="mu")  # type: ignore[arg-type]


def test_the_summary_does_not_overflow_near_the_float_limit() -> None:
    summary = summarize_sample([1.0e308, 1.7e308], name="x")
    assert summary.mean == pytest.approx(1.35e308)
    assert math.isfinite(summary.sample_std)


# ---------------------------------------------------------------------------
# calibrate_pour_time_coefficient
# ---------------------------------------------------------------------------


def test_the_noise_free_round_trip_returns_the_pour_time_coefficient() -> None:
    coefficient_s_per_sqrt_kg = 2.5
    masses_kg = [16.0, 64.0, 100.0, 400.0]
    times_s = [
        _pour_time_s(m, coefficient_s_per_sqrt_kg=coefficient_s_per_sqrt_kg) for m in masses_kg
    ]
    assert times_s == [10.0, 20.0, 25.0, 50.0]

    result = calibrate_pour_time_coefficient(
        times_s, masses_kg=masses_kg, mass_basis="casting", effective_heads_m=[0.3, 0.25, 0.4, 0.5]
    )

    assert result.unit == POUR_TIME_COEFFICIENT_UNIT == "s/kg^0.5"
    assert is_si_unit(result.unit)
    assert not result.warnings
    assert result.source_keys == ()
    calibration = result.value
    # sum(t * sqrt(m)) / sum(m) = (40 + 160 + 250 + 1000) / 580 = 2.5
    assert calibration.coefficient_s_per_sqrt_kg == pytest.approx(2.5, rel=1e-15)
    assert calibration.spread.count == 4
    assert calibration.spread.mean == pytest.approx(2.5, rel=1e-15)
    assert calibration.spread.sample_std == pytest.approx(0.0, abs=1e-15)
    assert calibration.mass_basis == "casting"
    domain = calibration.input_domain
    assert (domain.mass_kg.min, domain.mass_kg.max, domain.mass_kg.unit) == (16.0, 400.0, "kg")
    assert domain.h_eff_m is not None
    assert (domain.h_eff_m.min, domain.h_eff_m.max) == (0.25, 0.5)
    assert domain.h_eff_m.unit == "m"


def test_the_noisy_fit_matches_hand_computed_values() -> None:
    masses_kg = [4.0, 16.0, 36.0]
    times_s = [5.0, 9.0, 16.0]

    result = calibrate_pour_time_coefficient(times_s, masses_kg=masses_kg, mass_basis="casting")

    calibration = result.value
    # sum(t * sqrt(m)) = 5 * 2 + 9 * 4 + 16 * 6 = 142; sum(m) = 56; s = 142 / 56 = 71 / 28.
    assert calibration.coefficient_s_per_sqrt_kg == pytest.approx(71.0 / 28.0, rel=1e-15)
    # s_i = 5/2, 9/4, 16/6; mean 89/36; deviations 1/36, -8/36, 7/36;
    # sample variance (1 + 64 + 49) / 1296 / 2 = 57 / 1296.
    spread = calibration.spread
    assert spread.count == 3
    assert spread.mean == pytest.approx(89.0 / 36.0, rel=1e-15)
    assert spread.sample_std == pytest.approx(math.sqrt(57.0) / 36.0, rel=1e-14)
    assert spread.min == 2.25
    assert spread.max == pytest.approx(8.0 / 3.0, rel=1e-15)
    assert calibration.input_domain.h_eff_m is None


def test_the_fit_minimizes_the_squared_residuals() -> None:
    masses_kg = [4.0, 16.0, 36.0]
    times_s = [5.0, 9.0, 16.0]
    fitted = calibrate_pour_time_coefficient(
        times_s, masses_kg=masses_kg, mass_basis="casting"
    ).value.coefficient_s_per_sqrt_kg

    def residual(coefficient: float) -> float:
        return sum(
            (t - coefficient * math.sqrt(m)) ** 2 for t, m in zip(times_s, masses_kg, strict=True)
        )

    step = 1e-3
    assert residual(fitted) < residual(fitted + step)
    assert residual(fitted) < residual(fitted - step)


def test_the_noisy_round_trip_stays_near_the_true_coefficient() -> None:
    coefficient_s_per_sqrt_kg = 3.0
    masses_kg = [9.0, 25.0, 49.0, 81.0, 121.0]
    relative_noise = [0.02, -0.01, 0.0, 0.01, -0.02]
    times_s = [
        _pour_time_s(m, coefficient_s_per_sqrt_kg=coefficient_s_per_sqrt_kg) * (1.0 + noise)
        for m, noise in zip(masses_kg, relative_noise, strict=True)
    ]

    calibration = calibrate_pour_time_coefficient(
        times_s, masses_kg=masses_kg, mass_basis="casting"
    ).value

    # The fit is a mass-weighted mean of s_i, so it lies within their span.
    assert calibration.spread.min <= calibration.coefficient_s_per_sqrt_kg
    assert calibration.coefficient_s_per_sqrt_kg <= calibration.spread.max
    # sum(m * (1 + e)) / sum(m) - 1 = (0.18 - 0.25 + 0 + 0.81 - 2.42) / 285
    expected = coefficient_s_per_sqrt_kg * (1.0 + (0.18 - 0.25 + 0.81 - 2.42) / 285.0)
    assert calibration.coefficient_s_per_sqrt_kg == pytest.approx(expected, rel=1e-14)
    assert calibration.spread.min == pytest.approx(3.0 * 0.98, rel=1e-15)
    assert calibration.spread.max == pytest.approx(3.0 * 1.02, rel=1e-15)


def test_the_fit_states_its_mass_basis() -> None:
    calibration = calibrate_pour_time_coefficient(
        [5.0, 9.0], masses_kg=[4.0, 16.0], mass_basis="gross_poured"
    ).value
    assert calibration.mass_basis == "gross_poured"


def test_the_fit_rejects_an_unknown_mass_basis() -> None:
    with pytest.raises(ValueError, match="mass_basis 'net' is not one of"):
        calibrate_pour_time_coefficient(
            [5.0, 9.0],
            masses_kg=[4.0, 16.0],
            mass_basis="net",  # type: ignore[arg-type]
        )


def test_the_unit_and_input_domain_match_the_profile_format() -> None:
    assert POUR_TIME_COEFFICIENT_UNIT == SQRT_MASS_COEFFICIENT_UNIT
    # Every InputDomain field is an input_domain quantity of a profile entry.
    assert set(InputDomain.model_fields) <= set(INPUT_QUANTITIES)
    domain = calibrate_pour_time_coefficient(
        [5.0, 9.0], masses_kg=[4.0, 16.0], mass_basis="casting", effective_heads_m=[0.1, 0.2]
    ).value.input_domain
    for name in InputDomain.model_fields:
        span = getattr(domain, name)
        assert span is not None
        assert span.unit == INPUT_QUANTITIES[name]


def test_the_pour_time_fit_needs_two_pours() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        calibrate_pour_time_coefficient([10.0], masses_kg=[16.0], mass_basis="casting")


def test_the_pour_time_fit_needs_one_value_per_pour() -> None:
    with pytest.raises(ValueError, match="masses_kg has 1 values"):
        calibrate_pour_time_coefficient([10.0, 20.0], masses_kg=[16.0], mass_basis="casting")
    with pytest.raises(ValueError, match="effective_heads_m has 3 values"):
        calibrate_pour_time_coefficient(
            [10.0, 20.0],
            masses_kg=[16.0, 64.0],
            mass_basis="casting",
            effective_heads_m=[0.1, 0.2, 0.3],
        )


@pytest.mark.parametrize("bad", [math.nan, math.inf, 0.0, -1.0])
@pytest.mark.parametrize("argument", ["times", "masses", "heads"])
def test_the_pour_time_fit_rejects_non_finite_and_non_positive_inputs(
    bad: float, argument: str
) -> None:
    values = {"times": [10.0, 20.0], "masses": [16.0, 64.0], "heads": [0.2, 0.3]}
    values[argument] = [values[argument][0], bad]
    with pytest.raises(ValueError, match=r"\[1\]"):
        calibrate_pour_time_coefficient(
            values["times"],
            masses_kg=values["masses"],
            mass_basis="casting",
            effective_heads_m=values["heads"],
        )


@pytest.mark.parametrize(
    ("times_s", "masses_kg"),
    [
        ([1.0e300, 1.0e300], [1.0e-300, 1.0e-300]),  # s_i overflows
        ([1.0e308, 1.0e308], [1.0e300, 1.0e300]),  # t_i * sqrt(m_i) overflows
    ],
)
def test_the_pour_time_fit_rejects_values_beyond_the_float_range(
    times_s: list[float], masses_kg: list[float]
) -> None:
    with pytest.raises(ValueError, match="floating-point range"):
        calibrate_pour_time_coefficient(times_s, masses_kg=masses_kg, mass_basis="casting")


# ---------------------------------------------------------------------------
# calibrate_loss_coefficient
# ---------------------------------------------------------------------------


def test_the_loss_coefficient_round_trips_through_the_choke_formula() -> None:
    loss_coefficient = 0.45
    masses_kg = [120.0, 250.0, 400.0, 900.0]
    heads_m = [0.2, 0.3, 0.35, 0.5]
    times_s = [
        _choke_pour_time_s(m, loss_coefficient=loss_coefficient, head_m=h)
        for m, h in zip(masses_kg, heads_m, strict=True)
    ]
    mus = [
        _loss_coefficient(m, pour_time_s=t, head_m=h)
        for m, t, h in zip(masses_kg, times_s, heads_m, strict=True)
    ]

    result = calibrate_loss_coefficient(mus, poured_masses_kg=masses_kg, effective_heads_m=heads_m)

    assert result.unit == "1"
    assert not result.warnings
    assert result.source_keys == ()
    calibration = result.value
    assert calibration.loss_coefficient == pytest.approx(loss_coefficient, rel=1e-14)
    assert calibration.spread.count == 4
    assert calibration.spread.sample_std == pytest.approx(0.0, abs=1e-14)
    assert calibration.excluded == ()
    domain = calibration.input_domain
    assert (domain.mass_kg.min, domain.mass_kg.max) == (120.0, 900.0)
    assert domain.h_eff_m is not None
    assert (domain.h_eff_m.min, domain.h_eff_m.max) == (0.2, 0.5)


def test_pours_outside_the_bounds_are_excluded_and_listed_with_a_warning() -> None:
    mus = [0.8, 1.2, 0.9, 0.0, 0.7, -0.1]
    masses_kg = [100.0, 5.0, 200.0, 6.0, 300.0, 7.0]
    heads_m = [0.3, 0.05, 0.4, 0.06, 0.2, 0.07]

    result = calibrate_loss_coefficient(mus, poured_masses_kg=masses_kg, effective_heads_m=heads_m)

    calibration = result.value
    assert calibration.excluded == (
        ExcludedPour(index=1, loss_coefficient=1.2),
        ExcludedPour(index=3, loss_coefficient=0.0),
        ExcludedPour(index=5, loss_coefficient=-0.1),
    )
    assert [w.code for w in result.warnings] == [WarningCode.OUT_OF_RANGE] * 3
    assert [w.value for w in result.warnings] == [1.2, 0.0, -0.1]
    # mu_i > 1 lies outside the closed bounds [0, 1]; mu_i <= 0 lies inside them, so its
    # warning reports the normal range [smallest normal float, 1] it lies outside.
    normal_range = ValidityRange(min=sys.float_info.min, max=1.0, unit="1")
    expected_ranges = (LOSS_COEFFICIENT_BOUNDS, normal_range, normal_range)
    for warning, index, expected_range in zip(
        result.warnings, (1, 3, 5), expected_ranges, strict=True
    ):
        assert warning.quantity == LOSS_COEFFICIENT_QUANTITY
        assert warning.valid_range == expected_range
        assert warning.value is not None
        assert not warning.valid_range.contains(warning.value)
        assert f"pour {index}" in warning.message
        assert "excluded" in warning.message
    # Mean, spread and input domain use only the kept pours 0, 2 and 4.
    assert calibration.loss_coefficient == pytest.approx(0.8, rel=1e-15)
    assert calibration.spread.count == 3
    assert calibration.spread.sample_std == pytest.approx(0.1, rel=1e-14)
    assert (calibration.spread.min, calibration.spread.max) == (0.7, 0.9)
    domain = calibration.input_domain
    assert (domain.mass_kg.min, domain.mass_kg.max) == (100.0, 300.0)
    assert domain.h_eff_m is not None
    assert (domain.h_eff_m.min, domain.h_eff_m.max) == (0.2, 0.4)


@pytest.mark.parametrize("mu", [0.0, -0.0, -0.1])
def test_the_warning_of_a_non_positive_loss_coefficient_has_a_range_without_it(
    mu: float,
) -> None:
    # The closed ValidityRange [0, 1] cannot express the open lower bound of mu, so the
    # warning for mu_i <= 0 carries the normal range [smallest normal float, 1], which
    # does not contain its value; the message states the actual bounds (0, 1].
    result = calibrate_loss_coefficient(
        [mu, 0.5, 0.6], poured_masses_kg=[1.0, 2.0, 3.0], effective_heads_m=[0.1, 0.2, 0.3]
    )
    (warning,) = result.warnings
    assert warning.value == mu
    assert warning.valid_range == ValidityRange(min=sys.float_info.min, max=1.0, unit="1")
    assert not warning.valid_range.contains(warning.value)
    assert "outside (0.0, 1.0]" in warning.message


def test_no_excluded_pour_has_a_warning_range_that_contains_its_value() -> None:
    excluded_mus = [
        -sys.float_info.max,
        -1.0,
        -sys.float_info.min,
        -5e-324,
        -0.0,
        0.0,
        5e-324,
        sys.float_info.min / 2.0,
        math.nextafter(1.0, math.inf),
        2.0,
        sys.float_info.max,
    ]
    mus = [0.5, 0.6, *excluded_mus]
    count = len(mus)

    result = calibrate_loss_coefficient(
        mus, poured_masses_kg=[1.0] * count, effective_heads_m=[0.1] * count
    )

    assert len(result.value.excluded) == len(excluded_mus)
    assert len(result.warnings) == len(excluded_mus)
    for pour, warning in zip(result.value.excluded, result.warnings, strict=True):
        assert warning.value == pour.loss_coefficient
        assert warning.valid_range is not None
        assert not warning.valid_range.contains(warning.value), warning


@pytest.mark.parametrize("method", ["two_heights", "fill_profile"])
def test_the_loss_coefficient_records_the_effective_head_method_of_its_pours(
    method: EffectiveHeadMethod,
) -> None:
    # Issue #1696: mu belongs to the method of the effective head it was calibrated with.
    result = calibrate_loss_coefficient(
        [0.5, 0.6],
        poured_masses_kg=[1.0, 2.0],
        effective_heads_m=[0.1, 0.2],
        effective_head_methods=[method, method],
    )
    assert result.value.effective_head_method == method
    assert result.warnings == ()


def test_the_loss_coefficient_without_effective_head_methods_records_none() -> None:
    result = calibrate_loss_coefficient(
        [0.5, 0.6], poured_masses_kg=[1.0, 2.0], effective_heads_m=[0.1, 0.2]
    )
    assert result.value.effective_head_method is None
    assert result.warnings == ()


def test_mixed_effective_head_methods_give_a_warning() -> None:
    result = calibrate_loss_coefficient(
        [0.5, 0.6, 0.7],
        poured_masses_kg=[1.0, 2.0, 3.0],
        effective_heads_m=[0.1, 0.2, 0.3],
        effective_head_methods=["fill_profile", "two_heights", "fill_profile"],
    )
    # No pour is left out, and no single method is recorded.
    assert result.value.spread.count == 3
    assert result.value.effective_head_method is None
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == LOSS_COEFFICIENT_QUANTITY
    assert warning.message == (
        "the pours of loss_coefficient mix effective-head methods (fill_profile: 2 pour(s), "
        "two_heights: 1 pour(s)); a loss coefficient belongs to one method, so none is recorded"
    )


def test_pours_of_another_effective_head_method_may_mix_methods() -> None:
    result = calibrate_loss_coefficient(
        [0.5, 0.6],
        poured_masses_kg=[1.0, 2.0],
        effective_heads_m=[0.1, 0.2],
        effective_head_methods=["other", "other"],
    )
    assert result.value.effective_head_method == "other"
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert "'other', which does not say which method it is" in warning.message


def test_an_excluded_pour_does_not_mix_the_effective_head_methods() -> None:
    result = calibrate_loss_coefficient(
        [0.5, 1.5, 0.6],
        poured_masses_kg=[1.0, 2.0, 3.0],
        effective_heads_m=[0.1, 0.2, 0.3],
        effective_head_methods=["two_heights", "fill_profile", "two_heights"],
    )
    assert result.value.effective_head_method == "two_heights"
    (warning,) = result.warnings
    assert "excluded from the calibration" in warning.message


def test_the_effective_head_methods_are_checked() -> None:
    def calibrate(methods: object) -> None:
        calibrate_loss_coefficient(
            [0.5, 0.6],
            poured_masses_kg=[1.0, 2.0],
            effective_heads_m=[0.1, 0.2],
            effective_head_methods=methods,  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="effective_head_methods has 1 values"):
        calibrate(["two_heights"])
    for bad in ("drawing", None, 1, ["two_heights"]):
        with pytest.raises(ValueError, match=r"effective_head_methods\[1\] = .* is not one of"):
            calibrate(["two_heights", bad])
    for not_a_sequence in ("two_heights", {"two_heights"}, 5):
        with pytest.raises(TypeError, match="effective_head_methods must be a sequence"):
            calibrate(not_a_sequence)


def test_a_loss_coefficient_of_exactly_one_is_kept() -> None:
    result = calibrate_loss_coefficient(
        [1.0, 0.5], poured_masses_kg=[10.0, 20.0], effective_heads_m=[0.1, 0.2]
    )
    assert result.value.excluded == ()
    assert result.value.loss_coefficient == 0.75


def test_the_loss_coefficient_needs_two_kept_pours() -> None:
    with pytest.raises(ValueError, match="after excluding 2 pour"):
        calibrate_loss_coefficient(
            [0.5, 1.5, 0.0], poured_masses_kg=[1.0, 2.0, 3.0], effective_heads_m=[0.1, 0.2, 0.3]
        )
    with pytest.raises(ValueError, match="at least 2"):
        calibrate_loss_coefficient([0.5], poured_masses_kg=[1.0], effective_heads_m=[0.1])


def test_the_loss_coefficient_needs_one_value_per_pour() -> None:
    with pytest.raises(ValueError, match="poured_masses_kg has 1 values"):
        calibrate_loss_coefficient([0.5, 0.6], poured_masses_kg=[1.0], effective_heads_m=[0.1, 0.2])
    with pytest.raises(ValueError, match="effective_heads_m has 3 values"):
        calibrate_loss_coefficient(
            [0.5, 0.6], poured_masses_kg=[1.0, 2.0], effective_heads_m=[0.1, 0.2, 0.3]
        )


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_the_loss_coefficient_rejects_non_finite_values(bad: float) -> None:
    with pytest.raises(ValueError, match=r"loss_coefficients\[1\]"):
        calibrate_loss_coefficient(
            [0.5, bad, 0.6], poured_masses_kg=[1.0, 2.0, 3.0], effective_heads_m=[0.1, 0.2, 0.3]
        )


@pytest.mark.parametrize("bad", [math.nan, math.inf, 0.0, -1.0])
def test_the_loss_coefficient_rejects_non_finite_and_non_positive_masses_and_heads(
    bad: float,
) -> None:
    with pytest.raises(ValueError, match=r"poured_masses_kg\[0\]"):
        calibrate_loss_coefficient(
            [0.5, 0.6], poured_masses_kg=[bad, 2.0], effective_heads_m=[0.1, 0.2]
        )
    with pytest.raises(ValueError, match=r"effective_heads_m\[0\]"):
        calibrate_loss_coefficient(
            [0.5, 0.6], poured_masses_kg=[1.0, 2.0], effective_heads_m=[bad, 0.2]
        )


def test_the_loss_coefficient_rejects_non_numbers() -> None:
    with pytest.raises(TypeError):
        calibrate_loss_coefficient(
            [0.5, "0.6"],  # type: ignore[list-item]
            poured_masses_kg=[1.0, 2.0],
            effective_heads_m=[0.1, 0.2],
        )


# ---------------------------------------------------------------------------
# Subnormal values (issue #504)
# ---------------------------------------------------------------------------

SUBNORMALS = [
    math.ulp(0.0),  # the smallest subnormal float, 5e-324
    1e-310,
    math.nextafter(sys.float_info.min, 0.0),  # the largest subnormal float
]

NOT_SUBNORMAL = r"\[1\] = .* must be a normal float, not subnormal"


@pytest.mark.parametrize("subnormal", SUBNORMALS)
def test_the_summary_rejects_subnormal_values(subnormal: float) -> None:
    with pytest.raises(ValueError, match=f"mu{NOT_SUBNORMAL}"):
        summarize_sample([0.5, subnormal, 0.6], name="mu")


@pytest.mark.parametrize("subnormal", SUBNORMALS)
@pytest.mark.parametrize(
    ("argument", "name"),
    [("times", "pour_times_s"), ("masses", "masses_kg"), ("heads", "effective_heads_m")],
)
def test_the_pour_time_fit_rejects_subnormal_inputs(
    subnormal: float, argument: str, name: str
) -> None:
    values = {"times": [10.0, 20.0], "masses": [16.0, 64.0], "heads": [0.2, 0.3]}
    values[argument] = [values[argument][0], subnormal]
    with pytest.raises(ValueError, match=f"{name}{NOT_SUBNORMAL}"):
        calibrate_pour_time_coefficient(
            values["times"],
            masses_kg=values["masses"],
            mass_basis="casting",
            effective_heads_m=values["heads"],
        )


@pytest.mark.parametrize("subnormal", SUBNORMALS)
def test_the_loss_coefficient_rejects_subnormal_masses_and_heads(subnormal: float) -> None:
    with pytest.raises(ValueError, match=f"poured_masses_kg{NOT_SUBNORMAL}"):
        calibrate_loss_coefficient(
            [0.5, 0.6], poured_masses_kg=[1.0, subnormal], effective_heads_m=[0.1, 0.2]
        )
    with pytest.raises(ValueError, match=f"effective_heads_m{NOT_SUBNORMAL}"):
        calibrate_loss_coefficient(
            [0.5, 0.6], poured_masses_kg=[1.0, 2.0], effective_heads_m=[0.1, subnormal]
        )


@pytest.mark.parametrize("subnormal", SUBNORMALS)
def test_a_subnormal_loss_coefficient_is_excluded_like_a_non_positive_one(
    subnormal: float,
) -> None:
    result = calibrate_loss_coefficient(
        [0.4, subnormal, 0.6], poured_masses_kg=[1.0, 2.0, 3.0], effective_heads_m=[0.1, 0.2, 0.3]
    )
    calibration = result.value
    assert calibration.excluded == (ExcludedPour(index=1, loss_coefficient=subnormal),)
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == LOSS_COEFFICIENT_QUANTITY
    assert warning.value == subnormal
    # The warning's range must not contain the value it reports as out of range.
    assert warning.valid_range == ValidityRange(min=sys.float_info.min, max=1.0, unit="1")
    assert not warning.valid_range.contains(warning.value)
    assert "pour 1" in warning.message
    assert "subnormal" in warning.message
    assert "excluded" in warning.message
    assert calibration.loss_coefficient == pytest.approx(0.5, rel=1e-15)
    assert calibration.spread.count == 2
    assert (calibration.input_domain.mass_kg.min, calibration.input_domain.mass_kg.max) == (
        1.0,
        3.0,
    )


def test_only_subnormal_loss_coefficients_leave_no_pours() -> None:
    # The example of issue #504: the mean of these was the subnormal 1e-310.
    with pytest.raises(ValueError, match="after excluding 5 pour"):
        calibrate_loss_coefficient(
            [1e-310] * 5, poured_masses_kg=[1.0] * 5, effective_heads_m=[0.1] * 5
        )


def test_the_smallest_normal_loss_coefficient_is_kept() -> None:
    result = calibrate_loss_coefficient(
        [sys.float_info.min, sys.float_info.min],
        poured_masses_kg=[1.0, 2.0],
        effective_heads_m=[0.1, 0.2],
    )
    assert result.value.excluded == ()
    assert result.value.loss_coefficient == sys.float_info.min


def test_a_subnormal_spread_is_rejected() -> None:
    # Two normal values one float step apart: their sample standard deviation is a
    # subnormal float, which has lost precision (a zero spread is kept, see above).
    values = [sys.float_info.min, math.nextafter(sys.float_info.min, 1.0)]
    match = "sample_std = .* is outside the normal floating-point range"
    with pytest.raises(ValueError, match=match):
        summarize_sample(values, name="mu")
    with pytest.raises(ValueError, match=match):
        calibrate_loss_coefficient(
            values, poured_masses_kg=[1.0, 2.0], effective_heads_m=[0.1, 0.2]
        )


@pytest.mark.parametrize(
    ("name", "times_s", "masses_kg"),
    [
        # s_0 = 1e-300 / sqrt(1e20) = 1e-310.
        (r"pour_time_coefficient\[0\]", [1e-300, 10.0], [1e20, 16.0]),
        # t_0 sqrt(m_0) = 1e-300 * 1e-15 is subnormal; s_0 = 1e-285 and the sum are normal.
        (r"t_i \* sqrt\(m_i\)\[0\]", [1e-300, 10.0], [1e-30, 16.0]),
    ],
)
def test_the_pour_time_fit_rejects_subnormal_results(
    name: str, times_s: list[float], masses_kg: list[float]
) -> None:
    with pytest.raises(ValueError, match=f"{name} = .* is outside the normal floating-point range"):
        calibrate_pour_time_coefficient(times_s, masses_kg=masses_kg, mass_basis="casting")


# ---------------------------------------------------------------------------
# Round trip through the gating rules
# ---------------------------------------------------------------------------
# mrf-analysis does not depend on mrf-rules (the layers contract keeps them independent), so
# these tests run only where the workspace installs both, as the workflow will compose them.


def test_the_bounds_match_the_gating_rules() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")
    assert LOSS_COEFFICIENT_BOUNDS == gating.LOSS_COEFFICIENT_LIMITS
    assert LOSS_COEFFICIENT_QUANTITY == gating.LOSS_COEFFICIENT_QUANTITY


def test_the_mass_bases_match_the_gating_rules() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")
    assert set(get_args(MassBasis)) == {basis.value for basis in gating.MassBasis}


def test_the_calibration_round_trips_through_the_gating_rules() -> None:
    gating = pytest.importorskip("mrfoundry.rules.gating")
    loss_coefficient = 0.55
    coefficient_s_per_sqrt_kg = 2.2
    masses_kg = [150.0, 320.0, 610.0]
    heads_m = [0.25, 0.32, 0.41]
    times_s = [
        gating.pour_time_sqrt_mass_s(
            m,
            mass_basis="gross_poured",
            coefficient_s_per_sqrt_kg=coefficient_s_per_sqrt_kg,
            coefficient_mass_basis="gross_poured",
            coefficient_source_keys=(),
        ).value
        for m in masses_kg
    ]
    choke_areas_m2 = [
        gating.choke_area_m2(
            m,
            liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
            pour_time_s=t,
            effective_head_m=h,
            loss_coefficient=loss_coefficient,
            loss_coefficient_source_keys=(),
            gravity_m_per_s2=GRAVITY_M_PER_S2,
            gravity_source_keys=(),
            mold_class="sand",
        ).value
        for m, t, h in zip(masses_kg, times_s, heads_m, strict=True)
    ]
    mus = [
        gating.loss_coefficient_from_pour(
            m,
            liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
            choke_area_m2=a,
            pour_time_s=t,
            effective_head_m=h,
            gravity_m_per_s2=GRAVITY_M_PER_S2,
            gravity_source_keys=(),
        ).value
        for m, a, t, h in zip(masses_kg, choke_areas_m2, times_s, heads_m, strict=True)
    ]
    per_pour_s = [
        gating.pour_time_coefficient_from_pour(
            m, pour_time_s=t, mass_basis="gross_poured"
        ).value.coefficient_s_per_sqrt_kg
        for m, t in zip(masses_kg, times_s, strict=True)
    ]

    mu_calibration = calibrate_loss_coefficient(
        mus, poured_masses_kg=masses_kg, effective_heads_m=heads_m
    ).value
    s_calibration = calibrate_pour_time_coefficient(
        times_s, masses_kg=masses_kg, mass_basis="gross_poured", effective_heads_m=heads_m
    ).value

    assert mu_calibration.loss_coefficient == pytest.approx(loss_coefficient, rel=1e-14)
    assert s_calibration.coefficient_s_per_sqrt_kg == pytest.approx(
        coefficient_s_per_sqrt_kg, rel=1e-14
    )
    # The spread computed here equals the summary of the rules' own s_i.
    expected = summarize_sample(per_pour_s, name="s_i")
    assert s_calibration.spread.mean == pytest.approx(expected.mean, rel=1e-15)
    assert s_calibration.spread.min == pytest.approx(expected.min, rel=1e-15)
    assert s_calibration.spread.max == pytest.approx(expected.max, rel=1e-15)
