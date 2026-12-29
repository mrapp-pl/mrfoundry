"""Tests for mrfoundry.rules.gating: the gating system rules of ADR 0016.

Apart from the Erbul oracle, whose inputs and published result are named below, the masses,
densities, coefficients, ratios and limits are test inputs chosen for easy hand arithmetic,
not literature or foundry values. The source keys are made up and are not real references.
"""

import math
import re
import sys
from collections.abc import Callable, Generator, Iterator, Sequence
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.core.profile import SQRT_MASS_COEFFICIENT_UNIT
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.units import (
    cm2_to_m2,
    cm_to_m,
    format_significant,
    g_per_cm3_to_kg_per_m3,
    is_si_unit,
    m2_to_cm2,
)
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.rules import gating, sources
from mrfoundry.rules.gating import (
    CASTING_HEIGHT_ABOVE_GATE_QUANTITY,
    CHOKE_QUANTITY,
    FILTER_CAPACITY_QUANTITY,
    FILTER_POSITION_QUANTITY,
    FILTER_TO_CHOKE_RATIO_QUANTITY,
    GATING_RATIO_QUANTITY,
    GRAVITY_QUANTITY,
    HEAD_QUANTITY,
    HEAD_RATIO_QUANTITY,
    INGATE_VELOCITY_QUANTITY,
    LOSS_COEFFICIENT_QUANTITY,
    MAX_COUNT,
    MIN_HEAD_RATIO,
    MOLD_CLASS_QUANTITY,
    POUR_TIME_CHART_MASS_QUANTITY,
    POUR_TIME_CHART_QUANTITY,
    POUR_TIME_COEFFICIENT_QUANTITY,
    RISER_TOP_QUANTITY,
    RUNNER_TYPE_QUANTITY,
    VELOCITY_LIMIT_QUANTITY,
    VELOCITY_REDUCER_QUANTITY,
    FilterCriterion,
    FilterPosition,
    GatingAreas,
    GatingElement,
    GatingRatio,
    GatingType,
    IngateVelocities,
    MassBasis,
    MoldClass,
    PourTimeCoefficient,
    RunnerType,
    SystemType,
    check_filter_choke,
    check_filter_free_fall,
    check_series_runner_split,
    check_velocity_reducer,
    choke_area_m2,
    choke_location,
    effective_head_m,
    filter_areas,
    gating_areas,
    ingate_velocities,
    loss_coefficient_from_pour,
    pour_flow_m3_per_s,
    pour_time_chart_s,
    pour_time_coefficient_from_pour,
    pour_time_manual_s,
    pour_time_sqrt_mass_s,
    sprue_top_area_m2,
)

KEY = ("Fixture2000",)
G_KEY = ("Fixture2001",)
OTHER_KEY = ("Fixture2002",)
# Placeholder key for the mu of the Erbul oracle: refs.bib has no entry for it yet.
ERBUL_MU_KEY = ("Fixture2003",)

# Standard gravity: 9.80665 m/s2, the conventional value adopted by the 3rd General
# Conference on Weights and Measures (CGPM, 1901). Test input only: the rules take g as a
# parameter until data/constants/ has an entry with a source (ADR 0016 open question 5).
STANDARD_GRAVITY_M_PER_S2 = 9.80665

# Simple test inputs (not literature values).
MASS_KG = 100.0
DENSITY_KG_PER_M3 = 7000.0
TIME_S = 10.0
HEAD_M = 0.2
MU = 0.5
G_TEST = 9.8

positive = st.floats(min_value=1e-3, max_value=1e3, allow_nan=False, allow_infinity=False)
factors = st.floats(min_value=0.1, max_value=10.0, allow_nan=False, allow_infinity=False)
mus = st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False)


def codes(result: Result[Any]) -> set[tuple[WarningCode, str]]:
    return {(warning.code, warning.quantity) for warning in result.warnings}


def choke(
    mass_kg: float = MASS_KG,
    *,
    density: float = DENSITY_KG_PER_M3,
    time_s: float = TIME_S,
    head_m: float = HEAD_M,
    mu: float = MU,
    gravity: float = G_TEST,
    mold_class: MoldClass = MoldClass.SAND,
) -> Result[float]:
    return choke_area_m2(
        mass_kg,
        liquid_density_kg_per_m3=density,
        pour_time_s=time_s,
        effective_head_m=head_m,
        loss_coefficient=mu,
        loss_coefficient_source_keys=KEY,
        gravity_m_per_s2=gravity,
        gravity_source_keys=G_KEY,
        mold_class=mold_class,
    )


# ---------------------------------------------------------------------------
# Erbul oracle (ADR 0016 section 9)
# ---------------------------------------------------------------------------

# Worked example of the Foseco practical choke formula in Erbul et al. 2017 (ref [14] of
# the gating literature review): W = 62.5 kg, rho = 7.1 g/cm3, mu = 0.4, t = 11 s,
# H = 23.4 cm, published result CA = 9.36 cm2, with
#   CA[cm2] = 22.6 W[kg] / (rho[g/cm3] mu t[s] sqrt(H[cm])).
# 22.6 is a rounded 1000 / sqrt(2 * 981), so it lives only here, never in a rule.
ERBUL_MASS_KG = 62.5
ERBUL_DENSITY_G_PER_CM3 = 7.1
ERBUL_MU = 0.4
ERBUL_TIME_S = 11.0
ERBUL_HEAD_CM = 23.4
ERBUL_PRACTICAL_CONSTANT = 22.6
ERBUL_PUBLISHED_CHOKE_CM2 = 9.36
# Acceptance tolerances of ADR 0016 section 9, backed by its recomputation (9.347 cm2 from
# the practical form, 9.339 cm2 from the SI rule with standard gravity).
PRACTICAL_FORM_REL_TOL = 2e-3
PUBLISHED_REL_TOL = 5e-3


def erbul_practical_choke_cm2() -> float:
    return (
        ERBUL_PRACTICAL_CONSTANT
        * ERBUL_MASS_KG
        / (ERBUL_DENSITY_G_PER_CM3 * ERBUL_MU * ERBUL_TIME_S * math.sqrt(ERBUL_HEAD_CM))
    )


def erbul_si_choke() -> Result[float]:
    return choke_area_m2(
        ERBUL_MASS_KG,
        liquid_density_kg_per_m3=g_per_cm3_to_kg_per_m3(ERBUL_DENSITY_G_PER_CM3),
        pour_time_s=ERBUL_TIME_S,
        effective_head_m=cm_to_m(ERBUL_HEAD_CM),
        loss_coefficient=ERBUL_MU,
        loss_coefficient_source_keys=ERBUL_MU_KEY,
        gravity_m_per_s2=STANDARD_GRAVITY_M_PER_S2,
        gravity_source_keys=G_KEY,
        mold_class=MoldClass.SAND,
    )


def test_erbul_si_rule_matches_the_practical_form() -> None:
    si_cm2 = m2_to_cm2(erbul_si_choke().value)
    assert si_cm2 == pytest.approx(erbul_practical_choke_cm2(), rel=PRACTICAL_FORM_REL_TOL)


def test_erbul_si_rule_matches_the_published_choke() -> None:
    result = erbul_si_choke()
    assert m2_to_cm2(result.value) == pytest.approx(
        ERBUL_PUBLISHED_CHOKE_CM2, rel=PUBLISHED_REL_TOL
    )
    assert result.unit == "m2"
    assert result.warnings == ()
    assert result.source_keys == (*ERBUL_MU_KEY, *G_KEY)


def test_erbul_inversion_of_the_published_choke_gives_mu() -> None:
    # ADR 0017 section 6: inverting the published 9.36 cm2 gives about 0.399.
    result = loss_coefficient_from_pour(
        ERBUL_MASS_KG,
        liquid_density_kg_per_m3=g_per_cm3_to_kg_per_m3(ERBUL_DENSITY_G_PER_CM3),
        choke_area_m2=cm2_to_m2(ERBUL_PUBLISHED_CHOKE_CM2),
        pour_time_s=ERBUL_TIME_S,
        effective_head_m=cm_to_m(ERBUL_HEAD_CM),
        gravity_m_per_s2=STANDARD_GRAVITY_M_PER_S2,
        gravity_source_keys=G_KEY,
    )
    assert result.value == pytest.approx(ERBUL_MU, rel=PUBLISHED_REL_TOL)
    assert result.warnings == ()


# ---------------------------------------------------------------------------
# G1. Effective head
# ---------------------------------------------------------------------------


def test_effective_head_top_gate_is_the_head() -> None:
    result = effective_head_m(0.3, casting_height_above_gate_m=0.0, casting_height_m=0.2)
    assert result.value == 0.3
    assert result.unit == "m"
    assert result.warnings == ()
    assert result.source_keys == ()


def test_effective_head_bottom_gate_is_head_minus_half_the_casting() -> None:
    result = effective_head_m(0.4, casting_height_above_gate_m=0.2, casting_height_m=0.2)
    assert result.value == pytest.approx(0.4 - 0.2 / 2.0, rel=1e-15)
    assert result.warnings == ()


def test_effective_head_in_between() -> None:
    # P = 0.1, C = 0.4: P^2 / (2 C) = 0.01 / 0.8 = 0.0125.
    result = effective_head_m(0.3, casting_height_above_gate_m=0.1, casting_height_m=0.4)
    assert result.value == pytest.approx(0.3 - 0.0125, rel=1e-15)


@pytest.mark.parametrize(("above_m", "clamped_m"), [(-0.05, 0.0), (0.25, 0.2)])
def test_effective_head_clamps_p_with_a_warning(above_m: float, clamped_m: float) -> None:
    result = effective_head_m(0.4, casting_height_above_gate_m=above_m, casting_height_m=0.2)
    expected = effective_head_m(0.4, casting_height_above_gate_m=clamped_m, casting_height_m=0.2)
    assert result.value == expected.value
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == CASTING_HEIGHT_ABOVE_GATE_QUANTITY
    assert warning.value == above_m
    assert warning.valid_range == ValidityRange(min=0.0, max=0.2, unit="m")


def warning_on(result: Result[float], quantity: str) -> RuleWarning:
    (warning,) = (w for w in result.warnings if w.quantity == quantity)
    assert warning.code is WarningCode.OUT_OF_RANGE
    # A machine-readable range that contradicts its own warning would mislead a consumer.
    assert warning.value is not None
    assert warning.valid_range is not None
    assert not warning.valid_range.contains(warning.value)
    return warning


@pytest.mark.parametrize(
    ("head_m", "above_m", "height_m", "filled_m", "expected_m"),
    [
        # Gate inside the casting or at its bottom: C' = C - (P - H), P' = H.
        # C' = 0.15, H_eff = 0.15 - 0.15 / 2.
        (0.15, 0.2, 0.2, 0.15, 0.075),
        # H - C / 2 is zero and negative for the whole casting; for the part it is H / 2.
        (0.1, 0.2, 0.2, 0.1, 0.05),
        (0.05, 0.2, 0.2, 0.05, 0.025),
        # C' = 0.4 - (0.2 - 0.1) = 0.3, H_eff = 0.1 - 0.01 / 0.6.
        (0.1, 0.2, 0.4, 0.3, 0.1 - 0.01 / 0.6),
        # Gate below the casting, P > C: P' = C' = 0.2 - (0.25 - 0.21) = 0.16 (issue #1674).
        (0.21, 0.25, 0.2, 0.16, 0.13),
        (0.15, 0.25, 0.2, 0.1, 0.1),
    ],
)
def test_a_metal_level_below_the_casting_top_gives_the_head_of_the_part_that_fills(
    head_m: float, above_m: float, height_m: float, filled_m: float, expected_m: float
) -> None:
    result = effective_head_m(
        head_m, casting_height_above_gate_m=above_m, casting_height_m=height_m
    )
    assert result.value == pytest.approx(expected_m, rel=1e-14)
    warning = warning_on(result, HEAD_QUANTITY)
    assert warning.value == head_m
    assert warning.valid_range == ValidityRange(min=above_m, max=math.inf, unit="m")
    assert "cannot fill" in warning.message
    stated = re.search(r"fills up to (\S+) mm of its height", warning.message)
    assert stated is not None
    assert float(stated.group(1)) == pytest.approx(1000.0 * filled_m, rel=5e-6)  # six digits
    # The low-head warning uses the given P, and so does the one about the gate level.
    low_head = warning_on(result, HEAD_RATIO_QUANTITY)
    assert low_head.value == head_m / above_m
    # It draws no conclusion on the pour time: only a part of the metal is poured (issue #2336).
    assert low_head.message.endswith("a constant cross-section too small")
    quantities = {HEAD_QUANTITY, HEAD_RATIO_QUANTITY}
    if above_m > height_m:
        quantities.add(CASTING_HEIGHT_ABOVE_GATE_QUANTITY)
        above_warning = warning_on(result, CASTING_HEIGHT_ABOVE_GATE_QUANTITY)
        assert above_warning.value == above_m
        # The range is that of the whole casting, not of the part that fills.
        assert above_warning.valid_range == ValidityRange(min=0.0, max=height_m, unit="m")
    assert {w.quantity for w in result.warnings} == quantities


@pytest.mark.parametrize(
    ("head_m", "above_m", "height_m"),
    [
        (0.2, 10.0, 0.2),  # the casting is far above the metal level (issue #1674)
        (0.25, 0.75, 0.5),  # H = P - C exactly: the level is at the bottom of the casting
        (math.nextafter(0.25, 0.0), 0.75, 0.5),
    ],
)
def test_a_metal_level_that_does_not_reach_the_casting_is_an_error(
    head_m: float, above_m: float, height_m: float
) -> None:
    with pytest.raises(ValueError, match="no metal reaches the casting"):
        effective_head_m(head_m, casting_height_above_gate_m=above_m, casting_height_m=height_m)


def test_a_metal_level_just_above_the_casting_bottom_is_calculated() -> None:
    head_m = math.nextafter(0.25, 1.0)
    result = effective_head_m(head_m, casting_height_above_gate_m=0.75, casting_height_m=0.5)
    # A layer C' of one float step fills. The decided formula gives H - C'/2, about H (issue
    # #1674). It does not model that this layer, above the gate, has almost no head over it.
    assert result.value == pytest.approx(0.25, rel=1e-15)
    message = warning_on(result, HEAD_QUANTITY).message
    filled = format_significant(1000.0 * (head_m - 0.25))
    assert f"fills up to {filled} mm of its height of 500 mm" in message


def test_the_height_that_fills_is_rounded_once() -> None:
    # C' = C - (P - H) is exactly H = 1e-20 m here. A plain C - (P - H) rounds P - H to 1 and
    # gives 0, which would wrongly mean that no metal reaches the casting.
    result = effective_head_m(1e-20, casting_height_above_gate_m=1.0, casting_height_m=1.0)
    assert result.value == pytest.approx(5e-21, rel=1e-15)
    assert "fills up to 1e-17 mm" in warning_on(result, HEAD_QUANTITY).message


@pytest.mark.parametrize(("above_m", "height_m"), [(0.2, 0.2), (0.1, 1.0), (0.25, 0.2)])
def test_the_effective_head_is_continuous_at_the_casting_top(
    above_m: float, height_m: float
) -> None:
    def at(head_m: float) -> Result[float]:
        return effective_head_m(
            head_m, casting_height_above_gate_m=above_m, casting_height_m=height_m
        )

    level, below = at(above_m), at(math.nextafter(above_m, 0.0))
    assert below.value == pytest.approx(level.value, rel=1e-14)
    assert HEAD_QUANTITY not in {w.quantity for w in level.warnings}
    assert HEAD_QUANTITY in {w.quantity for w in below.warnings}


def test_a_metal_level_at_the_casting_top_is_allowed() -> None:
    # H = P = C: H_eff = H - C / 2, with only the low-head warning.
    result = effective_head_m(0.2, casting_height_above_gate_m=0.2, casting_height_m=0.2)
    assert result.value == pytest.approx(0.1, rel=1e-15)
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, HEAD_RATIO_QUANTITY)}


def test_a_low_head_warns_and_keeps_the_value() -> None:
    # H / P = 1.2: the value is still H - P^2 / (2 C).
    result = effective_head_m(0.24, casting_height_above_gate_m=0.2, casting_height_m=0.4)
    assert result.value == 0.24 - 0.2 * (0.2 / 0.4) / 2.0
    (warning,) = result.warnings
    assert warning == warning_on(result, HEAD_RATIO_QUANTITY)
    assert warning.value == 0.24 / 0.2
    assert warning.valid_range == ValidityRange(min=MIN_HEAD_RATIO, max=math.inf, unit="1")
    assert "choke" in warning.message


def test_the_low_head_limit_itself_gives_no_warning() -> None:
    # Binary fractions, so H / P is exactly 1.5.
    at = effective_head_m(0.375, casting_height_above_gate_m=0.25, casting_height_m=0.25)
    assert at.warnings == ()
    below = effective_head_m(
        math.nextafter(0.375, 0.0), casting_height_above_gate_m=0.25, casting_height_m=0.25
    )
    assert codes(below) == {(WarningCode.OUT_OF_RANGE, HEAD_RATIO_QUANTITY)}
    # There is no rounding tolerance: the floats 0.3 and 0.2 have a ratio just below 1.5.
    rounded = effective_head_m(0.3, casting_height_above_gate_m=0.2, casting_height_m=0.2)
    assert rounded.value == 0.3 - 0.2 / 2.0
    assert codes(rounded) == {(WarningCode.OUT_OF_RANGE, HEAD_RATIO_QUANTITY)}


def test_a_top_gate_gives_no_low_head_warning() -> None:
    # P = 0: the head is constant and the formula is exact, however low the head is. A gate
    # above the casting (P < 0) only gives the warning about the gate level.
    low = effective_head_m(1e-6, casting_height_above_gate_m=0.0, casting_height_m=1.0)
    assert (low.value, low.warnings) == (1e-6, ())
    above = effective_head_m(1e-6, casting_height_above_gate_m=-0.1, casting_height_m=1.0)
    assert above.value == 1e-6
    assert codes(above) == {(WarningCode.OUT_OF_RANGE, CASTING_HEIGHT_ABOVE_GATE_QUANTITY)}


def test_a_head_ratio_that_overflows_gives_no_warning() -> None:
    result = effective_head_m(1e10, casting_height_above_gate_m=1e-300, casting_height_m=1.0)
    assert (result.value, result.warnings) == (1e10, ())


def choke_shortfall(head_ratio: float, gate_share: float) -> float:
    """Return how much too small G1 makes the choke of a prismatic casting, as a fraction.

    Independent of the rule's docstring: the fill time is integrated numerically (midpoint
    rule) over the casting height, with the quasi-steady speed sqrt(2 g h) at each level and
    ``h`` the head over the metal, or over the gate while the metal is below it.
    """
    above = 1.0
    head, height = head_ratio * above, above / gate_share
    steps = 200_000
    level = (np.arange(steps) + 0.5) * (height / steps) - (height - above)
    mean_inverse_speed = float(np.mean(1.0 / np.sqrt(head - np.maximum(level, 0.0))))
    exact_head = 1.0 / mean_inverse_speed**2
    formula_head = effective_head_m(
        head, casting_height_above_gate_m=above, casting_height_m=height
    ).value
    # A_ch is proportional to H_eff^(-1/2).
    return 1.0 - math.sqrt(exact_head / formula_head)


def test_the_low_head_limit_is_the_ratio_of_a_3_4_percent_smaller_choke() -> None:
    # The stated basis of MIN_HEAD_RATIO (issue #1686), for a bottom gate, P = C.
    assert MIN_HEAD_RATIO == 1.5
    assert choke_shortfall(MIN_HEAD_RATIO, 1.0) == pytest.approx(0.034, abs=5e-4)


@pytest.mark.parametrize(
    ("head_ratio", "gate_share", "percent"),
    [
        (3.0, 1.0, 0.5),
        (2.0, 1.0, 1.4),
        (1.25, 1.0, 6.6),
        (1.1, 1.0, 11.9),
        (1.5, 0.5, 3.4),
        (1.1, 0.5, 10.3),
    ],
)
def test_the_choke_shortfall_grows_towards_the_casting_top(
    head_ratio: float, gate_share: float, percent: float
) -> None:
    # The table of issue #1686.
    assert 100.0 * choke_shortfall(head_ratio, gate_share) == pytest.approx(percent, abs=0.051)


@pytest.mark.parametrize(
    ("head_ratio", "gate_share", "percent"), [(1.5, 1.25, 11.9), (1.5, 20.0, 40.4)]
)
def test_the_3_4_percent_does_not_hold_for_a_gate_below_the_casting(
    head_ratio: float, gate_share: float, percent: float
) -> None:
    # P > C: P is clamped to C in the formula, and the choke is much smaller than the integral
    # over the casting says, although H / P is at the limit. The docstring of MIN_HEAD_RATIO
    # states this.
    assert 100.0 * choke_shortfall(head_ratio, gate_share) == pytest.approx(percent, abs=0.051)


@pytest.mark.parametrize("riser_top_m", [0.35, 0.3, math.nextafter(0.3, 1.0)])
def test_a_metal_level_not_above_the_highest_riser_top_gives_a_warning(riser_top_m: float) -> None:
    # H = 0.3 m must exceed the riser top; equal is not enough. H_eff does not change.
    result = effective_head_m(
        0.3,
        casting_height_above_gate_m=0.1,
        casting_height_m=0.2,
        riser_top_height_above_gate_m=riser_top_m,
    )
    without = effective_head_m(0.3, casting_height_above_gate_m=0.1, casting_height_m=0.2)
    assert result.value == without.value
    (warning,) = result.warnings
    assert warning == warning_on(result, RISER_TOP_QUANTITY)
    assert warning.value == riser_top_m
    assert "too low to fill the risers" in warning.message
    # The largest riser top in range is one float step below H = 0.3 m, which is left out.
    assert warning.valid_range is not None
    assert warning.valid_range.min == 0.0
    assert warning.valid_range.max is not None
    assert warning.valid_range.max < 0.3
    assert math.nextafter(warning.valid_range.max, 1.0) == 0.3


def test_a_metal_level_below_the_casting_and_the_riser_gives_both_warnings() -> None:
    result = effective_head_m(
        0.15,
        casting_height_above_gate_m=0.2,
        casting_height_m=0.2,
        riser_top_height_above_gate_m=0.3,
    )
    assert result.value == pytest.approx(0.075, rel=1e-14)
    assert [w.quantity for w in result.warnings] == [
        HEAD_QUANTITY,
        HEAD_RATIO_QUANTITY,
        RISER_TOP_QUANTITY,
    ]


@pytest.mark.parametrize("riser_top_m", [0.25, math.nextafter(0.3, 0.0)])
def test_a_riser_top_below_the_metal_level_leaves_the_head_unchanged(riser_top_m: float) -> None:
    result = effective_head_m(
        0.3,
        casting_height_above_gate_m=0.1,
        casting_height_m=0.2,
        riser_top_height_above_gate_m=riser_top_m,
    )
    assert result == effective_head_m(0.3, casting_height_above_gate_m=0.1, casting_height_m=0.2)


def test_a_riser_top_that_is_not_a_number_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="must be a number"):
        effective_head_m(
            0.3,
            casting_height_above_gate_m=0.1,
            casting_height_m=0.2,
            riser_top_height_above_gate_m="0.25",  # type: ignore[arg-type]
        )


@given(head=positive, fraction=st.floats(min_value=0.0, max_value=1.0), height=positive)
def test_effective_head_lies_between_h_minus_c_over_2_and_h(
    head: float, fraction: float, height: float
) -> None:
    above = fraction * height
    if 0.0 < above < sys.float_info.min:
        return  # a subnormal P is rejected (issue #504)
    value = effective_head_m(head, casting_height_above_gate_m=above, casting_height_m=height).value
    assert head - height / 2.0 - 1e-12 * head <= value <= head
    # H_eff >= H / 2 (up to rounding), also for the part that fills when H < P.
    assert value >= head / 2.0 * (1.0 - 1e-15)


@given(head=positive, above=positive, height=positive)
def test_a_metal_level_that_reaches_the_casting_always_gives_a_result(
    head: float, above: float, height: float
) -> None:
    def call() -> Result[float]:
        return effective_head_m(head, casting_height_above_gate_m=above, casting_height_m=height)

    if Fraction(head) <= Fraction(above) - Fraction(height):
        with pytest.raises(ValueError, match="no metal reaches the casting"):
            call()
        return
    result = call()
    assert head / 2.0 * (1.0 - 1e-15) <= result.value <= head
    if head >= above:
        # Unchanged from before the warnings were added: P clamped to C.
        top = min(above, height)
        assert result.value == head - top * (top / height) / 2.0
    quantities = {w.quantity for w in result.warnings}
    assert (HEAD_QUANTITY in quantities) == (head < above)
    assert (HEAD_RATIO_QUANTITY in quantities) == (head / above < MIN_HEAD_RATIO)
    assert (CASTING_HEIGHT_ABOVE_GATE_QUANTITY in quantities) == (above > height)


# ---------------------------------------------------------------------------
# G2. Pour time
# ---------------------------------------------------------------------------


def test_sqrt_mass_pour_time() -> None:
    result = pour_time_sqrt_mass_s(
        100.0,
        mass_basis=MassBasis.GROSS_POURED,
        coefficient_s_per_sqrt_kg=2.0,
        coefficient_mass_basis="gross_poured",
        coefficient_source_keys=KEY,
    )
    assert result.value == pytest.approx(20.0, rel=1e-15)
    assert result.unit == "s"
    assert result.warnings == ()
    assert result.source_keys == KEY


def test_sqrt_mass_without_source_warns() -> None:
    result = pour_time_sqrt_mass_s(
        4.0,
        mass_basis=MassBasis.CASTING,
        coefficient_s_per_sqrt_kg=1.5,
        coefficient_mass_basis=MassBasis.CASTING,
        coefficient_source_keys=(),
    )
    assert result.value == pytest.approx(3.0)
    assert codes(result) == {(WarningCode.MISSING_SOURCE, POUR_TIME_COEFFICIENT_QUANTITY)}


def test_sqrt_mass_rejects_a_mass_on_another_basis() -> None:
    with pytest.raises(ValueError, match="casting mass but the coefficient"):
        pour_time_sqrt_mass_s(
            4.0,
            mass_basis=MassBasis.CASTING,
            coefficient_s_per_sqrt_kg=1.5,
            coefficient_mass_basis=MassBasis.GROSS_POURED,
            coefficient_source_keys=KEY,
        )


def test_sqrt_mass_rejects_an_unknown_basis() -> None:
    with pytest.raises(ValueError, match="mass_basis must be one of"):
        pour_time_sqrt_mass_s(
            4.0,
            mass_basis="net",
            coefficient_s_per_sqrt_kg=1.5,
            coefficient_mass_basis=MassBasis.CASTING,
            coefficient_source_keys=KEY,
        )


CHART = PiecewiseLinearTable.from_points((10.0, 100.0), (5.0, 14.0), x_unit="kg", y_unit="s")


def test_chart_interpolates() -> None:
    result = pour_time_chart_s(
        55.0,
        mass_basis=MassBasis.GROSS_POURED,
        chart=CHART,
        chart_mass_basis=MassBasis.GROSS_POURED,
        chart_source_keys=KEY,
    )
    assert result.value == pytest.approx(9.5, rel=1e-15)
    assert result.unit == "s"
    assert result.warnings == ()
    assert result.source_keys == KEY


def chart_time(mass_kg: float, chart: PiecewiseLinearTable = CHART) -> Result[float | None]:
    return pour_time_chart_s(
        mass_kg,
        mass_basis=MassBasis.CASTING,
        chart=chart,
        chart_mass_basis=MassBasis.CASTING,
        chart_source_keys=KEY,
    )


# Three coordinates of an STL file, each rounded to single precision (unit roundoff 2**-24).
CHART_MASS_RTOL = 3 * 2.0**-24


@pytest.mark.parametrize(
    ("mass_kg", "time_s"),
    [
        (math.nextafter(10.0, 0.0), 5.0),
        (10.0 * (1.0 - 0.99 * CHART_MASS_RTOL), 5.0),
        (math.nextafter(100.0, math.inf), 14.0),
        (100.0 * (1.0 + 0.99 * CHART_MASS_RTOL), 14.0),
    ],
)
def test_a_mass_within_rounding_of_a_chart_end_gets_its_time(mass_kg: float, time_s: float) -> None:
    result = chart_time(mass_kg)
    assert result.value == time_s
    assert result.unit == "s"
    assert result.warnings == ()
    assert result.source_keys == KEY


@pytest.mark.parametrize(
    ("mass_kg", "text"),
    [
        (10.0 * (1.0 - 1.01 * CHART_MASS_RTOL), "9.999998"),
        (100.0 * (1.0 + 1.01 * CHART_MASS_RTOL), "100.00002"),
    ],
)
def test_a_mass_past_the_rounding_of_a_chart_end_is_outside(mass_kg: float, text: str) -> None:
    result = chart_time(mass_kg)
    assert result.value is None
    # The warning of the table itself, with the mass as given.
    assert (
        result.warnings
        == CHART.evaluate_result(mass_kg, quantity=POUR_TIME_CHART_MASS_QUANTITY).warnings
    )
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == mass_kg
    assert warning.message == (
        "pour_time_chart_mass_kg is tabulated only for [10.0, 100.0] kg; "
        f"{text} kg is outside the table and it is not extrapolated"
    )


def test_a_mass_inside_the_chart_is_not_moved_to_its_end() -> None:
    # Two points closer than the tolerance: the mass between them is still interpolated.
    chart = PiecewiseLinearTable.from_points(
        (1.0, 1.0 + 2.0**-26), (5.0, 6.0), x_unit="kg", y_unit="s"
    )
    assert chart_time(1.0 + 2.0**-27, chart).value == 5.5


@pytest.mark.parametrize(
    ("edge_mm", "end"),
    [(100.2, "lower"), (100.3, "upper")],
)
def test_a_chart_that_ends_at_the_nominal_mass_of_an_stl_cube_covers_it(
    edge_mm: float, end: str
) -> None:
    # A cube centered on the origin, 8000 kg/m3 (fictitious), with the corners in mm as an STL
    # file keeps them: the first edge is rounded down and the second one up, by much more than
    # a few units in the last place of a double.
    nominal_kg = 8000.0 * (edge_mm * 1e-3) ** 3
    mass_kg = 8000.0 * (2.0 * float(np.float32(edge_mm / 2.0)) * 1e-3) ** 3
    error = mass_kg / nominal_kg - 1.0
    assert error < -1e-9 if end == "lower" else error > 1e-9
    masses_kg = (nominal_kg, 20.0) if end == "lower" else (1.0, nominal_kg)
    chart = PiecewiseLinearTable.from_points(masses_kg, (4.0, 6.0), x_unit="kg", y_unit="s")
    assert chart_time(mass_kg, chart).value == (4.0 if end == "lower" else 6.0)


def test_the_chart_mass_tolerance_is_three_single_precision_roundings() -> None:
    assert gating.POUR_TIME_CHART_MASS_RTOL == CHART_MASS_RTOL


def test_chart_does_not_extrapolate() -> None:
    result = pour_time_chart_s(
        200.0,
        mass_basis=MassBasis.GROSS_POURED,
        chart=CHART,
        chart_mass_basis=MassBasis.GROSS_POURED,
        chart_source_keys=(),
    )
    assert result.value is None
    assert codes(result) == {
        (WarningCode.OUT_OF_RANGE, POUR_TIME_CHART_MASS_QUANTITY),
        (WarningCode.MISSING_SOURCE, POUR_TIME_CHART_QUANTITY),
    }


def test_chart_rejects_wrong_units_and_times() -> None:
    by_volume = PiecewiseLinearTable.from_points((1.0, 2.0), (5.0, 6.0), x_unit="m3", y_unit="s")
    to_volume = PiecewiseLinearTable.from_points((1.0, 2.0), (5.0, 6.0), x_unit="kg", y_unit="m3")
    zero_time = PiecewiseLinearTable.from_points((1.0, 2.0), (0.0, 6.0), x_unit="kg", y_unit="s")
    for chart, match in (
        (by_volume, "maps kg to s"),
        (to_volume, "maps kg to s, got 'kg' to 'm3'"),
        (zero_time, "positive times"),
    ):
        with pytest.raises(ValueError, match=match):
            pour_time_chart_s(
                1.5,
                mass_basis=MassBasis.CASTING,
                chart=chart,
                chart_mass_basis=MassBasis.CASTING,
                chart_source_keys=KEY,
            )


@pytest.mark.parametrize(
    ("masses_kg", "smallest_kg"),
    [
        ((-10.0, 20.0), "-10.0"),
        ((-10.0, -5.0, 20.0), "-10.0"),
        # The mass of 8 kg lies between two correct points; the chart is still wrong.
        ((-10.0, 5.0, 20.0), "-10.0"),
        ((-5e-324, 20.0), "-5e-324"),
    ],
)
def test_chart_rejects_a_negative_mass(masses_kg: tuple[float, ...], smallest_kg: str) -> None:
    times_s = tuple(4.0 + index for index in range(len(masses_kg)))
    chart = PiecewiseLinearTable.from_points(masses_kg, times_s, x_unit="kg", y_unit="s")
    match = rf"^the masses of the pour time chart must not be negative, got {smallest_kg} kg$"
    with pytest.raises(ValueError, match=match):
        pour_time_chart_s(
            8.0,
            mass_basis=MassBasis.CASTING,
            chart=chart,
            chart_mass_basis=MassBasis.CASTING,
            chart_source_keys=KEY,
        )


@pytest.mark.parametrize("origin_kg", [0.0, -0.0])
def test_chart_may_start_at_zero_mass(origin_kg: float) -> None:
    chart = PiecewiseLinearTable.from_points((origin_kg, 20.0), (4.0, 6.0), x_unit="kg", y_unit="s")
    result = pour_time_chart_s(
        10.0,
        mass_basis=MassBasis.CASTING,
        chart=chart,
        chart_mass_basis=MassBasis.CASTING,
        chart_source_keys=KEY,
    )
    assert result.value == 5.0
    assert result.warnings == ()


def test_chart_rejects_a_zero_time_at_zero_mass() -> None:
    chart = PiecewiseLinearTable.from_points((0.0, 20.0), (0.0, 6.0), x_unit="kg", y_unit="s")
    with pytest.raises(ValueError, match=r"must have positive times, got 0\.0 s"):
        pour_time_chart_s(
            10.0,
            mass_basis=MassBasis.CASTING,
            chart=chart,
            chart_mass_basis=MassBasis.CASTING,
            chart_source_keys=KEY,
        )


def test_a_chart_interpolation_that_overflows_is_rejected() -> None:
    # The exact time at 1e299 kg is about 1e299 s, but the table's partial product
    # (y1 - y0) (at - x0) overflows to inf; the rule raises instead of returning it.
    chart = PiecewiseLinearTable.from_points((1.0, 1e300), (1.0, 1e300), x_unit="kg", y_unit="s")
    with pytest.raises(ValueError, match="pour_time_s = inf is outside the normal"):
        pour_time_chart_s(
            1e299,
            mass_basis=MassBasis.CASTING,
            chart=chart,
            chart_mass_basis=MassBasis.CASTING,
            chart_source_keys=KEY,
        )


def test_chart_rejects_a_mass_on_another_basis() -> None:
    with pytest.raises(ValueError, match="gross_poured mass but"):
        pour_time_chart_s(
            50.0,
            mass_basis=MassBasis.GROSS_POURED,
            chart=CHART,
            chart_mass_basis=MassBasis.CASTING,
            chart_source_keys=KEY,
        )


def test_manual_pour_time_passes_through() -> None:
    result = pour_time_manual_s(12.5)
    assert result.value == 12.5
    assert result.unit == "s"
    assert result.warnings == ()


# ---------------------------------------------------------------------------
# G3. Choke
# ---------------------------------------------------------------------------


def test_choke_by_hand() -> None:
    # sqrt(2 * 9.8 * 0.2) = sqrt(3.92) = 1.979899; 100 / (7000 * 0.5 * 10 * 1.979899).
    expected = 100.0 / (7000.0 * 0.5 * 10.0 * math.sqrt(3.92))
    result = choke()
    assert result.value == pytest.approx(expected, rel=1e-14)
    assert result.unit == "m2"
    assert result.warnings == ()
    assert result.source_keys == (*KEY, *G_KEY)


@given(time_s=positive, longer=st.floats(min_value=1.01, max_value=10.0))
def test_a_longer_pour_time_gives_a_smaller_choke(time_s: float, longer: float) -> None:
    assert choke(time_s=time_s * longer).value < choke(time_s=time_s).value


@given(mass=positive, factor=factors)
def test_choke_is_proportional_to_mass(mass: float, factor: float) -> None:
    assert choke(mass * factor).value == pytest.approx(factor * choke(mass).value, rel=1e-12)


@given(mu=mus, factor=st.floats(min_value=0.1, max_value=1.0))
def test_choke_is_inversely_proportional_to_mu(mu: float, factor: float) -> None:
    assert choke(mu=mu * factor).value == pytest.approx(choke(mu=mu).value / factor, rel=1e-12)


@given(head=positive, factor=factors)
def test_choke_scales_with_the_inverse_square_root_of_the_head(head: float, factor: float) -> None:
    assert choke(head_m=head * factor).value == pytest.approx(
        choke(head_m=head).value / math.sqrt(factor), rel=1e-12
    )


def test_mu_of_one_is_allowed() -> None:
    assert choke(mu=1.0).value == pytest.approx(choke(mu=0.5).value / 2.0, rel=1e-14)


@pytest.mark.parametrize("mu", [0.0, -0.1, 1.0000001, 2.0])
def test_mu_outside_zero_one_is_an_error(mu: float) -> None:
    with pytest.raises(ValueError, match="loss_coefficient"):
        choke(mu=mu)


def test_permanent_mold_gives_out_of_range_and_low_confidence() -> None:
    sand = choke()
    permanent = choke(mold_class=MoldClass.PERMANENT)
    assert permanent.value == sand.value
    assert codes(permanent) == {
        (WarningCode.OUT_OF_RANGE, MOLD_CLASS_QUANTITY),
        (WarningCode.LOW_CONFIDENCE, MOLD_CLASS_QUANTITY),
    }


def test_choke_warns_for_missing_sources_and_mu_outside_its_range() -> None:
    result = choke_area_m2(
        MASS_KG,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        pour_time_s=TIME_S,
        effective_head_m=HEAD_M,
        loss_coefficient=0.9,
        loss_coefficient_source_keys=(),
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=(),
        mold_class="sand",
        loss_coefficient_range=ValidityRange(min=0.2, max=0.6, unit="1"),
    )
    assert codes(result) == {
        (WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_QUANTITY),
        (WarningCode.MISSING_SOURCE, LOSS_COEFFICIENT_QUANTITY),
        (WarningCode.MISSING_SOURCE, GRAVITY_QUANTITY),
    }
    assert result.source_keys == ()


@pytest.mark.parametrize(
    ("mu_keys", "gravity_keys", "quantity", "value"),
    [((), G_KEY, LOSS_COEFFICIENT_QUANTITY, MU), (KEY, (), GRAVITY_QUANTITY, G_TEST)],
)
def test_the_source_of_one_choke_input_does_not_cover_the_other(
    mu_keys: tuple[str, ...], gravity_keys: tuple[str, ...], quantity: str, value: float
) -> None:
    result = choke_area_m2(
        MASS_KG,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        pour_time_s=TIME_S,
        effective_head_m=HEAD_M,
        loss_coefficient=MU,
        loss_coefficient_source_keys=mu_keys,
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=gravity_keys,
        mold_class=MoldClass.SAND,
    )
    (warning,) = result.warnings
    assert (warning.code, warning.quantity) == (WarningCode.MISSING_SOURCE, quantity)
    assert warning.value == value


# A fictitious stated range of mu, as in the test of the missing sources.
MU_RANGE = ValidityRange(min=0.2, max=0.6, unit="1")


def choke_with_mu_range(mu: float) -> Result[float]:
    return choke_area_m2(
        MASS_KG,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        pour_time_s=TIME_S,
        effective_head_m=HEAD_M,
        loss_coefficient=mu,
        loss_coefficient_source_keys=KEY,
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=G_KEY,
        mold_class=MoldClass.SAND,
        loss_coefficient_range=MU_RANGE,
    )


@pytest.mark.parametrize("mu", [0.2, 0.4, 0.6])
def test_choke_gives_no_warning_for_mu_inside_its_range_or_at_a_bound(mu: float) -> None:
    result = choke_with_mu_range(mu)
    assert result.value == choke(mu=mu).value
    assert result.warnings == ()


@pytest.mark.parametrize("mu", [math.nextafter(0.2, 0.0), math.nextafter(0.6, 1.0)])
def test_choke_warns_for_mu_just_outside_its_range(mu: float) -> None:
    result = choke_with_mu_range(mu)
    assert result.value == choke(mu=mu).value
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_QUANTITY)}
    assert len(result.warnings) == 1
    assert result.warnings[0].value == mu
    assert result.warnings[0].valid_range == MU_RANGE


def test_choke_rejects_a_range_with_a_unit() -> None:
    with pytest.raises(ValueError, match="unit '1'"):
        choke_area_m2(
            MASS_KG,
            liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
            pour_time_s=TIME_S,
            effective_head_m=HEAD_M,
            loss_coefficient=MU,
            loss_coefficient_source_keys=KEY,
            gravity_m_per_s2=G_TEST,
            gravity_source_keys=G_KEY,
            mold_class=MoldClass.SAND,
            loss_coefficient_range=ValidityRange(min=0.0, max=1.0, unit="m"),
        )


def test_choke_rejects_an_unknown_mold_class() -> None:
    with pytest.raises(ValueError, match="mold_class must be one of"):
        choke(mold_class="ceramic")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# G4. Choke location and element areas
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ratio", "system", "element"),
    [
        ((1.0, 1.1, 1.2), SystemType.UNPRESSURIZED, GatingElement.SPRUE_BOTTOM),
        ((1.0, 4.0, 4.0), "unpressurized", GatingElement.SPRUE_BOTTOM),
        ((1.0, 1.0, 1.0), SystemType.NATURALLY_PRESSURIZED, GatingElement.SPRUE_BOTTOM),
        ((1.0, 1.0, 2.0), SystemType.NATURALLY_PRESSURIZED, GatingElement.SPRUE_BOTTOM),
        ((1.6, 1.3, 1.0), SystemType.PRESSURIZED, GatingElement.INGATE),
        # A tie of the runner and the ingates: the ingates, the pressurized choke.
        ((2.0, 1.0, 1.0), SystemType.PRESSURIZED, GatingElement.INGATE),
        ((1.5, 1.0, 1.0), "pressurized", GatingElement.INGATE),
    ],
)
def test_choke_location(
    ratio: tuple[float, float, float], system: SystemType | str, element: GatingElement
) -> None:
    result = choke_location(ratio, system_type=system)
    assert result.value is element
    assert result.unit == "1"
    assert result.warnings == ()


@pytest.mark.parametrize(
    ("ratio", "system", "message"),
    [
        (
            (1.0, 2.0, 0.5),
            SystemType.UNPRESSURIZED,
            "the gating ratio 1:2:0.5 chokes at the ingates, but an unpressurized system "
            "chokes at the sprue bottom",
        ),
        (
            (1.0, 2.0, 2.0),
            SystemType.PRESSURIZED,
            "the gating ratio 1:2:2 chokes at the sprue bottom, but a pressurized system "
            "chokes at the ingates",
        ),
        (
            (2.0, 1.0, 1.5),
            SystemType.NATURALLY_PRESSURIZED,
            "the gating ratio 2:1:1.5 chokes at the runner, but a naturally pressurized "
            "system chokes at the sprue bottom",
        ),
    ],
)
def test_the_error_of_the_system_type_is_in_words(
    ratio: tuple[float, float, float], system: SystemType, message: str
) -> None:
    with pytest.raises(ValueError, match="chokes at") as caught:
        choke_location(ratio, system_type=system)
    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("ratio", "system", "match"),
    [
        ((1.0, 1.1, 1.2), SystemType.PRESSURIZED, "chokes at the sprue bottom"),
        ((1.6, 1.3, 1.0), SystemType.UNPRESSURIZED, "chokes at the ingates"),
        ((1.0, 1.0, 1.0), SystemType.PRESSURIZED, "chokes at the sprue bottom"),
        ((2.0, 1.0, 1.5), SystemType.UNPRESSURIZED, "chokes at the runner"),
        ((2.0, 1.0, 1.5), SystemType.PRESSURIZED, "chokes at the runner"),
        ((2.0, 1.0, 1.5), SystemType.NATURALLY_PRESSURIZED, "chokes at the runner"),
        ((2.0, 1.0, 1.0), SystemType.UNPRESSURIZED, "chokes at the ingates"),
        ((2.0, 1.0, 1.0), SystemType.NATURALLY_PRESSURIZED, "chokes at the ingates"),
        # An unpressurized system grows downstream of the sprue: the runner and the ingates
        # are both strictly larger than the sprue bottom (issue #718).
        ((1.0, 1.0, 1.0), SystemType.UNPRESSURIZED, "does not grow downstream"),
        ((1.0, 1.0, 2.0), SystemType.UNPRESSURIZED, "does not grow downstream"),
        ((1.0, 2.0, 1.0), SystemType.UNPRESSURIZED, "does not grow downstream"),
        ((1.0, 1.0, 1.0), "unpressurized", "an unpressurized system has"),
    ],
)
def test_a_ratio_that_disagrees_with_its_system_type_fails(
    ratio: tuple[float, float, float], system: SystemType, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        choke_location(ratio, system_type=system)


@pytest.mark.parametrize(
    "ratio", [(0.0, 1.0, 1.0), (1.0, -1.0, 1.0), (1.0, 1.0, math.nan), (1.0, 1.0)]
)
def test_a_bad_ratio_is_rejected(ratio: tuple[float, ...]) -> None:
    with pytest.raises(ValueError, match="gating ratio"):
        choke_location(ratio, system_type=SystemType.UNPRESSURIZED)  # type: ignore[arg-type]


@given(
    sprue=st.floats(min_value=0.1, max_value=1.0),
    runner_extra=st.floats(min_value=0.01, max_value=5.0),
    ingate_extra=st.floats(min_value=0.01, max_value=5.0),
    choke_area=positive,
    count=st.integers(min_value=1, max_value=8),
)
def test_unpressurized_areas_reproduce_the_ratio(
    sprue: float, runner_extra: float, ingate_extra: float, choke_area: float, count: int
) -> None:
    ratio = GatingRatio(sprue, sprue + runner_extra, sprue + ingate_extra)
    areas = gating_areas(
        choke_area,
        ratio=ratio,
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=count,
    ).value
    assert areas.choke is GatingElement.SPRUE_BOTTOM
    assert areas.sprue_bottom_m2 == pytest.approx(choke_area, rel=1e-14)
    assert areas.runner_m2 / areas.sprue_bottom_m2 == pytest.approx(ratio.runner / sprue)
    assert areas.ingate_total_m2 / areas.sprue_bottom_m2 == pytest.approx(ratio.ingate / sprue)
    assert len(areas.ingate_areas_m2) == count
    assert math.fsum(areas.ingate_areas_m2) == pytest.approx(areas.ingate_total_m2, rel=1e-12)
    assert max(areas.ingate_areas_m2) == pytest.approx(min(areas.ingate_areas_m2), rel=1e-15)


def test_pressurized_areas_scale_from_the_ingates() -> None:
    result = gating_areas(
        2.0e-4,
        ratio=(1.6, 1.2, 1.0),
        system_type="pressurized",
        ratio_source_keys=KEY,
        ingate_count=4,
        ingate_split=(0.1, 0.2, 0.3, 0.4),
    )
    areas = result.value
    assert result.unit == "m2"
    assert result.source_keys == KEY
    assert result.warnings == ()
    assert areas.choke is GatingElement.INGATE
    assert areas.ingate_total_m2 == pytest.approx(2.0e-4, rel=1e-15)
    assert areas.sprue_bottom_m2 == pytest.approx(3.2e-4, rel=1e-14)
    assert areas.runner_m2 == pytest.approx(2.4e-4, rel=1e-14)
    assert areas.ingate_areas_m2 == pytest.approx((0.2e-4, 0.4e-4, 0.6e-4, 0.8e-4), rel=1e-14)


def test_a_custom_ratio_has_no_source() -> None:
    result = gating_areas(
        1e-4,
        ratio=(1.0, 2.0, 2.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=(),
        ingate_count=2,
    )
    assert codes(result) == {(WarningCode.MISSING_SOURCE, GATING_RATIO_QUANTITY)}


@pytest.mark.parametrize(
    ("split", "count", "match"),
    [
        ((0.5, 0.4), 2, "add up to"),
        ((0.5, 0.5), 3, "2 fractions for 3 ingates"),
        ((1.5, -0.5), 2, "must be positive"),
    ],
)
def test_a_bad_ingate_split_is_rejected(split: tuple[float, ...], count: int, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=count,
            ingate_split=split,
        )


@pytest.mark.parametrize(
    ("split", "text"),
    [
        ((0.3, 0.6), "add up to 0.9, not 1"),  # the float sum is 0.8999999999999999
        ((0.5, 0.50000001), "add up to 1.00000001, not 1"),
        ((0.5, 0.49999999), "add up to 0.99999999, not 1"),
    ],
)
def test_the_sum_of_a_bad_split_is_readable(split: tuple[float, ...], text: str) -> None:
    with pytest.raises(ValueError, match=re.escape(text)):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=2,
            ingate_split=split,
        )


@pytest.mark.parametrize("count", [0, -1])
def test_gating_areas_need_an_ingate(count: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=count,
        )


def test_gating_areas_reject_a_bool_count() -> None:
    with pytest.raises(TypeError, match="integer"):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=True,
        )


# Every sequence input of the gating rules: the word its messages use for one item, and
# the rule as a function of that input. A string or a binary sequence (bytes, bytearray,
# memoryview) iterates as characters or integers, so it would be read as numbers that
# nobody meant; each one is rejected by its type instead.
SEQUENCE_INPUTS: dict[str, tuple[str, Callable[[object], object]]] = {
    "ingate_split": (
        "fractions",
        lambda value: gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=2,
            ingate_split=value,  # type: ignore[arg-type]
        ),
    ),
    "ingate_areas_m2": ("areas", lambda value: velocities(value)),  # type: ignore[arg-type]
    "flow_split": (
        "fractions",
        lambda value: velocities((1e-3, 1e-3), split=value),  # type: ignore[arg-type]
    ),
}
BINARY_TYPES: dict[str, Callable[[bytes], object]] = {
    "bytes": bytes,
    "bytearray": bytearray,
    "memoryview": memoryview,
}


@pytest.mark.parametrize("name", list(SEQUENCE_INPUTS))
def test_a_string_sequence_input_is_rejected(name: str) -> None:
    items, rule = SEQUENCE_INPUTS[name]
    with pytest.raises(TypeError, match=rf"^{name} must be a sequence of {items}, not a string$"):
        rule("ab")


@pytest.mark.parametrize("kind", list(BINARY_TYPES))
@pytest.mark.parametrize("name", list(SEQUENCE_INPUTS))
def test_a_binary_sequence_input_is_rejected(name: str, kind: str) -> None:
    # b"ab" would otherwise be read as the numbers 97 and 98.
    items, rule = SEQUENCE_INPUTS[name]
    with pytest.raises(TypeError, match=rf"^{name} must be a sequence of {items}, not {kind}$"):
        rule(BINARY_TYPES[kind](b"ab"))


def test_gating_and_sources_share_one_tuple_of_binary_types() -> None:
    # One definition, so a type added for the source keys is also rejected as a sequence
    # input of the gating rules (issue #1077). Read through vars(): gating imports the
    # name from sources and does not re-export it.
    assert vars(gating)["_BINARY_TYPES"] is sources._BINARY_TYPES
    assert (bytes, bytearray, memoryview) == sources._BINARY_TYPES


@pytest.mark.parametrize("kind", ["str", *BINARY_TYPES])
def test_a_string_or_binary_ratio_is_rejected(kind: str) -> None:
    # Three characters or bytes have the length of a ratio; b"abc" would be read as 97:98:99.
    ratio = "abc" if kind == "str" else BINARY_TYPES[kind](b"abc")
    with pytest.raises(ValueError, match="a gating ratio has three numbers"):
        choke_location(ratio, system_type=SystemType.UNPRESSURIZED)  # type: ignore[arg-type]


# Every rule that takes a number of ingates or filters, as a function of that number.
COUNT_RULES: dict[str, Callable[[int], object]] = {
    "gating_areas": lambda count: gating_areas(
        1e-4,
        ratio=(1.0, 2.0, 2.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=count,
    ),
    "check_series_runner_split": lambda count: check_series_runner_split(
        runner_type=RunnerType.SERIES_ONE_SIDE, ingate_count=count
    ),
    "filter_areas_by_capacity": lambda count: filter_areas(
        10.0, filter_count=count, choke_area_m2=1e-3, capacity_kg_per_m2=1e4
    ),
    "filter_areas_by_the_choke": lambda count: filter_areas(
        10.0, filter_count=count, choke_area_m2=1e-3, filter_to_choke_ratio=2.0
    ),
}


@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_count_beyond_the_float_range_is_a_value_error(rule: Callable[[int], object]) -> None:
    # 10**400 is above the largest float: converting it raises OverflowError, which the
    # rules report as the ValueError of their Raises sections.
    with pytest.raises(ValueError, match="too large for a float"):
        rule(10**400)


@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_count_above_the_software_limit_is_rejected(rule: Callable[[int], object]) -> None:
    rule(MAX_COUNT)
    with pytest.raises(ValueError, match=rf"= {MAX_COUNT + 1} is above {MAX_COUNT}, the software"):
        rule(MAX_COUNT + 1)


# A number is any numbers.Real but a bool, as in mrf-core, so a NumPy scalar is accepted and
# used as the float it converts to: the result holds only Python floats (issue #1672).
NUMPY_FLOAT_RULES: dict[str, Callable[[Callable[[float], float]], object]] = {
    "choke_area_m2": lambda to: choke(
        to(MASS_KG),
        density=to(DENSITY_KG_PER_M3),
        time_s=to(TIME_S),
        head_m=to(HEAD_M),
        mu=to(MU),
        gravity=to(G_TEST),
    ),
    "gating_areas": lambda to: gating_areas(
        to(1e-4),
        ratio=(to(1.0), to(2.0), to(2.0)),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=(),
        ingate_count=2,
        ingate_split=(to(0.25), to(0.75)),
    ),
    "ingate_velocities": lambda to: velocities(
        (to(1e-3), to(2e-3)), limit=to(1.0), split=(to(0.25), to(0.75)), flow=to(1e-3)
    ),
}


@pytest.mark.parametrize("kind", ["float16", "float32", "float64"])
@pytest.mark.parametrize("rule", list(NUMPY_FLOAT_RULES.values()), ids=list(NUMPY_FLOAT_RULES))
def test_numpy_numbers_give_the_result_of_their_python_floats(
    rule: Callable[[Callable[[float], float]], object], kind: str
) -> None:
    scalar = getattr(np, kind)

    def numpy_value(value: float) -> float:
        return scalar(value)  # type: ignore[no-any-return]

    def python_value(value: float) -> float:
        return float(scalar(value))

    # repr, not ==: it also shows that no NumPy scalar reaches the result.
    assert repr(rule(numpy_value)) == repr(rule(python_value))


def test_a_negative_numpy_number_is_shown_as_given() -> None:
    # The message shows -0.1, the value as given, as for a Python float, not
    # -0.10000000149011612, the float it converts to.
    with pytest.raises(ValueError, match=r"^poured_mass_kg = -0\.1 must be positive$"):
        choke(np.float32(-0.1))  # type: ignore[arg-type]


# A count is any integer that operator.index accepts, such as a NumPy integer, as mrf-core
# accepts numbers.Real for a number; it is used as a Python int (issue #1672).
NUMPY_INTEGERS = ["int64", "int32", "uint8"]


@pytest.mark.parametrize("kind", NUMPY_INTEGERS)
@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_numpy_integer_count_gives_the_result_of_an_int(
    rule: Callable[[int], object], kind: str
) -> None:
    # repr, not ==: it also shows that no NumPy scalar reaches the result.
    assert repr(rule(getattr(np, kind)(3))) == repr(rule(3))


@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_numpy_integer_count_is_checked_like_an_int(rule: Callable[[int], object]) -> None:
    with pytest.raises(ValueError, match=r"= 0 must be at least 1$"):
        rule(np.int64(0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match=rf"= {MAX_COUNT + 1} is above {MAX_COUNT}, the software"):
        rule(np.int64(MAX_COUNT + 1))  # type: ignore[arg-type]


@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_zero_dimensional_integer_array_count_gives_the_result_of_an_int(
    rule: Callable[[int], object],
) -> None:
    # A count is what operator.index accepts, as in mrf-analysis, and that includes a 0-d
    # integer array (a check_finite number does not: a 0-d array is not a numbers.Real). It
    # is used as a Python int.
    assert repr(rule(np.array(3))) == repr(rule(3))  # type: ignore[arg-type]
    # Any other array is not a count.
    for count in (np.array([3]), np.array(3.0)):
        with pytest.raises(TypeError, match=r" must be an integer, got ndarray$"):
            rule(count)  # type: ignore[arg-type]


@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_count_that_is_not_an_integer_is_a_type_error(rule: Callable[[int], object]) -> None:
    # A bool (Python's or NumPy's) is not a count, nor is a float with an integral value.
    for count in (True, np.True_, 2.0, np.float32(2.0), "2"):
        with pytest.raises(TypeError, match=rf" must be an integer, got {type(count).__name__}$"):
            rule(count)  # type: ignore[arg-type]


@pytest.fixture
def default_int_max_str_digits() -> Generator[None]:
    """Run a test with Python's default int-to-str digit limit and restore the limit after."""
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.default_max_str_digits)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(previous)


@pytest.mark.usefixtures("default_int_max_str_digits")
@pytest.mark.parametrize("rule", list(COUNT_RULES.values()), ids=list(COUNT_RULES))
def test_a_negative_count_too_large_to_show_is_described(rule: Callable[[int], object]) -> None:
    # Formatting it would fail on Python's digit limit instead of giving the rule's message.
    with pytest.raises(ValueError, match=r"= an int too large to show must be at least 1$"):
        rule(-(10**5000))


@pytest.mark.usefixtures("default_int_max_str_digits")
def test_a_negative_fraction_too_large_to_show_is_described() -> None:
    # About -10, with more digits than Python turns into a str by default.
    mass = Fraction(-(10**5000) - 1, 10**4999)
    with pytest.raises(
        ValueError, match=r"^poured_mass_kg = a Fraction too large to show must be positive$"
    ):
        choke(mass)  # type: ignore[arg-type]


@pytest.mark.parametrize("above_m", [Fraction(1, 10**400), Fraction(-1, 10**400)])
def test_a_casting_height_above_the_gate_that_rounds_to_zero_is_rejected(
    above_m: Fraction,
) -> None:
    # Zero is a valid height above the gate, but a nonzero one is not silently made zero.
    with pytest.raises(
        ValueError,
        match=r"^casting_height_above_gate_m = .* is too small for a float: it rounds to zero$",
    ):
        effective_head_m(
            0.3,
            casting_height_above_gate_m=above_m,  # type: ignore[arg-type]
            casting_height_m=0.2,
        )


def test_the_count_limit_is_a_positive_integer() -> None:
    assert isinstance(MAX_COUNT, int)
    assert MAX_COUNT >= 1


def test_the_count_limit_is_one_thousand() -> None:
    # Issue #980: a software resource limit, not a physical value.
    assert MAX_COUNT == 1_000


def test_ingate_velocities_accept_areas_up_to_the_software_limit() -> None:
    result = velocities((1e-3,) * MAX_COUNT)
    assert len(result.value.ingates) == MAX_COUNT
    with pytest.raises(
        ValueError,
        match=rf"len\(ingate_areas_m2\) = {MAX_COUNT + 1} is above {MAX_COUNT}, the software "
        r"limit of the rules on the number of ingates or filters \(MAX_COUNT\)",
    ):
        velocities((1e-3,) * (MAX_COUNT + 1))


def test_ingate_velocities_check_the_count_before_the_areas() -> None:
    # Too many areas are rejected before each one is checked: the limit bounds the work.
    with pytest.raises(ValueError, match="software limit"):
        velocities((0.0,) * (MAX_COUNT + 1))


class _UnreadableAreas(Sequence[float]):
    """A sequence with a length but no readable areas: reading one fails the test."""

    def __init__(self, length: int) -> None:
        self._length = length

    def __len__(self) -> int:
        return self._length

    def __getitem__(self, index: Any) -> Any:
        pytest.fail("an area was read before the count was checked")


def test_ingate_velocities_check_the_length_before_reading_the_areas() -> None:
    # Too many areas are rejected from the length alone: none is read or copied.
    with pytest.raises(
        ValueError, match=rf"len\(ingate_areas_m2\) = {10 * MAX_COUNT} is above {MAX_COUNT}"
    ):
        velocities(_UnreadableAreas(10 * MAX_COUNT))  # type: ignore[arg-type]


def test_ingate_velocities_read_at_most_one_area_past_the_limit_of_an_iterator() -> None:
    read = 0

    def areas() -> Iterator[float]:
        # Far more areas than the limit; reading them all would be the unbounded work.
        nonlocal read
        for _ in range(100 * MAX_COUNT):
            read += 1
            yield 1e-3

    with pytest.raises(
        ValueError,
        match=rf"len\(ingate_areas_m2\) is above {MAX_COUNT}, the software limit of the rules "
        r"on the number of ingates or filters \(MAX_COUNT\)",
    ):
        velocities(areas())  # type: ignore[arg-type]
    assert read == MAX_COUNT + 1


def test_ingate_velocities_accept_an_iterator_of_areas_up_to_the_limit() -> None:
    result = velocities(iter((1e-3,) * MAX_COUNT))  # type: ignore[arg-type]
    assert len(result.value.ingates) == MAX_COUNT


def test_an_accepted_ingate_split_is_renormalized() -> None:
    # The fractions add up to 1 + 9e-10, inside SPLIT_SUM_TOLERANCE: accepted, and scaled
    # so that the ingate areas add up to the total to rounding, not to 9e-10.
    split = (0.5, 0.5 + 9e-10)
    areas = gating_areas(
        1e-3,
        ratio=(1.0, 2.0, 2.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=2,
        ingate_split=split,
    ).value
    assert math.fsum(areas.ingate_areas_m2) == pytest.approx(
        areas.ingate_total_m2, rel=4 * sys.float_info.epsilon, abs=0.0
    )
    first, second = areas.ingate_areas_m2
    assert second / first == pytest.approx(split[1] / split[0], rel=4 * sys.float_info.epsilon)


def _areas_with_split(split: Any) -> Result[GatingAreas]:
    return gating_areas(
        1e-3,
        ratio=(1.0, 2.0, 2.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=2,
        ingate_split=split,
    )


def _velocities_with_split(split: Any) -> Result[IngateVelocities]:
    return velocities((1e-3, 1e-3), split=split)


SPLIT_RULES = [
    pytest.param(_areas_with_split, "ingate_split", id="gating_areas"),
    pytest.param(_velocities_with_split, "flow_split", id="ingate_velocities"),
]


class _UnreadableSplit(Sequence[float]):
    """A split with a length but no readable fractions: reading one fails the test."""

    def __init__(self, length: int) -> None:
        self._length = length

    def __len__(self) -> int:
        return self._length

    def __getitem__(self, index: Any) -> Any:
        pytest.fail("a fraction was read before the length of the split was checked")


@pytest.mark.parametrize(("rule", "name"), SPLIT_RULES)
def test_a_split_is_rejected_from_its_length_before_a_fraction_is_read(
    rule: Callable[[Any], object], name: str
) -> None:
    # Far more fractions than ingates: checking each one would be work the count does not
    # bound, so the length alone rejects the split.
    with pytest.raises(
        ValueError, match=rf"^{name} has {100 * MAX_COUNT} fractions for 2 ingates$"
    ):
        rule(_UnreadableSplit(100 * MAX_COUNT))


@pytest.mark.parametrize(("rule", "name"), SPLIT_RULES)
def test_a_split_iterator_is_read_at_most_one_fraction_past_the_count(
    rule: Callable[[Any], object], name: str
) -> None:
    read = 0

    def split() -> Iterator[float]:
        nonlocal read
        for _ in range(100 * MAX_COUNT):
            read += 1
            yield 0.5

    with pytest.raises(ValueError, match=rf"^{name} has more than 2 fractions for 2 ingates$"):
        rule(split())
    assert read == 3


@pytest.mark.parametrize(("rule", "name"), SPLIT_RULES)
def test_a_short_split_iterator_is_rejected_with_its_length(
    rule: Callable[[Any], object], name: str
) -> None:
    with pytest.raises(ValueError, match=rf"^{name} has 1 fractions for 2 ingates$"):
        rule(iter((1.0,)))


def _ingate_areas(split: Any) -> tuple[float, ...]:
    return _areas_with_split(split).value.ingate_areas_m2


def _ingate_flows(split: Any) -> tuple[float, ...]:
    return tuple(ingate.flow_m3_per_s for ingate in _velocities_with_split(split).value.ingates)


@pytest.mark.parametrize(
    ("per_ingate", "expected"),
    [
        # ingate_total_m2 = 2 * 1e-3 m2 for the ratio 1:2:2 on a 1e-3 m2 sprue.
        pytest.param(_ingate_areas, (0.5e-3, 1.5e-3), id="gating_areas"),
        # The total flow of velocities() is 1e-3 m3/s.
        pytest.param(_ingate_flows, (0.25e-3, 0.75e-3), id="ingate_velocities"),
    ],
)
def test_a_split_iterator_of_the_right_length_is_used_in_order(
    per_ingate: Callable[[Any], tuple[float, ...]], expected: tuple[float, ...]
) -> None:
    # The fractions read from an iterator are the ones applied, in their order.
    assert per_ingate(iter((0.25, 0.75))) == pytest.approx(expected, rel=1e-14)
    assert per_ingate(iter((0.25, 0.75))) == pytest.approx(per_ingate((0.25, 0.75)), rel=1e-15)


@pytest.mark.parametrize(("rule", "name"), SPLIT_RULES)
def test_the_length_of_a_split_is_checked_before_its_fractions(
    rule: Callable[[Any], object], name: str
) -> None:
    # A bad fraction in a split of the wrong length: the length is reported.
    with pytest.raises(ValueError, match=rf"^{name} has 3 fractions for 2 ingates$"):
        rule((0.0, 0.5, 0.5))


# ---------------------------------------------------------------------------
# G5. Sprue taper
# ---------------------------------------------------------------------------


def test_sprue_taper_by_hand() -> None:
    # h_bottom / h_top = 4, so the entrance is twice the bottom area.
    result = sprue_top_area_m2(
        3e-4, metal_level_to_sprue_top_m=0.05, metal_level_to_sprue_bottom_m=0.2
    )
    assert result.value == pytest.approx(6e-4, rel=1e-15)
    assert result.unit == "m2"
    assert result.warnings == ()


@given(area=positive, h_top=positive, extra=positive)
def test_sprue_taper_keeps_the_flow_of_the_falling_stream(
    area: float, h_top: float, extra: float
) -> None:
    h_bottom = h_top + extra
    top = sprue_top_area_m2(
        area, metal_level_to_sprue_top_m=h_top, metal_level_to_sprue_bottom_m=h_bottom
    ).value
    # Continuity with v = sqrt(2 g h): A_top sqrt(h_top) = A_bottom sqrt(h_bottom).
    assert top * math.sqrt(h_top) == pytest.approx(area * math.sqrt(h_bottom), rel=1e-12)
    assert top > area


def test_messages_with_calculated_numbers_have_no_needless_digits() -> None:
    # Issue #2990. The numbers are what a float32 mesh and a sum of floats give.
    with pytest.raises(ValueError, match=r"H = 0\.05 m .* casting, 0\.07 m above the gate level"):
        effective_head_m(
            0.05,
            casting_height_above_gate_m=0.17000000074505806,
            casting_height_m=0.10000000149011612,
        )
    with pytest.raises(ValueError, match=r"bottom \(0\.1 m below .* entrance \(0\.3 m below it"):
        sprue_top_area_m2(
            1e-4, metal_level_to_sprue_top_m=0.1 + 0.2, metal_level_to_sprue_bottom_m=0.1
        )
    (warning,) = gating_areas(
        1e-3,
        ratio=(1.0, 1.1 * 1.1, 2.2 * 1.1),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=(),
        ingate_count=1,
    ).warnings
    assert "the gating ratio 1:1.21:2.42 was given without a source" in warning.message


def test_a_ratio_shows_the_difference_that_the_choke_depends_on() -> None:
    with pytest.raises(ValueError, match=r"ratio 1:0\.9999999:2 chokes at the runner"):
        choke_location((1.0, 0.9999999, 2.0), system_type=SystemType.UNPRESSURIZED)


@pytest.mark.parametrize("h_bottom", [0.1, 0.05])
def test_sprue_bottom_must_lie_below_the_entrance(h_bottom: float) -> None:
    with pytest.raises(ValueError, match="must lie below"):
        sprue_top_area_m2(
            1e-4, metal_level_to_sprue_top_m=0.1, metal_level_to_sprue_bottom_m=h_bottom
        )


# ---------------------------------------------------------------------------
# G6. Flow and ingate velocities
# ---------------------------------------------------------------------------


def test_pour_flow_by_hand() -> None:
    result = pour_flow_m3_per_s(70.0, liquid_density_kg_per_m3=7000.0, pour_time_s=10.0)
    assert result.value == pytest.approx(1e-3, rel=1e-15)
    assert result.unit == "m3/s"


def velocities(
    areas: tuple[float, ...],
    *,
    limit: float = 1.0,
    keys: tuple[str, ...] = KEY,
    verified: bool = True,
    split: tuple[float, ...] | None = None,
    flow: float = 1e-3,
) -> Result[IngateVelocities]:
    return ingate_velocities(
        flow,
        ingate_areas_m2=areas,
        velocity_limit_m_per_s=limit,
        velocity_limit_source_keys=keys,
        velocity_limit_verified=verified,
        flow_split=split,
    )


@given(
    areas=st.lists(positive, min_size=1, max_size=8),
    flow=st.floats(min_value=1e-6, max_value=1.0),
)
def test_ingate_flows_add_up_to_the_total_and_share_one_velocity(
    areas: list[float], flow: float
) -> None:
    result = ingate_velocities(
        flow,
        ingate_areas_m2=areas,
        velocity_limit_m_per_s=1e9,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
    ).value
    assert math.fsum(i.flow_m3_per_s for i in result.ingates) == pytest.approx(flow, rel=1e-12)
    expected = flow / math.fsum(areas)
    for ingate in result.ingates:
        assert ingate.velocity_m_per_s == pytest.approx(expected, rel=1e-12)


def test_given_flow_split_and_exceeded_limit_name_the_ingate() -> None:
    result = ingate_velocities(
        1e-3,
        ingate_areas_m2=(1e-3, 1e-3),
        velocity_limit_m_per_s=0.5,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
        flow_split=(0.25, 0.75),
    )
    first, second = result.value.ingates
    assert first.velocity_m_per_s == pytest.approx(0.25, rel=1e-15)
    assert second.velocity_m_per_s == pytest.approx(0.75, rel=1e-15)
    assert not first.exceeds_limit
    assert second.exceeds_limit
    assert result.unit == "m/s"
    assert result.source_keys == KEY
    (warning,) = result.warnings
    assert warning.code is WarningCode.INGATE_VELOCITY_EXCEEDED
    assert warning.quantity == INGATE_VELOCITY_QUANTITY
    assert warning.value == second.velocity_m_per_s
    assert warning.valid_range == ValidityRange(min=0.0, max=0.5, unit="m/s")
    assert "ingate 2 of 2" in warning.message
    assert "Fixture2000" in warning.message


@pytest.mark.parametrize(
    ("velocity_m_per_s", "text"),
    [(0.655694276244002, "0.655694 m/s"), (0.5000001, "0.5000001 m/s")],
)
def test_the_velocity_warning_is_rounded_but_never_to_the_limit(
    velocity_m_per_s: float, text: str
) -> None:
    # Issue #2990: 16 digits. The value of the warning stays exact.
    result = ingate_velocities(
        velocity_m_per_s,
        ingate_areas_m2=(1.0,),
        velocity_limit_m_per_s=0.5,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
    )
    (warning,) = result.warnings
    assert warning.value == velocity_m_per_s
    assert f"the metal velocity {text} is above the limit 0.5 m/s" in warning.message


def test_an_unverified_velocity_limit_is_rounded() -> None:
    result = ingate_velocities(
        0.1,
        ingate_areas_m2=(1.0,),
        velocity_limit_m_per_s=0.1 + 0.2,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=False,
    )
    (warning,) = result.warnings
    assert warning.value == 0.1 + 0.2
    assert "the ingate velocity limit 0.3 m/s (" in warning.message


def test_the_heights_of_a_warning_are_rounded_but_differ_where_they_do() -> None:
    noise = 1.4901161e-09  # the rounding of an STL coordinate
    result = effective_head_m(
        0.05, casting_height_above_gate_m=0.07 + noise, casting_height_m=0.1 + noise
    )
    message = warning_on(result, HEAD_QUANTITY).message
    assert "H = 50 mm is below the casting height above the gate level P = 70 mm" in message
    assert "fills up to 80 mm of its height of 100 mm" in message
    assert "H / P = 0.714286, is below 1.5" in warning_on(result, HEAD_RATIO_QUANTITY).message

    close = effective_head_m(
        0.07, casting_height_above_gate_m=0.07 + noise, casting_height_m=0.07 + noise / 2
    )
    message = warning_on(close, HEAD_QUANTITY).message
    shown = [float(text) for text in re.findall(r"(\d+(?:\.\d+)?) mm\b", message)]
    head, above, filled, height = shown
    assert head < above
    assert filled < height
    message = warning_on(close, CASTING_HEIGHT_ABOVE_GATE_QUANTITY).message
    found = re.search(
        r"level, (\S+) mm, is outside \[0, (\S+)\] mm .* clamped to (\S+) mm", message
    )
    assert found is not None
    above, height, clamped = map(float, found.groups())
    assert clamped < height < above


def test_a_head_ratio_just_below_its_limit_does_not_read_as_the_limit() -> None:
    result = effective_head_m(
        1.5 * (1.0 - 1e-9), casting_height_above_gate_m=1.0, casting_height_m=1.0
    )
    assert "H / P = 1.499999999, is below 1.5" in warning_on(result, HEAD_RATIO_QUANTITY).message


def test_a_riser_top_just_above_the_metal_level_does_not_read_as_level_with_it() -> None:
    def message(riser_top_m: float) -> str:
        result = effective_head_m(
            0.5,
            casting_height_above_gate_m=0.1,
            casting_height_m=0.1,
            riser_top_height_above_gate_m=riser_top_m,
        )
        return warning_on(result, RISER_TOP_QUANTITY).message

    assert "H = 500 mm does not exceed the highest riser top, 500 mm above" in message(0.5)
    assert "riser top, 500.000001 mm above" in message(0.500000001)


def test_an_accepted_flow_split_is_renormalized() -> None:
    # sum Q_i = Q to rounding (ADR 0016 section 9) for a split inside SPLIT_SUM_TOLERANCE.
    split = (0.5, 0.5 + 9e-10)
    result = velocities((1e-3, 1e-3), split=split).value
    flows = [ingate.flow_m3_per_s for ingate in result.ingates]
    assert math.fsum(flows) == pytest.approx(
        result.flow_m3_per_s, rel=4 * sys.float_info.epsilon, abs=0.0
    )
    assert flows[1] / flows[0] == pytest.approx(split[1] / split[0], rel=4 * sys.float_info.epsilon)


def test_a_velocity_at_the_limit_does_not_exceed_it() -> None:
    result = velocities((1e-3,), limit=1.0)
    assert result.warnings == ()


def assert_same_verdict(result: Result[IngateVelocities], *, exceeds: bool) -> None:
    """Every ingate has the verdict ``exceeds``, and the warnings name the same ingates."""
    ingates = result.value.ingates
    assert [ingate.exceeds_limit for ingate in ingates] == [exceeds] * len(ingates)
    exceeded = (WarningCode.INGATE_VELOCITY_EXCEEDED, INGATE_VELOCITY_QUANTITY)
    assert [(w.code, w.quantity) for w in result.warnings] == [exceeded] * (
        len(ingates) if exceeds else 0
    )


@pytest.mark.parametrize(
    ("flow", "areas"),
    [
        (0.000165, (0.00011,) * 3),
        (0.0009005, (0.000237, 0.000682, 0.000882)),
    ],
)
def test_ingates_sized_exactly_for_the_limit_do_not_exceed_it(
    flow: float, areas: tuple[float, ...]
) -> None:
    result = velocities(areas, limit=0.5, flow=flow)
    # The reported velocity is not moved to the limit.
    assert max(i.velocity_m_per_s for i in result.value.ingates) == math.nextafter(0.5, 1.0)
    assert_same_verdict(result, exceeds=False)


@pytest.mark.parametrize("limit", [0.5, 0.6, 0.8])
def test_equal_ingates_sized_for_the_limit_never_exceed_it(limit: float) -> None:
    for area_mm2 in range(100, 1001, 10):
        for count in range(1, 7):
            areas = (area_mm2 * 1e-6,) * count
            result = velocities(areas, limit=limit, flow=limit * math.fsum(areas))
            assert_same_verdict(result, exceeds=False)


@pytest.mark.parametrize("split", [None, (0.5, 0.5)])
@pytest.mark.parametrize(
    ("roundings", "exceeds"), [(-1.01, False), (0.99, False), (1.01, True), (100.0, True)]
)
def test_the_velocity_check_allows_the_rounding_of_a_mesh_volume_only(
    roundings: float, exceeds: bool, split: tuple[float, ...] | None
) -> None:
    # The flow is off its nominal value by this share of the rounding of an STL volume.
    flow = 1e-3 * (1.0 + roundings * CHART_MASS_RTOL)
    result = velocities((1e-3, 1e-3), limit=0.5, flow=flow, split=split)
    assert_same_verdict(result, exceeds=exceeds)
    for ingate in result.value.ingates:
        assert ingate.velocity_m_per_s == pytest.approx(flow / 2e-3, rel=1e-15, abs=0.0)
    assert [w.value for w in result.warnings] == [
        i.velocity_m_per_s for i in result.value.ingates if i.exceeds_limit
    ]


def test_the_velocity_tolerance_is_the_rounding_of_a_mesh_volume() -> None:
    assert gating.INGATE_VELOCITY_RTOL == CHART_MASS_RTOL


def test_an_ingate_sized_for_the_nominal_mass_of_an_stl_cube_does_not_exceed_the_limit() -> None:
    # A cube centered on the origin with its corners in mm rounded as an STL file keeps them,
    # poured in 4 s (fictitious values): this edge is rounded up.
    edge_mm = 100.3
    density = 8000.0
    nominal_m3 = (edge_mm * 1e-3) ** 3
    mesh_m3 = (2.0 * float(np.float32(edge_mm / 2.0)) * 1e-3) ** 3
    flow = pour_flow_m3_per_s(
        density * mesh_m3, liquid_density_kg_per_m3=density, pour_time_s=4.0
    ).value
    result = velocities((nominal_m3 / 4.0 / 0.5,), limit=0.5, flow=flow)
    (ingate,) = result.value.ingates
    assert ingate.velocity_m_per_s > 0.5 * (1.0 + 1e-9)
    assert_same_verdict(result, exceeds=False)


def test_an_unverified_limit_without_source_warns() -> None:
    # The velocity is 1 m/s.
    result = velocities((1e-3,), limit=2.0, keys=(), verified=False)
    # One warning is enough: a limit without a source has no verified one either (issue #3044).
    assert codes(result) == {(WarningCode.MISSING_SOURCE, VELOCITY_LIMIT_QUANTITY)}
    # The warning and the result name the limit itself, not the velocity.
    assert [warning.value for warning in result.warnings] == [2.0]
    assert result.value.velocity_limit_m_per_s == 2.0


def test_a_verified_limit_needs_a_source() -> None:
    with pytest.raises(ValueError, match="verified velocity limit needs source keys"):
        velocities((1e-3,), keys=(), verified=True)


def test_ingate_velocities_reject_bad_inputs() -> None:
    with pytest.raises(ValueError, match="at least one ingate"):
        velocities(())
    with pytest.raises(ValueError, match="must be positive"):
        velocities((1e-3, 0.0))
    with pytest.raises(ValueError, match="1 fractions for 2"):
        velocities((1e-3, 1e-3), split=(1.0,))
    with pytest.raises(TypeError, match="bool"):
        ingate_velocities(
            1e-3,
            ingate_areas_m2=(1e-3,),
            velocity_limit_m_per_s=1.0,
            velocity_limit_source_keys=KEY,
            velocity_limit_verified=1,  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# Qualitative layout checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("system", list(SystemType))
@pytest.mark.parametrize("position", list(FilterPosition))
@pytest.mark.parametrize("vortex", [False, True])
def test_velocity_reducer_check(system: SystemType, position: FilterPosition, vortex: bool) -> None:
    result = check_velocity_reducer(
        system_type=system, filter_position=position, has_vortex_element_or_trap=vortex
    )
    flagged = (
        system is SystemType.NATURALLY_PRESSURIZED
        and position is FilterPosition.NONE
        and not vortex
    )
    assert result.value is flagged
    assert result.unit == "1"
    expected = {(WarningCode.NO_VELOCITY_REDUCER, VELOCITY_REDUCER_QUANTITY)} if flagged else set()
    assert codes(result) == expected


@pytest.mark.parametrize("flag", ["no", 1, None])
def test_velocity_reducer_check_rejects_a_flag_that_is_not_a_bool(flag: object) -> None:
    # A truthy text such as "no" would drop the warning of this layout.
    with pytest.raises(TypeError, match="must be a bool"):
        check_velocity_reducer(
            system_type=SystemType.NATURALLY_PRESSURIZED,
            filter_position=FilterPosition.NONE,
            has_vortex_element_or_trap=flag,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize("gating", list(GatingType))
@pytest.mark.parametrize("position", list(FilterPosition))
def test_filter_free_fall_check(gating: GatingType, position: FilterPosition) -> None:
    result = check_filter_free_fall(gating_type=gating, filter_position=position)
    flagged = gating is GatingType.TOP and position is not FilterPosition.NONE
    assert result.value is flagged
    expected = {(WarningCode.FILTER_FREE_FALL, FILTER_POSITION_QUANTITY)} if flagged else set()
    assert codes(result) == expected


@pytest.mark.parametrize("element", list(GatingElement))
@pytest.mark.parametrize("position", list(FilterPosition))
def test_filter_choke_check(element: GatingElement, position: FilterPosition) -> None:
    result = check_filter_choke(filter_position=position, choke=element)
    flagged = position is not FilterPosition.NONE and element is not GatingElement.SPRUE_BOTTOM
    assert result.value is flagged
    expected = {(WarningCode.FILTER_REQUIRES_SPRUE_CHOKE, CHOKE_QUANTITY)} if flagged else set()
    assert codes(result) == expected


def test_filter_choke_check_on_a_pressurized_preset() -> None:
    element = choke_location((1.4, 1.2, 1.0), system_type=SystemType.PRESSURIZED).value
    result = check_filter_choke(filter_position="horizontal_at_sprue_base", choke=element)
    assert result.value is True


@pytest.mark.parametrize("runner", list(RunnerType))
@pytest.mark.parametrize("count", [1, 2, 5])
def test_series_runner_split_check(runner: RunnerType, count: int) -> None:
    result = check_series_runner_split(runner_type=runner, ingate_count=count)
    flagged = runner is RunnerType.SERIES_ONE_SIDE and count > 1
    assert result.value is flagged
    if flagged:
        (warning,) = result.warnings
        assert warning.code is WarningCode.SERIES_RUNNER_SPLIT
        assert warning.quantity == RUNNER_TYPE_QUANTITY
        assert warning.value == count
        assert "low confidence" in warning.message
    else:
        assert result.warnings == ()


@pytest.mark.parametrize("split", [None, (0.2, 0.8)])
def test_the_series_runner_warning_is_true_for_an_entered_flow_split_too(
    split: tuple[float, float] | None,
) -> None:
    velocities = ingate_velocities(
        1e-3,
        ingate_areas_m2=(1e-3, 1e-3),
        velocity_limit_m_per_s=1.0,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
        flow_split=split,
    ).value
    first, farthest = (ingate.velocity_m_per_s for ingate in velocities.ingates)
    # Only without an entered split is it an even one, so the warning cannot call it that.
    assert (first == farthest) is (split is None)
    (warning,) = check_series_runner_split(
        runner_type=RunnerType.SERIES_ONE_SIDE, ingate_count=len(velocities.ingates)
    ).warnings
    assert warning.message == (
        "2 ingates on a runner fed from one side: the flow may not split as calculated, and the "
        "first or the farthest ingate may be faster than shown (a rule of low confidence in the "
        "literature)"
    )


def test_layout_checks_reject_unknown_values() -> None:
    with pytest.raises(ValueError, match="gating_type must be one of"):
        check_filter_free_fall(gating_type="side", filter_position=FilterPosition.NONE)
    with pytest.raises(ValueError, match="filter_position must be one of"):
        check_filter_choke(filter_position="vertical", choke=GatingElement.INGATE)
    with pytest.raises(ValueError, match="runner_type must be one of"):
        check_series_runner_split(runner_type="ring", ingate_count=2)
    with pytest.raises(ValueError, match="system_type must be one of"):
        check_velocity_reducer(
            system_type="vacuum", filter_position="none", has_vortex_element_or_trap=False
        )


# ---------------------------------------------------------------------------
# G7. Filter area
# ---------------------------------------------------------------------------


def test_filter_area_by_both_criteria_the_larger_governs() -> None:
    # Capacity: 100 kg / (2 * 20000 kg/m2) = 2.5e-3 m2 per filter.
    # Choke: 3 * 1e-3 m2 / 2 = 1.5e-3 m2 per filter.
    result = filter_areas(
        100.0,
        filter_count=2,
        choke_area_m2=1e-3,
        capacity_kg_per_m2=20000.0,
        capacity_source_keys=KEY,
        filter_to_choke_ratio=3.0,
        filter_to_choke_ratio_source_keys=OTHER_KEY,
    )
    areas = result.value
    assert areas.from_capacity_m2 == pytest.approx(2.5e-3, rel=1e-15)
    assert areas.from_choke_m2 == pytest.approx(1.5e-3, rel=1e-15)
    assert areas.required_m2 == areas.from_capacity_m2
    assert areas.governing is FilterCriterion.CAPACITY
    assert result.unit == "m2"
    assert result.warnings == ()
    assert result.source_keys == (*KEY, *OTHER_KEY)
    assert areas.from_capacity_source_keys == KEY
    assert areas.from_choke_source_keys == OTHER_KEY


def test_filter_area_by_the_choke_when_it_is_larger() -> None:
    result = filter_areas(
        10.0,
        filter_count=1,
        choke_area_m2=1e-3,
        capacity_kg_per_m2=20000.0,
        capacity_source_keys=KEY,
        filter_to_choke_ratio=3.0,
        filter_to_choke_ratio_source_keys=OTHER_KEY,
    )
    assert result.value.governing is FilterCriterion.CHOKE
    assert result.value.required_m2 == pytest.approx(3e-3, rel=1e-15)


@pytest.mark.parametrize(
    ("capacity_keys", "ratio_keys", "quantity", "value"),
    [((), KEY, FILTER_CAPACITY_QUANTITY, 2e4), (KEY, (), FILTER_TO_CHOKE_RATIO_QUANTITY, 3.0)],
)
def test_the_source_of_one_filter_criterion_does_not_cover_the_other(
    capacity_keys: tuple[str, ...], ratio_keys: tuple[str, ...], quantity: str, value: float
) -> None:
    result = filter_areas(
        10.0,
        filter_count=1,
        choke_area_m2=1e-3,
        capacity_kg_per_m2=2e4,
        capacity_source_keys=capacity_keys,
        filter_to_choke_ratio=3.0,
        filter_to_choke_ratio_source_keys=ratio_keys,
    )
    (warning,) = result.warnings
    assert (warning.code, warning.quantity) == (WarningCode.MISSING_SOURCE, quantity)
    assert warning.value == value


def test_filter_area_names_the_choke_on_a_tie() -> None:
    # 2 kg / (1 * 4 kg/m2) = 0.5 m2 and 2 * 0.25 m2 / 1 = 0.5 m2, both exact.
    areas = filter_areas(
        2.0, filter_count=1, choke_area_m2=0.25, capacity_kg_per_m2=4.0, filter_to_choke_ratio=2.0
    ).value
    assert areas.from_capacity_m2 == areas.from_choke_m2 == areas.required_m2 == 0.5
    assert areas.governing is FilterCriterion.CHOKE


def test_filter_area_by_one_criterion_without_source() -> None:
    by_capacity = filter_areas(10.0, filter_count=1, choke_area_m2=1e-3, capacity_kg_per_m2=1e4)
    assert by_capacity.value.from_choke_m2 is None
    assert by_capacity.value.governing is FilterCriterion.CAPACITY
    assert codes(by_capacity) == {(WarningCode.MISSING_SOURCE, FILTER_CAPACITY_QUANTITY)}
    assert by_capacity.value.from_capacity_source_keys == ()
    assert by_capacity.value.from_choke_source_keys == ()
    by_choke = filter_areas(10.0, filter_count=1, choke_area_m2=1e-3, filter_to_choke_ratio=2.0)
    assert by_choke.value.from_capacity_m2 is None
    assert by_choke.value.required_m2 == pytest.approx(2e-3, rel=1e-15)
    assert codes(by_choke) == {(WarningCode.MISSING_SOURCE, FILTER_TO_CHOKE_RATIO_QUANTITY)}


def test_filter_area_needs_a_criterion_and_keys_need_a_value() -> None:
    with pytest.raises(ValueError, match="or both"):
        filter_areas(10.0, filter_count=1, choke_area_m2=1e-3)
    with pytest.raises(ValueError, match="without capacity_kg_per_m2"):
        filter_areas(
            10.0,
            filter_count=1,
            choke_area_m2=1e-3,
            capacity_source_keys=KEY,
            filter_to_choke_ratio=2.0,
        )
    with pytest.raises(ValueError, match="without filter_to_choke_ratio"):
        filter_areas(
            10.0,
            filter_count=1,
            choke_area_m2=1e-3,
            capacity_kg_per_m2=1e4,
            filter_to_choke_ratio_source_keys=KEY,
        )
    with pytest.raises(ValueError, match="at least 1"):
        filter_areas(10.0, filter_count=0, choke_area_m2=1e-3, filter_to_choke_ratio=2.0)


# ---------------------------------------------------------------------------
# G8, G9. Inversions
# ---------------------------------------------------------------------------


@given(mass=positive, time_s=positive, head=positive, mu=mus)
def test_mu_inversion_round_trips_the_choke(
    mass: float, time_s: float, head: float, mu: float
) -> None:
    area = choke(mass, time_s=time_s, head_m=head, mu=mu).value
    result = loss_coefficient_from_pour(
        mass,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        choke_area_m2=area,
        pour_time_s=time_s,
        effective_head_m=head,
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=G_KEY,
    )
    assert result.value == pytest.approx(mu, rel=1e-12)
    assert result.unit == "1"
    assert result.source_keys == G_KEY


def test_mu_above_one_is_returned_with_a_warning() -> None:
    area = choke(mu=1.0).value
    result = loss_coefficient_from_pour(
        MASS_KG,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        choke_area_m2=area / 2.0,
        pour_time_s=TIME_S,
        effective_head_m=HEAD_M,
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=(),
    )
    assert result.value == pytest.approx(2.0, rel=1e-14)
    assert codes(result) == {
        (WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_QUANTITY),
        (WarningCode.MISSING_SOURCE, GRAVITY_QUANTITY),
    }


# Fictitious pour whose G8 denominator rho_l A_ch t sqrt(2 g H_eff) is exact in binary in any
# order of multiplication: sqrt(2 * 8 * 0.25) = 2 m/s and A_ch = 2^-10 m2 give
# 7000 * 2^-10 * 10 * 2 = 136.71875 kg. For mu = 0.5 and mu = 1 (powers of two), a mass of mu
# times that gives mu_i = mu exactly; for other mu the quotient can be off by an ulp.
EXACT_GRAVITY_M_PER_S2 = 8.0
EXACT_HEAD_M = 0.25
EXACT_CHOKE_AREA_M2 = 2.0**-10
EXACT_MU_ONE_MASS_KG = 136.71875


def mu_of_exact_pour(mass_kg: float, *, gravity_source_keys: tuple[str, ...]) -> Result[float]:
    return loss_coefficient_from_pour(
        mass_kg,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        choke_area_m2=EXACT_CHOKE_AREA_M2,
        pour_time_s=TIME_S,
        effective_head_m=EXACT_HEAD_M,
        gravity_m_per_s2=EXACT_GRAVITY_M_PER_S2,
        gravity_source_keys=gravity_source_keys,
    )


def test_the_exact_pour_has_the_stated_denominator() -> None:
    speed = math.sqrt(2.0 * EXACT_GRAVITY_M_PER_S2 * EXACT_HEAD_M)
    assert speed == 2.0
    assert DENSITY_KG_PER_M3 * EXACT_CHOKE_AREA_M2 * TIME_S * speed == EXACT_MU_ONE_MASS_KG


@pytest.mark.parametrize("mu", [0.5, 1.0])
def test_mu_up_to_one_is_returned_without_a_limit_warning(mu: float) -> None:
    result = mu_of_exact_pour(mu * EXACT_MU_ONE_MASS_KG, gravity_source_keys=G_KEY)
    assert result.value == mu
    assert result.warnings == ()
    without_keys = mu_of_exact_pour(mu * EXACT_MU_ONE_MASS_KG, gravity_source_keys=())
    assert without_keys.value == mu
    assert codes(without_keys) == {(WarningCode.MISSING_SOURCE, GRAVITY_QUANTITY)}


def test_mu_just_above_one_is_returned_with_a_warning() -> None:
    # The next float above the mass of mu = 1 is one ulp above the denominator, so the
    # quotient rounds to the next float above 1.
    mass = math.nextafter(EXACT_MU_ONE_MASS_KG, math.inf)
    result = mu_of_exact_pour(mass, gravity_source_keys=G_KEY)
    assert result.value == math.nextafter(1.0, 2.0)
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_QUANTITY)}
    assert len(result.warnings) == 1
    assert result.warnings[0].value == result.value
    assert result.warnings[0].valid_range == gating.LOSS_COEFFICIENT_LIMITS
    assert "exclude the pour" in result.warnings[0].message


def test_a_pour_at_mu_one_can_be_flagged_by_rounding() -> None:
    # The bound has no rounding tolerance (issue #1675): a choke sized with mu = 1 gives back
    # the next float above 1 for this fictitious pour, so the pour is flagged, and choke_area_m2
    # does not accept that mu.
    area = choke(10.0, mu=1.0, time_s=5.0, head_m=0.15).value
    result = loss_coefficient_from_pour(
        10.0,
        liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
        choke_area_m2=area,
        pour_time_s=5.0,
        effective_head_m=0.15,
        gravity_m_per_s2=G_TEST,
        gravity_source_keys=G_KEY,
    )
    assert result.value == math.nextafter(1.0, 2.0)
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_QUANTITY)}
    with pytest.raises(ValueError, match="loss_coefficient"):
        choke(mu=result.value)


@given(mass=positive, coefficient=positive, basis=st.sampled_from(list(MassBasis)))
def test_s_inversion_round_trips_the_pour_time(
    mass: float, coefficient: float, basis: MassBasis
) -> None:
    tau = pour_time_sqrt_mass_s(
        mass,
        mass_basis=basis,
        coefficient_s_per_sqrt_kg=coefficient,
        coefficient_mass_basis=basis,
        coefficient_source_keys=KEY,
    ).value
    result = pour_time_coefficient_from_pour(mass, pour_time_s=tau, mass_basis=basis.value)
    assert result.value.coefficient_s_per_sqrt_kg == pytest.approx(coefficient, rel=1e-12)
    assert result.value.mass_basis is basis
    assert result.warnings == ()


@given(mass=positive, pour_time=positive, basis=st.sampled_from(list(MassBasis)))
def test_s_from_a_pour_gives_back_its_pour_time(
    mass: float, pour_time: float, basis: MassBasis
) -> None:
    # The other direction: G2 with the s of G9 gives back the measured pour time.
    s = pour_time_coefficient_from_pour(mass, pour_time_s=pour_time, mass_basis=basis)
    tau = pour_time_sqrt_mass_s(
        mass,
        mass_basis=basis,
        coefficient_s_per_sqrt_kg=s.value.coefficient_s_per_sqrt_kg,
        coefficient_mass_basis=s.value.mass_basis,
        coefficient_source_keys=KEY,
    )
    assert tau.value == pytest.approx(pour_time, rel=1e-12)
    assert tau.unit == "s"


def test_s_inversion_by_hand() -> None:
    result = pour_time_coefficient_from_pour(25.0, pour_time_s=10.0, mass_basis=MassBasis.CASTING)
    assert result.value.coefficient_s_per_sqrt_kg == pytest.approx(2.0, rel=1e-15)
    assert result.value.mass_basis is MassBasis.CASTING
    assert result.unit == "s/kg^0.5"


def test_the_unit_of_s_is_an_si_unit_and_that_of_the_profile() -> None:
    # The result unit of G9 is the unit a foundry profile states s in (ADR 0017), so a
    # calibrated s can be stored in the profile as it is.
    result = pour_time_coefficient_from_pour(25.0, pour_time_s=10.0, mass_basis="casting")
    assert is_si_unit(result.unit)
    assert result.unit == SQRT_MASS_COEFFICIENT_UNIT


def test_the_pour_time_coefficient_holds_only_s_and_its_mass_basis() -> None:
    # s is returned in s/kg^0.5 itself; no s^2 in s2/kg next to it (issue #451).
    assert set(PourTimeCoefficient.model_fields) == {"coefficient_s_per_sqrt_kg", "mass_basis"}


# ---------------------------------------------------------------------------
# Dimensional consistency
# ---------------------------------------------------------------------------

# Another consistent unit system: lengths in L meters, masses in M kilograms, times in T
# seconds. A quantity of dimension L^a M^b T^c has the number value / (L^a M^b T^c) there.
SYSTEMS = [(0.01, 0.001, 60.0), (0.3048, 0.45359237, 1.0), (1e3, 1e3, 1e-2)]


@pytest.mark.parametrize(("length", "mass", "time"), SYSTEMS)
def test_the_rules_are_dimensionally_consistent(length: float, mass: float, time: float) -> None:
    def to(value: float, a: float, b: float, c: float) -> float:
        return value / float(length**a * mass**b * time**c)

    def back(value: float, a: float, b: float, c: float) -> float:
        return value * float(length**a * mass**b * time**c)

    rho = to(DENSITY_KG_PER_M3, -3, 1, 0)
    g = to(G_TEST, 1, 0, -2)

    head = effective_head_m(
        to(0.3, 1, 0, 0),
        casting_height_above_gate_m=to(0.1, 1, 0, 0),
        casting_height_m=to(0.25, 1, 0, 0),
    ).value
    reference_head = effective_head_m(
        0.3, casting_height_above_gate_m=0.1, casting_height_m=0.25
    ).value
    assert back(head, 1, 0, 0) == pytest.approx(reference_head, rel=1e-12)

    area = choke(
        to(MASS_KG, 0, 1, 0), density=rho, time_s=to(TIME_S, 0, 0, 1), head_m=head, gravity=g
    ).value
    reference_area = choke(head_m=reference_head).value
    assert back(area, 2, 0, 0) == pytest.approx(reference_area, rel=1e-12)

    mu = loss_coefficient_from_pour(
        to(MASS_KG, 0, 1, 0),
        liquid_density_kg_per_m3=rho,
        choke_area_m2=area,
        pour_time_s=to(TIME_S, 0, 0, 1),
        effective_head_m=head,
        gravity_m_per_s2=g,
        gravity_source_keys=G_KEY,
    ).value
    assert mu == pytest.approx(MU, rel=1e-12)

    flow = pour_flow_m3_per_s(
        to(MASS_KG, 0, 1, 0), liquid_density_kg_per_m3=rho, pour_time_s=to(TIME_S, 0, 0, 1)
    ).value
    reference_flow = pour_flow_m3_per_s(
        MASS_KG, liquid_density_kg_per_m3=DENSITY_KG_PER_M3, pour_time_s=TIME_S
    ).value
    assert back(flow, 3, 0, -1) == pytest.approx(reference_flow, rel=1e-12)

    ingate_areas = (2e-4, 3e-4)
    scaled = ingate_velocities(
        flow,
        ingate_areas_m2=[to(a, 2, 0, 0) for a in ingate_areas],
        velocity_limit_m_per_s=to(0.5, 1, 0, -1),
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
    )
    reference = ingate_velocities(
        reference_flow,
        ingate_areas_m2=ingate_areas,
        velocity_limit_m_per_s=0.5,
        velocity_limit_source_keys=KEY,
        velocity_limit_verified=True,
    )
    for ours, theirs in zip(scaled.value.ingates, reference.value.ingates, strict=True):
        assert back(ours.velocity_m_per_s, 1, 0, -1) == pytest.approx(
            theirs.velocity_m_per_s, rel=1e-12
        )
        assert ours.exceeds_limit is theirs.exceeds_limit
    assert codes(scaled) == codes(reference)

    scaled_areas = gating_areas(
        area,
        ratio=(1.0, 2.0, 3.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=2,
        ingate_split=(0.25, 0.75),
    ).value
    reference_areas = gating_areas(
        reference_area,
        ratio=(1.0, 2.0, 3.0),
        system_type=SystemType.UNPRESSURIZED,
        ratio_source_keys=KEY,
        ingate_count=2,
        ingate_split=(0.25, 0.75),
    ).value
    assert scaled_areas.choke is reference_areas.choke
    for ours_m2, theirs_m2 in zip(
        (
            scaled_areas.sprue_bottom_m2,
            scaled_areas.runner_m2,
            scaled_areas.ingate_total_m2,
            *scaled_areas.ingate_areas_m2,
        ),
        (
            reference_areas.sprue_bottom_m2,
            reference_areas.runner_m2,
            reference_areas.ingate_total_m2,
            *reference_areas.ingate_areas_m2,
        ),
        strict=True,
    ):
        assert back(ours_m2, 2, 0, 0) == pytest.approx(theirs_m2, rel=1e-12)

    top = sprue_top_area_m2(
        area,
        metal_level_to_sprue_top_m=to(0.05, 1, 0, 0),
        metal_level_to_sprue_bottom_m=to(0.25, 1, 0, 0),
    ).value
    reference_top = sprue_top_area_m2(
        reference_area, metal_level_to_sprue_top_m=0.05, metal_level_to_sprue_bottom_m=0.25
    ).value
    assert back(top, 2, 0, 0) == pytest.approx(reference_top, rel=1e-12)

    filters = filter_areas(
        to(MASS_KG, 0, 1, 0),
        filter_count=2,
        choke_area_m2=area,
        capacity_kg_per_m2=to(2e4, -2, 1, 0),
        capacity_source_keys=KEY,
        filter_to_choke_ratio=3.0,
        filter_to_choke_ratio_source_keys=KEY,
    ).value
    reference_filters = filter_areas(
        MASS_KG,
        filter_count=2,
        choke_area_m2=reference_area,
        capacity_kg_per_m2=2e4,
        capacity_source_keys=KEY,
        filter_to_choke_ratio=3.0,
        filter_to_choke_ratio_source_keys=KEY,
    ).value
    assert back(filters.required_m2, 2, 0, 0) == pytest.approx(
        reference_filters.required_m2, rel=1e-12
    )
    assert filters.governing is reference_filters.governing

    # s has dimension T M^-1/2.
    tau = pour_time_sqrt_mass_s(
        to(MASS_KG, 0, 1, 0),
        mass_basis=MassBasis.GROSS_POURED,
        coefficient_s_per_sqrt_kg=to(2.0, 0, -0.5, 1),
        coefficient_mass_basis=MassBasis.GROSS_POURED,
        coefficient_source_keys=KEY,
    ).value
    assert back(tau, 0, 0, 1) == pytest.approx(2.0 * math.sqrt(MASS_KG), rel=1e-12)
    s = pour_time_coefficient_from_pour(
        to(MASS_KG, 0, 1, 0), pour_time_s=tau, mass_basis=MassBasis.GROSS_POURED
    ).value.coefficient_s_per_sqrt_kg
    assert back(s, 0, -0.5, 1) == pytest.approx(2.0, rel=1e-12)


def test_the_sprue_taper_is_independent_of_gravity() -> None:
    # Dimensional check: the taper has no g, so it depends only on the height ratio.
    first = sprue_top_area_m2(
        1.0, metal_level_to_sprue_top_m=1.0, metal_level_to_sprue_bottom_m=3.0
    )
    second = sprue_top_area_m2(
        1.0, metal_level_to_sprue_top_m=10.0, metal_level_to_sprue_bottom_m=30.0
    )
    assert first.value == pytest.approx(second.value, rel=1e-15)


# ---------------------------------------------------------------------------
# Rejection of non-finite and non-positive inputs
# ---------------------------------------------------------------------------

BAD_NUMBERS = [0.0, -1.0, math.nan, math.inf, -math.inf]


def _scalar_calls() -> list[tuple[str, Callable[[float], object]]]:
    return [
        (
            "head_m",
            lambda x: effective_head_m(x, casting_height_above_gate_m=0.0, casting_height_m=0.1),
        ),
        (
            "casting_height_m",
            lambda x: effective_head_m(0.3, casting_height_above_gate_m=0.0, casting_height_m=x),
        ),
        (
            "riser_top_height_above_gate_m",
            lambda x: effective_head_m(
                0.3,
                casting_height_above_gate_m=0.0,
                casting_height_m=0.1,
                riser_top_height_above_gate_m=x,
            ),
        ),
        (
            "mass_kg",
            lambda x: pour_time_sqrt_mass_s(
                x,
                mass_basis="casting",
                coefficient_s_per_sqrt_kg=1.0,
                coefficient_mass_basis="casting",
                coefficient_source_keys=KEY,
            ),
        ),
        (
            "coefficient_s_per_sqrt_kg",
            lambda x: pour_time_sqrt_mass_s(
                1.0,
                mass_basis="casting",
                coefficient_s_per_sqrt_kg=x,
                coefficient_mass_basis="casting",
                coefficient_source_keys=KEY,
            ),
        ),
        (
            "mass_kg",
            lambda x: pour_time_chart_s(
                x,
                mass_basis="casting",
                chart=CHART,
                chart_mass_basis="casting",
                chart_source_keys=KEY,
            ),
        ),
        ("pour_time_s", pour_time_manual_s),
        ("poured_mass_kg", lambda x: choke(x)),
        ("liquid_density_kg_per_m3", lambda x: choke(density=x)),
        ("pour_time_s", lambda x: choke(time_s=x)),
        ("effective_head_m", lambda x: choke(head_m=x)),
        ("loss_coefficient", lambda x: choke(mu=x)),
        ("gravity_m_per_s2", lambda x: choke(gravity=x)),
        (
            "choke_area_m2",
            lambda x: gating_areas(
                x,
                ratio=(1.0, 2.0, 2.0),
                system_type="unpressurized",
                ratio_source_keys=KEY,
                ingate_count=1,
            ),
        ),
        (
            "sprue_bottom_area_m2",
            lambda x: sprue_top_area_m2(
                x, metal_level_to_sprue_top_m=0.1, metal_level_to_sprue_bottom_m=0.2
            ),
        ),
        (
            "metal_level_to_sprue_top_m",
            lambda x: sprue_top_area_m2(
                1e-4, metal_level_to_sprue_top_m=x, metal_level_to_sprue_bottom_m=0.2
            ),
        ),
        (
            "poured_mass_kg",
            lambda x: pour_flow_m3_per_s(x, liquid_density_kg_per_m3=7e3, pour_time_s=1.0),
        ),
        ("flow_m3_per_s", lambda x: velocities((1e-3,), flow=x)),
        ("velocity_limit_m_per_s", lambda x: velocities((1e-3,), limit=x)),
        (
            "capacity_kg_per_m2",
            lambda x: filter_areas(10.0, filter_count=1, choke_area_m2=1e-3, capacity_kg_per_m2=x),
        ),
        (
            "filter_to_choke_ratio",
            lambda x: filter_areas(
                10.0, filter_count=1, choke_area_m2=1e-3, filter_to_choke_ratio=x
            ),
        ),
        (
            "choke_area_m2",
            lambda x: loss_coefficient_from_pour(
                10.0,
                liquid_density_kg_per_m3=7e3,
                choke_area_m2=x,
                pour_time_s=1.0,
                effective_head_m=0.1,
                gravity_m_per_s2=G_TEST,
                gravity_source_keys=G_KEY,
            ),
        ),
        (
            "pour_time_s",
            lambda x: pour_time_coefficient_from_pour(10.0, pour_time_s=x, mass_basis="casting"),
        ),
        (
            "mass_kg",
            lambda x: pour_time_coefficient_from_pour(x, pour_time_s=10.0, mass_basis="casting"),
        ),
        (
            "metal_level_to_sprue_bottom_m",
            lambda x: sprue_top_area_m2(
                1e-4, metal_level_to_sprue_top_m=0.1, metal_level_to_sprue_bottom_m=x
            ),
        ),
        (
            "liquid_density_kg_per_m3",
            lambda x: pour_flow_m3_per_s(1.0, liquid_density_kg_per_m3=x, pour_time_s=1.0),
        ),
        (
            "pour_time_s",
            lambda x: pour_flow_m3_per_s(1.0, liquid_density_kg_per_m3=7e3, pour_time_s=x),
        ),
        ("ingate_areas_m2", lambda x: velocities((1e-3, x))),
        (
            "poured_mass_kg",
            lambda x: filter_areas(x, filter_count=1, choke_area_m2=1e-3, capacity_kg_per_m2=1e4),
        ),
        (
            "choke_area_m2",
            lambda x: filter_areas(
                10.0, filter_count=1, choke_area_m2=x, filter_to_choke_ratio=2.0
            ),
        ),
        ("poured_mass_kg", lambda x: _pour_mu(mass=x)),
        ("liquid_density_kg_per_m3", lambda x: _pour_mu(density=x)),
        ("pour_time_s", lambda x: _pour_mu(time_s=x)),
        ("effective_head_m", lambda x: _pour_mu(head_m=x)),
        ("gravity_m_per_s2", lambda x: _pour_mu(gravity=x)),
    ]


def _pour_mu(
    *,
    mass: float = 10.0,
    density: float = 7e3,
    time_s: float = 1.0,
    head_m: float = 0.1,
    gravity: float = G_TEST,
) -> Result[float]:
    return loss_coefficient_from_pour(
        mass,
        liquid_density_kg_per_m3=density,
        choke_area_m2=1e-3,
        pour_time_s=time_s,
        effective_head_m=head_m,
        gravity_m_per_s2=gravity,
        gravity_source_keys=G_KEY,
    )


@pytest.mark.parametrize("bad", BAD_NUMBERS)
@pytest.mark.parametrize(("name", "call"), _scalar_calls())
def test_non_finite_and_non_positive_inputs_are_rejected(
    name: str, call: Callable[[float], object], bad: float
) -> None:
    with pytest.raises(ValueError, match=name):
        call(bad)


def test_the_casting_height_above_gate_must_be_finite() -> None:
    with pytest.raises(ValueError, match="casting_height_above_gate_m"):
        effective_head_m(0.3, casting_height_above_gate_m=math.nan, casting_height_m=0.1)


def test_non_numbers_are_type_errors() -> None:
    with pytest.raises(TypeError, match="must be a number"):
        choke(mass_kg="100")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="must be a number"):
        pour_time_manual_s(True)


def test_results_that_underflow_are_rejected() -> None:
    with pytest.raises(ValueError, match="floating-point range"):
        choke(1e-300, density=1e300)


def _subnormal_calls() -> list[tuple[str, Callable[[], object]]]:
    # Inputs whose result (or an intermediate value) is a subnormal float: a nonzero value
    # below sys.float_info.min that has lost precision. At least one call per rule family,
    # except G5: with normal inputs A_top >= A_bottom is never subnormal, and subnormal
    # inputs are rejected (test_subnormal_inputs_are_rejected). Every input is a normal float.
    return [
        (
            "effective_head_m",
            # H = P = C = 3e-308 is normal, and H_eff = H / 2 = 1.5e-308 is subnormal.
            lambda: effective_head_m(
                3e-308, casting_height_above_gate_m=3e-308, casting_height_m=3e-308
            ),
        ),
        (
            "the casting height that fills",
            # C' = C - (P - H) = 5e-309 is subnormal; H, P and C are normal.
            lambda: effective_head_m(
                2.5e-308, casting_height_above_gate_m=5e-308, casting_height_m=3e-308
            ),
        ),
        (
            "pour_time_s",
            lambda: pour_time_sqrt_mass_s(
                1e-20,
                mass_basis="casting",
                coefficient_s_per_sqrt_kg=1e-300,
                coefficient_mass_basis="casting",
                coefficient_source_keys=KEY,
            ),
        ),
        ("choke_area_m2", lambda: choke(1e-300, density=1e12)),
        # Partial products of the G3 denominator rho_l mu t sqrt(2 g H): one is subnormal,
        # the full denominator and the choke area are normal again.
        (
            "rho_l mu in the denominator of choke_area_m2",
            lambda: choke(density=1.2345678901234567e-300, mu=1.2345678901234567e-10, time_s=1e10),
        ),
        (
            "rho_l mu t in the denominator of choke_area_m2",
            lambda: choke(density=1e-200, mu=1e-50, time_s=1e-60, gravity=1e10, head_m=5e9),
        ),
        ("2 g H", lambda: choke(gravity=1e-160, head_m=1e-160)),
        (
            "ingate_areas_m2\\[0\\]",
            lambda: gating_areas(
                1e-300,
                ratio=(1.0, 2.0, 2.0),
                system_type=SystemType.UNPRESSURIZED,
                ratio_source_keys=KEY,
                ingate_count=2,
                ingate_split=(1e-11, 1.0 - 1e-11),
            ),
        ),
        # The choke (sprue bottom) is 1e-20 of the ingate number: A_ch / r_choke is subnormal.
        (
            "scale of the gating ratio",
            lambda: gating_areas(
                1e-300,
                ratio=(1e10, 1e20, 1e20),
                system_type=SystemType.UNPRESSURIZED,
                ratio_source_keys=KEY,
                ingate_count=1,
            ),
        ),
        (
            "flow_m3_per_s",
            lambda: pour_flow_m3_per_s(1e-300, liquid_density_kg_per_m3=1e5, pour_time_s=1e5),
        ),
        (
            "denominator of flow_m3_per_s",
            lambda: pour_flow_m3_per_s(1e-305, liquid_density_kg_per_m3=1e-160, pour_time_s=1e-155),
        ),
        # A given split whose sum is inside SPLIT_SUM_TOLERANCE but above 1 is scaled by
        # that sum: the smallest normal fraction becomes subnormal, while the area or flow
        # it gives would be normal again.
        (
            "ingate_split\\[0\\] scaled by the sum of ingate_split",
            lambda: gating_areas(
                1e3,
                ratio=(1.0, 2.0, 2.0),
                system_type=SystemType.UNPRESSURIZED,
                ratio_source_keys=KEY,
                ingate_count=2,
                ingate_split=(sys.float_info.min, 1.0 + 5e-10),
            ),
        ),
        (
            "flow_split\\[0\\] scaled by the sum of flow_split",
            lambda: velocities(
                (1e-3, 1e-3), flow=1e10, limit=1e20, split=(sys.float_info.min, 1.0 + 5e-10)
            ),
        ),
        ("velocity of ingate 1", lambda: velocities((1e10,), flow=1e-300)),
        # Area-proportional split: ingate 1 has a subnormal share of the total area.
        ("fraction of ingate 1", lambda: velocities((1e-300, 1e10), flow=1e10, limit=10.0)),
        ("flow of ingate 1", lambda: velocities((1e-10, 1.0), flow=1e-300)),
        (
            "from_capacity_m2",
            lambda: filter_areas(
                1e-300, filter_count=1, choke_area_m2=1e-3, capacity_kg_per_m2=1e10
            ),
        ),
        (
            "from_choke_m2",
            lambda: filter_areas(
                10.0, filter_count=1, choke_area_m2=1e-300, filter_to_choke_ratio=1e-10
            ),
        ),
        ("loss_coefficient", lambda: _pour_mu(mass=1e-300, density=1e10, time_s=1e5)),
        # Partial products of the G8 denominator rho_l A_ch t sqrt(2 g H), with A_ch = 1e-3.
        (
            "rho_l A_ch in the denominator of loss_coefficient",
            lambda: _pour_mu(mass=1e-300, density=1e-306, time_s=1e10),
        ),
        (
            "rho_l A_ch t in the denominator of loss_coefficient",
            lambda: _pour_mu(mass=1e-301, density=1e-300, time_s=1e-10, gravity=1e13, head_m=1e13),
        ),
        (
            "coefficient_s_per_sqrt_kg",
            lambda: pour_time_coefficient_from_pour(
                1e308, pour_time_s=1e-160, mass_basis="casting"
            ),
        ),
    ]


@pytest.mark.parametrize(("name", "call"), _subnormal_calls())
def test_subnormal_results_are_rejected(name: str, call: Callable[[], object]) -> None:
    with pytest.raises(ValueError, match=f"{name} = .* is outside the normal floating-point"):
        call()


SUBNORMALS = [
    math.ulp(0.0),  # the smallest subnormal float, 5e-324
    1e-310,
    math.nextafter(sys.float_info.min, 0.0),  # the largest subnormal float
]


@pytest.mark.parametrize("subnormal", SUBNORMALS)
@pytest.mark.parametrize(("name", "call"), _scalar_calls())
def test_subnormal_inputs_are_rejected(
    name: str, call: Callable[[float], object], subnormal: float
) -> None:
    with pytest.raises(ValueError, match=f"{name}.* must be a normal float, not subnormal"):
        call(subnormal)


@pytest.mark.parametrize("subnormal", [*SUBNORMALS, *(-value for value in SUBNORMALS)])
def test_a_subnormal_casting_height_above_gate_is_rejected(subnormal: float) -> None:
    # P may be zero and is clamped with a warning when negative, but a nonzero P must be a
    # normal float like every other gating input (issue #504).
    with pytest.raises(
        ValueError, match=r"casting_height_above_gate_m = .* must be a normal float, not subnormal"
    ):
        effective_head_m(1.0, casting_height_above_gate_m=subnormal, casting_height_m=1.0)


def test_a_zero_casting_height_above_gate_is_still_allowed() -> None:
    result = effective_head_m(1.0, casting_height_above_gate_m=0.0, casting_height_m=1.0)
    assert result.value == 1.0
    assert result.warnings == ()


def test_a_subnormal_p_over_c_is_accepted() -> None:
    # P / C = 1e-308 is subnormal and may underflow without an error. With H >= P the term
    # P (P / C) / 2, about 5e-309, is far below one step of H, so this only checks that the
    # underflow is accepted and H_eff equals H.
    result = effective_head_m(1.0, casting_height_above_gate_m=1.0, casting_height_m=1e308)
    assert result.value == pytest.approx(1.0, rel=1e-15)


@pytest.mark.parametrize("subnormal", SUBNORMALS)
def test_subnormal_split_fractions_are_rejected(subnormal: float) -> None:
    match = r"split\[0\] = .* must be a normal float, not subnormal"
    with pytest.raises(ValueError, match=f"ingate_{match}"):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=2,
            ingate_split=(subnormal, 1.0),
        )
    with pytest.raises(ValueError, match=f"flow_{match}"):
        velocities((1e-3, 1e-3), split=(subnormal, 1.0))


@pytest.mark.parametrize("subnormal", SUBNORMALS)
def test_a_chart_with_subnormal_times_is_rejected(subnormal: float) -> None:
    chart = PiecewiseLinearTable.from_points((1.0, 2.0), (6.0, subnormal), x_unit="kg", y_unit="s")
    # The same message as for every other subnormal input; the subnormal time is the
    # smallest one, since the times are checked positive first.
    match = r"min\(chart\.y\) = .* must be a normal float, not subnormal \(below the smallest"
    with pytest.raises(ValueError, match=match):
        pour_time_chart_s(
            1.5,
            mass_basis=MassBasis.CASTING,
            chart=chart,
            chart_mass_basis=MassBasis.CASTING,
            chart_source_keys=KEY,
        )


def test_the_smallest_normal_result_is_returned() -> None:
    # sys.float_info.min itself is a normal float and is kept.
    result = pour_flow_m3_per_s(sys.float_info.min, liquid_density_kg_per_m3=1.0, pour_time_s=1.0)
    assert result.value == sys.float_info.min


def test_sums_that_overflow_are_rejected() -> None:
    # Finite positive parts whose sum overflows: a ValueError, not an OverflowError.
    with pytest.raises(ValueError, match="floating-point range"):
        gating_areas(
            1e-4,
            ratio=(1.0, 2.0, 2.0),
            system_type=SystemType.UNPRESSURIZED,
            ratio_source_keys=KEY,
            ingate_count=2,
            ingate_split=(1e308, 1e308),
        )
    with pytest.raises(ValueError, match="floating-point range"):
        velocities((1e308, 1e308))


def test_source_keys_are_checked() -> None:
    with pytest.raises(TypeError, match="not a string"):
        choke_area_m2(
            MASS_KG,
            liquid_density_kg_per_m3=DENSITY_KG_PER_M3,
            pour_time_s=TIME_S,
            effective_head_m=HEAD_M,
            loss_coefficient=MU,
            loss_coefficient_source_keys="Fixture2000",  # type: ignore[arg-type]
            gravity_m_per_s2=G_TEST,
            gravity_source_keys=G_KEY,
            mold_class=MoldClass.SAND,
        )
    with pytest.raises(ValueError, match="not a valid BibTeX key"):
        velocities((1e-3,), keys=("not a key",))
