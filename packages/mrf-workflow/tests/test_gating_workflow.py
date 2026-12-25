"""Tests of the gating calculation from the casting model to the ingate velocities (ADR 0016).

Every input is fictitious: round numbers that make the arithmetic easy to follow, not values of
a real alloy, foundry or filter, and source keys that name no real source. The tests check that
the steps are put together correctly, not the physics of the model.
"""

import dataclasses
import json
import math
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.fill_profile import (
    FILL_HEAD_ERROR_QUANTITY,
    FILL_VOLUME_QUANTITY,
    MAX_LAYER_COUNT,
    fill_volume_profile,
)
from mrfoundry.analysis.gating_inputs import (
    CASTING_HEIGHT_ABOVE_GATE_QUANTITY,
    casting_heights,
    mass_balance,
    snap_ingates,
)
from mrfoundry.core.profile import EffectiveHeadMethod
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.rules import gating as rules
from mrfoundry.rules.fill_profile import effective_head_from_fill_profile
from mrfoundry.workflow import (
    DENSITY_LIQUID_QUANTITY,
    DENSITY_SOLID_QUANTITY,
    ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    ENTERED_INGATE_AREA_QUANTITY,
    INGATE_ABOVE_METAL_QUANTITY,
    INGATE_LEVEL_QUANTITY,
    LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY,
    OPEN_INGATE_AREA_QUANTITY,
    POURED_MASS_QUANTITY,
    RISER_VOLUME_QUANTITY,
    ChartPourTime,
    FilterInput,
    GatingCalculation,
    GatingInputs,
    GatingRatioInput,
    GatingSizing,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    PourTimeInput,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)
from mrfoundry.workflow import gating as gating_module

UP_Z = (0.0, 0.0, 1.0)
Point = tuple[float, float, float]


def _boxes(*boxes: tuple[Point, Point]) -> SurfaceMesh:
    mesh = boxes_union_mesh(list(boxes))
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _box(lower: Point, upper: Point) -> SurfaceMesh:
    return _boxes((lower, upper))


def _pyramid(height: float, half_width: float, *, point_up: bool) -> SurfaceMesh:
    """Square pyramid with its lowest level at z = 0."""
    base, tip = (0.0, height) if point_up else (height, 0.0)
    a = half_width
    vertices = [(-a, -a, base), (a, -a, base), (a, a, base), (-a, a, base), (0.0, 0.0, tip)]
    faces = np.array([(0, 2, 1), (0, 3, 2), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])
    return SurfaceMesh.from_arrays(np.array(vertices), faces if point_up else faces[:, ::-1])


BOX = _box((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))
"""Fictitious casting of 2 liters: a box 0.1 m high."""

INGATES = (IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.0)))


def _mu(method: EffectiveHeadMethod | None, **changes: Any) -> LossCoefficientInput:
    """Fictitious loss coefficient calibrated with the effective heads of ``method``."""
    mu = LossCoefficientInput(value=0.5, source_keys=("FakeMu2000",), effective_head_method=method)
    return dataclasses.replace(mu, **changes)


def _inputs(**changes: Any) -> GatingInputs:
    """Fictitious inputs for :data:`BOX`, with a bottom gate."""
    inputs = GatingInputs(
        gate_level_m=0.0,
        metal_level_m=0.2,
        density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
        gating_mass_kg=5.0,
        loss_coefficient=_mu("fill_profile"),
        gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
        mold_class="sand",
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)),
            mass_basis="gross_poured",
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
        ),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
        ),
        ingates=INGATES,
        riser_volumes_m3=(0.0005,),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
            filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
        ),
    )
    return dataclasses.replace(inputs, **changes)


def _sizing(result: Result[GatingCalculation]) -> GatingSizing:
    assert result.value.sizing is not None
    return result.value.sizing


def _velocities(result: Result[GatingCalculation]) -> rules.IngateVelocities:
    velocities = _sizing(result).velocities
    assert velocities is not None
    return velocities


def _found(result: Result[GatingCalculation]) -> list[tuple[WarningCode, str]]:
    return [(warning.code, warning.quantity) for warning in result.warnings]


def _warning(result: Result[GatingCalculation], quantity: str) -> RuleWarning:
    (warning,) = [w for w in result.warnings if w.quantity == quantity]
    return warning


# ---------------------------------------------------------------------------
# The runner type
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("runner_type", list(rules.RunnerType))
def test_the_runner_type_changes_nothing_but_the_warning(runner_type: rules.RunnerType) -> None:
    without = calculate_gating(BOX, UP_Z, _inputs())
    result = calculate_gating(BOX, UP_Z, _inputs(runner_type=runner_type))
    assert repr(result.value) == repr(without.value)
    assert result.source_keys == without.source_keys
    if runner_type is rules.RunnerType.CENTRAL:
        assert result.warnings == without.warnings
    else:
        warning = _warning(result, rules.RUNNER_TYPE_QUANTITY)
        assert tuple(w for w in result.warnings if w is not warning) == without.warnings
        rule = rules.check_series_runner_split(runner_type=runner_type, ingate_count=2)
        assert (warning,) == rule.warnings


def test_a_single_ingate_on_a_one_sided_runner_gives_no_warning() -> None:
    result = calculate_gating(
        BOX, UP_Z, _inputs(runner_type="series_one_side", ingates=INGATES[:1])
    )
    assert WarningCode.SERIES_RUNNER_SPLIT not in [w.code for w in result.warnings]


@pytest.mark.parametrize("all_dry", [False, True])
def test_an_unknown_runner_type_is_an_error(all_dry: bool) -> None:
    changes: dict[str, Any] = {"metal_level_m": 0.05} if all_dry else {}
    if all_dry:
        changes["ingates"] = (IngateInput((0.0, 0.05, 0.08)),)
    with pytest.raises(ValueError, match="runner_type must be one of series_one_side, central"):
        calculate_gating(BOX, UP_Z, _inputs(runner_type="ring", **changes))


def test_the_runner_warning_counts_the_ingates_that_are_not_left_out() -> None:
    dry = IngateInput((0.0, 0.05, 0.08))

    def runner_warnings(*ingates: IngateInput) -> list[RuleWarning]:
        inputs = _inputs(runner_type="series_one_side", metal_level_m=0.05, ingates=ingates)
        warnings = calculate_gating(BOX, UP_Z, inputs).warnings
        return [w for w in warnings if w.quantity == rules.RUNNER_TYPE_QUANTITY]

    assert [w.value for w in runner_warnings(*INGATES, dry)] == [2.0]
    assert runner_warnings(INGATES[0], dry) == []
    assert runner_warnings(dry, dry) == []


@pytest.mark.parametrize(
    ("ratio", "system_type"),
    [((1.0, 2.0, 2.0), "unpressurized"), ((2.0, 3.0, 1.0), "pressurized")],
)
def test_the_area_ratio_is_that_of_the_gating_ratio(
    ratio: tuple[float, float, float], system_type: str
) -> None:
    """A ratio from a foundry profile comes in the same input, with other source keys."""
    gating_ratio = GatingRatioInput(
        ratio=ratio, system_type=system_type, source_keys=("profile:fake_foundry@r1#ratio",)
    )
    sizing = _sizing(calculate_gating(BOX, UP_Z, _inputs(gating_ratio=gating_ratio)))
    assert sizing.ingate_to_runner_area_ratio == pytest.approx(ratio[2] / ratio[1])
    # The mean velocity in the runner over that in the ingates.
    assert sizing.velocities is not None
    in_runner = sizing.flow_m3_per_s / sizing.areas.runner_m2
    assert sizing.ingate_to_runner_area_ratio == pytest.approx(
        in_runner / sizing.velocities.ingates[0].velocity_m_per_s
    )


def test_the_flow_split_of_the_engineer_changes_neither_the_warning_nor_the_area_ratio() -> None:
    inputs = _inputs(runner_type="series_one_side", ingates=_entered(3e-4, 5e-4))
    by_area = calculate_gating(BOX, UP_Z, inputs)
    result = calculate_gating(BOX, UP_Z, dataclasses.replace(inputs, flow_split=(0.2, 0.8)))
    quantity = rules.RUNNER_TYPE_QUANTITY
    assert _warning(result, quantity) == _warning(by_area, quantity)
    sizing = _sizing(result)
    assert sizing.ingate_to_runner_area_ratio == _sizing(by_area).ingate_to_runner_area_ratio
    # The mean velocity in the ingates is the flow over their total area, not a plain average.
    in_runner = sizing.flow_m3_per_s / sizing.areas.runner_m2
    mean = sizing.flow_m3_per_s / 8e-4
    assert sizing.ingate_to_runner_area_ratio == pytest.approx(in_runner / mean)


def test_the_area_ratio_takes_entered_areas_and_the_runner_of_the_gating_ratio() -> None:
    sizing = _sizing(calculate_gating(BOX, UP_Z, _inputs(ingates=_entered(3e-4, 5e-4))))
    # The runner is twice the choke, whatever the entered areas are.
    assert sizing.areas.runner_m2 == pytest.approx(2.0 * sizing.choke_area_m2)
    expected = 8e-4 / (2.0 * sizing.choke_area_m2)
    assert sizing.ingate_to_runner_area_ratio == pytest.approx(expected)


@pytest.mark.parametrize("entered", [False, True])
def test_an_ingate_that_is_left_out_does_not_count_in_the_area_ratio(entered: bool) -> None:
    area = 3e-4 if entered else None
    points = ((0.0, 0.05, 0.0), (0.2, 0.05, 0.0), (0.0, 0.05, 0.08))
    ingates = tuple(IngateInput(point, area) for point in points)
    result = calculate_gating(BOX, UP_Z, _inputs(metal_level_m=0.05, ingates=ingates))
    assert [placement.left_out for placement in result.value.ingates] == [False, False, True]
    sizing = _sizing(result)
    # From the ratio 1 : 2 : 2 each of the three ingates has a third of the ingate part.
    expected = 6e-4 / sizing.areas.runner_m2 if entered else 2.0 / 3.0
    assert sizing.ingate_to_runner_area_ratio == pytest.approx(expected)


def test_without_an_open_ingate_there_is_no_area_ratio() -> None:
    inputs = _inputs(metal_level_m=0.05, ingates=(IngateInput((0.0, 0.05, 0.08)),))
    assert _sizing(calculate_gating(BOX, UP_Z, inputs)).ingate_to_runner_area_ratio is None


# ---------------------------------------------------------------------------
# By hand
# ---------------------------------------------------------------------------


def test_a_box_by_hand_from_end_to_end() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs())
    value = result.value

    # H = 0.2 m, and P = C = 0.1 m with the gate at the bottom.
    assert value.heights.casting_height_m == pytest.approx(0.1)
    assert value.heights.casting_height_above_gate_m == pytest.approx(0.1)
    assert value.metal_level_m == 0.2
    assert value.head_m == pytest.approx(0.2)
    # For a box with a bottom gate the integral of dz / sqrt(H - z) gives
    # sqrt(H_eff) = (sqrt(H) + sqrt(H - C)) / 2; the literature gives H - C / 2.
    head = ((math.sqrt(0.2) + math.sqrt(0.1)) / 2.0) ** 2
    assert head == pytest.approx(0.1457107, rel=1e-6)
    assert value.fill_head.effective_head_m == pytest.approx(head)
    assert value.fill_head.filled_volume_fraction == 1.0
    assert value.literature_effective_head_m == pytest.approx(0.15)

    # 2 liters at 8000 kg/m3, half a liter of riser and 5 kg of gating.
    assert value.volume_profile.cumulative_volumes_m3[-1] == pytest.approx(0.002)
    assert value.masses.casting_mass_kg == pytest.approx(16.0)
    assert value.masses.riser_masses_kg == pytest.approx((4.0,))
    assert value.masses.gross_poured_mass_kg == pytest.approx(25.0)
    assert value.masses.yield_fraction == pytest.approx(0.64)

    sizing = _sizing(result)
    # tau = 1.6 sqrt(25) = 8 s; Q = 25 / (7000 * 8) m3/s.
    assert value.pour_time_method is PourTimeMethod.SQRT_MASS
    assert sizing.pour_time_s == pytest.approx(8.0)
    assert sizing.flow_m3_per_s == pytest.approx(4.4642857e-4)
    # sqrt(2 g H_eff) = (2 + sqrt(2)) / 2 = 1.7071 m/s and sqrt(3) m/s; mu = 0.5.
    choke = 25.0 / (7000.0 * 0.5 * 8.0 * (2.0 + math.sqrt(2.0)) / 2.0)
    assert choke == pytest.approx(5.2302360e-4, rel=1e-6)
    assert sizing.choke_area_m2 == pytest.approx(choke)
    literature_choke = 25.0 / (7000.0 * 0.5 * 8.0 * math.sqrt(3.0))
    assert literature_choke == pytest.approx(5.1549131e-4, rel=1e-6)
    assert sizing.literature_choke_area_m2 == pytest.approx(literature_choke)
    assert sizing.choke_to_literature_choke_ratio == pytest.approx(1.0146119, rel=1e-6)

    # Ratio 1 : 2 : 2, the choke at the sprue bottom, two ingates.
    assert sizing.areas.choke is rules.GatingElement.SPRUE_BOTTOM
    assert sizing.areas.sprue_bottom_m2 == sizing.choke_area_m2
    assert sizing.areas.runner_m2 == pytest.approx(2.0 * choke)
    assert sizing.areas.ingate_areas_m2 == pytest.approx((choke, choke))
    # Twice the choke area: half of mu sqrt(2 g H_eff) = 0.85355 m/s.
    assert [i.velocity_m_per_s for i in _velocities(result).ingates] == pytest.approx(
        [0.4267767] * 2, rel=1e-6
    )

    # 25 kg / 10000 kg/m2 against 4 times the choke.
    assert sizing.filters is not None
    assert sizing.filters.from_capacity_m2 == pytest.approx(2.5e-3)
    assert sizing.filters.from_choke_m2 == pytest.approx(4.0 * choke)
    assert sizing.filters.governing is rules.FilterCriterion.CAPACITY

    assert result.unit == "m2"
    assert _found(result) == [(WarningCode.LOW_CONFIDENCE, RISER_VOLUME_QUANTITY)]
    assert "casting alone" in result.warnings[0].message
    assert result.source_keys == (
        "FakeSolid2000",
        "FakeS2000",
        "FakeMu2000",
        "FakeGravity2000",
        "FakeLiquid2000",
        "FakeRatio2000",
        "FakeLimit2000",
        "FakeFilter2000",
        "FakeFilter2001",
    )


def test_the_result_cannot_be_changed_and_reads_back_from_json() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs())
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.value.head_m = 1.0  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        _sizing(result).choke_area_m2 = 1.0  # type: ignore[misc]
    read = Result[GatingCalculation].model_validate_json(result.model_dump_json())
    assert read == result


# ---------------------------------------------------------------------------
# Against the rules called one by one
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mesh",
    [
        _pyramid(0.3, 0.1, point_up=True),
        _pyramid(0.3, 0.1, point_up=False),
        _boxes(((0.0, 0.0, 0.0), (0.1, 0.1, 0.2)), ((0.0, 0.0, 0.2), (0.4, 0.1, 0.3))),
    ],
    ids=["point_up", "point_down", "stem_and_plate"],
)
def test_the_steps_are_the_rules_called_one_by_one(mesh: SurfaceMesh) -> None:
    gate, level = 0.1, 0.45
    inputs = _inputs(gate_level_m=gate, metal_level_m=level)
    result = calculate_gating(mesh, UP_Z, inputs, layer_count=100)
    value, sizing = result.value, _sizing(result)

    heights = casting_heights(mesh, UP_Z, gate_level_m=gate).value
    profile = fill_volume_profile(mesh, UP_Z, gate_level_m=gate, layer_count=100).value
    fill_head = effective_head_from_fill_profile(
        level - gate,
        levels_above_gate_m=profile.levels_above_gate_m,
        cumulative_volumes_m3=profile.cumulative_volumes_m3,
    ).value
    literature_head = rules.effective_head_m(
        level - gate,
        casting_height_above_gate_m=heights.casting_height_above_gate_m,
        casting_height_m=heights.casting_height_m,
    ).value
    masses = mass_balance(
        mesh, density_solid_kg_per_m3=8000.0, riser_volumes_m3=(0.0005,), gating_mass_kg=5.0
    ).value
    mass = masses.gross_poured_mass_kg
    time = 1.6 * math.sqrt(mass)

    def choke(head: float) -> float:
        return rules.choke_area_m2(
            mass,
            liquid_density_kg_per_m3=7000.0,
            pour_time_s=time,
            effective_head_m=head,
            loss_coefficient=0.5,
            loss_coefficient_source_keys=("FakeMu2000",),
            gravity_m_per_s2=10.0,
            gravity_source_keys=("FakeGravity2000",),
            mold_class="sand",
        ).value

    assert value.heights == heights
    assert value.volume_profile == profile
    assert value.fill_head == fill_head
    assert value.literature_effective_head_m == literature_head
    assert value.masses == masses
    snapped = snap_ingates(mesh, [ingate.point_m for ingate in INGATES]).value
    assert tuple(ingate.snapped for ingate in value.ingates) == snapped
    assert sizing.choke_area_m2 == choke(fill_head.effective_head_m)
    assert sizing.literature_choke_area_m2 == choke(literature_head)
    areas = rules.gating_areas(
        sizing.choke_area_m2,
        ratio=(1.0, 2.0, 2.0),
        system_type="unpressurized",
        ratio_source_keys=("FakeRatio2000",),
        ingate_count=2,
    ).value
    assert sizing.areas == areas
    flow = rules.pour_flow_m3_per_s(mass, liquid_density_kg_per_m3=7000.0, pour_time_s=time).value
    assert sizing.flow_m3_per_s == flow
    assert (
        sizing.velocities
        == rules.ingate_velocities(
            flow,
            ingate_areas_m2=areas.ingate_areas_m2,
            velocity_limit_m_per_s=0.5,
            velocity_limit_source_keys=("FakeLimit2000",),
            velocity_limit_verified=True,
        ).value
    )
    assert (
        sizing.filters
        == rules.filter_areas(
            mass,
            filter_count=1,
            choke_area_m2=sizing.choke_area_m2,
            capacity_kg_per_m2=10_000.0,
            capacity_source_keys=("FakeFilter2000",),
            filter_to_choke_ratio=4.0,
            filter_to_choke_ratio_source_keys=("FakeFilter2001",),
        ).value
    )


def test_the_literature_head_can_err_in_either_direction() -> None:
    def ratio(mesh: SurfaceMesh) -> float:
        return _sizing(
            calculate_gating(mesh, UP_Z, _inputs(metal_level_m=0.45))
        ).choke_to_literature_choke_ratio

    assert ratio(_pyramid(0.3, 0.1, point_up=False)) > 1.0
    assert ratio(_pyramid(0.3, 0.1, point_up=True)) < 1.0


# ---------------------------------------------------------------------------
# Pour time
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pour_time", "method", "expected_s", "keys"),
    [
        (ManualPourTime(pour_time_s=12.0), PourTimeMethod.MANUAL, 12.0, ()),
        (
            SqrtMassPourTime(
                coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)), mass_basis="casting"
            ),
            PourTimeMethod.SQRT_MASS,
            1.6 * 4.0,
            ("FakeS2000",),
        ),
        (
            ChartPourTime(
                chart=PiecewiseLinearTable(x=(0.0, 50.0), y=(5.0, 15.0), x_unit="kg", y_unit="s"),
                mass_basis="gross_poured",
                source_keys=("FakeChart2000",),
            ),
            PourTimeMethod.CHART,
            10.0,
            ("FakeChart2000",),
        ),
        (
            ChartPourTime(
                chart=PiecewiseLinearTable(x=(0.0, 50.0), y=(5.0, 15.0), x_unit="kg", y_unit="s"),
                mass_basis="casting",
                source_keys=("FakeChart2000",),
            ),
            PourTimeMethod.CHART,
            8.2,
            ("FakeChart2000",),
        ),
    ],
)
def test_the_pour_time_methods_take_the_mass_they_are_stated_for(
    pour_time: PourTimeInput, method: PourTimeMethod, expected_s: float, keys: tuple[str, ...]
) -> None:
    # The casting has 16 kg, the pour 25 kg.
    result = calculate_gating(BOX, UP_Z, _inputs(pour_time=pour_time, riser_volumes_m3=(0.0005,)))
    assert result.value.pour_time_method is method
    assert _sizing(result).pour_time_s == pytest.approx(expected_s)
    assert set(keys) <= set(result.source_keys)
    assert ("FakeS2000" in result.source_keys) == ("FakeS2000" in keys)


def test_a_mass_outside_the_chart_gives_everything_but_the_sizing() -> None:
    chart = PiecewiseLinearTable(x=(1.0, 20.0), y=(5.0, 15.0), x_unit="kg", y_unit="s")
    pour_time = ChartPourTime(chart=chart, mass_basis="gross_poured", source_keys=("Fake2000",))
    result = calculate_gating(BOX, UP_Z, _inputs(pour_time=pour_time))

    assert result.value.sizing is None
    assert result.value.masses.gross_poured_mass_kg == pytest.approx(25.0)
    assert result.value.fill_head.effective_head_m > 0.0
    warning = _warning(result, rules.POUR_TIME_CHART_MASS_QUANTITY)
    assert warning.code is WarningCode.OUT_OF_RANGE


def test_an_unknown_pour_time_input_is_an_error() -> None:
    with pytest.raises(TypeError, match="pour_time must be"):
        calculate_gating(BOX, UP_Z, _inputs(pour_time=8.0))


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------


def test_a_low_metal_level_gives_warnings_and_a_result() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(metal_level_m=0.05, riser_volumes_m3=()))
    value = result.value

    assert value.fill_head.filled_volume_fraction == pytest.approx(0.5)
    assert value.fill_head.level_reached_above_gate_m == pytest.approx(0.05)
    # sqrt(H_eff) = sqrt(H) / 2 where the flow stops at the metal level.
    assert value.fill_head.effective_head_m == pytest.approx(0.05 / 4.0)
    assert _sizing(result).choke_area_m2 > 0.0
    # The profile head and G1 both report the low level: it is in the result once.
    assert _found(result) == [
        (WarningCode.OUT_OF_RANGE, rules.HEAD_QUANTITY),
        (WarningCode.OUT_OF_RANGE, rules.HEAD_RATIO_QUANTITY),
        (WarningCode.LOW_CONFIDENCE, POURED_MASS_QUANTITY),
    ]
    assert "share of its volume" in _warning(result, rules.HEAD_QUANTITY).message
    # The accuracy limit of the literature formula does not concern the choke.
    ratio = _warning(result, rules.HEAD_RATIO_QUANTITY)
    assert ratio.message.startswith("literature effective head (G1), given for comparison only")
    assert "is 0.5, but the gross poured mass, 21 kg," in (
        _warning(result, POURED_MASS_QUANTITY).message
    )


@pytest.mark.parametrize(
    ("missing_share", "text"),
    [(0.1, "0.9"), (1e-5, "0.99999"), (2e-8, "0.99999998"), (2.0**-53, "0.9999999999999999")],
)
def test_the_share_that_fills_never_reads_as_1(missing_share: float, text: str) -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(metal_level_m=0.05, riser_volumes_m3=()))
    fill_head = result.value.fill_head.model_copy(
        update={"filled_volume_fraction": 1.0 - missing_share}
    )
    (warning,) = gating_module._mass_warnings(
        result.value.masses, fill_head, has_pour_time=True, has_velocities=True
    )
    assert f"that fills is {text}, but" in warning.message


def test_a_casting_that_almost_fills_has_no_text_that_says_it_fills() -> None:
    result = calculate_gating(
        BOX, UP_Z, _inputs(metal_level_m=0.1 * (1.0 - 2e-8), riser_volumes_m3=())
    )
    assert 1.0 - 3e-8 < result.value.fill_head.filled_volume_fraction < 1.0
    assert "that fills is 0.99999998, but" in _warning(result, POURED_MASS_QUANTITY).message


def test_a_gate_level_outside_the_casting_is_reported_once() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(gate_level_m=-0.05, riser_volumes_m3=()))
    assert _found(result) == [
        (WarningCode.OUT_OF_RANGE, CASTING_HEIGHT_ABOVE_GATE_QUANTITY),
        # The ingates are at the bottom of the casting, not at the gate level.
        (WarningCode.LOW_CONFIDENCE, INGATE_LEVEL_QUANTITY),
    ]
    assert "comparison" not in result.warnings[0].message


def test_missing_sources_are_named_once_each_and_do_not_stop_the_calculation() -> None:
    sourced = calculate_gating(BOX, UP_Z, _inputs())
    result = calculate_gating(
        BOX,
        UP_Z,
        _inputs(
            density_liquid_kg_per_m3=SourcedValue(7000.0, ()),
            density_solid_kg_per_m3=SourcedValue(8000.0, ()),
            loss_coefficient=_mu("fill_profile", source_keys=()),
            gravity_m_per_s2=SourcedValue(10.0, ()),
            pour_time=SqrtMassPourTime(
                coefficient_s_per_sqrt_kg=SourcedValue(1.6, ()), mass_basis="gross_poured"
            ),
            gating_ratio=GatingRatioInput(
                ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=()
            ),
            velocity_limit=VelocityLimitInput(
                velocity_limit_m_per_s=SourcedValue(0.5, ()), verified=False
            ),
            filters=FilterInput(
                count=1,
                capacity_kg_per_m2=SourcedValue(10_000.0, ()),
                filter_to_choke_ratio=SourcedValue(4.0, ()),
            ),
        ),
    )
    # The filter areas hold their source keys; every other value is the same.
    values, expected = _sizing(result), _sizing(sourced)
    assert values.filters is not None
    assert expected.filters is not None
    assert values.filters.required_m2 == expected.filters.required_m2
    assert dataclasses.replace(values, filters=None) == dataclasses.replace(expected, filters=None)
    assert result.value.masses == sourced.value.masses
    assert result.value.fill_head == sourced.value.fill_head
    assert result.source_keys == ()
    missing = [w.quantity for w in result.warnings if w.code is WarningCode.MISSING_SOURCE]
    assert sorted(missing) == sorted(
        [
            DENSITY_LIQUID_QUANTITY,
            DENSITY_SOLID_QUANTITY,
            rules.LOSS_COEFFICIENT_QUANTITY,
            rules.GRAVITY_QUANTITY,
            rules.POUR_TIME_COEFFICIENT_QUANTITY,
            rules.GATING_RATIO_QUANTITY,
            rules.VELOCITY_LIMIT_QUANTITY,
            rules.FILTER_CAPACITY_QUANTITY,
            rules.FILTER_TO_CHOKE_RATIO_QUANTITY,
        ]
    )
    assert (WarningCode.UNVERIFIED_THRESHOLD, rules.VELOCITY_LIMIT_QUANTITY) in _found(result)


def test_the_warnings_of_the_choke_are_not_repeated_for_the_literature_choke() -> None:
    mu = _mu("fill_profile", valid_range=ValidityRange(min=0.6, max=0.9, unit="1"))
    result = calculate_gating(
        BOX, UP_Z, _inputs(loss_coefficient=mu, mold_class="permanent", riser_volumes_m3=())
    )
    assert _found(result) == [
        (WarningCode.OUT_OF_RANGE, rules.LOSS_COEFFICIENT_QUANTITY),
        (WarningCode.OUT_OF_RANGE, rules.MOLD_CLASS_QUANTITY),
        (WarningCode.LOW_CONFIDENCE, rules.MOLD_CLASS_QUANTITY),
    ]


@pytest.mark.parametrize(
    ("method", "message"),
    [
        ("fill_profile", None),
        ("two_heights", "was calibrated with effective_head_method 'two_heights', but"),
        ("other", "effective_head_method 'other', which does not say which method it is"),
        (None, "states no effective_head_method"),
    ],
)
def test_a_loss_coefficient_of_another_head_method_gives_a_warning(
    method: EffectiveHeadMethod | None, message: str | None
) -> None:
    matching = calculate_gating(BOX, UP_Z, _inputs())
    result = calculate_gating(BOX, UP_Z, _inputs(loss_coefficient=_mu(method)))

    assert _sizing(result).loss_coefficient_head_method == method
    read = Result[GatingCalculation].model_validate_json(result.model_dump_json())
    assert read == result
    assert _sizing(read).loss_coefficient_head_method == method

    # The method changes no number and no other warning.
    assert result.source_keys == matching.source_keys
    assert (
        dataclasses.replace(
            result.value,
            sizing=dataclasses.replace(
                _sizing(result), loss_coefficient_head_method="fill_profile"
            ),
        )
        == matching.value
    )
    others = [w for w in result.warnings if w.quantity != LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY]
    assert others == list(matching.warnings)
    if message is None:
        assert list(result.warnings) == others
        return
    warning = _warning(result, LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert message in warning.message


def test_a_loss_coefficient_input_without_a_method_states_none() -> None:
    mu = LossCoefficientInput(value=0.5, source_keys=("FakeMu2000",))
    assert mu.effective_head_method is None


def test_the_head_method_warning_stays_next_to_the_range_warning_of_mu() -> None:
    mu = _mu("two_heights", valid_range=ValidityRange(min=0.6, max=0.9, unit="1"))
    result = calculate_gating(BOX, UP_Z, _inputs(loss_coefficient=mu, riser_volumes_m3=()))
    assert _found(result) == [
        (WarningCode.OUT_OF_RANGE, rules.LOSS_COEFFICIENT_QUANTITY),
        (WarningCode.OUT_OF_RANGE, LOSS_COEFFICIENT_HEAD_METHOD_QUANTITY),
    ]


def test_a_result_stored_without_the_head_method_of_mu_still_reads() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(loss_coefficient=_mu(None)))
    stored = json.loads(result.model_dump_json())
    del stored["value"]["sizing"]["loss_coefficient_head_method"]
    assert Result[GatingCalculation].model_validate_json(json.dumps(stored)) == result


def test_every_ingate_above_the_limit_has_its_own_warning() -> None:
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.1, ("FakeLimit2000",)), verified=True
    )
    result = calculate_gating(BOX, UP_Z, _inputs(velocity_limit=limit))
    messages = [
        w.message for w in result.warnings if w.code is WarningCode.INGATE_VELOCITY_EXCEEDED
    ]
    # Both ingates have the same velocity, but they are two findings.
    assert [message[: message.index(":")] for message in messages] == [
        "ingate 1 of 2",
        "ingate 2 of 2",
    ]


def test_a_filter_with_the_choke_at_the_ingates_gives_a_warning() -> None:
    ratio = GatingRatioInput(
        ratio=(2.0, 1.5, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
    )
    expected = (WarningCode.FILTER_REQUIRES_SPRUE_CHOKE, rules.CHOKE_QUANTITY)
    with_filter = calculate_gating(BOX, UP_Z, _inputs(gating_ratio=ratio))
    assert expected in _found(with_filter)
    without = calculate_gating(BOX, UP_Z, _inputs(gating_ratio=ratio, filters=None))
    assert expected not in _found(without)
    assert _sizing(without).filters is None


# ---------------------------------------------------------------------------
# Ingates
# ---------------------------------------------------------------------------


def test_the_ingates_are_moved_to_the_surface_and_their_levels_are_checked() -> None:
    ingates = (IngateInput((-0.01, 0.05, 0.02)), IngateInput((0.21, 0.05, 0.05)))
    result = calculate_gating(BOX, UP_Z, _inputs(gate_level_m=0.02, ingates=ingates))
    first, second = result.value.ingates

    assert first.snapped.snapped_point_m == pytest.approx((0.0, 0.05, 0.02))
    assert first.snapped.snap_distance_m == pytest.approx(0.01)
    assert first.level_above_gate_m == pytest.approx(0.0, abs=1e-12)
    assert second.level_above_gate_m == pytest.approx(0.03)
    warning = _warning(result, INGATE_LEVEL_QUANTITY)
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert warning.value == pytest.approx(0.03)
    assert "from 0 m to 0.03 m" in warning.message


@pytest.mark.parametrize(("gate", "offset"), [(0.0, 0.1), (0.1, -0.1)], ids=["above", "below"])
def test_ingates_that_share_a_level_off_the_gate_level_give_a_warning(
    gate: float, offset: float
) -> None:
    level = gate + offset
    ingates = (IngateInput((0.0, 0.05, level)), IngateInput((0.2, 0.05, level)))
    result = calculate_gating(BOX, UP_Z, _inputs(gate_level_m=gate, ingates=ingates))
    warning = _warning(result, INGATE_LEVEL_QUANTITY)
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert warning.value == pytest.approx(offset)
    assert f"the ingates lie at {offset:g} m relative to the reference gate level" in (
        warning.message
    )
    assert INGATE_ABOVE_METAL_QUANTITY not in {w.quantity for w in result.warnings}


@pytest.mark.parametrize("level", [0.05, 0.1], ids=["at the metal level", "above it"])
def test_an_ingate_that_the_metal_does_not_reach_gives_a_warning(level: float) -> None:
    ingates = (IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, level)))
    result = calculate_gating(BOX, UP_Z, _inputs(metal_level_m=0.05, ingates=ingates))
    # Only the second ingate, and the calculation goes on.
    warning = _warning(result, INGATE_ABOVE_METAL_QUANTITY)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == pytest.approx(level - 0.05, abs=1e-12)
    assert warning.valid_range is not None
    assert warning.value is not None
    assert not warning.valid_range.contains(warning.value)
    assert warning.message.startswith("ingate 2 of 2")
    assert _sizing(result).choke_area_m2 > 0.0


def test_a_single_ingate_above_the_metal_gives_a_warning() -> None:
    result = calculate_gating(
        BOX, UP_Z, _inputs(metal_level_m=0.05, ingates=(IngateInput((0.0, 0.05, 0.1)),))
    )
    assert (WarningCode.OUT_OF_RANGE, INGATE_ABOVE_METAL_QUANTITY) in _found(result)
    assert (WarningCode.LOW_CONFIDENCE, INGATE_LEVEL_QUANTITY) in _found(result)


def _with_dry_ingates(
    *ingates: tuple[float | None, bool], **changes: Any
) -> Result[GatingCalculation]:
    """Ingates of (area, dry) on :data:`BOX` with the metal level at half of its height.

    ``Q = 25 / (7000 * 8)`` m3/s, as in the calculation by hand above.
    """
    points = tuple(
        IngateInput((0.0, 0.02 * number, 0.08 if dry else 0.0), area)
        for number, (area, dry) in enumerate(ingates, start=1)
    )
    return calculate_gating(BOX, UP_Z, _inputs(metal_level_m=0.05, ingates=points, **changes))


def test_a_dry_ingate_gets_no_flow_and_the_others_share_it_by_area() -> None:
    result = _with_dry_ingates((6e-4, False), (5e-4, True), (3e-4, False))
    velocities = _velocities(result)

    assert [placement.left_out for placement in result.value.ingates] == [False, True, False]
    # 4.4642857e-4 m3/s through 6e-4 + 3e-4 m2, not through 14e-4 m2.
    assert velocities.flow_m3_per_s == pytest.approx(4.4642857e-4)
    assert [i.area_m2 for i in velocities.ingates] == [6e-4, 3e-4]
    assert [i.flow_m3_per_s for i in velocities.ingates] == pytest.approx(
        [2.9761905e-4, 1.4880952e-4]
    )
    assert [i.velocity_m_per_s for i in velocities.ingates] == pytest.approx([0.49603175] * 2)

    warning = _warning(result, INGATE_ABOVE_METAL_QUANTITY)
    assert warning.message.startswith("ingate 2 of 3")
    assert "left out" in warning.message
    assert "as if it did" not in warning.message
    assert Result[GatingCalculation].model_validate_json(result.model_dump_json()) == result


def test_the_flow_split_of_the_engineer_is_scaled_to_the_ingates_that_are_left() -> None:
    result = _with_dry_ingates(
        (6e-4, False), (5e-4, True), (3e-4, False), flow_split=(0.2, 0.5, 0.3)
    )
    velocities = _velocities(result)
    # 0.2 : 0.3 becomes 0.4 : 0.6.
    assert [i.flow_m3_per_s for i in velocities.ingates] == pytest.approx(
        [1.7857143e-4, 2.6785714e-4]
    )
    assert [i.velocity_m_per_s for i in velocities.ingates] == pytest.approx(
        [0.29761905, 0.89285714]
    )
    # The limit is 0.5 m/s, and the warning names the ingate by its number in the input.
    (exceeded,) = [w for w in result.warnings if w.code is WarningCode.INGATE_VELOCITY_EXCEEDED]
    assert exceeded.message.startswith("ingate 3 of 3: ")


@pytest.mark.parametrize("kept", [0.5, 1e-3, 1e-12])
def test_the_only_ingate_below_the_metal_gets_all_of_the_flow(kept: float) -> None:
    # However small its fraction was: 4.4642857e-4 m3/s through 5e-4 m2.
    result = _with_dry_ingates((5e-4, False), (5e-4, True), flow_split=(kept, 1.0 - kept))
    (ingate,) = _velocities(result).ingates
    assert ingate.flow_m3_per_s == pytest.approx(4.4642857e-4)
    assert ingate.velocity_m_per_s == pytest.approx(0.89285714)


@pytest.mark.parametrize("flow_split", [(0.0, 1.0), (1.0, 0.0)])
def test_a_fraction_of_zero_is_refused_also_next_to_a_dry_ingate(
    flow_split: tuple[float, float],
) -> None:
    with pytest.raises(ValueError, match=r"flow_split\[[01]\]"):
        _with_dry_ingates((5e-4, False), (5e-4, True), flow_split=flow_split)


def test_only_the_warnings_of_the_real_flow_split_are_given() -> None:
    # With all three ingates the first would have 0.3 * Q / 2e-4 m2 = 0.67 m/s, and the dry one
    # 0.6 * Q / 1e-4 m2 = 2.7 m/s. The flow that is left goes 3 : 1 through the other two.
    result = _with_dry_ingates(
        (2e-4, False), (1e-4, True), (8e-4, False), flow_split=(0.3, 0.6, 0.1)
    )
    (exceeded,) = [w for w in result.warnings if w.code is WarningCode.INGATE_VELOCITY_EXCEEDED]
    assert exceeded.message.startswith("ingate 1 of 3: ")
    assert exceeded.value == pytest.approx(1.6741071)


def test_a_renumbered_warning_is_otherwise_that_of_the_rule() -> None:
    # Fails when the rule words the number of the ingate in another way.
    result = _with_dry_ingates((1e-4, True), (3e-4, False), (1e-4, True), (3e-4, False))
    exceeded = [
        w.message for w in result.warnings if w.code is WarningCode.INGATE_VELOCITY_EXCEEDED
    ]
    direct = rules.ingate_velocities(
        _sizing(result).flow_m3_per_s,
        ingate_areas_m2=(3e-4, 3e-4),
        velocity_limit_m_per_s=0.5,
        velocity_limit_source_keys=("FakeLimit2000",),
        velocity_limit_verified=True,
    )
    first, second = (w.message for w in direct.warnings)
    assert first.startswith("ingate 1 of 2: ")
    assert second.startswith("ingate 2 of 2: ")
    assert exceeded == [
        first.replace("ingate 1 of 2: ", "ingate 2 of 4: "),
        second.replace("ingate 2 of 2: ", "ingate 4 of 4: "),
    ]


@pytest.mark.parametrize("base", [0.0, 10.0], ids=["at the origin", "10 m above it"])
@pytest.mark.parametrize(
    ("share_of_tolerance", "left_out"), [(0.0, True), (-0.5, True), (-2.0, False), (2.0, True)]
)
def test_the_metal_level_itself_counts_as_dry_within_rounding(
    base: float, share_of_tolerance: float, left_out: bool
) -> None:
    # The tolerance is 1e-6 of the largest coordinate: 0.2 m, or 10.1 m.
    mesh = _box((0.0, 0.0, base), (0.2, 0.1, base + 0.1))
    level = base + 0.05 + share_of_tolerance * 1e-6 * max(0.2, base + 0.1)
    result = calculate_gating(
        mesh,
        UP_Z,
        _inputs(
            gate_level_m=base,
            metal_level_m=base + 0.05,
            ingates=(IngateInput((0.0, 0.05, level)),),
        ),
    )
    (placement,) = result.value.ingates
    assert placement.left_out is left_out
    assert (_sizing(result).velocities is None) is left_out
    assert (INGATE_ABOVE_METAL_QUANTITY in {w.quantity for w in result.warnings}) is left_out


def test_a_dry_ingate_keeps_its_area_from_the_gating_ratio() -> None:
    result = _with_dry_ingates((None, False), (None, True))
    sizing = _sizing(result)
    # H_eff = 0.05 / 4 m, so sqrt(2 g H_eff) = 0.5 m/s and the choke is Q / (0.5 * 0.5).
    assert sizing.choke_area_m2 == pytest.approx(1.7857143e-3)
    # Ratio 1 : 2 : 2: each of the two ingates has the area of the choke.
    assert sizing.areas.ingate_areas_m2 == pytest.approx((1.7857143e-3,) * 2)
    (ingate,) = _velocities(result).ingates
    assert ingate.flow_m3_per_s == pytest.approx(4.4642857e-4)
    assert ingate.velocity_m_per_s == pytest.approx(0.25)


@pytest.mark.parametrize("area", [None, 5e-4], ids=["area from the ratio", "entered area"])
def test_without_an_ingate_below_the_metal_there_are_no_velocities(area: float | None) -> None:
    result = _with_dry_ingates((area, True), (area, True))
    sizing = _sizing(result)

    assert sizing.velocities is None
    assert sizing.choke_area_m2 == pytest.approx(1.7857143e-3)
    assert sizing.flow_m3_per_s == pytest.approx(4.4642857e-4)
    assert sizing.filters is not None
    assert all(placement.left_out for placement in result.value.ingates)
    dry = [w for w in result.warnings if w.quantity == INGATE_ABOVE_METAL_QUANTITY]
    assert len(dry) == 2
    assert all("no ingate lies below the metal level" in w.message for w in dry)
    # Nothing is said about velocities, or a total area, that do not exist.
    found = {w.quantity for w in result.warnings}
    assert not found & {rules.INGATE_VELOCITY_QUANTITY, ENTERED_INGATE_AREA_QUANTITY}
    assert Result[GatingCalculation].model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("dry", [False, True])
def test_the_choke_checks_take_the_ingates_the_metal_flows_through(dry: bool) -> None:
    # The choke is 1.79e-3 m2: three ingates of 8e-4 m2 are wider, two of them are narrower.
    result = _with_dry_ingates((8e-4, False), (8e-4, False), (8e-4, dry))
    found = _found(result)
    assert ((WarningCode.OUT_OF_RANGE, ENTERED_INGATE_AREA_QUANTITY) in found) is dry
    assert ((WarningCode.FILTER_REQUIRES_SPRUE_CHOKE, rules.CHOKE_QUANTITY) in found) is dry
    if dry:
        warning = _warning(result, ENTERED_INGATE_AREA_QUANTITY)
        assert warning.value == pytest.approx(16e-4)
        assert "below the metal level" in warning.message


@pytest.mark.parametrize(("dry_count", "at_the_ingates"), [(0, False), (1, False), (2, True)])
def test_the_filter_check_counts_the_ratio_areas_the_metal_flows_through(
    dry_count: int, at_the_ingates: bool
) -> None:
    # Ratio 1 : 2 : 2 with three ingates: each has 2/3 of the choke area.
    result = _with_dry_ingates(*((None, number < dry_count) for number in range(3)))
    expected = (WarningCode.FILTER_REQUIRES_SPRUE_CHOKE, rules.CHOKE_QUANTITY)
    assert (expected in _found(result)) is at_the_ingates


@pytest.mark.parametrize(
    ("dry_area", "flow_split", "message"),
    [
        (1e-4, (0.5, 0.6), "add up to"),
        (1e-4, (1.0,), "1 fractions for 2 ingates"),
        (-1e-4, None, r"ingate_areas_m2\[1\]"),
    ],
    ids=["sum of the split", "length of the split", "area"],
)
def test_the_input_of_a_dry_ingate_is_still_checked(
    dry_area: float, flow_split: tuple[float, ...] | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _with_dry_ingates((1e-4, False), (dry_area, True), flow_split=flow_split)


def test_a_dry_ingate_is_shown_without_a_pour_time() -> None:
    chart = PiecewiseLinearTable(x=(1.0, 20.0), y=(5.0, 15.0), x_unit="kg", y_unit="s")
    pour_time = ChartPourTime(chart=chart, mass_basis="gross_poured", source_keys=("Fake2000",))
    result = _with_dry_ingates((None, False), (None, True), pour_time=pour_time)
    assert result.value.sizing is None
    assert [placement.left_out for placement in result.value.ingates] == [False, True]
    # No flow is calculated, so the warning must not say that it was divided.
    message = _warning(result, INGATE_ABOVE_METAL_QUANTITY).message
    assert "a calculated flow is divided among the ingates below the metal level" in message


def test_a_result_stored_without_the_left_out_ingates_still_reads() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs())
    stored = json.loads(result.model_dump_json())
    for placement in stored["value"]["ingates"]:
        assert placement.pop("left_out") is False
    read = Result[GatingCalculation].model_validate_json(json.dumps(stored))
    assert read == result
    assert read.value.ingate_flows == _velocities(result).ingates


def test_an_old_result_with_a_flow_through_a_dry_ingate_keeps_its_velocities() -> None:
    # Before, every ingate had a velocity: such a result has no left_out and is shown as it is.
    stored = json.loads(calculate_gating(BOX, UP_Z, _inputs()).model_dump_json())
    for placement in stored["value"]["ingates"]:
        del placement["left_out"]
    stored["value"]["ingates"][1]["level_above_gate_m"] = 0.3
    read = Result[GatingCalculation].model_validate_json(json.dumps(stored))
    assert [placement.left_out for placement in read.value.ingates] == [False, False]
    assert None not in read.value.ingate_flows


def test_every_ingate_has_its_flow_or_none() -> None:
    result = _with_dry_ingates((6e-4, True), (5e-4, False), (3e-4, True), (3e-4, False))
    first, last = _velocities(result).ingates
    assert result.value.ingate_flows == (None, first, None, last)
    assert _with_dry_ingates((None, True)).value.ingate_flows == (None,)
    without_sizing = dataclasses.replace(result.value, sizing=None)
    assert without_sizing.ingate_flows == (None,) * 4

    one_open = dataclasses.replace(result.value, ingates=result.value.ingates[:2])
    with pytest.raises(ValueError, match="2 ingate velocities for 1 ingates"):
        _ = one_open.ingate_flows


@pytest.mark.parametrize("height", [0.0, 10.0], ids=["at the origin", "10 m above it"])
def test_the_rounding_of_single_precision_coordinates_is_not_another_level(height: float) -> None:
    # The rounding grows with the distance from the origin, not with the size of the casting.
    gate = height + 0.03
    mesh = _box((0.0, 0.0, height), (0.2, 0.1, height + 0.1))
    ingates = (
        IngateInput((0.0, 0.05, gate)),
        IngateInput((0.2, 0.05, float(np.float32(gate)))),
    )
    result = calculate_gating(
        mesh, UP_Z, _inputs(gate_level_m=gate, metal_level_m=height + 0.2, ingates=ingates)
    )
    levels = [ingate.level_above_gate_m for ingate in result.value.ingates]
    assert levels[0] != levels[1]
    assert INGATE_LEVEL_QUANTITY not in {w.quantity for w in result.warnings}


def _entered(first_m2: float, second_m2: float) -> tuple[IngateInput, ...]:
    return tuple(
        IngateInput(ingate.point_m, area)
        for ingate, area in zip(INGATES, (first_m2, second_m2), strict=True)
    )


def test_entered_ingate_areas_and_the_flow_split_set_the_velocities() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(ingates=_entered(6e-4, 3e-4)))
    sizing = _sizing(result)
    velocity = sizing.flow_m3_per_s / 9e-4
    assert [i.area_m2 for i in _velocities(result).ingates] == [6e-4, 3e-4]
    assert [i.velocity_m_per_s for i in _velocities(result).ingates] == pytest.approx(
        [velocity] * 2
    )
    # The areas from the ratio stay next to them.
    assert sizing.areas.ingate_total_m2 == pytest.approx(2.0 * sizing.choke_area_m2)
    assert ENTERED_INGATE_AREA_QUANTITY not in {w.quantity for w in result.warnings}

    split = calculate_gating(BOX, UP_Z, _inputs(flow_split=(0.25, 0.75)))
    flows = [i.flow_m3_per_s for i in _velocities(split).ingates]
    assert flows == pytest.approx([0.25 * sizing.flow_m3_per_s, 0.75 * sizing.flow_m3_per_s])


@pytest.mark.parametrize(
    ("ratio", "system_type", "total_share", "choke"),
    [
        ((1.0, 2.0, 2.0), "unpressurized", 0.9, rules.GatingElement.INGATE),
        ((1.0, 2.0, 2.0), "unpressurized", 1.1, None),
        ((1.0, 1.0, 1.0), "naturally_pressurized", 1.0, None),
        ((2.0, 1.5, 1.0), "pressurized", 1.0, rules.GatingElement.INGATE),
        ((2.0, 1.5, 1.0), "pressurized", 1.6, rules.GatingElement.RUNNER),
        ((1.5, 2.0, 1.0), "pressurized", 1.6, None),
    ],
)
def test_the_filter_check_takes_the_smallest_element_of_the_entered_areas(
    ratio: tuple[float, float, float],
    system_type: str,
    total_share: float,
    choke: rules.GatingElement | None,
) -> None:
    gating_ratio = GatingRatioInput(ratio=ratio, system_type=system_type, source_keys=("F2000",))
    calculated = calculate_gating(BOX, UP_Z, _inputs(gating_ratio=gating_ratio))
    area = total_share * _sizing(calculated).choke_area_m2 / 2.0
    result = calculate_gating(
        BOX, UP_Z, _inputs(gating_ratio=gating_ratio, ingates=_entered(area, area))
    )
    found = [w for w in result.warnings if w.code is WarningCode.FILTER_REQUIRES_SPRUE_CHOKE]
    if choke is None:
        assert not found
        return
    (warning,) = found
    assert f"chokes at the {choke.value};" in warning.message


@pytest.mark.parametrize(
    ("ratio", "system_type", "total_share", "side"),
    [
        ((1.0, 2.0, 2.0), "unpressurized", 0.9, "narrower"),
        ((1.0, 2.0, 2.0), "unpressurized", 1.1, None),
        ((2.0, 1.5, 1.0), "pressurized", 0.9, "narrower"),
        ((2.0, 1.5, 1.0), "pressurized", 1.0, None),
        ((2.0, 1.5, 1.0), "pressurized", 1.2, "wider"),
    ],
)
def test_entered_ingate_areas_that_change_the_choke_give_a_warning(
    ratio: tuple[float, float, float], system_type: str, total_share: float, side: str | None
) -> None:
    gating_ratio = GatingRatioInput(ratio=ratio, system_type=system_type, source_keys=("F2000",))
    plain = _inputs(gating_ratio=gating_ratio, riser_volumes_m3=())
    choke = _sizing(calculate_gating(BOX, UP_Z, plain)).choke_area_m2
    area = total_share * choke / 2.0
    result = calculate_gating(BOX, UP_Z, dataclasses.replace(plain, ingates=_entered(area, area)))
    if side is None:
        assert ENTERED_INGATE_AREA_QUANTITY not in {w.quantity for w in result.warnings}
        return
    warning = _warning(result, ENTERED_INGATE_AREA_QUANTITY)
    assert warning.value == pytest.approx(total_share * choke)
    assert warning.valid_range is not None
    assert not warning.valid_range.contains(total_share * choke)
    assert f"is {side} than the calculated choke" in warning.message
    assert (_LESS_FLOW if side == "narrower" else _MORE_FLOW) in warning.message


# ---------------------------------------------------------------------------
# Ingates that are left, against the calculated choke
# ---------------------------------------------------------------------------

_PRESSURIZED = GatingRatioInput(
    ratio=(4.0, 3.0, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
)
_WIDE_INGATES = GatingRatioInput(
    ratio=(1.0, 2.0, 3.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
)
_LESS_FLOW = "at the calculated effective head the flow is smaller than the calculated flow"
_MORE_FLOW = "at the calculated effective head the flow is larger than the calculated flow"
_AT_THE_TOP = 7.5e-4 * math.sqrt(2.0)
"""Choke in m2 for :data:`BOX` with the metal level at its top, without risers.

The poured mass is 16 + 5 = 21 kg, so Q = 21 / (7000 * 8) = 3.75e-4 m3/s. With H = C = 0.1 m,
sqrt(H_eff) = (sqrt(0.1) + 0) / 2, so H_eff = 0.025 m and sqrt(2 g H_eff) = sqrt(0.5) m/s. The
choke is 3.75e-4 / (0.5 sqrt(0.5)) = 7.5e-4 sqrt(2) = 1.0606602e-3 m2.
"""


def _filled_to_the_top(
    *ingates: tuple[float | None, bool], **changes: Any
) -> Result[GatingCalculation]:
    """Ingates of (area, dry) with the metal level, and the dry ingates, at the top of the box."""
    points = tuple(
        IngateInput((0.0, 0.02 * number, 0.1 if dry else 0.0), area)
        for number, (area, dry) in enumerate(ingates, start=1)
    )
    inputs = _inputs(
        metal_level_m=0.1,
        ingates=points,
        pour_time=ManualPourTime(pour_time_s=8.0),
        riser_volumes_m3=(),
        filters=None,
    )
    return calculate_gating(BOX, UP_Z, dataclasses.replace(inputs, **changes))


def _entered_area_warnings(result: Result[GatingCalculation]) -> list[str]:
    """The quantities of the warnings that compare ingate areas with the choke."""
    both = (OPEN_INGATE_AREA_QUANTITY, ENTERED_INGATE_AREA_QUANTITY)
    return [w.quantity for w in result.warnings if w.quantity in both]


@pytest.mark.parametrize(
    ("ratio", "dry", "share", "areas"),
    [
        # Half of 1.0606602e-3 m2.
        (
            _PRESSURIZED,
            (False, True),
            0.5,
            "0.00053033 m2 (5.3033 cm2) in total, are narrower than the calculated choke, "
            "0.00106066 m2 (10.6066 cm2):",
        ),
        # Each of three ingates has 2/3 of the choke, and one is left.
        (
            None,
            (False, True, True),
            2.0 / 3.0,
            "0.000707107 m2 (7.07107 cm2) in total, are narrower than the calculated choke, "
            "0.00106066 m2 (10.6066 cm2):",
        ),
    ],
    ids=["4:3:1", "1:2:2"],
)
def test_ratio_ingates_that_are_left_and_entered_area_warnings_give_a_warning(
    ratio: GatingRatioInput | None, dry: tuple[bool, ...], share: float, areas: str
) -> None:
    """The two rows of the table of issue #2312: the casting fills, and the pour time is 8 s."""
    changes = {} if ratio is None else {"gating_ratio": ratio}
    result = _filled_to_the_top(*((None, out) for out in dry), **changes)
    assert result.value.fill_head.filled_volume_fraction == 1.0
    assert _sizing(result).choke_area_m2 == pytest.approx(_AT_THE_TOP)

    assert _entered_area_warnings(result) == [OPEN_INGATE_AREA_QUANTITY]
    warning = _warning(result, OPEN_INGATE_AREA_QUANTITY)
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.value == pytest.approx(share * _AT_THE_TOP)
    assert warning.valid_range is not None
    assert warning.valid_range.min == _sizing(result).choke_area_m2
    assert (warning.valid_range.max, warning.valid_range.unit) == (math.inf, "m2")
    assert warning.message == (
        f"the ingates below the metal level, with their areas from the gating ratio {areas} they "
        "are the smallest element of the gating system, because the choke by the gating ratio "
        "counts all ingates, also those left out; at the calculated effective head the flow is "
        "smaller than the calculated flow, for which the ingate velocities are given"
    )
    assert Result[GatingCalculation].model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    ("ratio", "dry"),
    [
        (_PRESSURIZED, (False, False)),
        (None, (False, False, False)),
        # Two of three ingates: 4/3 of the choke.
        (None, (False, False, True)),
        # Exactly the choke: one of two with 1 : 2 : 2, and one of three with 1 : 2 : 3.
        (None, (False, True)),
        (_WIDE_INGATES, (True, False, True)),
        # No ingate is left, so there is no area to compare.
        (None, (True, True)),
        (_PRESSURIZED, (True,)),
    ],
)
def test_ratio_ingates_that_are_wide_enough_or_absent_give_no_such_warning(
    ratio: GatingRatioInput | None, dry: tuple[bool, ...]
) -> None:
    changes = {} if ratio is None else {"gating_ratio": ratio}
    assert not _entered_area_warnings(_filled_to_the_top(*((None, out) for out in dry), **changes))


def test_the_new_warning_explains_the_one_about_the_filter() -> None:
    filters = _inputs().filters
    ingates = ((None, False), (None, True), (None, True))
    with_filter = _filled_to_the_top(*ingates, filters=filters)
    assert _sizing(with_filter).areas.choke is rules.GatingElement.SPRUE_BOTTOM
    assert [w.quantity for w in with_filter.warnings][-2:] == [
        OPEN_INGATE_AREA_QUANTITY,
        rules.CHOKE_QUANTITY,
    ]
    assert "chokes at the ingate;" in _warning(with_filter, rules.CHOKE_QUANTITY).message
    # The filter does not change the comparison.
    without = _filled_to_the_top(*ingates)
    assert with_filter.warnings[:-1] == without.warnings


@pytest.mark.parametrize("risers", [(), (0.0005,)], ids=["no riser", "a riser"])
@pytest.mark.parametrize("metal", [0.05, 0.1], ids=["partial fill", "filled"])
def test_the_new_warning_says_nothing_about_a_longer_pour(
    metal: float, risers: tuple[float, ...]
) -> None:
    points = (IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.1)))
    result = calculate_gating(
        BOX,
        UP_Z,
        _inputs(
            metal_level_m=metal, ingates=points, gating_ratio=_PRESSURIZED, riser_volumes_m3=risers
        ),
    )
    message = _warning(result, OPEN_INGATE_AREA_QUANTITY).message
    assert "pour takes" not in message
    assert _LESS_FLOW in message


def test_a_partial_fill_does_not_say_that_a_narrow_ingate_makes_the_pour_longer() -> None:
    """The entered ingate is narrower than the choke, and the pour is still shorter than 8 s."""
    result = _with_dry_ingates(
        (1.2e-3, False), pour_time=ManualPourTime(pour_time_s=8.0), riser_volumes_m3=()
    )
    # Q = 21 / (7000 * 8) = 3.75e-4 m3/s, H_eff = 0.05 / 4 m and sqrt(2 g H_eff) = 0.5 m/s, so
    # the choke is 3.75e-4 / 0.25 = 1.5e-3 m2.
    assert _sizing(result).choke_area_m2 == pytest.approx(1.5e-3)
    # Half of the casting has 8 kg, and with the 5 kg of the gating system 13 kg are poured. They
    # take 13 / (7000 * 0.5 * 0.5 * 1.2e-3) = 6.19 s through the ingate, less than the 8 s.
    assert _entered_area_warnings(result) == [ENTERED_INGATE_AREA_QUANTITY]
    message = _warning(result, ENTERED_INGATE_AREA_QUANTITY).message
    assert message == (
        "with the entered ingate areas, 0.0012 m2 in total, the smallest element of the gating "
        "system has 0.0012 m2 and is narrower than the calculated choke, 0.0015 m2: at the "
        "calculated effective head the flow is smaller than the calculated flow, for which the "
        "ingate velocities are given"
    )


def _hand_time_s(
    result: Result[GatingCalculation], filled_m: float, ingate_level_m: float, choke_m2: float
) -> float:
    """The least time in which the metal rises to ``filled_m`` in :data:`BOX`.

    From dV/dt = 0.5 choke sqrt(2 g h), where h is the depth of the ingate below the metal level
    or, once the metal covers the ingate, that of the metal surface. The section of the box is
    0.02 m2, and the 5 kg of the gating system flow at the full head, so in the least time.
    """
    head = result.value.head_m
    submerged = 2.0 * (math.sqrt(head - ingate_level_m) - math.sqrt(head - filled_m))
    box = 0.02 * (ingate_level_m / math.sqrt(head - ingate_level_m) + submerged)
    system = 5.0 / 8000.0 / math.sqrt(head)
    return (box + system) / (0.5 * choke_m2 * math.sqrt(20.0))


def test_a_wider_ingate_above_the_gate_level_does_not_read_as_a_shorter_pour() -> None:
    # Issue #2375: the effective head is that of the reference gate level, this ingate has less.
    high = IngateInput((0.0, 0.05, 0.08))
    inputs = _inputs(
        metal_level_m=0.1,
        density_liquid_kg_per_m3=SourcedValue(8000.0, ("FakeAlloy2000",)),
        gating_ratio=_PRESSURIZED,
        ingates=(high,),
        riser_volumes_m3=(),
        filters=None,
    )
    choke = _sizing(calculate_gating(BOX, UP_Z, inputs)).choke_area_m2
    area = 1.1 * choke
    ingates = (IngateInput(high.point_m, area),)
    result = calculate_gating(BOX, UP_Z, dataclasses.replace(inputs, ingates=ingates))
    assert _hand_time_s(result, 0.1, 0.08, area) > _sizing(result).pour_time_s
    message = _warning(result, ENTERED_INGATE_AREA_QUANTITY).message
    assert "is wider than the calculated choke" in message
    assert message.endswith(f"{_MORE_FLOW}, for which the ingate velocities are given")


def test_the_choke_of_a_partial_fill_is_compared_at_the_calculated_effective_head() -> None:
    # Issue #2375: through an ingate at 0.08 m the calculated choke is too small for this part.
    inputs = _inputs(
        metal_level_m=0.098,
        density_liquid_kg_per_m3=SourcedValue(8000.0, ("FakeAlloy2000",)),
        ingates=(IngateInput((0.0, 0.05, 0.08)),),
        riser_volumes_m3=(),
        filters=None,
    )
    result = calculate_gating(BOX, UP_Z, inputs)
    sizing = _sizing(result)
    assert _hand_time_s(result, 0.098, 0.08, sizing.choke_area_m2) > sizing.pour_time_s
    assert _warning(result, POURED_MASS_QUANTITY).message.endswith(
        ": at the calculated effective head the choke, the flow and the ingate velocities are "
        "larger than those that fill this part in the pour time"
    )


def test_a_wider_ingate_in_a_partial_fill_has_a_larger_flow() -> None:
    result = _with_dry_ingates((3e-3, False), gating_ratio=_PRESSURIZED, riser_volumes_m3=())
    message = _warning(result, ENTERED_INGATE_AREA_QUANTITY).message
    assert "the flow is larger than the calculated flow, for which" in message


@pytest.mark.parametrize("risers", [(), (0.0005,)])
@pytest.mark.parametrize("dry", [False, True])
@pytest.mark.parametrize(
    ("area_m2", "text"), [(3e-4, "narrower"), (3e-3, "wider")], ids=["narrow", "wide"]
)
def test_entered_ingates_change_the_flow_at_the_calculated_effective_head(
    area_m2: float, text: str, dry: bool, risers: tuple[float, ...]
) -> None:
    # The choke is 1.06e-3 m2, or with the risers 25 / 21 of that.
    result = _filled_to_the_top(
        (area_m2, False), (area_m2, dry), riser_volumes_m3=risers, gating_ratio=_PRESSURIZED
    )
    assert _entered_area_warnings(result) == [ENTERED_INGATE_AREA_QUANTITY]
    message = _warning(result, ENTERED_INGATE_AREA_QUANTITY).message
    assert f"{text} than the calculated choke" in message
    assert (_LESS_FLOW if text == "narrower" else _MORE_FLOW) in message
    assert "the pour takes" not in message


@pytest.mark.parametrize("entered", [False, True])
def test_a_choke_that_is_nearly_equal_does_not_read_as_the_ingates(entered: bool) -> None:
    # 1.0606602e-3 m2 and a hundred-millionth less: with six digits they read the same.
    share = 1.0 - 1e-8
    if entered:
        result = _filled_to_the_top((share * _AT_THE_TOP, False))
        quantity = ENTERED_INGATE_AREA_QUANTITY
    else:
        # The ingates have twice the choke by the ratio, less the small share; half is left.
        ratio = GatingRatioInput(
            ratio=(1.0, 2.0, 2.0 * share), system_type="unpressurized", source_keys=("F2000",)
        )
        result = _filled_to_the_top((None, False), (None, True), gating_ratio=ratio)
        quantity = OPEN_INGATE_AREA_QUANTITY
    message = _warning(result, quantity).message
    # 7.5e-4 sqrt(2) = 0.00106066017178 and, less 1e-8 of it, 0.00106066016117: with eight digits
    # they are 0.0010606602 both, with nine 0.00106066017 and 0.00106066016.
    assert "0.00106066016 m2" in message
    assert "calculated choke, 0.00106066017 m2" in message


def test_the_new_warning_changes_no_number() -> None:
    # The flow of 3.75e-4 m3/s goes through 0.5 * 1.0606602e-3 m2, at sqrt(0.5) m/s.
    result = _filled_to_the_top((None, False), (None, True), gating_ratio=_PRESSURIZED)
    sizing = _sizing(result)
    assert sizing.pour_time_s == 8.0
    assert sizing.flow_m3_per_s == pytest.approx(3.75e-4)
    assert sizing.areas.ingate_total_m2 == pytest.approx(_AT_THE_TOP)
    (ingate,) = _velocities(result).ingates
    assert ingate.area_m2 == pytest.approx(0.5 * _AT_THE_TOP)
    assert ingate.velocity_m_per_s == pytest.approx(math.sqrt(0.5))


def test_the_partial_fill_warning_names_only_what_the_result_has() -> None:
    chart = PiecewiseLinearTable(x=(1.0, 20.0), y=(5.0, 15.0), x_unit="kg", y_unit="s")
    no_time = ChartPourTime(chart=chart, mass_basis="gross_poured", source_keys=("Fake2000",))

    def ending(result: Result[GatingCalculation]) -> str:
        message = _warning(result, POURED_MASS_QUANTITY).message
        # Half of the casting fills; 16 + 4 + 5 = 25 kg.
        start = (
            "the share of the casting volume that fills is 0.5, but the gross poured mass, 25 kg, "
            "is that of the whole casting"
        )
        assert message.startswith(start)
        return message.removeprefix(start)

    larger = "are larger than those that fill this part in the pour time"
    assert ending(_with_dry_ingates((None, False), (None, True))) == (
        f": at the calculated effective head the choke, the flow and the ingate velocities {larger}"
    )
    assert ending(_with_dry_ingates((None, True), (None, True))) == (
        f": at the calculated effective head the choke and the flow {larger}"
    )
    for dry in (False, True):
        result = _with_dry_ingates((None, dry), pour_time=no_time)
        assert result.value.sizing is None
        assert not ending(result)
        assert not _entered_area_warnings(result)


# ---------------------------------------------------------------------------
# Entered ingate areas against the surface of the casting
# ---------------------------------------------------------------------------


def _above_surface(result: Result[GatingCalculation]) -> list[RuleWarning]:
    return [w for w in result.warnings if w.quantity == ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY]


def _cube(area_m2: float | None) -> Result[GatingCalculation]:
    """The steps of issue #2107: a cube of 0.1 m around the origin, one ingate, 4 s."""
    return calculate_gating(
        _box((-0.05, -0.05, -0.05), (0.05, 0.05, 0.05)),
        UP_Z,
        _inputs(
            metal_level_m=0.3,
            gating_mass_kg=1.0,
            pour_time=ManualPourTime(pour_time_s=4.0),
            ingates=(IngateInput((0.05, 0.0, 0.0), area_m2),),
            riser_volumes_m3=(),
            filters=None,
        ),
    )


def test_an_area_in_cm2_entered_as_m2_does_not_fit_on_the_casting() -> None:
    # 5 cm2 entered as 5 m2; the six faces of the cube have 6 * 0.1^2 = 0.06 m2.
    result = _cube(5.0)
    (warning,) = result.warnings
    assert (warning.code, warning.quantity) == (
        WarningCode.OUT_OF_RANGE,
        ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
    )
    assert warning.value == 5.0
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.unit) == (0.0, "m2")
    assert warning.valid_range.max == pytest.approx(0.06)
    assert warning.message == (
        "the entered ingate areas, 5 m2 (50000 cm2) for all ingates together, are larger than "
        "the whole surface of the casting, 0.06 m2 (600 cm2): ingates of this size cannot exist, "
        "so check the unit in which the areas were entered; an ingate velocity calculated from "
        "a wrong area, and its comparison with the velocity limit, have no meaning until the "
        "areas are corrected"
    )
    # The numbers are still those of the entered area: 9 kg / (7000 kg/m3 * 4 s) over 5 m2.
    (ingate,) = _velocities(result).ingates
    assert ingate.area_m2 == 5.0
    assert ingate.flow_m3_per_s == pytest.approx(3.2142857e-4)
    assert ingate.velocity_m_per_s == pytest.approx(6.4285714e-5)
    assert not ingate.exceeds_limit


def test_the_area_that_was_meant_gives_only_the_velocity_warning() -> None:
    result = _cube(5e-4)
    assert _found(result) == [
        (WarningCode.INGATE_VELOCITY_EXCEEDED, rules.INGATE_VELOCITY_QUANTITY)
    ]
    (ingate,) = _velocities(result).ingates
    assert ingate.velocity_m_per_s == pytest.approx(0.64285714)


@pytest.mark.parametrize(
    ("first_m2", "second_m2", "warns"),
    [
        (0.06, 0.03, False),
        (0.06, 0.04, False),  # the whole surface: 2 (0.2 * 0.1 + 0.2 * 0.1 + 0.1 * 0.1) = 0.1 m2
        (0.06, 0.04 + 1e-12, False),  # rounding
        (0.06, 0.05, True),  # each one alone would fit
        (0.11, 1e-4, True),
    ],
)
def test_all_entered_areas_together_must_fit_on_the_casting(
    first_m2: float, second_m2: float, warns: bool
) -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(ingates=_entered(first_m2, second_m2)))
    assert [w.value for w in _above_surface(result)] == (
        [pytest.approx(first_m2 + second_m2)] if warns else []
    )


def test_two_areas_that_are_nearly_equal_do_not_read_the_same() -> None:
    result = calculate_gating(BOX, UP_Z, _inputs(ingates=_entered(0.05, 0.05 + 1e-8)))
    (warning,) = _above_surface(result)
    assert "0.10000001 m2 (1000.0001 cm2) for all ingates" in warning.message
    assert "casting, 0.1 m2 (1000 cm2):" in warning.message


@pytest.mark.parametrize("second_is_dry", [False, True])
def test_the_area_of_an_ingate_that_is_left_out_counts_too(second_is_dry: bool) -> None:
    # The surface has 0.1 m2: the first ingate, which the metal flows through, would fit alone.
    result = _with_dry_ingates((0.06, False), (0.06, second_is_dry))
    (warning,) = _above_surface(result)
    assert warning.value == pytest.approx(0.12)


def test_entered_areas_are_checked_also_when_every_ingate_is_left_out() -> None:
    result = _with_dry_ingates((5.0, True), (6e-4, True))
    assert _sizing(result).velocities is None
    assert [w.value for w in _above_surface(result)] == [pytest.approx(5.0006)]


def test_the_warning_about_the_surface_stands_before_that_about_the_choke() -> None:
    # With the choke at the ingates, areas that are too large also move the choke to the runner.
    ratio = GatingRatioInput(
        ratio=(2.0, 1.5, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
    )
    result = calculate_gating(BOX, UP_Z, _inputs(gating_ratio=ratio, ingates=_entered(5.0, 6.0)))
    entered = [w for w in result.warnings if w.value == 11.0]
    assert [w.quantity for w in entered] == [
        ENTERED_INGATE_AREA_ABOVE_SURFACE_QUANTITY,
        ENTERED_INGATE_AREA_QUANTITY,
    ]


def _joined(*meshes: SurfaceMesh) -> SurfaceMesh:
    """The triangles of all ``meshes`` as one surface."""
    offsets = np.cumsum([0, *(len(mesh.vertices_m) for mesh in meshes[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([mesh.vertices_m for mesh in meshes]),
        np.concatenate([mesh.faces + offset for mesh, offset in zip(meshes, offsets, strict=True)]),
    )


def _cavity() -> SurfaceMesh:
    """A cube of 0.1 m with a closed cubic cavity of 0.05 m: 0.06 + 0.015 = 0.075 m2."""
    void = _box((0.025, 0.025, 0.025), (0.075, 0.075, 0.075))
    void = SurfaceMesh.from_arrays(void.vertices_m, void.faces[:, ::-1])
    return _joined(_box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), void)


def _two_cubes() -> SurfaceMesh:
    """Two separate cubes of 0.1 m: 0.12 m2."""
    return _joined(_box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), _box((0.2, 0.0, 0.0), (0.3, 0.1, 0.1)))


@pytest.mark.parametrize(
    ("mesh", "surface_m2"), [(_cavity(), 0.075), (_two_cubes(), 0.12)], ids=["cavity", "two bodies"]
)
def test_the_surface_of_every_body_and_cavity_counts(mesh: SurfaceMesh, surface_m2: float) -> None:
    def warnings(area_m2: float) -> list[RuleWarning]:
        ingates = (IngateInput((0.0, 0.05, 0.0), area_m2),)
        return _above_surface(calculate_gating(mesh, UP_Z, _inputs(ingates=ingates)))

    assert not warnings(surface_m2 - 0.001)
    (warning,) = warnings(surface_m2 + 0.001)
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(surface_m2)


def test_areas_from_the_gating_ratio_are_not_compared_with_the_surface() -> None:
    # Nothing was entered, so there is no unit to check. A pour time of 0.01 s makes them large.
    result = calculate_gating(BOX, UP_Z, _inputs(pour_time=ManualPourTime(pour_time_s=0.01)))
    assert _sizing(result).areas.ingate_total_m2 > BOX.area_m2
    assert not _above_surface(result)


# ---------------------------------------------------------------------------
# Size of the casting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [0.02, 20.0], ids=["2 mm high", "2 m high"])
def test_castings_from_millimeters_to_meters(scale: float) -> None:
    """With every length scaled by k and the time by sqrt(k), areas scale by k^2 and
    velocities by sqrt(k)."""

    def run(k: float) -> Result[GatingCalculation]:
        mesh = SurfaceMesh.from_arrays(BOX.vertices_m * k, BOX.faces)
        ingates = tuple(
            IngateInput((x * k, y * k, z * k)) for x, y, z in (i.point_m for i in INGATES)
        )
        return calculate_gating(
            mesh,
            UP_Z,
            _inputs(
                metal_level_m=0.2 * k,
                gating_mass_kg=5.0 * k**3,
                riser_volumes_m3=(0.0005 * k**3,),
                pour_time=ManualPourTime(pour_time_s=8.0 * math.sqrt(k)),
                ingates=ingates,
                filters=None,
            ),
        )

    base, scaled = run(1.0), run(scale)
    assert _sizing(scaled).choke_area_m2 == pytest.approx(
        _sizing(base).choke_area_m2 * scale**2, rel=1e-9
    )
    assert _sizing(scaled).choke_to_literature_choke_ratio == pytest.approx(
        _sizing(base).choke_to_literature_choke_ratio, rel=1e-9
    )
    assert _velocities(scaled).ingates[0].velocity_m_per_s == pytest.approx(
        _velocities(base).ingates[0].velocity_m_per_s * math.sqrt(scale), rel=1e-9
    )
    assert scaled.value.masses.yield_fraction == pytest.approx(0.64)
    assert INGATE_LEVEL_QUANTITY not in {w.quantity for w in scaled.warnings}


def test_another_up_direction_gives_the_same_result() -> None:
    lying = SurfaceMesh.from_arrays(BOX.vertices_m[:, [2, 0, 1]], BOX.faces)
    ingates = tuple(IngateInput((i.point_m[2], i.point_m[0], i.point_m[1])) for i in INGATES)
    result = calculate_gating(lying, (1.0, 0.0, 0.0), _inputs(ingates=ingates))
    expected = _sizing(calculate_gating(BOX, UP_Z, _inputs()))
    assert _sizing(result).choke_area_m2 == pytest.approx(expected.choke_area_m2)


# ---------------------------------------------------------------------------
# Nothing to calculate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"metal_level_m": 0.0}, "must be above the reference gate level"),
        ({"gate_level_m": -0.2, "metal_level_m": -0.1}, "no metal reaches the casting"),
        ({"metal_level_m": math.nan}, "not a finite number"),
        ({"ingates": ()}, "number of ingates, 0,"),
        ({"ingates": INGATES[:1] * (rules.MAX_COUNT + 1)}, "number of ingates, 1001,"),
        (
            {"ingates": (INGATES[0], IngateInput((0.2, 0.05, 0.0), 1e-4))},
            "an area for every ingate",
        ),
        (
            {
                "gating_ratio": GatingRatioInput(
                    ratio=(1.0, 1.0, 1.0), system_type="unpressurized", source_keys=()
                )
            },
            "does not grow downstream",
        ),
        ({"gating_mass_kg": -1.0}, "must not be negative"),
        (
            {"loss_coefficient": _mu("fill profile")},  # type: ignore[arg-type]
            "effective_head_method of the loss coefficient must be one of",
        ),
    ],
)
def test_input_that_gives_nothing_to_calculate_is_an_error(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        calculate_gating(BOX, UP_Z, _inputs(**changes))


def test_overlapping_bodies_have_no_mass_so_they_are_an_error() -> None:
    other = _box((0.1, 0.0, 0.0), (0.3, 0.1, 0.1))
    mesh = SurfaceMesh.from_arrays(
        np.vstack([BOX.vertices_m, other.vertices_m]),
        np.vstack([BOX.faces, other.faces + len(BOX.vertices_m)]),
        merge_vertices=False,
    )
    # The profile alone would only warn.
    profile = fill_volume_profile(mesh, UP_Z, gate_level_m=0.0)
    assert [w.quantity for w in profile.warnings] == [FILL_VOLUME_QUANTITY]
    with pytest.raises(ValueError, match="does not enclose the casting volume"):
        calculate_gating(mesh, UP_Z, _inputs())


def _stem_with_nearly_flat_plate() -> SurfaceMesh:
    """A stem 0.2 m high and, in its lower half, a plate 0.1 mm thick that rises by 1e-6 m."""
    stem = _box((-0.02, 0.0, 0.0), (-0.01, 0.01, 0.2))
    plate = _box((0.0, 0.0, 0.0), (1.0, 0.01, 1.0))
    x, y, z = plate.vertices_m.T
    vertices = np.column_stack([x, y, 0.0501 + 1e-4 * z + 1e-6 * x])
    return SurfaceMesh.from_arrays(
        np.vstack([stem.vertices_m, vertices]),
        np.vstack([stem.faces, plate.faces + len(stem.vertices_m)]),
        merge_vertices=False,
    )


def test_the_profile_is_checked_at_the_metal_level() -> None:
    # Issue #1894: the metal stops 1e-6 m above the plate. As a slab the plate starts to fill
    # half its rise higher.
    metal, stem, plate = 0.050202, 1e-4, 1e-2
    lower = 0.0501 + 5e-7
    volume = stem * metal + plate * 1e-4
    time = 2.0 * stem * math.sqrt(metal)
    time += 2.0 * plate * (math.sqrt(metal - lower) - math.sqrt(metal - lower - 1e-4))
    exact = (volume / time) ** 2
    inputs = _inputs(metal_level_m=metal, ingates=(IngateInput((-0.015, 0.0, 0.0)),))
    mesh = _stem_with_nearly_flat_plate()

    result = calculate_gating(mesh, UP_Z, inputs)
    assert result.value.head_m in result.value.volume_profile.levels_above_gate_m
    assert result.value.fill_head.effective_head_m == pytest.approx(exact, rel=0.01)
    assert FILL_HEAD_ERROR_QUANTITY not in [warning.quantity for warning in result.warnings]

    # With no level left for the plate, one warning names the metal level.
    result = calculate_gating(mesh, UP_Z, inputs, layer_count=MAX_LAYER_COUNT)
    warning = _warning(result, FILL_HEAD_ERROR_QUANTITY)
    assert warning.code is WarningCode.LOW_CONFIDENCE
    assert "at the given metal level, 0.050202 m along up" in warning.message
    assert warning.value is not None
    assert abs(result.value.fill_head.effective_head_m / exact - 1.0) < warning.value
