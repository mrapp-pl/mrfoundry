"""Display rows of a gating calculation (mrfoundry.app.gating_rows).

Every input is fictitious: round numbers that make the arithmetic easy to follow, not values of
a real alloy, foundry or filter, and source keys that name no real source.
"""

import dataclasses
import json
import subprocess
import sys
from typing import Any

import pytest

from mrfoundry.app.feeding_zone_rows import MISSING, MISSING_ASCII
from mrfoundry.app.gating_rows import (
    GatingQuantity,
    GatingRow,
    GatingRowGroup,
    GatingRows,
    MissingSizing,
    gating_rows,
)
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.rules.gating import IngateFlow
from mrfoundry.workflow import (
    ChartPourTime,
    FilterInput,
    GatingCalculation,
    GatingInputs,
    GatingRatioInput,
    GatingSizing,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)

_Q = GatingQuantity
_LEFT, _RIGHT = (0.0, 0.05, 0.0), (0.2, 0.05, 0.0)

_CHART_TOO_SMALL = ChartPourTime(
    chart=PiecewiseLinearTable(x=(1.0, 20.0), y=(5.0, 15.0), x_unit="kg", y_unit="s"),
    mass_basis="gross_poured",
    source_keys=("FakeChart2000",),
)
"""Fictitious chart that ends below the poured mass of 25 kg."""


def _box(bottom_m: float = 0.0) -> SurfaceMesh:
    """Fictitious casting of 2 liters: a box 0.1 m high."""
    mesh = boxes_union_mesh([((0.0, 0.0, bottom_m), (0.2, 0.1, bottom_m + 0.1))])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)


def _calculation(bottom_m: float = 0.0, **changes: Any) -> GatingCalculation:
    inputs = GatingInputs(
        gate_level_m=0.0,
        metal_level_m=0.2,
        density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
        gating_mass_kg=5.0,
        loss_coefficient=LossCoefficientInput(value=0.5, source_keys=("FakeMu2000",)),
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
        ingates=(IngateInput(_LEFT), IngateInput(_RIGHT)),
        riser_volumes_m3=(0.0003, 0.0002),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
            filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
        ),
    )
    changed = dataclasses.replace(inputs, **changes)
    return calculate_gating(_box(bottom_m), (0.0, 0.0, 1.0), changed).value


def _sizing(calculation: GatingCalculation) -> GatingSizing:
    assert calculation.sizing is not None
    return calculation.sizing


def _flows(calculation: GatingCalculation) -> tuple[IngateFlow, ...]:
    velocities = _sizing(calculation).velocities
    assert velocities is not None
    return velocities.ingates


def _shown(rows: GatingRows, group: GatingRowGroup) -> list[tuple[GatingQuantity, str, str]]:
    return [(row.quantity, row.cell.text, row.cell.unit) for row in rows.group(group)]


def _row(rows: GatingRows, quantity: GatingQuantity) -> GatingRow:
    (row,) = [row for row in rows.rows if row.quantity is quantity]
    return row


def test_the_rows_of_a_box_by_hand() -> None:
    """The numbers of ``test_a_box_by_hand_from_end_to_end`` of the calculation."""
    rows = gating_rows(_calculation())
    group = GatingRowGroup
    assert _shown(rows, group.HEIGHTS) == [
        (_Q.CASTING_HEIGHT, "100", "mm"),
        (_Q.CASTING_HEIGHT_ABOVE_GATE, "100", "mm"),
        (_Q.BOTTOM_LEVEL, "0", "mm"),
        (_Q.TOP_LEVEL, "100", "mm"),
        (_Q.GATE_LEVEL, "0", "mm"),
        (_Q.METAL_LEVEL, "200", "mm"),
        (_Q.HEAD, "200", "mm"),
    ]
    assert _shown(rows, group.EFFECTIVE_HEAD) == [
        (_Q.EFFECTIVE_HEAD, "145.7", "mm"),
        (_Q.LITERATURE_EFFECTIVE_HEAD, "150", "mm"),
        (_Q.FILLED_VOLUME_FRACTION, "100", "%"),
        (_Q.LEVEL_REACHED_ABOVE_GATE, "100", "mm"),
        (_Q.PEAK_TO_MEAN_FLOW_RATIO, "1.172", ""),  # sqrt(0.2 / 0.1457107)
    ]
    assert _shown(rows, group.MASSES) == [
        (_Q.CASTING_MASS, "16", "kg"),
        (_Q.RISER_MASS, "2.4", "kg"),
        (_Q.RISER_MASS, "1.6", "kg"),
        (_Q.GATING_MASS, "5", "kg"),
        (_Q.GROSS_POURED_MASS, "25", "kg"),
        (_Q.YIELD_FRACTION, "64", "%"),
    ]
    assert [row.number for row in rows.group(group.MASSES)] == [None, 1, 2, None, None, None]
    assert _shown(rows, group.POUR) == [
        (_Q.POUR_TIME, "8", "s"),
        (_Q.FLOW, "446.4", "cm3/s"),  # 4.4642857e-4 m3/s
    ]
    assert _shown(rows, group.CHOKE) == [
        (_Q.CHOKE_AREA, "5.23", "cm2"),
        (_Q.LITERATURE_CHOKE_AREA, "5.155", "cm2"),
        (_Q.CHOKE_TO_LITERATURE_CHOKE_RATIO, "1.015", ""),
    ]
    assert _shown(rows, group.AREAS) == [
        (_Q.SPRUE_BOTTOM_AREA, "5.23", "cm2"),
        (_Q.RUNNER_AREA, "10.46", "cm2"),
        (_Q.INGATE_TOTAL_AREA, "10.46", "cm2"),
    ]
    assert _shown(rows, group.FILTERS) == [
        (_Q.FILTER_AREA_FROM_CAPACITY, "25", "cm2"),
        (_Q.FILTER_AREA_FROM_CHOKE, "20.92", "cm2"),
        (_Q.FILTER_AREA_REQUIRED, "25", "cm2"),
    ]
    assert [ingate.number for ingate in rows.ingates] == [1, 2]
    for ingate in rows.ingates:
        cells = (ingate.level_above_gate, ingate.area, ingate.flow)
        assert [(cell.text, cell.unit) for cell in cells] == [
            ("0", "mm"),
            ("5.23", "cm2"),
            ("223.2", "cm3/s"),
        ]
        assert (ingate.velocity.text, ingate.velocity.unit) == ("0.4268", "m/s")
        assert (ingate.velocity_limit.text, ingate.velocity_limit.unit) == ("0.5", "m/s")
        assert ingate.exceeds_limit is False
    assert rows.pour_time_method is PourTimeMethod.SQRT_MASS
    assert rows.choke_element == "sprue_bottom"
    assert rows.governing_filter_criterion == "capacity"
    assert rows.missing_sizing is None


def test_only_the_literature_values_are_marked_as_a_comparison() -> None:
    rows = gating_rows(_calculation())
    assert [row.quantity for row in rows.rows if row.comparison] == [
        _Q.LITERATURE_EFFECTIVE_HEAD,
        _Q.LITERATURE_CHOKE_AREA,
        _Q.CHOKE_TO_LITERATURE_CHOKE_RATIO,
    ]


def test_the_rows_keep_the_si_values_of_the_calculation() -> None:
    calculation = _calculation()
    sizing = _sizing(calculation)
    heights, fill, masses = calculation.heights, calculation.fill_head, calculation.masses
    assert sizing.filters is not None
    rows = gating_rows(calculation)
    assert [(row.quantity, row.cell.value_si, row.cell.si_unit) for row in rows.rows] == [
        (_Q.CASTING_HEIGHT, heights.casting_height_m, "m"),
        (_Q.CASTING_HEIGHT_ABOVE_GATE, heights.casting_height_above_gate_m, "m"),
        (_Q.BOTTOM_LEVEL, heights.bottom_level_m, "m"),
        (_Q.TOP_LEVEL, heights.top_level_m, "m"),
        (_Q.GATE_LEVEL, heights.reference_level_m, "m"),
        (_Q.METAL_LEVEL, calculation.metal_level_m, "m"),
        (_Q.HEAD, calculation.head_m, "m"),
        (_Q.EFFECTIVE_HEAD, fill.effective_head_m, "m"),
        (_Q.LITERATURE_EFFECTIVE_HEAD, calculation.literature_effective_head_m, "m"),
        (_Q.FILLED_VOLUME_FRACTION, fill.filled_volume_fraction, "1"),
        (_Q.LEVEL_REACHED_ABOVE_GATE, fill.level_reached_above_gate_m, "m"),
        (_Q.PEAK_TO_MEAN_FLOW_RATIO, fill.peak_to_mean_flow_ratio, "1"),
        (_Q.CASTING_MASS, masses.casting_mass_kg, "kg"),
        (_Q.RISER_MASS, masses.riser_masses_kg[0], "kg"),
        (_Q.RISER_MASS, masses.riser_masses_kg[1], "kg"),
        (_Q.GATING_MASS, masses.gating_mass_kg, "kg"),
        (_Q.GROSS_POURED_MASS, masses.gross_poured_mass_kg, "kg"),
        (_Q.YIELD_FRACTION, masses.yield_fraction, "1"),
        (_Q.POUR_TIME, sizing.pour_time_s, "s"),
        (_Q.FLOW, sizing.flow_m3_per_s, "m3/s"),
        (_Q.CHOKE_AREA, sizing.choke_area_m2, "m2"),
        (_Q.LITERATURE_CHOKE_AREA, sizing.literature_choke_area_m2, "m2"),
        (_Q.CHOKE_TO_LITERATURE_CHOKE_RATIO, sizing.choke_to_literature_choke_ratio, "1"),
        (_Q.SPRUE_BOTTOM_AREA, sizing.areas.sprue_bottom_m2, "m2"),
        (_Q.RUNNER_AREA, sizing.areas.runner_m2, "m2"),
        (_Q.INGATE_TOTAL_AREA, sizing.areas.ingate_total_m2, "m2"),
        (_Q.FILTER_AREA_FROM_CAPACITY, sizing.filters.from_capacity_m2, "m2"),
        (_Q.FILTER_AREA_FROM_CHOKE, sizing.filters.from_choke_m2, "m2"),
        (_Q.FILTER_AREA_REQUIRED, sizing.filters.required_m2, "m2"),
    ]


def test_heights_and_areas_that_all_differ_are_not_mixed_up() -> None:
    # Bottom 300 mm, gate 330 mm, metal level 380 mm, top 400 mm: the casting does not fill.
    calculation = _calculation(
        bottom_m=0.3,
        gate_level_m=0.33,
        metal_level_m=0.38,
        gating_ratio=GatingRatioInput(
            ratio=(2.0, 1.5, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
        ),
    )
    rows = gating_rows(calculation)
    assert [text for _, text, _ in _shown(rows, GatingRowGroup.HEIGHTS)] == [
        "100",
        "70",
        "300",
        "400",
        "330",
        "380",
        "50",
    ]
    assert _row(rows, _Q.LEVEL_REACHED_ABOVE_GATE).cell.text == "50"
    assert _row(rows, _Q.FILLED_VOLUME_FRACTION).cell.text == "80"
    # The choke is the total ingate area; the sprue bottom is twice as large.
    assert rows.choke_element == "ingate"
    choke = _row(rows, _Q.CHOKE_AREA).cell.value_si
    assert choke is not None
    areas = [row.cell.value_si for row in rows.group(GatingRowGroup.AREAS)]
    assert areas == pytest.approx([2.0 * choke, 1.5 * choke, choke])


def test_the_height_above_a_gate_below_the_casting_is_the_casting_height() -> None:
    rows = gating_rows(_calculation(bottom_m=0.3, gate_level_m=0.28, metal_level_m=0.5))
    assert _row(rows, _Q.CASTING_HEIGHT_ABOVE_GATE).cell.text == "100"
    assert _row(rows, _Q.LEVEL_REACHED_ABOVE_GATE).cell.text == "120"


def test_the_choke_element_is_that_of_the_ratio_with_entered_areas() -> None:
    ingates = (IngateInput(_LEFT, 1.0e-4), IngateInput(_RIGHT, 1.0e-4))
    assert gating_rows(_calculation(ingates=ingates)).choke_element == "sprue_bottom"


def test_a_velocity_at_its_limit_does_not_exceed_it() -> None:
    velocity = _flows(_calculation())[0].velocity_m_per_s
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(velocity, ("FakeLimit2000",)), verified=True
    )
    ingate = gating_rows(_calculation(velocity_limit=limit)).ingates[0]
    assert ingate.exceeds_limit is False
    assert ingate.velocity.text == ingate.velocity_limit.text == "0.4268"


def _levels(rows: GatingRows) -> list[str]:
    """The texts of the casting bottom, the casting top, the gate level and the metal level."""
    quantities = (_Q.BOTTOM_LEVEL, _Q.TOP_LEVEL, _Q.GATE_LEVEL, _Q.METAL_LEVEL)
    return [_row(rows, quantity).cell.text for quantity in quantities]


def _far_calculation(
    bottom_m: float, gate_m: float = 0.0, metal_m: float = 0.2
) -> GatingCalculation:
    """The box with its bottom at ``bottom_m``; the two levels are above that bottom."""
    ingates = tuple(IngateInput((x, y, bottom_m + gate_m)) for x, y, _ in (_LEFT, _RIGHT))
    return _calculation(
        bottom_m,
        gate_level_m=bottom_m + gate_m,
        metal_level_m=bottom_m + metal_m,
        ingates=ingates,
    )


@pytest.mark.parametrize(
    ("bottom_m", "levels"),
    [
        (12.3456, ["12345.6", "12445.6", "12375.6", "12545.6"]),
        (1234.5678, ["1234567.8", "1234667.8", "1234597.8", "1234767.8"]),
        (-1234.5678, ["-1234567.8", "-1234467.8", "-1234537.8", "-1234367.8"]),
        (1.2345, ["1234.5", "1334.5", "1264.5", "1434.5"]),
    ],
)
def test_the_levels_far_from_the_origin_are_as_fine_as_the_casting_height(
    bottom_m: float, levels: list[str]
) -> None:
    calculation = _far_calculation(bottom_m, gate_m=0.03)
    rows = gating_rows(calculation)
    assert _levels(rows) == levels
    assert _row(rows, _Q.CASTING_HEIGHT).cell.text == "100"
    assert _row(rows, _Q.HEAD).cell.text == "170"
    assert _row(rows, _Q.BOTTOM_LEVEL).cell.value_si == calculation.heights.bottom_level_m


@pytest.mark.parametrize("offset_m", [0.0, 0.3, 12.0, 1000.0])
def test_levels_one_step_of_the_casting_height_apart_do_not_read_the_same(offset_m: float) -> None:
    # The casting height, 100 mm, is shown in steps of 0.1 mm; the levels are at ties of it.
    for tie in range(10):
        bottom_m = offset_m + 0.1 + 1e-4 * tie + 5e-5
        texts = _levels(gating_rows(_far_calculation(bottom_m, gate_m=1e-4)))
        assert texts[0] != texts[2], bottom_m


def test_the_levels_near_the_origin_keep_four_digits() -> None:
    rows = gating_rows(_far_calculation(0.312345, gate_m=0.03))
    assert _levels(rows) == ["312.3", "412.3", "342.3", "512.3"]
    # A level smaller than the casting height does not get fewer digits.
    rows = gating_rows(_far_calculation(0.0, gate_m=0.012345))
    assert _levels(rows) == ["0", "100", "12.35", "200"]


def test_the_levels_of_a_low_casting_near_the_origin_are_as_fine_as_its_height() -> None:
    # A height of 50.12 mm is shown in steps of 0.01 mm, so the metal level is as well.
    calculation = _calculation()
    heights = calculation.heights.model_copy(
        update={"casting_height_m": 0.05012, "top_level_m": 0.05012}
    )
    rows = gating_rows(dataclasses.replace(calculation, heights=heights, metal_level_m=0.25123))
    assert _row(rows, _Q.CASTING_HEIGHT).cell.text == "50.12"
    assert _levels(rows) == ["0", "50.12", "0", "251.23"]


def test_the_digits_of_a_level_follow_the_casting_height() -> None:
    # A casting 12345.6 mm high reads 12350 mm, and its levels are no finer than that.
    calculation = _calculation()
    heights = calculation.heights.model_copy(
        update={"casting_height_m": 12.3456, "bottom_level_m": 0.0, "top_level_m": 12.3456}
    )
    rows = gating_rows(dataclasses.replace(calculation, heights=heights, metal_level_m=13.4567))
    assert _row(rows, _Q.CASTING_HEIGHT).cell.text == "12350"
    assert _levels(rows) == ["0", "12350", "0", "13460"]


def test_a_float_residue_of_a_level_is_zero() -> None:
    calculation = dataclasses.replace(_calculation(), metal_level_m=-1e-14)
    cell = _row(gating_rows(calculation), _Q.METAL_LEVEL).cell
    assert (cell.value_si, cell.text) == (-1e-14, "0")


def test_the_rows_can_be_written_as_json() -> None:
    rows = gating_rows(_calculation())
    read = json.loads(json.dumps(dataclasses.asdict(rows)))
    assert read["pour_time_method"] == "sqrt_mass"
    assert read["rows"][0]["quantity"] == "casting_height_m"
    assert read["rows"][0]["cell"]["value_si"] == rows.rows[0].cell.value_si


def test_entered_ingates_have_their_own_level_area_flow_and_velocity() -> None:
    ingates = (IngateInput(_LEFT, 4.0e-4), IngateInput((0.2, 0.05, 0.05), 8.0e-4))
    calculation = _calculation(ingates=ingates, flow_split=(0.5, 0.5))
    rows = gating_rows(calculation)
    # Half of 4.4642857e-4 m3/s through 4 cm2 and through 8 cm2.
    assert [
        (i.level_above_gate.text, i.area.text, i.flow.text, i.velocity.text, i.exceeds_limit)
        for i in rows.ingates
    ] == [("0", "4", "223.2", "0.558", True), ("50", "8", "223.2", "0.279", False)]
    flows = _flows(calculation)
    assert [
        (i.area.value_si, i.flow.value_si, i.velocity.value_si, i.velocity_limit.value_si)
        for i in rows.ingates
    ] == [(f.area_m2, f.flow_m3_per_s, f.velocity_m_per_s, 0.5) for f in flows]
    # The element areas stay those of the gating ratio.
    assert _row(rows, _Q.INGATE_TOTAL_AREA).cell.text == "10.46"


def test_an_ingate_beside_the_casting_has_the_distance_to_its_surface() -> None:
    # 0.25 m beside the box, a float residue beside it, and on its other side face.
    ingates = (IngateInput((-0.25, 0.05, 0.0)), IngateInput((-1e-15, 0.05, 0.0)))
    calculation = _calculation(ingates=(*ingates, IngateInput(_RIGHT)))
    cells = [ingate.snap_distance for ingate in gating_rows(calculation).ingates]
    assert [(cell.text, cell.unit, cell.si_unit) for cell in cells] == [
        ("250", "mm", "m"),
        ("0", "mm", "m"),
        ("0", "mm", "m"),
    ]
    assert [cell.value_si for cell in cells] == [
        placement.snapped.snap_distance_m for placement in calculation.ingates
    ]


def test_a_left_out_ingate_has_a_distance_and_a_level_but_no_flow_and_no_velocity() -> None:
    above = (-0.03, 0.05, 0.08)
    ingates = (IngateInput(above, 4.0e-4), IngateInput(_RIGHT, 8.0e-4))
    calculation = _calculation(metal_level_m=0.05, ingates=ingates)
    left_out, open_ingate = gating_rows(calculation).ingates
    assert (left_out.number, left_out.level_above_gate.text) == (1, "80")
    assert left_out.snap_distance.text == "30"
    for cell in (left_out.area, left_out.flow, left_out.velocity, left_out.velocity_limit):
        assert (cell.value_si, cell.text) == (None, MISSING)
    assert left_out.exceeds_limit is None
    assert (left_out.left_out, open_ingate.left_out) == (True, False)
    # All of 4.4642857e-4 m3/s through 8 cm2.
    assert (open_ingate.number, open_ingate.area.text) == (2, "8")
    assert (open_ingate.flow.text, open_ingate.velocity.text) == ("446.4", "0.558")
    assert open_ingate.exceeds_limit is True


def test_without_an_ingate_below_the_metal_the_other_rows_stay() -> None:
    above = (IngateInput((0.0, 0.05, 0.08)), IngateInput((0.2, 0.05, 0.08)))
    rows = gating_rows(_calculation(metal_level_m=0.05, ingates=above))
    assert [ingate.velocity.value_si for ingate in rows.ingates] == [None, None]
    assert rows.missing_sizing is None
    assert _row(rows, _Q.CHOKE_AREA).cell.text == "17.86"


@pytest.mark.parametrize(("factor", "exceeds"), [(1.0 - 1e-6, True), (1.0 + 1e-6, False)])
def test_a_velocity_next_to_its_limit_does_not_read_as_the_limit(
    factor: float, exceeds: bool
) -> None:
    velocity = _flows(_calculation())[0].velocity_m_per_s
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(velocity * factor, ("FakeLimit2000",)), verified=True
    )
    ingate = gating_rows(_calculation(velocity_limit=limit)).ingates[0]
    assert ingate.exceeds_limit is exceeds
    assert (float(ingate.velocity.text) > float(ingate.velocity_limit.text)) is exceeds
    assert ingate.velocity.text != ingate.velocity_limit.text


def test_a_casting_that_does_not_quite_fill_does_not_read_100_percent() -> None:
    rows = gating_rows(_calculation(metal_level_m=0.1 - 1e-7))
    cell = _row(rows, _Q.FILLED_VOLUME_FRACTION).cell
    assert cell.value_si is not None
    assert cell.value_si < 1.0
    assert float(cell.text) < 100.0


def test_a_mass_outside_the_chart_gives_the_rows_that_exist_and_the_reason() -> None:
    complete = gating_rows(_calculation())
    rows = gating_rows(_calculation(pour_time=_CHART_TOO_SMALL))
    assert rows.missing_sizing is MissingSizing.MASS_OUTSIDE_POUR_TIME_CHART
    assert rows.pour_time_method is PourTimeMethod.CHART
    assert rows.choke_element is None
    assert rows.governing_filter_criterion is None
    # The heights, the heads and the masses are those of the complete calculation.
    before = (GatingRowGroup.HEIGHTS, GatingRowGroup.EFFECTIVE_HEAD, GatingRowGroup.MASSES)
    assert rows.rows == tuple(row for row in complete.rows if row.group in before)
    assert len(rows.ingates) == 2
    for ingate, expected in zip(rows.ingates, complete.ingates, strict=True):
        assert ingate.number == expected.number
        assert ingate.level_above_gate == expected.level_above_gate
        assert ingate.exceeds_limit is None
        for name in ("area", "flow", "velocity", "velocity_limit"):
            cell, other = getattr(ingate, name), getattr(expected, name)
            assert (cell.value_si, cell.text) == (None, MISSING)
            assert (cell.si_unit, cell.unit) == (other.si_unit, other.unit)


def test_without_filters_and_risers() -> None:
    rows = gating_rows(_calculation(filters=None, riser_volumes_m3=()))
    assert rows.group(GatingRowGroup.FILTERS) == ()
    assert rows.governing_filter_criterion is None
    assert rows.missing_sizing is None
    quantities = [row.quantity for row in rows.rows]
    assert _Q.RISER_MASS not in quantities
    assert _Q.CHOKE_AREA in quantities


def test_a_filter_criterion_without_data_has_no_row() -> None:
    filters = FilterInput(count=2, filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)))
    rows = gating_rows(_calculation(filters=filters))
    assert _shown(rows, GatingRowGroup.FILTERS) == [
        (_Q.FILTER_AREA_FROM_CHOKE, "10.46", "cm2"),
        (_Q.FILTER_AREA_REQUIRED, "10.46", "cm2"),
    ]
    assert rows.governing_filter_criterion == "choke"


def test_the_method_of_an_entered_pour_time() -> None:
    rows = gating_rows(_calculation(pour_time=ManualPourTime(pour_time_s=12.5)))
    assert rows.pour_time_method is PourTimeMethod.MANUAL
    assert _row(rows, _Q.POUR_TIME).cell.text == "12.5"


def test_decimal_comma_and_ascii_missing_text() -> None:
    rows = gating_rows(_calculation(), decimal_point=",")
    assert _row(rows, _Q.EFFECTIVE_HEAD).cell.text == "145,7"
    assert rows.ingates[0].velocity.text == "0,4268"
    ascii_rows = gating_rows(_calculation(pour_time=_CHART_TOO_SMALL), missing=MISSING_ASCII)
    assert ascii_rows.ingates[0].flow.text == MISSING_ASCII


def test_a_value_that_is_not_finite_in_the_shown_unit_is_missing() -> None:
    calculation = dataclasses.replace(_calculation(), metal_level_m=1e306)
    cell = _row(gating_rows(calculation), _Q.METAL_LEVEL).cell
    assert (cell.value_si, cell.text) == (1e306, MISSING)


def test_the_module_does_not_load_qt() -> None:
    probe = (
        "import sys\n"
        "import mrfoundry.app.gating_rows\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"
