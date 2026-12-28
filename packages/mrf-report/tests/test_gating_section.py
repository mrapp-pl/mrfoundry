"""The gating calculation section of the report (ADR 0016).

Every input is fictitious: round numbers that are not values of a real alloy, foundry or filter,
and source keys that name no real source. The numbers come from ``calculate_gating``; the tests
check that the section shows them, not the physics of the model.
"""

import ast
import dataclasses
import html
import inspect
import math
import re
from fractions import Fraction
from html.parser import HTMLParser
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis import fill_profile, gating_inputs
from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.report import gating_section
from mrfoundry.report import html as report_html
from mrfoundry.report.gating_section import render_gating_section
from mrfoundry.report.gating_words import WARNING_CODE_WORDS
from mrfoundry.rules import fill_profile as fill_profile_rules
from mrfoundry.rules import gating as gating_rules
from mrfoundry.rules.gating import POUR_TIME_CHART_MASS_QUANTITY
from mrfoundry.workflow import gating
from mrfoundry.workflow.gating import (
    OPEN_INGATE_AREA_QUANTITY,
    ChartPourTime,
    FilterInput,
    GatingCalculation,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)

TODO = "TODO(source): no source recorded"
RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING

_MESH = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
BOX = SurfaceMesh.from_arrays(_MESH.vertices, _MESH.faces)
"""Fictitious casting of 2 liters: a box 0.1 m high."""


def _inputs(**changes: Any) -> GatingInputs:
    """Fictitious inputs for :data:`BOX`, with a bottom gate."""
    inputs = GatingInputs(
        gate_level_m=0.0,
        metal_level_m=0.2,
        density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
        gating_mass_kg=5.0,
        loss_coefficient=LossCoefficientInput(
            value=0.5,
            source_keys=("FakeMu2000", "FakeMu2001"),
            valid_range=ValidityRange(min=0.4, max=0.6, unit="1"),
            effective_head_method="fill_profile",
        ),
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
        ingates=(IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.0))),
        riser_volumes_m3=(0.0005,),
        filters=FilterInput(
            count=3,
            capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
            filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
        ),
    )
    return dataclasses.replace(inputs, **changes)


def _chart(*mass_kg: float) -> ChartPourTime:
    return ChartPourTime(
        chart=PiecewiseLinearTable(x=mass_kg, y=(5.0, 9.0), x_unit="kg", y_unit="s"),
        mass_basis="gross_poured",
        source_keys=("FakeChart2000",),
    )


def _calculate(inputs: GatingInputs) -> Result[GatingCalculation]:
    return calculate_gating(BOX, (0.0, 0.0, 1.0), inputs, layer_count=50)


def _render(inputs: GatingInputs) -> str:
    return render_gating_section(inputs, _calculate(inputs))


class _Rows(HTMLParser):
    """The cells of every table row as text, the exact values and the tags of a fragment."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.exact: list[str] = []
        self.exact_rows: list[list[str]] = []
        self.tags: set[str] = set()
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        if tag != "br":
            self.open.append(tag)
        if tag == "tr":
            self.rows.append([])
            self.exact_rows.append([])
        if tag in ("td", "th"):
            self.rows[-1].append("")
        exact = [value or "" for name, value in attrs if name == "data-si"]
        self.exact.extend(exact)
        if "td" in self.open:
            self.exact_rows[-1].extend(exact)

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag

    def handle_data(self, data: str) -> None:
        if "td" in self.open or "th" in self.open:
            self.rows[-1][-1] += data


def _parsed(fragment: str) -> _Rows:
    parser = _Rows()
    parser.feed(fragment)
    parser.close()
    assert parser.open == []
    return parser


def _row(fragment: str, label: str) -> list[str]:
    (row,) = [row for row in _parsed(fragment).rows if row and row[0] == label]
    return row[1:]


# --- inputs -----------------------------------------------------------------------------


def test_every_input_is_shown_with_its_source_and_range() -> None:
    out = _render(_inputs())
    given = ["given for this casting", "not applicable"]
    assert _row(out, "Reference gate level") == ["0 mm", *given]
    assert _row(out, "Metal level in the pouring basin") == ["200 mm", *given]
    assert _row(out, "Solid density") == ["8000.0 kg/m3", "FakeSolid2000", "none stated"]
    assert _row(out, "Riser volumes") == ["500 cm3", *given]
    assert _row(out, "Pour time coefficient s") == ["1.6 s/kg^0.5", "FakeS2000", "none stated"]
    assert _row(out, "Mass the pour time is stated for")[0] == "gross poured mass"
    assert _row(out, "Number of ingates") == ["2", *given]
    assert _row(out, "Liquid density") == ["7000.0 kg/m3", "FakeLiquid2000", "none stated"]
    assert _row(out, "Loss coefficient mu") == ["0.5", "FakeMu2000, FakeMu2001", "[0.4, 0.6]"]
    assert _row(out, "Effective-head method of mu")[:2] == [
        "from the real shape",
        "FakeMu2000, FakeMu2001",
    ]
    assert _row(out, "Gravity g") == ["10.0 m/s2", "FakeGravity2000", "none stated"]
    assert _row(out, "Mold class") == ["sand mold", *given]
    ratio = "Gating ratio (sprue bottom : runner : ingates)"
    assert _row(out, ratio) == ["1.0 : 2.0 : 2.0", "FakeRatio2000", "none stated"]
    assert _row(out, "System type")[:2] == ["unpressurized", "FakeRatio2000"]
    assert _row(out, "Ingate velocity limit") == ["0.5 m/s", "FakeLimit2000", "none stated"]
    assert _row(out, "Velocity limit verified for the alloy family")[0] == "yes"
    assert _row(out, "Number of filters")[0] == "3"
    assert _row(out, "Filter capacity")[:2] == ["10000.0 kg/m2", "FakeFilter2000"]
    assert _row(out, "Filter face area over choke area")[:2] == ["4.0", "FakeFilter2001"]
    assert "TODO(source)" not in out
    assert "not used" not in out


@pytest.mark.parametrize(
    ("head_method", "head_words"),
    [("two_heights", "from two heights"), ("other", "by another method")],
)
def test_the_chosen_inputs_are_shown_in_words(head_method: Any, head_words: str) -> None:
    mu = LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method=head_method
    )
    ratio = GatingRatioInput(
        ratio=(1.0, 1.0, 1.0),
        system_type="naturally_pressurized",
        source_keys=("FakeRatio2000",),
    )
    out = _render(_inputs(loss_coefficient=mu, mold_class="permanent", gating_ratio=ratio))
    assert _row(out, "Effective-head method of mu")[0] == head_words
    assert _row(out, "Mold class")[0] == "permanent mold"
    assert _row(out, "System type")[0] == "naturally pressurized"


def test_every_parameter_without_a_source_is_shown_as_such() -> None:
    inputs = _inputs(
        density_liquid_kg_per_m3=SourcedValue(7000.0, ()),
        density_solid_kg_per_m3=SourcedValue(8000.0, ()),
        loss_coefficient=LossCoefficientInput(value=0.5, source_keys=()),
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
    )
    out = _render(inputs)
    for label in (
        "Liquid density",
        "Solid density",
        "Loss coefficient mu",
        "Gravity g",
        "Pour time coefficient s",
        "Mass the pour time is stated for",
        "Gating ratio (sprue bottom : runner : ingates)",
        "System type",
        "Ingate velocity limit",
        "Filter capacity",
        "Filter face area over choke area",
    ):
        assert _row(out, label)[1] == TODO, label
    assert _row(out, "Loss coefficient mu")[2] == "none stated"
    assert _row(out, "Effective-head method of mu")[0] == "not stated"
    assert _row(out, "Velocity limit verified for the alloy family")[0] == "no"
    assert "not verified for the alloy family" in out
    for label in ("Face area per filter from the capacity", "Face area per filter from the choke"):
        assert f"(source: {TODO})" in _row(out, label)[0]
    assert f"<h3>Source keys of the result</h3>\n<p><strong>{TODO}</strong></p>" in out


def test_a_chart_is_shown_with_its_points_and_mass_range() -> None:
    out = _render(_inputs(pour_time=_chart(10.0, 40.0)))
    assert _row(out, "Mass-time chart (mass: pour time)") == [
        "10.0 kg: 5.0 s40.0 kg: 9.0 s",
        "FakeChart2000",
        "mass from 10.0 kg to 40.0 kg",
    ]
    assert "mass-time chart of the foundry (G2)" in out
    assert _row(out, "Pour time") == ["7 s"]


def test_a_manual_pour_time_needs_no_source() -> None:
    out = _render(_inputs(pour_time=ManualPourTime(pour_time_s=8.5)))
    assert _row(out, "Pour time (entered)")[:2] == ["8.5 s", "given for this casting"]
    assert "Pour time: entered by the engineer." in out


def test_entered_areas_flow_split_and_missing_filters() -> None:
    ingates = (IngateInput((0.0, 0.05, 0.0), 0.0004), IngateInput((0.2, 0.05, 0.0), 0.0008))
    out = _render(_inputs(ingates=ingates, flow_split=(0.25, 0.75), filters=None))
    assert _row(out, "Ingate areas")[0] == "4 cm2, 8 cm2"
    assert _row(out, "Flow split")[0] == "0.25, 0.75"
    assert "by the given fractions" in out
    assert "Area used (entered)" in out
    assert _row(out, "Filters")[0] == "no filter data"
    assert "No filter data were given." in out
    assert "(G7)" not in out


def test_with_filters_the_method_says_how_their_area_is_chosen() -> None:
    """Two other tests check that "(G7)" is absent, which says something only with this one."""
    assert (
        "<li>The filter area (G7) is the larger one of the given criteria: the capacity of the "
        "filter and the ratio to the choke area.</li>"
    ) in _render(_inputs())


def test_one_filter_criterion() -> None:
    filters = FilterInput(count=1, filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)))
    out = _render(_inputs(filters=filters, riser_volumes_m3=()))
    assert _row(out, "Filter capacity")[0] == "not given"
    assert _row(out, "Face area per filter from the capacity") == ["not given"]
    assert _row(out, "Governing criterion") == ["the ratio of the filter area to the choke area"]
    assert _row(out, "Riser volumes")[0] == "no risers"
    assert _row(out, "Riser masses") == ["no risers"]


def test_numpy_inputs_read_as_plain_numbers() -> None:
    inputs = _inputs(
        gating_mass_kg=np.float64(5.0),
        gravity_m_per_s2=SourcedValue(np.float64(10.0), ("FakeGravity2000",)),
    )
    out = _render(inputs)
    assert "np." not in out
    assert out == _render(_inputs())


# --- results ----------------------------------------------------------------------------


def _numbers(value: object) -> list[float]:
    """Every float in a result, except the points of the volume profile and the triangles."""
    if isinstance(value, float):
        return [value]
    if isinstance(value, tuple):
        return [number for item in value for number in _numbers(item)]
    if dataclasses.is_dataclass(value):
        names = [field.name for field in dataclasses.fields(value)]
    else:
        names = list(getattr(type(value), "model_fields", {}))
    return [
        number
        for name in names
        if name != "volume_profile"
        for number in _numbers(getattr(value, name))
    ]


def test_every_number_of_the_result_is_shown_exactly() -> None:
    ingates = (IngateInput((0.01, 0.05, -0.01)), IngateInput((0.2, 0.05, 0.02)))
    inputs = _inputs(ingates=ingates, flow_split=(0.4, 0.6))
    result = _calculate(inputs)
    exact = {
        float(text.split()[0]) for text in _parsed(render_gating_section(inputs, result)).exact
    }
    numbers = _numbers(result.value)
    assert len(numbers) > 40
    assert [number for number in numbers if number not in exact] == []


def test_results_are_labeled() -> None:
    inputs = _inputs()
    result = _calculate(inputs)
    sizing = result.value.sizing
    assert sizing is not None
    out = render_gating_section(inputs, result)
    # The values by hand are those of test_gating_workflow.py: 25 kg in 8 s.
    assert _row(out, "Gross poured mass") == ["25 kg"]
    assert _row(out, "Yield (casting mass over gross poured mass)") == ["64 %"]
    assert _row(out, "Metal head above the gate") == ["200 mm"]
    assert _row(out, "Literature effective head (G1), for comparison only") == ["150 mm"]
    assert _row(out, "Pour time") == ["8 s"]
    # 25 kg over 7000 kg/m3 in 8 s, split evenly over the two ingates.
    assert _row(out, "Mean flow") == ["446.429 cm3/s"]
    parsed = _parsed(out).rows
    header = next(index for index, row in enumerate(parsed) if row[-1] == "Above the limit")
    assert [row[3] for row in parsed[header + 1 : header + 3]] == ["223.214 cm3/s"] * 2
    assert _row(out, "Choke element from the gating ratio") == ["sprue bottom"]
    assert _row(out, "Governing criterion") == ["the filter capacity"]
    levels = len(result.value.volume_profile.levels_above_gate_m)
    assert _row(out, "Levels of the volume profile") == [str(levels)]
    for label, area in (
        ("Choke area", sizing.choke_area_m2),
        (
            "Choke area from the literature head, for comparison only",
            sizing.literature_choke_area_m2,
        ),
        ("Runner area", sizing.areas.runner_m2),
        ("Total ingate area from the gating ratio", sizing.areas.ingate_total_m2),
    ):
        assert f'<th>{label}</th><td><span data-si="{area!r} m2"' in out
    keys = ", ".join(f"<code>{key}</code>" for key in result.source_keys)
    assert f"<h3>Source keys of the result</h3>\n<p>{keys}</p>" in out


_FILLED = "Share of the casting volume that fills"
_YIELD = "Yield (casting mass over gross poured mass)"


def test_a_casting_that_does_not_fill_never_reads_filled() -> None:
    """The metal level is 1 nm below the top of the casting: six digits would read 100 %."""
    inputs = _inputs(metal_level_m=0.1 - 1e-9)
    result = _calculate(inputs)
    fraction = result.value.fill_head.filled_volume_fraction
    assert fraction < 1.0
    out = render_gating_section(inputs, result)
    assert _row(out, _FILLED) == ["99.999999 %"]
    assert _exact_row(out, _FILLED) == [repr(fraction)]


def test_print_shows_the_exact_si_value_after_the_converted_one() -> None:
    inputs = _inputs()
    result = _calculate(inputs)
    assert result.value.sizing is not None
    flow = result.value.sizing.flow_m3_per_s
    token = report_html._FOR_PRINT.set(True)
    try:
        out = render_gating_section(inputs, result)
    finally:
        report_html._FOR_PRINT.reset(token)
    assert _row(out, _YIELD) == ["64 % (0.64)"]
    assert _row(out, "Mean flow") == [f"446.429 cm3/s ({flow!r} m3/s)"]


@pytest.mark.parametrize(
    ("fraction", "text"),
    [
        (1.0, "100 %"),
        (0.0, "0 %"),
        (0.5, "50 %"),
        (1 / 3, "33.3333 %"),
        (0.999999, "99.9999 %"),
        (0.9999999, "99.99999 %"),
        (math.nextafter(1.0, 0.0), "99.99999999999999 %"),
    ],
)
def test_a_fraction_reads_100_percent_only_when_it_is_1(fraction: float, text: str) -> None:
    inputs = _inputs()
    result = _calculate(inputs)
    value = dataclasses.replace(
        result.value,
        fill_head=result.value.fill_head.model_copy(update={"filled_volume_fraction": fraction}),
        masses=result.value.masses.model_copy(update={"yield_fraction": fraction}),
    )
    out = render_gating_section(inputs, result.model_copy(update={"value": value}))
    for label in (_FILLED, _YIELD):
        assert _row(out, label) == [text]
        assert _exact_row(out, label) == [repr(fraction)]


def test_an_ingate_above_the_limit_is_marked() -> None:
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.42, ("FakeLimit2000",)), verified=True
    )
    fast = _parsed(_render(_inputs(velocity_limit=limit, flow_split=(0.4, 0.6)))).rows
    header = next(index for index, row in enumerate(fast) if row[-1] == "Above the limit")
    assert [row[-1] for row in fast[header + 1 : header + 3]] == ["no", "yes"]


@pytest.mark.parametrize("for_print", [False, True], ids=["screen", "print"])
@pytest.mark.parametrize(
    ("factor", "verdict"), [(1.0 - 4e-7, "yes"), (1.0 + 4e-7, "no"), (1.0, "no")]
)
def test_a_velocity_reads_as_its_limit_only_when_it_is_equal(
    factor: float, verdict: str, for_print: bool
) -> None:
    inputs = _inputs()
    sizing = _calculate(inputs).value.sizing
    assert sizing is not None
    assert sizing.velocities is not None
    velocity = sizing.velocities.ingates[0].velocity_m_per_s
    limit = velocity * factor
    inputs = _inputs(
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(limit, ("FakeLimit2000",)), verified=True
        )
    )
    token = report_html._FOR_PRINT.set(for_print)
    try:
        out = _render(inputs)
    finally:
        report_html._FOR_PRINT.reset(token)
    row = next(row for row in _parsed(out).rows if row[0] == "1" and row[-1] in ("yes", "no"))
    shown = float(row[-2].split()[0])
    assert row[-1] == verdict
    assert f"{limit!r} m/s" in out
    if factor == 1.0:
        assert shown == float(f"{limit:.6g}")
    else:
        assert f"{velocity:.6g}" == f"{limit:.6g}"  # six digits would hide the difference
        assert shown != float(f"{limit:.6g}")
        assert (shown > limit) is (verdict == "yes")


@pytest.mark.parametrize("area", [None, 8e-4], ids=["area from the ratio", "entered area"])
def test_a_left_out_ingate_keeps_its_row_without_a_flow(area: float | None) -> None:
    ingates = (IngateInput((0.0, 0.05, 0.08), area), IngateInput((0.2, 0.05, 0.0), area))
    inputs = _inputs(metal_level_m=0.05, ingates=ingates)
    result = _calculate(inputs)
    assert result.value.sizing is not None
    velocities = result.value.sizing.velocities
    assert velocities is not None
    (flow,) = velocities.ingates
    parsed = _parsed(render_gating_section(inputs, result))
    left_out, kept = (
        [row for row in parsed.rows if row[0] == number and len(row) == 6][-1]
        for number in ("1", "2")
    )
    assert left_out[2:] == ["\N{EM DASH}"] * 3 + ["left out"]
    assert kept[5] in ("yes", "no")
    (exact,) = [row for row in parsed.exact_rows if f"{flow.velocity_m_per_s!r} m/s" in row]
    assert exact[2:] == [
        f"{flow.area_m2!r} m2",
        f"{flow.flow_m3_per_s!r} m3/s",
        f"{flow.velocity_m_per_s!r} m/s",
    ]


@pytest.mark.parametrize(
    ("area", "dry", "noted"),
    [
        (8e-4, (False, False), True),
        (8e-4, (True, False), True),
        (8e-4, (True, True), False),
        (None, (True, False), False),
    ],
)
def test_the_note_on_entered_areas_needs_an_ingate_below_the_metal(
    area: float | None, dry: tuple[bool, bool], noted: bool
) -> None:
    ingates = tuple(
        IngateInput((x, 0.05, 0.08 if out else 0.0), area)
        for x, out in zip((0.0, 0.2), dry, strict=True)
    )
    out = _render(_inputs(metal_level_m=0.05, ingates=ingates))
    assert ("The ingate areas were entered" in out) is noted


def test_the_warning_about_too_narrow_open_ingates_is_in_the_section() -> None:
    inputs = _inputs(
        metal_level_m=0.05,
        gating_ratio=GatingRatioInput(
            ratio=(4.0, 3.0, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
        ),
        ingates=(IngateInput((0.0, 0.05, 0.08)), IngateInput((0.2, 0.05, 0.0))),
    )
    result = _calculate(inputs)
    (warning,) = [w for w in result.warnings if w.quantity == OPEN_INGATE_AREA_QUANTITY]
    assert html.escape(warning.message) in render_gating_section(inputs, result)


def test_without_an_ingate_below_the_metal_the_section_has_no_velocities() -> None:
    out = _render(_inputs(metal_level_m=0.05, ingates=(IngateInput((0.0, 0.05, 0.08)),)))
    (row,) = [row for row in _parsed(out).rows if row[-1] == "left out"]
    assert row[0] == "1"
    assert "No ingate lies below the metal level, so there is no velocity to check" in out
    assert "Velocity limit: " not in out
    assert _row(out, "Ingate velocity limit (not used)")[0] == "0.5 m/s"
    assert "count only for an ingate below the metal level, and there is none" in out
    assert _row(out, "Gravity g")[0] == "10.0 m/s2"
    assert "The mean flow is split" not in out
    compared = "The entered ingate areas were still compared with the surface of the casting."
    assert compared not in out
    entered = IngateInput((0.0, 0.05, 0.08), area_m2=5e-4)
    assert compared in _render(_inputs(metal_level_m=0.05, ingates=(entered,)))


@pytest.mark.parametrize(
    ("flow_split", "split"),
    [
        (None, "in proportion to the ingate areas (G6)"),
        ((0.4, 0.6), "by the given fractions, scaled to add up to 1 (G6)"),
    ],
)
def test_a_left_out_ingate_is_named_in_the_inputs_and_the_method(
    flow_split: tuple[float, float] | None, split: str
) -> None:
    ingates = (IngateInput((0.0, 0.05, 0.08), 8e-4), IngateInput((0.2, 0.05, 0.0), 7e-4))
    out = _render(_inputs(metal_level_m=0.05, ingates=ingates, flow_split=flow_split))
    assert _row(out, "Ingate areas")[0] == "8 cm2 (not used), 7 cm2"
    assert "is that of an ingate at the metal level or above it, which is left out" in out
    assert f"The mean flow is split over the ingates below the metal level {split}." in out


def test_entered_areas_of_other_ingates_are_refused_also_next_to_a_left_out_one() -> None:
    def inputs(open_area_m2: float) -> GatingInputs:
        above, below = (0.0, 0.05, 0.08), (0.2, 0.05, 0.0)
        ingates = (IngateInput(above, 8e-4), IngateInput(below, open_area_m2))
        return _inputs(metal_level_m=0.05, ingates=ingates)

    with pytest.raises(ValueError, match="ingate areas differs"):
        render_gating_section(inputs(7e-4), _calculate(inputs(8e-4)))


def test_a_rounding_residue_of_a_level_reads_zero() -> None:
    inputs = _inputs()
    result = _calculate(inputs)
    first, second = result.value.ingates
    moved = dataclasses.replace(first, level_above_gate_m=-1e-17)
    value = dataclasses.replace(result.value, ingates=(moved, second))
    out = render_gating_section(inputs, result.model_copy(update={"value": value}))
    assert '<span data-si="-1e-17 m" title="-1e-17 m">0 mm</span>' in out


def _exact_row(fragment: str, label: str) -> list[str]:
    parsed = _parsed(fragment)
    (index,) = [i for i, row in enumerate(parsed.rows) if row and row[0] == label]
    return parsed.exact_rows[index]


_LEVEL_LABELS = (
    "Lowest level of the casting",
    "Highest level of the casting",
    "Reference gate level",
    "Metal level in the pouring basin",
)


def _box_at(
    offset_m: float, gate_above_bottom_m: float = 0.003
) -> tuple[GatingInputs, Result[GatingCalculation]]:
    """:data:`BOX` moved by ``offset_m`` along every axis."""
    low, high = (offset_m,) * 3, (offset_m + 0.2, offset_m + 0.1, offset_m + 0.1)
    mesh = boxes_union_mesh([(low, high)])
    gate_m = offset_m + gate_above_bottom_m
    inputs = _inputs(
        gate_level_m=gate_m,
        metal_level_m=offset_m + 0.2,
        ingates=(
            IngateInput((offset_m, offset_m + 0.05, gate_m)),
            IngateInput((offset_m + 0.203, offset_m + 0.05, gate_m)),
        ),
    )
    box = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces)
    return inputs, calculate_gating(box, (0.0, 0.0, 1.0), inputs, layer_count=50)


def _level_texts(fragment: str) -> list[str]:
    return [_row(fragment, label)[0] for label in _LEVEL_LABELS]


def _ingate_points(fragment: str) -> list[list[str]]:
    """The given point and the point on the casting of every ingate."""
    rows = _parsed(fragment).rows
    header = next(i for i, row in enumerate(rows) if row[1:2] == ["Given point (x, y, z)"])
    return [row[1:3] for row in rows[header + 1 : header + 3]]


def test_the_levels_far_from_the_origin_are_as_fine_as_the_casting_height() -> None:
    inputs, result = _box_at(1234.5678)
    out = render_gating_section(inputs, result)
    assert _row(out, "Casting height") == ["100 mm"]
    assert _level_texts(out) == ["1234567.8 mm", "1234667.8 mm", "1234570.8 mm", "1234767.8 mm"]
    heights = result.value.heights
    exact = (
        heights.bottom_level_m,
        heights.top_level_m,
        inputs.gate_level_m,
        inputs.metal_level_m,
    )
    for label, level in zip(_LEVEL_LABELS, exact, strict=True):
        assert _exact_row(out, label) == [f"{level!r} m"]


def test_the_ingate_points_far_from_the_origin_are_as_fine_as_the_casting_height() -> None:
    out = render_gating_section(*_box_at(1234.5678))
    y_z = "1234617.8 mm, 1234570.8 mm"
    assert _ingate_points(out) == [
        [f"1234567.8 mm, {y_z}"] * 2,
        [f"1234770.8 mm, {y_z}", f"1234767.8 mm, {y_z}"],
    ]


def test_print_shows_the_levels_far_from_the_origin_with_their_exact_values() -> None:
    inputs, result = _box_at(1234.5678)
    token = report_html._FOR_PRINT.set(True)
    try:
        out = render_gating_section(inputs, result)
    finally:
        report_html._FOR_PRINT.reset(token)
    heights = result.value.heights
    assert _level_texts(out) == [
        f"1234567.8 mm ({heights.bottom_level_m!r} m)",
        f"1234667.8 mm ({heights.top_level_m!r} m)",
        f"1234570.8 mm ({inputs.gate_level_m!r} m)",
        f"1234767.8 mm ({inputs.metal_level_m!r} m)",
    ]


def test_levels_and_points_one_step_of_the_casting_height_apart_do_not_read_the_same() -> None:
    # The casting height, 100 mm, counts in steps of 0.1 mm. Rounding to that step, which is that
    # of six digits here, writes some of these pairs the same, so they need one more digit.
    needed = 0
    for tie in range(10):
        bottom_m = 12.0 + 1e-4 * tie + 5e-5
        gate_m = bottom_m + 1e-4
        needed += f"{bottom_m * 1000:.6g}" == f"{gate_m * 1000:.6g}"
        inputs, result = _box_at(bottom_m, gate_above_bottom_m=1e-4)
        first, second = result.value.ingates
        # As if the first point had been moved down to the bottom of the casting.
        point = (*first.snapped.given_point_m[:2], bottom_m)
        snapped = first.snapped.model_copy(update={"snapped_point_m": point})
        ingates = (dataclasses.replace(first, snapped=snapped), second)
        value = dataclasses.replace(result.value, ingates=ingates)
        out = render_gating_section(inputs, result.model_copy(update={"value": value}))
        bottom, _, gate, _ = _level_texts(out)
        assert bottom != gate, bottom_m
        given, on_casting = _ingate_points(out)[0]
        assert given != on_casting, bottom_m
    assert needed > 0


def test_the_levels_and_points_near_the_origin_keep_six_digits() -> None:
    out = render_gating_section(*_box_at(0.31234567))
    assert _level_texts(out) == ["312.346 mm", "412.346 mm", "315.346 mm", "512.346 mm"]
    y_z = "362.346 mm, 315.346 mm"
    assert _ingate_points(out) == [
        [f"312.346 mm, {y_z}"] * 2,
        [f"515.346 mm, {y_z}", f"512.346 mm, {y_z}"],
    ]


@pytest.mark.parametrize("gate_level_m", [-0.05, 0.02], ids=["gate_below", "gate_inside"])
@pytest.mark.parametrize("capacity", [1000.0, 100_000.0], ids=["by_capacity", "by_choke"])
def test_every_result_stands_at_its_label_with_its_unit(
    gate_level_m: float, capacity: float
) -> None:
    ingates = (
        IngateInput((-0.01, 0.05, 0.03), 0.0004),
        IngateInput((0.23, 0.04, 0.05), 0.0009),
    )
    inputs = _inputs(
        gate_level_m=gate_level_m,
        metal_level_m=0.09,
        ingates=ingates,
        flow_split=(0.3, 0.7),
        filters=FilterInput(
            count=3,
            capacity_kg_per_m2=SourcedValue(capacity, ("FakeFilter2000",)),
            filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
        ),
    )
    result = _calculate(inputs)
    out = render_gating_section(inputs, result)
    value, heights, fill = result.value, result.value.heights, result.value.fill_head
    masses, sizing = value.masses, value.sizing
    assert sizing is not None
    assert sizing.filters is not None
    velocities = sizing.velocities
    assert velocities is not None
    areas = sizing.areas
    for label, number, unit in (
        ("Casting height", heights.casting_height_m, "m"),
        ("Lowest level of the casting", heights.bottom_level_m, "m"),
        ("Highest level of the casting", heights.top_level_m, "m"),
        ("Casting height above the gate", heights.casting_height_above_gate_m, "m"),
        (
            "Casting top above the gate, not limited to the casting height",
            heights.unclamped_height_above_gate_m,
            "m",
        ),
        ("Metal head above the gate", value.head_m, "m"),
        ("Effective head from the real shape", fill.effective_head_m, "m"),
        ("Share of the casting volume that fills", fill.filled_volume_fraction, ""),
        ("Highest level reached above the gate", fill.level_reached_above_gate_m, "m"),
        ("Peak flow over mean flow", fill.peak_to_mean_flow_ratio, ""),
        (
            "Literature effective head (G1), for comparison only",
            value.literature_effective_head_m,
            "m",
        ),
        ("Casting volume", masses.casting_volume_m3, "m3"),
        ("Casting mass", masses.casting_mass_kg, "kg"),
        ("Riser masses", masses.riser_masses_kg[0], "kg"),
        ("Gross poured mass", masses.gross_poured_mass_kg, "kg"),
        ("Yield (casting mass over gross poured mass)", masses.yield_fraction, ""),
        ("Pour time", sizing.pour_time_s, "s"),
        ("Choke area", sizing.choke_area_m2, "m2"),
        (
            "Choke area from the literature head, for comparison only",
            sizing.literature_choke_area_m2,
            "m2",
        ),
        (
            "Choke area over that from the literature head",
            sizing.choke_to_literature_choke_ratio,
            "",
        ),
        ("Sprue bottom area", areas.sprue_bottom_m2, "m2"),
        ("Runner area", areas.runner_m2, "m2"),
        ("Total ingate area from the gating ratio", areas.ingate_total_m2, "m2"),
        ("Mean flow", sizing.flow_m3_per_s, "m3/s"),
        ("Face area per filter from the capacity", sizing.filters.from_capacity_m2, "m2"),
        ("Face area per filter from the choke", sizing.filters.from_choke_m2, "m2"),
        ("Face area needed per filter", sizing.filters.required_m2, "m2"),
    ):
        assert _exact_row(out, label) == [f"{number!r} {unit}".strip()], label

    parsed = _parsed(out)
    by_ingate = (
        [(i, parsed.rows[i]) for i, row in enumerate(parsed.rows) if row[0] == number]
        for number in ("1", "2")
    )
    for number, found in enumerate(by_ingate):
        assert len(found) == 2
        placed, flow = value.ingates[number], velocities.ingates[number]
        lengths = (
            *placed.snapped.given_point_m,
            *placed.snapped.snapped_point_m,
            placed.snapped.snap_distance_m,
            placed.level_above_gate_m,
        )
        assert parsed.exact_rows[found[0][0]] == [
            str(number + 1),
            *(f"{length!r} m" for length in lengths),
        ]
        assert parsed.exact_rows[found[1][0]] == [
            str(number + 1),
            f"{areas.ingate_areas_m2[number]!r} m2",
            f"{flow.area_m2!r} m2",
            f"{flow.flow_m3_per_s!r} m3/s",
            f"{flow.velocity_m_per_s!r} m/s",
        ]
        assert found[1][1][3].endswith(" cm3/s")
        assert found[1][1][4].endswith(" m/s")
    assert _row(out, "Mean flow")[0].endswith(" cm3/s")
    assert "The ingate areas were entered" in out


# --- warnings, limits, no pour time -------------------------------------------------------


def test_all_warnings_are_shown_in_full() -> None:
    inputs = _inputs(
        metal_level_m=0.09,
        mold_class="permanent",
        gravity_m_per_s2=SourcedValue(10.0, ()),
        loss_coefficient=LossCoefficientInput(
            value=0.7,
            source_keys=("FakeMu2000",),
            valid_range=ValidityRange(min=0.4, max=0.6, unit="1"),
        ),
        ingates=(IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.1))),
    )
    result = _calculate(inputs)
    assert len(result.warnings) >= 7
    out = render_gating_section(inputs, result)
    assert f"<h3>Warnings ({len(result.warnings)})</h3>" in out
    for warning in result.warnings:
        words = WARNING_CODE_WORDS[warning.code]
        if warning.code is WarningCode.OUT_OF_RANGE and warning.valid_range is None:
            words = "validity not confirmed"
        assert f"<strong>{words}</strong>: {html.escape(warning.message)}" in out
        assert f"quantity {warning.quantity}" in out
    assert "value 0.7; valid range [0.4, 0.6]" in out


_UNITS_OF_QUANTITIES = {
    # rules
    "casting_height_above_gate_m": "m",
    "choke_element": None,
    "filter_capacity_kg_per_m2": "kg/m2",
    "filter_position": None,
    "filter_to_choke_ratio": None,
    "gating_ratio": None,
    "gravity_m_per_s2": "m/s2",
    "head_m": "m",
    "head_to_casting_height_above_gate_ratio": None,
    "ingate_velocity_limit_m_per_s": "m/s",
    "ingate_velocity_m_per_s": "m/s",
    "loss_coefficient": None,
    "mold_class": None,
    "pour_time_chart": None,
    "pour_time_chart_mass_kg": "kg",
    "pour_time_coefficient_s_per_sqrt_kg": "s/kg^0.5",
    "riser_top_height_above_gate_m": "m",
    "runner_type": None,
    "velocity_reducer": None,
    # geometry
    "cumulative_volumes_m3": "m3",
    "effective_head_error_bound": None,
    # workflow
    "density_liquid_kg_per_m3": "kg/m3",
    "density_solid_kg_per_m3": "kg/m3",
    "entered_ingate_area_m2": "m2",
    "entered_ingate_area_on_casting_m2": "m2",
    "gross_poured_mass_kg": "kg",
    "ingate_level_above_gate_m": "m",
    "ingate_level_above_metal_m": "m",
    "loss_coefficient_effective_head_method": None,
    "open_ingate_area_m2": "m2",
    "ratio_ingate_area_on_casting_m2": "m2",
    "riser_volumes_m3": "m3",
}
"""The unit of every quantity that a warning of the calculation can name; ``None`` without a
dimension."""


_WARNING_MODULES = (gating_rules, fill_profile_rules, fill_profile, gating_inputs, gating)
"""The modules whose steps give the warnings of a gating calculation."""


def test_every_gating_warning_names_its_quantity_by_a_constant() -> None:
    """Otherwise the next test, which goes through the constants, would miss a warning."""
    for module in _WARNING_MODULES:
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.keyword) and node.arg == "quantity":
                name = ast.unparse(node.value)
                # "quantity" is the parameter of a helper, whose calls are checked here too.
                assert name == "quantity" or name.endswith("_QUANTITY"), (module.__name__, name)


def test_every_quantity_of_a_gating_warning_has_its_unit() -> None:
    """When the first assertion fails, a quantity is new or renamed: add it with its unit."""
    quantities = {
        value
        for module in _WARNING_MODULES
        for name, value in vars(module).items()
        if name.endswith("_QUANTITY")
    }
    assert quantities == set(_UNITS_OF_QUANTITIES)
    for quantity, unit in _UNITS_OF_QUANTITIES.items():
        warning = RuleWarning(
            code=WarningCode.MISSING_SOURCE, message="fictitious", quantity=quantity, value=2.0
        )
        assert gating_section._stored_form(warning).unit == unit, quantity


@pytest.mark.parametrize(
    "quantity",
    ["m", "fictitious", "x_per_m", "x_kg_per_m_s", "x_w_per_m2_k", "x_k_per_sqrt_s", "x_mm", "x_M"],
)
def test_a_name_without_a_known_unit_gets_none(quantity: str) -> None:
    assert gating_section._unit_of_name(quantity) is None


def test_the_values_of_warnings_without_a_range_have_their_unit() -> None:
    no_source = SourcedValue(8000.0, ())
    inputs = _inputs(
        metal_level_m=0.09,
        density_liquid_kg_per_m3=no_source,
        density_solid_kg_per_m3=no_source,
        gravity_m_per_s2=SourcedValue(10.0, ()),
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, ()), mass_basis="gross_poured"
        ),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.5, ()), verified=False
        ),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, ()),
            filter_to_choke_ratio=SourcedValue(4.0, ()),
        ),
        ingates=(IngateInput((0.0, 0.05, 0.05)), IngateInput((0.2, 0.05, 0.05))),
    )
    result = _calculate(inputs)
    out = render_gating_section(inputs, result)
    for warning in result.warnings:
        if warning.valid_range is None and warning.value is not None:
            unit = _UNITS_OF_QUANTITIES[warning.quantity]
            end = "</span>" if unit is None else f" {unit}</span>"
            assert re.search(rf"quantity {warning.quantity}; value [0-9.]+{re.escape(end)}", out), (
                warning.quantity
            )
    for text in (
        "quantity gross_poured_mass_kg; value 25 kg<",
        "quantity density_solid_kg_per_m3; value 8000 kg/m3<",
        "quantity ingate_level_above_gate_m; value 0.05 m<",
        "quantity riser_volumes_m3; value 0.0005 m3<",
        "quantity filter_to_choke_ratio; value 4<",
    ):
        assert text in out


def test_a_warning_with_an_open_range_and_no_finite_value() -> None:
    inputs = _inputs()
    warning = RuleWarning(
        code=WarningCode.NON_FINITE,
        quantity="fictitious_m",
        value=float("nan"),
        valid_range=ValidityRange(min=0.5, max=float("inf"), unit="m"),
        message="fictitious_m = nan m is not a finite number",
    )
    out = render_gating_section(inputs, _calculate(inputs).with_warnings(warning))
    assert "fictitious_m = nan m is not a finite number" in out
    assert "quantity fictitious_m; valid range [0.5, +inf] m" in out


def test_the_section_shows_words_instead_of_identifiers() -> None:
    inputs = _inputs(
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)), mass_basis="casting"
        ),
        # The ingates are the smallest element, and the choke gives the larger filter area.
        gating_ratio=GatingRatioInput(
            ratio=(2.0, 1.5, 1.0), system_type="pressurized", source_keys=("FakeRatio2000",)
        ),
        filters=FilterInput(count=1, filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",))),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.01, ()), verified=False
        ),
    )
    result = _calculate(inputs)
    out = render_gating_section(inputs, result)
    assert _row(out, "Mass the pour time is stated for")[0] == "casting mass"
    assert _row(out, "Choke element from the gating ratio") == ["ingates (their total area)"]
    assert _row(out, "Governing criterion") == ["the ratio of the filter area to the choke area"]
    codes = {warning.code for warning in result.warnings}
    assert {
        WarningCode.INGATE_VELOCITY_EXCEEDED,
        WarningCode.UNVERIFIED_THRESHOLD,
        WarningCode.MISSING_SOURCE,
        WarningCode.LOW_CONFIDENCE,
    } <= codes
    for code in codes:
        assert f"<li><strong>{WARNING_CODE_WORDS[code]}</strong>: " in out
        assert code.value not in out
    # The small print keeps the names of the quantities.
    assert "quantity ingate_velocity_m_per_s; value " in out


def test_a_velocity_warning_has_rounded_numbers_and_the_number_of_its_ingate() -> None:
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.1 + 0.2, ("Fake<Limit>2000",)), verified=True
    )
    # The first ingate lies above the metal level and is left out; the two others are equal.
    inputs = _inputs(
        metal_level_m=0.09,
        ingates=(
            IngateInput((0.0, 0.05, 0.1), 0.0007),
            IngateInput((0.2, 0.05, 0.0), 0.0003),
            IngateInput((0.0, 0.05, 0.0), 0.0003),
        ),
        velocity_limit=limit,
    )
    result = _calculate(inputs)
    warned = [w for w in result.warnings if w.code is WarningCode.INGATE_VELOCITY_EXCEEDED]
    assert len(warned) == 2
    assert all(re.search(r"\d\.\d{12,}", warning.message) for warning in warned)
    out = render_gating_section(inputs, result)
    for number, warning in zip((2, 3), warned, strict=True):
        assert warning.value is not None
        assert (
            f"ingate {number} of 3: the metal velocity {warning.value:.6g} m/s is above the limit "
            "0.3 m/s (Fake&lt;Limit&gt;2000)"
        ) in out
        assert html.escape(warning.message) not in out


def test_a_velocity_just_above_its_limit_does_not_read_as_the_limit() -> None:
    inputs = _inputs()
    velocities = _calculate(inputs).value.sizing
    assert velocities is not None
    assert velocities.velocities is not None
    velocity = velocities.velocities.ingates[0].velocity_m_per_s
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(velocity * (1.0 - 3e-7), ("FakeLimit2000",)),
        verified=True,
    )
    out = _render(_inputs(velocity_limit=limit))
    found = re.findall(r"the metal velocity ([0-9.]+) m/s is above the limit ([0-9.]+) m/s", out)
    assert len(found) == 2
    assert all(float(shown) > float(shown_limit) for shown, shown_limit in found)


def test_a_velocity_warning_of_no_ingate_keeps_its_message() -> None:
    inputs = _inputs(riser_volumes_m3=())
    warning = RuleWarning(
        code=WarningCode.INGATE_VELOCITY_EXCEEDED,
        quantity=gating_rules.INGATE_VELOCITY_QUANTITY,
        value=7.0,
        message="fictitious message",
    )
    out = render_gating_section(inputs, _calculate(inputs).with_warnings(warning))
    assert "ingate velocity above the limit</strong>: fictitious message" in out


def test_no_warnings() -> None:
    assert '<p class="ok">No warnings.</p>' in _render(_inputs(riser_volumes_m3=()))


def test_no_warnings_says_which_when_the_document_has_others() -> None:
    inputs = _inputs(riser_volumes_m3=())
    out = render_gating_section(inputs, _calculate(inputs), has_other_warnings=True)
    assert '<p class="ok">No warnings of the calculation.</p>' in out
    assert "No warnings." not in out


def test_the_warnings_of_the_result_do_not_depend_on_others() -> None:
    inputs = _inputs()
    warning = RuleWarning(
        code=WarningCode.NON_FINITE,
        quantity="fictitious_m",
        value=float("nan"),
        valid_range=ValidityRange(min=0.5, max=1.0, unit="m"),
        message="fictitious",
    )
    result = _calculate(inputs).with_warnings(warning)
    out = render_gating_section(inputs, result, has_other_warnings=True)
    assert out == render_gating_section(inputs, result)
    assert "No warnings" not in out


_DOCSTRING_LIMITS = (
    "``mu`` and the metal level in the pouring basin are constant during the pour;",
    "freezing of the metal, gas back pressure in the mold cavity, the inertia of the metal and "
    "the time to fill the gating system are left out;",
    "the flow and the ingate velocities are means over the pour. The flow is larger when the "
    "metal enters the casting, by ``fill_head.peak_to_mean_flow_ratio``, and the velocities are "
    "not raised by it;",
    "the risers fill together with the casting, but only their volume is known here, not their "
    "shape. Their mass is in the poured mass; the volume profile, and so the effective head, "
    "covers the casting alone. Whether the metal level reaches the riser tops is not checked;",
    "with a metal level below the top of the casting the effective head is that of the part that "
    "fills, but the poured mass is still that of the whole casting. At the calculated "
    "effective head the choke, the flow and the velocities are then larger than those that fill "
    "that part in the pour time;",
    "the effective head and the choke use the reference gate level alone, also when the ingates "
    "lie at another level or at several levels. A warning says so;",
    "an ingate at the metal level or above it is left out: it gets no flow and no velocity, and "
    "the flow is divided among the other ingates, by their areas or by the engineer's fractions "
    "scaled to add up to 1 again. A warning says so. The element areas from the gating ratio, the "
    "choke and the pour time are not adjusted: the left-out ingate keeps its share of the total "
    "ingate area. Another warning says when the ingates that remain are together narrower than the "
    "calculated choke;",
    "the ingate areas, entered or from the gating ratio, are compared with the surface of the "
    "casting only as a whole: a warning says when they are together larger than it. An area that "
    "is wrong but still fits on the casting is not found;",
    "the layout checks of the rules that need more than these inputs (velocity reducer, filter "
    "in free fall, one-sided runner) and the sprue taper (``G5``) are not called.",
)


def test_the_limits_are_those_of_the_module_docstring() -> None:
    """When this fails, the limits in ``gating.py`` changed: update ``_LIMITS`` and this list."""
    text = inspect.getdoc(gating) or ""
    section = text.split("What the result is not\n")[1].split("\n\nA pure function")[0]
    bullets = [" ".join(bullet.split()) for bullet in section.split("\n* ")[1:]]
    assert tuple(bullets) == _DOCSTRING_LIMITS
    assert "**not validated against measured pours**" in " ".join(section.split())

    assert len(gating_section._LIMITS) == len(bullets)
    out = _render(_inputs())
    assert "This model is not validated against measured pours." in out
    assert "not a filling simulation" in out
    for limit in gating_section._LIMITS:
        assert f"<li>{html.escape(limit)}</li>" in out


def test_without_a_pour_time_the_reason_stands_for_the_missing_part() -> None:
    inputs = _inputs(
        pour_time=_chart(30.0, 40.0), density_liquid_kg_per_m3=SourcedValue(7000.0, ())
    )
    result = _calculate(inputs)
    assert result.value.sizing is None
    (warning,) = [w for w in result.warnings if w.quantity == POUR_TIME_CHART_MASS_QUANTITY]
    out = render_gating_section(inputs, result)

    assert "There is no pour time" in out
    assert f"<h3>Reason (1)</h3><ul><li>{html.escape(warning.message)}</li></ul>" in out
    for missing in ("Choke area", "Mean flow", "Mean velocity", "Governing criterion", "(G7)"):
        assert missing not in out
    # What does not need a pour time is still there, with the limits.
    assert _row(out, "Gross poured mass") == ["25 kg"]
    assert "Ingate positions" in out
    assert "Limits of the model" in out
    # The inputs that were not used say so, also the one without a source.
    assert _row(out, "Liquid density (not used)")[:2] == ["7000.0 kg/m3", TODO]
    assert _row(out, "Loss coefficient mu (not used)")[0] == "0.5"
    assert _row(out, "Solid density")[0] == "8000.0 kg/m3"
    assert "not used or checked" in out


def test_the_chart_mass_quantity_is_that_of_the_rules() -> None:
    assert gating_section._CHART_MASS_QUANTITY == POUR_TIME_CHART_MASS_QUANTITY


# --- escaping, determinism, matching inputs -----------------------------------------------

HOSTILE_KEY = "<img/src=x/onerror=alert`1`>&\"'2000"
# The rules refuse a key with a format character, but the section also shows keys that no
# rule has checked.
HOSTILE_UNCHECKED_KEY = f"{HOSTILE_KEY}{RLO}"
HOSTILE_NAME = f"</td><script>alert('x')</script>{RLO}"


def _assert_harmless(out: str, plain: str) -> None:
    parsed = _parsed(out)
    assert parsed.tags <= _parsed(plain).tags | {"strong", "h3", "ul", "li"}
    assert not re.search(r"<(script|img)", out)
    assert RLO in out
    assert out.count(RLO) == out.count(PDF)


def _inputs_with_key(source_key: str) -> GatingInputs:
    key = (source_key,)
    return _inputs(
        density_liquid_kg_per_m3=SourcedValue(7000.0, key),
        density_solid_kg_per_m3=SourcedValue(8000.0, key),
        loss_coefficient=LossCoefficientInput(value=0.5, source_keys=key),
        gravity_m_per_s2=SourcedValue(10.0, key),
        pour_time=SqrtMassPourTime(
            coefficient_s_per_sqrt_kg=SourcedValue(1.6, key), mass_basis="gross_poured"
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=key
        ),
        # Too low, so the key is in the message of a warning as well.
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(0.1, key), verified=False
        ),
        filters=FilterInput(
            count=1,
            capacity_kg_per_m2=SourcedValue(10_000.0, key),
            filter_to_choke_ratio=SourcedValue(4.0, key),
        ),
    )


def test_hostile_source_keys_are_escaped() -> None:
    result = _calculate(_inputs_with_key(HOSTILE_KEY))
    assert any(HOSTILE_KEY in warning.message for warning in result.warnings)
    out = render_gating_section(_inputs_with_key(HOSTILE_KEY), result)
    assert not re.search(r"<(script|img)", out)
    assert f"<code>{html.escape(HOSTILE_KEY)}</code>" in out
    # A result that was not checked by today's rules may hold a format character in a key.
    unchecked = result.model_copy(update={"source_keys": (HOSTILE_UNCHECKED_KEY,)})
    out = render_gating_section(_inputs_with_key(HOSTILE_UNCHECKED_KEY), unchecked)
    _assert_harmless(out, _render(_inputs()))
    assert f"<code>{html.escape(HOSTILE_UNCHECKED_KEY)}{PDF}</code>" in out


def test_hostile_names_are_escaped() -> None:
    # Without a pour time the names and the key of the gating ratio are not checked, so any
    # text reaches the section.
    hostile_method: Any = HOSTILE_NAME
    chart = dataclasses.replace(_chart(30.0, 40.0), source_keys=(HOSTILE_KEY,))
    inputs = _inputs(
        pour_time=chart,
        mold_class=HOSTILE_NAME,
        loss_coefficient=dataclasses.replace(
            _inputs().loss_coefficient, effective_head_method=hostile_method
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 2.0),
            system_type=HOSTILE_NAME,
            source_keys=(HOSTILE_UNCHECKED_KEY,),
        ),
    )
    out = _render(inputs)
    _assert_harmless(out, _render(_inputs()))
    assert out.count(f"<td>{html.escape(HOSTILE_NAME)}{PDF}</td>") == 3


def test_the_reason_without_a_pour_time_is_escaped() -> None:
    inputs = _inputs(pour_time=_chart(30.0, 40.0))
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=POUR_TIME_CHART_MASS_QUANTITY,
        message=HOSTILE_NAME,
    )
    out = render_gating_section(inputs, _calculate(inputs).with_warnings(warning))
    _assert_harmless(out, _render(inputs))
    assert out.count(html.escape(HOSTILE_NAME)) == 2


def test_unchecked_inputs_are_shown_as_they_are() -> None:
    bad: Any = "<abc>"
    text_keys: Any = "Fake2000"
    count: Any = 2.7
    inputs = _inputs(
        pour_time=_chart(30.0, 40.0),
        loss_coefficient=LossCoefficientInput(value=bad, source_keys=text_keys),
        gravity_m_per_s2=SourcedValue(10**400, ("",)),
        ingates=(IngateInput((0.0, 0.05, 0.0), bad), IngateInput((0.2, 0.05, 0.0), 1e-4)),
        flow_split=(),
        filters=FilterInput(count=count),
    )
    out = _render(inputs)
    assert _row(out, "Loss coefficient mu (not used)")[:2] == ["<abc>", "Fake2000"]
    assert _row(out, "Gravity g (not used)")[1] == TODO
    assert _row(out, "Ingate areas (not used)")[0] == "<abc>, 1 cm2"
    assert _row(out, "Flow split (not used)")[0] == "empty"
    assert _row(out, "Number of filters (not used)")[0] == "2.7"


def test_a_hostile_mass_basis_is_escaped() -> None:
    inputs = _inputs()
    pour_time = SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(1.6, ("FakeS2000",)), mass_basis=HOSTILE_NAME
    )
    hostile = dataclasses.replace(inputs, pour_time=pour_time)
    _assert_harmless(render_gating_section(hostile, _calculate(inputs)), _render(inputs))


def test_the_same_input_gives_the_same_bytes() -> None:
    first, second = _render(_inputs()), _render(_inputs())
    assert first.encode() == second.encode()


@pytest.mark.parametrize(
    "changes",
    [
        {"gate_level_m": 0.01},
        {"metal_level_m": 0.3},
        {"density_solid_kg_per_m3": SourcedValue(8001.0, ("FakeSolid2000",))},
        {"gating_mass_kg": 6.0},
        {"riser_volumes_m3": ()},
        {"ingates": (IngateInput((0.0, 0.05, 0.0)),)},
        {"ingates": (IngateInput((0.0, 0.05, 0.0), 1e-4), IngateInput((0.2, 0.05, 0.0), 1e-4))},
        {"pour_time": ManualPourTime(pour_time_s=8.0)},
        {
            "velocity_limit": VelocityLimitInput(
                velocity_limit_m_per_s=SourcedValue(0.6, ("FakeLimit2000",)), verified=True
            )
        },
        {"filters": None},
        {
            "loss_coefficient": LossCoefficientInput(
                value=0.5,
                source_keys=("FakeMu2000", "FakeMu2001"),
                effective_head_method="two_heights",
            )
        },
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_result_of_other_inputs_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="not calculated from these inputs"):
        render_gating_section(_inputs(**changes), _calculate(_inputs()))


_OTHER_KEY = ("FakeOther2000",)


@pytest.mark.parametrize(
    ("name", "calculated", "changes"),
    [
        pytest.param(
            "density_solid_kg_per_m3",
            {},
            {"density_solid_kg_per_m3": SourcedValue(8000.0, _OTHER_KEY)},
            id="solid density",
        ),
        pytest.param(
            "density_liquid_kg_per_m3",
            {},
            {"density_liquid_kg_per_m3": SourcedValue(7000.0, _OTHER_KEY)},
            id="liquid density",
        ),
        pytest.param(
            # One of the two keys is in the result: every key must be.
            "loss_coefficient",
            {},
            {
                "loss_coefficient": dataclasses.replace(
                    _inputs().loss_coefficient, source_keys=("FakeMu2000", *_OTHER_KEY)
                )
            },
            id="loss coefficient",
        ),
        pytest.param(
            "gravity_m_per_s2",
            {},
            {"gravity_m_per_s2": SourcedValue(10.0, _OTHER_KEY)},
            id="gravity",
        ),
        pytest.param(
            "gating_ratio",
            {},
            {"gating_ratio": dataclasses.replace(_inputs().gating_ratio, source_keys=_OTHER_KEY)},
            id="gating ratio",
        ),
        pytest.param(
            "velocity_limit",
            {},
            {
                "velocity_limit": VelocityLimitInput(
                    velocity_limit_m_per_s=SourcedValue(0.5, _OTHER_KEY), verified=True
                )
            },
            id="velocity limit",
        ),
        pytest.param(
            "filters",
            {},
            {
                "filters": FilterInput(
                    count=3,
                    capacity_kg_per_m2=SourcedValue(10_000.0, _OTHER_KEY),
                    filter_to_choke_ratio=SourcedValue(4.0, ("FakeFilter2001",)),
                )
            },
            id="filter capacity",
        ),
        pytest.param(
            "filters",
            {},
            {
                "filters": FilterInput(
                    count=3,
                    capacity_kg_per_m2=SourcedValue(10_000.0, ("FakeFilter2000",)),
                    filter_to_choke_ratio=SourcedValue(4.0, _OTHER_KEY),
                )
            },
            id="filter ratio",
        ),
        pytest.param(
            "pour_time",
            {},
            {
                "pour_time": SqrtMassPourTime(
                    coefficient_s_per_sqrt_kg=SourcedValue(1.6, _OTHER_KEY),
                    mass_basis="gross_poured",
                )
            },
            id="pour time coefficient",
        ),
        pytest.param(
            "pour_time",
            {"pour_time": _chart(10.0, 40.0)},
            {"pour_time": dataclasses.replace(_chart(10.0, 40.0), source_keys=_OTHER_KEY)},
            id="pour time chart",
        ),
    ],
)
def test_a_result_without_a_key_of_the_inputs_is_refused(
    name: str, calculated: dict[str, Any], changes: dict[str, Any]
) -> None:
    """The inputs differ from those of the result in one source key only."""
    result = _calculate(_inputs(**calculated))
    with pytest.raises(ValueError, match=f"a source key of {name} is not in it"):
        render_gating_section(_inputs(**changes), result)


def test_one_shot_iterators_are_refused() -> None:
    keys: Any = iter(("FakeSolid2000",))
    split: Any = iter((0.5, 0.5))
    with pytest.raises(TypeError, match="source keys of density_solid_kg_per_m3"):
        _render(_inputs(density_solid_kg_per_m3=SourcedValue(8000.0, keys)))
    with pytest.raises(TypeError, match="flow_split"):
        _render(_inputs(flow_split=split))


def test_inputs_that_are_not_floats_match_their_result() -> None:
    time: Any = Fraction(81, 10)
    limit: Any = Fraction(1, 3)
    area: Any = Fraction(1, 3000)
    inputs = _inputs(
        pour_time=ManualPourTime(pour_time_s=time),
        velocity_limit=VelocityLimitInput(
            velocity_limit_m_per_s=SourcedValue(limit, ("FakeLimit2000",)), verified=True
        ),
        ingates=(IngateInput((0.0, 0.05, 0.0), area), IngateInput((0.2, 0.05, 0.0), area)),
    )
    assert _row(_render(inputs), "Pour time (entered)")[0] == "8.1 s"


def test_a_result_of_another_manual_pour_time_is_refused() -> None:
    result = _calculate(_inputs(pour_time=ManualPourTime(pour_time_s=8.0)))
    with pytest.raises(ValueError, match="pour_time_s differs"):
        render_gating_section(_inputs(pour_time=ManualPourTime(pour_time_s=9.0)), result)
