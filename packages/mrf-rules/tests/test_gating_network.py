"""Tests for mrfoundry.rules.gating_network, by hand calculation.

All areas, levels and coefficients are fictitious and chosen for easy arithmetic. ``g`` is 0.5
in most tests, so that ``v^2 / (2 g) = v^2``: the velocity head of 2 m/s is then 4 m.
"""

import itertools
import math
import random
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mrfoundry.core.validity import Result, WarningCode
from mrfoundry.rules.fill_profile import effective_head_from_fill_profile
from mrfoundry.rules.gating import (
    GRAVITY_QUANTITY,
    choke_area_m2,
    ingate_velocities,
    pour_flow_m3_per_s,
)
from mrfoundry.rules.gating_network import (
    INGATE_WITHOUT_FLOW_QUANTITY,
    MAX_SEGMENTS,
    NETWORK_LOSS_QUANTITY,
    PRESSURE_HEAD_QUANTITY,
    NetworkFilling,
    NetworkFlow,
    NetworkSegment,
    fill_through_network,
    network_flow_from_level,
    network_split_of_flow,
)

G = 0.5
KEYS = ("FakeLoss2000",)


def segment(
    name: str,
    fed_by: str | None,
    area: float,
    *,
    level: float = 0.0,
    loss: float = 0.0,
    feeding: float = 0.0,
    friction: float = 0.0,
    length: float = 1.0,
    diameter: float = 1.0,
    start_area: float | None = None,
    start_level: float | None = None,
) -> NetworkSegment:
    return NetworkSegment(
        name=name,
        fed_by=fed_by,
        area_m2=area,
        end_level_m=level,
        loss_coefficient=loss,
        feeding_loss_coefficient=feeding,
        friction_factor=friction,
        length_m=length,
        hydraulic_diameter_m=diameter,
        loss_source_keys=KEYS,
        start_area_m2=start_area,
        start_level_m=0.0 if fed_by is None and start_level is None else start_level,
    )


def flow_at(
    segments: list[NetworkSegment], level: float, casting: float | None = None
) -> Result[NetworkFlow]:
    return network_flow_from_level(
        segments,
        metal_level_m=level,
        gravity_m_per_s2=G,
        gravity_source_keys=("FakeGravity2000",),
        casting_metal_level_m=casting,
    )


def split_of(
    segments: list[NetworkSegment], flow: float, casting: float | None = None
) -> Result[NetworkFlow]:
    return network_split_of_flow(
        segments,
        flow_m3_per_s=flow,
        gravity_m_per_s2=G,
        gravity_source_keys=("FakeGravity2000",),
        casting_metal_level_m=casting,
    )


def by_name(result: Result[NetworkFlow]) -> dict[str, float]:
    return {item.name: item.flow_m3_per_s for item in result.value.segments}


def series(count: int, **branch: float) -> list[NetworkSegment]:
    """A sprue and a one-sided runner with ``count`` equal ingates at level 0, one per part."""
    segments = [segment("sprue", None, 2.0, start_level=-1.0, level=-1.0)]
    before = "sprue"
    for number in range(1, count + 1):
        if number > 1:
            segments.append(segment(f"run{number}", before, 2.0, level=-1.0, loss=0.1))
            before = f"run{number}"
        segments.append(segment(f"gate{number}", before, 0.5, **branch))
    return segments


# ---------------------------------------------------------------------------
# One ingate: the calculation of today
# ---------------------------------------------------------------------------


def test_one_ingate_without_losses_is_free_fall() -> None:
    # v^2 = 4, so v = 2 and Q = 6.
    result = flow_at([segment("gate", None, 3.0, start_level=-9.0)], 4.0)
    assert result.value.flow_m3_per_s == pytest.approx(6.0)
    assert result.value.segments[0].velocity_m_per_s == pytest.approx(2.0)
    assert result.value.runs_full
    assert result.warnings == ()


def test_losses_of_one_path_add_up_by_hand() -> None:
    # Ingate A = 1: exit 1, local 2, friction 0.5 * 4 / 2 = 1: 4 Q^2. Sprue A = 2 with K = 4:
    # 4 Q^2 / 4 = Q^2. Junction 3 at the velocity of the sprue: 3 Q^2 / 4. In all 5.75 Q^2.
    segments = [
        segment("sprue", None, 2.0, loss=4.0, level=-9.0, start_level=-9.0),
        segment("gate", "sprue", 1.0, loss=2.0, friction=0.5, length=4.0, diameter=2.0, feeding=3),
    ]
    assert flow_at(segments, 23.0).value.flow_m3_per_s == pytest.approx(2.0)
    needed = split_of(segments, 2.0).value
    assert needed.metal_level_m == pytest.approx(23.0)


def test_one_ingate_gives_the_choke_formula_of_today() -> None:
    # A loss coefficient K on the choke alone is mu = 1 / sqrt(1 + K).
    loss, gravity, head = 1.5, 9.81, 0.2
    mu = 1 / math.sqrt(1 + loss)
    area = choke_area_m2(
        20.0,
        liquid_density_kg_per_m3=7000.0,
        pour_time_s=8.0,
        effective_head_m=head,
        loss_coefficient=mu,
        loss_coefficient_source_keys=KEYS,
        gravity_m_per_s2=gravity,
        gravity_source_keys=KEYS,
        mold_class="sand",
    ).value
    today = pour_flow_m3_per_s(20.0, liquid_density_kg_per_m3=7000.0, pour_time_s=8.0).value
    result = network_flow_from_level(
        [segment("gate", None, area, loss=loss)],
        metal_level_m=head,
        gravity_m_per_s2=gravity,
        gravity_source_keys=KEYS,
    )
    assert result.value.flow_m3_per_s == pytest.approx(today, rel=1e-12)
    velocities = ingate_velocities(
        today,
        ingate_areas_m2=[area],
        velocity_limit_m_per_s=1.0,
        velocity_limit_source_keys=KEYS,
        velocity_limit_verified=False,
    ).value
    assert result.value.segments[0].velocity_m_per_s == pytest.approx(
        velocities.ingates[0].velocity_m_per_s, rel=1e-12
    )


@pytest.mark.parametrize(
    ("levels", "volumes"),
    [
        ((0.0, 0.3), (0.0, 0.01)),
        ((-0.1, 0.0, 0.05, 0.2, 0.3), (0.0, 0.002, 0.003, 0.009, 0.01)),
    ],
)
def test_one_ingate_fills_in_the_time_of_the_effective_head_of_today(
    levels: tuple[float, ...], volumes: tuple[float, ...]
) -> None:
    head, area, loss = 0.5, 4e-4, 0.8
    effective = effective_head_from_fill_profile(
        head, levels_above_gate_m=levels, cumulative_volumes_m3=volumes
    ).value.effective_head_m
    speed = math.sqrt(2 * 9.81 * effective / (1 + loss))
    result = fill_through_network(
        [segment("gate", None, area, loss=loss)],
        metal_level_m=head,
        gravity_m_per_s2=9.81,
        gravity_source_keys=KEYS,
        levels_m=levels,
        cumulative_volumes_m3=volumes,
    ).value
    assert result.fill_time_s == pytest.approx(volumes[-1] / (area * speed), rel=1e-12)
    assert result.fill_time_min_s <= result.fill_time_s <= result.fill_time_max_s
    assert result.ingate_volumes_m3 == pytest.approx((volumes[-1],))


# ---------------------------------------------------------------------------
# The split
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("casting", [None, 1.0])
def test_without_losses_the_split_is_that_of_today(casting: float | None) -> None:
    # All ingates have the head of the basin, so one velocity: flows as the areas.
    segments = [segment("sprue", None, 9.0, level=-5.0, start_level=-5.0)]
    segments += [segment(f"g{n}", "sprue", area) for n, area in enumerate((1.0, 2.0, 3.0))]
    result = flow_at(segments, 5.0, casting)
    fractions = [item.flow_fraction for item in result.value.segments[1:]]
    assert fractions == pytest.approx([1 / 6, 2 / 6, 3 / 6])


def test_loss_in_one_ingate_divides_by_hand() -> None:
    # Ingates 1 and 1/sqrt(1 + 3) = 1/2 per root of the head: 2/3 and 1/3.
    segments = [
        segment("sprue", None, 9.0, level=-5.0, start_level=-5.0),
        segment("a", "sprue", 1.0),
        segment("b", "sprue", 1.0, loss=3.0),
    ]
    flows = by_name(split_of(segments, 6.0))
    assert flows == pytest.approx({"sprue": 6.0, "a": 4.0, "b": 2.0})


def test_with_own_losses_alone_the_nearest_ingate_is_the_fastest() -> None:
    result = split_of(series(4, loss=0.1), 1.0)
    gates = [item.velocity_m_per_s for item in result.value.segments if item.is_ingate]
    assert all(near > far for near, far in itertools.pairwise(gates))


def test_a_junction_loss_can_make_the_farthest_ingate_the_fastest() -> None:
    # So the coefficients decide even the sign of the error of the equal split.
    result = split_of(series(4, loss=0.1, feeding=1.0), 1.0)
    gates = [item.velocity_m_per_s for item in result.value.segments if item.is_ingate]
    assert all(near < far for near, far in itertools.pairwise(gates))


def test_junction_loss_by_hand() -> None:
    # Sprue A = 1, ingates A = 1; "a" also loses the velocity head of the sprue. With
    # Q = q_a + q_b: q_a^2 + Q^2 = q_b^2, so (Q - q_b)^2 + Q^2 = q_b^2, q_b = Q.
    # With K_f = 1/2: Q^2 - 2 Q q_b + Q^2 / 2 = 0, so q_b = 3/4 Q and q_a = 1/4 Q.
    segments = [
        segment("sprue", None, 1.0, level=-9.0, start_level=-9.0),
        segment("a", "sprue", 1.0, feeding=0.5),
        segment("b", "sprue", 1.0),
    ]
    assert by_name(split_of(segments, 4.0)) == pytest.approx({"sprue": 4.0, "a": 1.0, "b": 3.0})


def test_a_symmetric_central_runner_splits_equally() -> None:
    segments = [segment("sprue", None, 4.0, level=-1.0, start_level=-1.0, loss=0.3)]
    for side in ("left", "right"):
        segments.append(segment(side, "sprue", 3.0, level=-1.0, friction=0.05, length=9.0))
        segments.append(segment(f"{side} near", side, 1.0, feeding=0.4))
        segments.append(segment(f"{side} end", side, 3.0, level=-1.0, friction=0.05, length=5.0))
        segments.append(segment(f"{side} far", f"{side} end", 1.0, level=0.2, loss=0.7))
    flows = by_name(flow_at(segments, 3.0))
    for name in ("", " near", " far"):
        assert flows["left" + name] == flows["right" + name]


def test_the_split_at_one_level_does_not_depend_on_flow_or_gravity() -> None:
    segments = series(5, loss=0.2, feeding=0.7)
    reference = [item.flow_fraction for item in split_of(segments, 1.0).value.segments]
    for flow, gravity in ((1e-4, 9.81), (30.0, 1.6)):
        other = network_split_of_flow(
            segments, flow_m3_per_s=flow, gravity_m_per_s2=gravity, gravity_source_keys=KEYS
        ).value
        assert [item.flow_fraction for item in other.segments] == pytest.approx(
            reference, rel=1e-12
        )


def test_the_order_of_the_segments_changes_nothing() -> None:
    segments = series(5, loss=0.2, feeding=0.7)
    segments[2] = replace(segments[2], end_level_m=0.3)
    reference = by_name(flow_at(segments, 2.0))
    shuffler = random.Random(1)
    for _ in range(10):
        shuffler.shuffle(segments)
        assert by_name(flow_at(segments, 2.0)) == pytest.approx(reference, rel=1e-12)


# ---------------------------------------------------------------------------
# Ingates at different levels, submerged ingates
# ---------------------------------------------------------------------------


def two_levels(upper: float = 3.0) -> list[NetworkSegment]:
    return [
        segment("sprue", None, 1e6, level=-5.0, start_level=-5.0),
        segment("low", "sprue", 1.0, level=0.0),
        segment("high", "sprue", 1.0, level=upper),
    ]


def test_open_ingates_at_two_levels_by_hand() -> None:
    # Heads 4 and 1: velocities 2 and 1.
    result = flow_at(two_levels(), 4.0)
    assert by_name(result) == pytest.approx({"sprue": 3.0, "low": 2.0, "high": 1.0})


def test_submerged_ingates_see_the_level_in_the_casting() -> None:
    # Metal at 1.75 m covers the lower one only: heads 2.25 and 1.
    result = flow_at(two_levels(), 4.0, 1.75)
    assert by_name(result) == pytest.approx({"sprue": 2.5, "low": 1.5, "high": 1.0})
    # At 3.75 m both are covered: heads 0.25.
    result = flow_at(two_levels(), 4.0, 3.75)
    assert by_name(result) == pytest.approx({"sprue": 1.0, "low": 0.5, "high": 0.5})
    assert result.value.segments[1].end_pressure_head_m == pytest.approx(3.75)


def test_an_ingate_above_the_head_gets_no_metal_and_a_warning() -> None:
    result = flow_at(two_levels(4.5), 4.0)
    assert by_name(result) == pytest.approx({"sprue": 2.0, "low": 2.0, "high": 0.0})
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == INGATE_WITHOUT_FLOW_QUANTITY
    assert warning.value == pytest.approx(-0.5)
    assert "'high'" in warning.message


def test_nearly_equal_levels_give_the_result_of_equal_levels() -> None:
    # Two ways of the solver: one resistance for equal levels, a search for unequal ones.
    segments = series(6, loss=0.2, feeding=0.7)
    same = by_name(flow_at(segments, 2.0))
    segments[2] = replace(segments[2], end_level_m=1e-13)
    assert by_name(flow_at(segments, 2.0)) == pytest.approx(same, rel=1e-9)


# ---------------------------------------------------------------------------
# Runs full
# ---------------------------------------------------------------------------


def test_a_runner_that_the_ingates_empty_does_not_run_full() -> None:
    # Ingates 2, runner 1: v = 2 at the ingates and 4 in the runner. Its pressure head is
    # 4 - 16 = -12 m at the level of the ingates.
    segments = [segment("runner", None, 1.0), segment("gate", "runner", 2.0)]
    result = flow_at(segments, 4.0)
    assert not result.value.runs_full
    assert [w.quantity for w in result.warnings] == [PRESSURE_HEAD_QUANTITY]
    assert result.warnings[0].value == pytest.approx(-12.0)
    # An expansion loss of 3 / 4 at the velocity of the runner is 12 / 16 of it: with it the
    # flow is Q^2 (1/4 + 3/4) = 4 and the pressure head is 4 - 4 = 0: just full.
    segments[1] = replace(segments[1], feeding_loss_coefficient=0.75)
    assert flow_at(segments, 4.0).value.runs_full


def test_a_straight_sprue_has_too_low_a_pressure_at_its_top_and_a_tapered_one_has_not() -> None:
    # Basin level 4, sprue from 3 to 0 with A = 1 at its end: v = 2 there.
    straight = [segment("sprue", None, 1.0, start_level=3.0)]
    result = flow_at(straight, 4.0)
    assert result.value.segments[0].start_pressure_head_m == pytest.approx(-3.0)
    assert not result.value.runs_full
    # The free stream has A = 2 at 1 m below the basin level (G5): the pressure is that of air.
    tapered = [replace(straight[0], start_area_m2=2.0)]
    assert flow_at(tapered, 4.0).value.runs_full


# ---------------------------------------------------------------------------
# Limits and monotonic behavior
# ---------------------------------------------------------------------------


def test_a_very_large_loss_closes_an_ingate() -> None:
    segments = series(3, loss=0.1)
    closed = [
        replace(item, loss_coefficient=1e18) if item.name == "gate1" else item for item in segments
    ]
    without = [item for item in segments if item.name != "gate1"]
    flows, expected = by_name(split_of(closed, 1.0)), by_name(split_of(without, 1.0))
    assert flows["gate1"] < 1e-8
    for name, value in expected.items():
        assert flows[name] == pytest.approx(value, rel=1e-7)


@st.composite
def networks(draw: st.DrawFn) -> list[NetworkSegment]:
    size = st.floats(min_value=0.1, max_value=5.0)
    loss = st.one_of(st.just(0.0), st.floats(min_value=1e-3, max_value=5.0))
    count = draw(st.integers(min_value=1, max_value=8))
    segments = [
        segment("0", None, draw(size), level=-9.0, loss=draw(loss), start_level=-9.0),
    ]
    for number in range(1, count):
        segments.append(
            segment(
                str(number),
                str(draw(st.integers(min_value=0, max_value=number - 1))),
                draw(size),
                level=draw(st.sampled_from([0.0, 0.0, 0.3, 0.7])),
                loss=draw(loss),
                feeding=draw(loss),
            )
        )
    if count == 1:
        segments[0] = replace(segments[0], end_level_m=0.0)
    return segments


@settings(max_examples=150, deadline=None)
@given(networks())
def test_mass_and_energy_are_conserved(segments: list[NetworkSegment]) -> None:
    value = flow_at(segments, 1.0).value
    flows = {item.name: item for item in value.segments}
    assert value.max_head_error_m < 1e-9
    for item in segments:
        fed = [flows[s.name].flow_m3_per_s for s in segments if s.fed_by == item.name]
        if fed:
            assert flows[item.name].flow_m3_per_s == pytest.approx(math.fsum(fed), rel=1e-14)
    # The same network driven by its own flow needs the same metal level.
    back = split_of(segments, value.flow_m3_per_s).value
    assert back.metal_level_m == pytest.approx(1.0, rel=1e-9)


@settings(max_examples=100, deadline=None)
@given(networks(), st.data())
def test_flow_rises_with_the_head_and_falls_with_losses_and_the_level_in_the_casting(
    segments: list[NetworkSegment], data: st.DataObject
) -> None:
    flow = flow_at(segments, 1.0).value.flow_m3_per_s
    slack = 1 + 1e-9
    assert flow_at(segments, 1.1).value.flow_m3_per_s > flow
    assert flow_at(segments, 1.0, 0.5).value.flow_m3_per_s <= flow * slack
    chosen = data.draw(st.integers(min_value=0, max_value=len(segments) - 1))
    lossy = list(segments)
    lossy[chosen] = replace(lossy[chosen], loss_coefficient=lossy[chosen].loss_coefficient + 1)
    before, after = by_name(flow_at(segments, 1.0)), by_name(flow_at(lossy, 1.0))
    assert after["0"] <= before["0"] * slack
    assert after[str(chosen)] <= before[str(chosen)] * slack


def test_filling_through_two_levels_starts_low_and_ends_through_both() -> None:
    result = fill_through_network(
        two_levels(),
        metal_level_m=4.0,
        gravity_m_per_s2=G,
        gravity_source_keys=KEYS,
        levels_m=[0.0, 3.0, 3.75],
        cumulative_volumes_m3=[0.0, 6.0, 7.5],
    ).value
    # Flows 2 + 1, 1 + 1 and 0.5 + 0.5: times 2 * 6 / 5 and 2 * 1.5 / 3.
    assert result.fill_time_s == pytest.approx(2.4 + 1.0)
    assert (result.fill_time_min_s, result.fill_time_max_s) == pytest.approx((2.75, 4.5))
    # Through the lower one 6 * 3 / 5 and half of 1.5.
    assert result.ingate_volumes_m3 == pytest.approx((3.6 + 0.75, 2.4 + 0.75))
    assert result.ingate_peak_velocities_m_per_s == pytest.approx((2.0, 1.0))


def filling(
    segments: list[NetworkSegment], level: float, levels: list[float], volumes: list[float]
) -> Result[NetworkFilling]:
    return fill_through_network(
        segments,
        metal_level_m=level,
        gravity_m_per_s2=G,
        gravity_source_keys=("FakeGravity2000",),
        levels_m=levels,
        cumulative_volumes_m3=volumes,
    )


def test_filling_is_also_solved_at_the_ingate_levels() -> None:
    # Below 0.25 m the ingate is open: 0.25 / 0.3 at the speed sqrt(0.051). Above it the speed
    # falls to sqrt(0.001) for the rest.
    gate = [segment("gate", None, 1.0, level=0.25, start_level=-9.0)]
    result = filling(gate, 0.301, [0.0, 0.3], [0.0, 1.0]).value
    fast, slow = math.sqrt(0.051), math.sqrt(0.001)
    assert result.levels_m == (0.0, 0.25, 0.3)
    assert result.fill_time_s == pytest.approx(0.25 / 0.3 / fast + 2 * (0.05 / 0.3) / (fast + slow))


def test_the_peak_velocity_of_an_ingate_is_where_the_metal_reaches_it() -> None:
    segments = [
        segment("sprue", None, 1.0, level=-5.0, start_level=-5.0, loss=0.5),
        segment("low", "sprue", 1.0),
        segment("high", "sprue", 0.3, level=0.4),
    ]
    coarse = filling(segments, 1.0, [0.0, 0.6], [0.0, 0.6]).value
    fine = filling(segments, 1.0, [n / 100 for n in range(61)], [n / 100 for n in range(61)]).value
    assert coarse.ingate_peak_velocities_m_per_s == pytest.approx(
        fine.ingate_peak_velocities_m_per_s, rel=1e-12
    )


@pytest.mark.parametrize("upper", [3.0, -0.5])
def test_an_ingate_outside_the_casting_is_an_error(upper: float) -> None:
    with pytest.raises(ValueError, match=r"'high' discharges at .* outside the casting"):
        filling(two_levels(upper), 4.0, [0.0, 1.0], [0.0, 1.0])


def test_filling_keeps_one_warning_per_segment_whatever_its_name() -> None:
    segments = [segment("sprue", None, 1.0, level=-1.0, start_level=0.0)]
    segments += [segment(name, "sprue", 3.0, start_level=2.0) for name in ("g:1", "g:2")]
    result = filling(segments, 1.0, [0.0, 0.5], [0.0, 1.0])
    named = [w.message for w in result.warnings if w.quantity == PRESSURE_HEAD_QUANTITY]
    assert sum("'g:1'" in text for text in named) == 1
    assert sum("'g:2'" in text for text in named) == 1


# ---------------------------------------------------------------------------
# Sources and errors
# ---------------------------------------------------------------------------


def test_losses_and_gravity_without_a_source_give_warnings() -> None:
    result = network_flow_from_level(
        [replace(segment("gate", None, 1.0), loss_source_keys=())],
        metal_level_m=1.0,
        gravity_m_per_s2=G,
        gravity_source_keys=(),
    )
    assert [(w.code, w.quantity) for w in result.warnings] == [
        (WarningCode.MISSING_SOURCE, GRAVITY_QUANTITY),
        (WarningCode.MISSING_SOURCE, NETWORK_LOSS_QUANTITY),
    ]


@pytest.mark.parametrize(
    ("segments", "message"),
    [
        ([], "at least one"),
        ([segment("a", None, 1.0), segment("b", None, 1.0)], "not 2"),
        ([segment("a", None, 1.0), segment("a", "a", 1.0)], "two segments"),
        ([segment("a", None, 1.0), segment("b", "x", 1.0)], "unknown"),
        ([segment("a", None, 1.0), segment("b", "c", 1.0), segment("c", "b", 1.0)], "loop"),
        ([segment("a", None, 1.0, feeding=1.0)], "root"),
        ([segment("a", None, 1.0, loss=-0.1)], "must not be negative"),
        ([segment("a", None, 0.0)], "must be positive"),
        ([segment(str(n), None, 1.0) for n in range(MAX_SEGMENTS + 1)], "at most"),
        ([segment("a", None, 1e-200)], "floating-point range"),
    ],
)
def test_a_network_that_cannot_be_calculated_is_an_error(
    segments: list[NetworkSegment], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        flow_at(segments, 1.0)


def test_a_metal_level_below_every_ingate_is_an_error() -> None:
    with pytest.raises(ValueError, match="no metal flows"):
        flow_at(two_levels(), 0.0)


def test_a_dry_runner_does_not_run_full() -> None:
    segments = [
        segment("sprue", None, 10.0, level=-5.0, start_level=-5.0),
        segment("low", "sprue", 1.0),
        segment("run", "sprue", 1.0, level=6.0),
        segment("up", "run", 1.0, level=5.0),
    ]
    assert not flow_at(segments, 4.0).value.runs_full


@pytest.mark.parametrize("loss", [1e6, 1e10, 1e14])
def test_a_dominant_loss_keeps_the_digits_behind_it(loss: float) -> None:
    # Q = 1 / sqrt(loss) to first order. Behind the sprue x = h loss, with the levels 0 and 0.1:
    # sqrt(x) + sqrt(x - 0.1) = 1, so sqrt(x) = 0.55.
    segments = [
        segment("sprue", None, 1.0, loss=loss, level=-5.0, start_level=-5.0),
        segment("low", "sprue", 1.0),
        segment("high", "sprue", 1.0, level=0.1 / loss),
    ]
    value = flow_at(segments, 1.0).value
    assert value.segments[1].flow_fraction == pytest.approx(0.55, rel=2 / loss + 1e-12)
    back = split_of(segments, value.flow_m3_per_s).value
    assert back.flow_m3_per_s == pytest.approx(value.flow_m3_per_s, rel=1e-12)


def test_a_dominant_junction_loss_is_not_a_division_by_zero() -> None:
    segments = [
        segment("sprue", None, 1.0, level=-5.0, start_level=-5.0),
        segment("a", "sprue", 1.0, feeding=1e16),
        segment("b", "sprue", 1.0, feeding=1e16),
    ]
    fractions = [item.flow_fraction for item in flow_at(segments, 1.0).value.segments]
    assert fractions == pytest.approx([1.0, 0.5, 0.5])


def test_a_network_that_takes_too_long_is_an_error() -> None:
    # A complete binary tree with 32 ingates, all at different levels within 1 mm.
    segments = [segment("1", None, 8.0, level=-1.0, start_level=-1.0)]
    for number in range(2, 64):
        level = (number * 7 % 32) / 32e3 if number >= 32 else -1.0
        segments.append(
            segment(str(number), str(number // 2), 1.0, level=level, loss=0.3, feeding=0.4)
        )
    with pytest.raises(ValueError, match="too long"):
        flow_at(segments, 2.0)


def test_with_a_negative_junction_loss_several_solutions_exist_so_it_is_refused() -> None:
    # Head 1 at a junction; the branches take 1 and sqrt(1 - 1.6 + F^2 / 2) of the flow F.
    for total in (2 - math.sqrt(0.8), 2 + math.sqrt(0.8)):
        assert 1 + math.sqrt(1 - 1.6 + total**2 / 2) == pytest.approx(total)
    with pytest.raises(ValueError, match="must not be negative"):
        flow_at([two_levels()[0], segment("a", "sprue", 1.0, feeding=-0.5)], 1.0)


def test_an_ingate_exactly_at_its_threshold_gets_no_metal_and_spoils_nothing() -> None:
    # The root loses as much as the velocity head of "a": half of 0.05 m is left at the junction,
    # which is the level of "b".
    segments = [
        segment("root", None, 1e-5, loss=1.0, level=-1.0, start_level=-1.0),
        segment("a", "root", 1e-5),
        segment("b", "root", 1e-3, level=0.025),
    ]
    result = flow_at(segments, 0.05)
    flows = by_name(result)
    assert flows["b"] == 0.0
    assert flows["a"] == pytest.approx(1e-5 * math.sqrt(0.025), rel=1e-12)
    assert [w.quantity for w in result.warnings] == [INGATE_WITHOUT_FLOW_QUANTITY]
