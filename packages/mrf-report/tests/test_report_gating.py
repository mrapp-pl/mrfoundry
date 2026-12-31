"""A gating calculation in the project report, beside what the project stores.

Every input is fictitious: round numbers that are not values of a real alloy, foundry or filter,
and source keys that name no real source. The section itself has its own tests
(``test_gating_section.py``).
"""

import dataclasses
import hashlib
import html
import re
import subprocess
import sys
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.core.tables import PiecewiseLinearTable
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    MoldOrientation,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import ReportedGating, render_project_file
from mrfoundry.report.html import _FOR_PRINT
from mrfoundry.workflow.gating import (
    ChartPourTime,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
    calculate_gating,
)

REPORT_DOC = Path(__file__).resolve().parents[3] / "docs" / "report.md"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"solid fake\nendsolid fake\n"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
UP = MoldOrientation.from_axis("+z")
RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING
HOSTILE = f"</code></section><script>alert(1)</script>&'{RLO}"

_MESH = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
BOX = SurfaceMesh.from_arrays(_MESH.vertices, _MESH.faces)
"""Fictitious casting of 2 liters: a box 0.1 m high."""

INPUTS = GatingInputs(
    gate_level_m=0.0,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
    gating_mass_kg=4.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=ManualPourTime(pour_time_s=4.0),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, 0.0)),),
)
"""16 kg of casting and 4 kg of gating system: a yield of 80 %."""

NO_POUR_TIME = dataclasses.replace(
    INPUTS,
    pour_time=ChartPourTime(
        chart=PiecewiseLinearTable(x=(100.0, 200.0), y=(5.0, 9.0), x_unit="kg", y_unit="s"),
        mass_basis="gross_poured",
        source_keys=("FakeChart2000",),
    ),
)
"""The mass-time chart starts far above the mass of the casting."""


def _gating(inputs: GatingInputs = INPUTS, **changes: Any) -> ReportedGating:
    gating = ReportedGating(
        inputs=inputs,
        result=calculate_gating(BOX, UP.up, inputs, layer_count=50),
        input_file="fictitious.toml",
        mold_top=UP,
        gate_level_source="the parting plane",
        model_sha256=MODEL_SHA,
        model_length_unit="mm",
        model_scale_to_m=0.001,
    )
    return dataclasses.replace(gating, **changes)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _save(tmp_path)


def _save(tmp_path: Path, *, mold_top: MoldOrientation | None = UP, model: bool = True) -> Path:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256=MODEL_SHA, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [30, 20, 10]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        min_voxels_across_wall=4.0,
        warnings=[AnalysisWarning(code="out_of_range", message="a stored warning")],
    )
    reference = CastingModelRef(
        path="input/part.stl", original_units="mm", scale_to_m=0.001, mold_orientation=mold_top
    )
    path = tmp_path / "p.mrcast"
    save_project(
        Project(
            name="Fictitious",
            created_at=NOW,
            modified_at=NOW,
            casting_model=reference if model else None,
            analyses=[record] if model else [],
        ),
        path,
        {"input/part.stl": MODEL_BYTES} if model else {},
        provenance=Provenance(),
    )
    return path


def _section(report: str) -> str:
    (section,) = re.findall(r"<section>.*?</section>", report, re.S)
    return str(section)


def _cell(report: str, label: str) -> str:
    (cell,) = re.findall(rf"<tr><th[^>]*>{re.escape(label)}</th><td>(.*?)</td></tr>", report)
    return str(cell)


def _yield(section: str) -> str:
    cell = _cell(section, "Yield (casting mass over gross poured mass)")
    return re.sub(r"<[^>]*>", "", cell)


def _part(report: str, heading: str) -> str:
    """The HTML from an ``<h2>`` heading to the next one."""
    start = report.index(f"<h2>{heading}</h2>")
    end = report.find("<h2", start + 1)
    return report[start : None if end < 0 else end]


class _Outline(HTMLParser):
    """The heading levels in their order; every element is closed in its own parent."""

    def __init__(self) -> None:
        super().__init__()
        self.levels: list[int] = []
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ("br", "meta"):
            self.open.append(tag)
        if re.fullmatch("h[1-6]", tag):
            self.levels.append(int(tag[1]))

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag


@pytest.mark.parametrize("for_print", [False, True])
def test_the_report_shows_the_inputs_sources_warnings_and_yield(
    project: Path, for_print: bool
) -> None:
    unsourced = dataclasses.replace(INPUTS, gravity_m_per_s2=SourcedValue(10.0, ()))
    gating = _gating(unsourced)
    assert gating.result.warnings
    report = render_project_file(project, gating=gating, for_print=for_print)
    section = _section(report)
    assert "FakeLiquid2000" in section
    assert "TODO(source): no source recorded" in section
    assert f"<h3>Warnings ({len(gating.result.warnings)})</h3>" in section
    for warning in gating.result.warnings:
        assert html.escape(warning.message, quote=True) in section
    assert _yield(section) == ("80 % (0.8)" if for_print else "80 %")
    assert ("data-si" in section) is not for_print


@pytest.mark.parametrize("for_print", [False, True])
def test_a_calculation_without_a_pour_time_still_has_its_yield(
    project: Path, for_print: bool
) -> None:
    gating = _gating(NO_POUR_TIME)
    assert gating.result.value.sizing is None
    section = _section(render_project_file(project, gating=gating, for_print=for_print))
    assert "There is no pour time" in section
    assert _yield(section) == ("80 % (0.8)" if for_print else "80 %")


@pytest.mark.parametrize("for_print", [False, True])
def test_the_calculation_changes_nothing_else_in_the_report(project: Path, for_print: bool) -> None:
    """Without the section, the note and the keys, the report is the one without a calculation."""
    plain = render_project_file(project, for_print=for_print)
    assert plain == render_project_file(project, for_print=for_print, gating=None)
    assert "ating calculation" not in plain
    note = (
        "All numbers are read from the stored records of the project and are not recomputed. The "
        "report holds only what the project stores: hot spots, feeding zones, necks, feeding "
        "routes, solidification times, riser sizes, gating results and the casting yield are not "
        "stored in the project and are therefore not in this report. Lengths"
    )
    note_with_gating = (
        "All numbers are read from the stored records of the project and are not recomputed, "
        'except those of the section "Gating calculation", which the project does not store. '
        "Apart from that section the report holds only what the project stores: hot spots, "
        "feeding zones, necks, feeding routes, solidification times and riser sizes are not "
        "stored in the project and are therefore not in this report. Lengths"
    )
    assert plain.count(note) == 1
    report = render_project_file(project, for_print=for_print, gating=_gating())
    assert report.count(note_with_gating) == 1
    own_note = ' The section "Gating calculation" holds no stored values and has a note of its own.'
    ranges = "attached to the warnings above."
    ranges_with_gating = (
        "attached to the warnings of the analyses above. The section &quot;Gating "
        "calculation&quot; shows validity ranges of its own, which are not stored."
    )
    assert plain.count(ranges) == 1
    assert report.count(own_note) == report.count(ranges_with_gating) == 1
    report = report.replace(own_note, "").replace(ranges_with_gating, ranges)
    keys = re.compile(r"<p><strong>Gating calculation</strong> \(not stored.*?</p>")
    assert len(keys.findall(report)) == 1
    rest = keys.sub("", report.replace(_section(report) + "\n", ""))
    assert rest.replace(note_with_gating, note) == plain


@pytest.mark.parametrize(
    ("input_file", "source"),
    [
        (None, "the open window of the app"),
        ("fictitious.toml", "the input file <code>fictitious.toml</code>"),
    ],
)
def test_the_section_says_where_it_comes_from_and_that_it_is_not_stored(
    project: Path, input_file: str | None, source: str
) -> None:
    section = _section(render_project_file(project, gating=_gating(input_file=input_file)))
    assert f"This calculation comes from {source}. It is not stored in the project" in section
    assert _cell(section, "Calculation from") == source
    assert _cell(section, "Calculated with model SHA-256") == f"<code>{MODEL_SHA}</code>"
    assert _cell(section, "Calculated with gate level from") == "the parting plane"
    assert "small print of a warning are in SI, unconverted" in section
    assert _cell(section, "Calculated with length unit").startswith("mm (scale to meters ")


@pytest.mark.parametrize("for_print", [False, True])
def test_the_exact_values_are_where_the_section_says(project: Path, for_print: bool) -> None:
    section = _section(render_project_file(project, gating=_gating(), for_print=for_print))
    assert ("is printed in parentheses after it" in section) is for_print
    assert ("the tooltip of the value" in section) is not for_print


@pytest.mark.parametrize(
    ("stored", "remark"),
    [
        (UP, ""),
        (MoldOrientation(up=(0.0, 1e-12, 1.0)), ""),
        (MoldOrientation.from_axis("+x"), "the project stores another mold top"),
        (None, "the project stores no mold top"),
    ],
)
def test_the_mold_top_is_named_and_compared_with_the_stored_one(
    tmp_path: Path, stored: MoldOrientation | None, remark: str
) -> None:
    report = render_project_file(_save(tmp_path, mold_top=stored), gating=_gating())
    shown = "+z axis, unit vector (0, 0, 1) in model coordinates"
    expected = f"{shown}; <strong>{remark}</strong>" if remark else shown
    assert _cell(report, "Calculated with mold top") == expected
    assert "not shown here" not in report


def test_the_warnings_are_not_mixed_with_those_of_the_analyses(project: Path) -> None:
    gating = _gating()
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE, message="a calculated warning", quantity="fictitious"
    )
    warned = dataclasses.replace(gating, result=gating.result.with_warnings(warning))
    report = render_project_file(project, gating=warned)
    assert "a stored warning" not in _section(report)
    assert report.count("a calculated warning") == _section(report).count("a calculated warning")
    count = _cell(report, "Warnings in all analyses")
    assert count == _cell(render_project_file(project), "Warnings in all analyses")
    assert ">1</span>" in count


def test_no_warnings_is_said_of_the_calculation_only(project: Path) -> None:
    gating = _gating()
    assert not gating.result.warnings
    section = _section(render_project_file(project, gating=gating))
    assert '<p class="ok">No warnings of the calculation.</p>' in section
    assert "No warnings.<" not in section


def test_the_source_keys_are_in_the_list_of_sources(project: Path) -> None:
    gating = _gating()
    sources = _part(render_project_file(project, gating=gating), "Sources and validity ranges")
    assert gating.result.source_keys
    keys = ", ".join(f"<code>{key}</code>" for key in gating.result.source_keys)
    assert f"(not stored in the project), source keys: {keys}." in sources


def test_the_headings_fit_into_the_outline_of_the_report(project: Path) -> None:
    report = render_project_file(project, gating=_gating())
    parser = _Outline()
    parser.feed(report)
    parser.close()
    assert parser.open == []
    assert parser.levels[0] == 1
    assert parser.levels.count(1) == 1
    assert all(b - a <= 1 for a, b in zip(parser.levels, parser.levels[1:], strict=False))
    order = [
        report.index(text)
        for text in ('<h2 id="analysis-1">', "<h2>Gating calculation</h2>", "<h2>Assumptions</h2>")
    ]
    assert order == sorted(order)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"model_sha256": "f" * 64}, "made with another model file"),
        ({"model_length_unit": "in", "model_scale_to_m": 0.0254}, "with the model read in 'in'"),
        ({"model_scale_to_m": 0.01}, "scale to meters 0.01"),
        ({"model_length_unit": "cm"}, "with the model read in 'cm'"),
    ],
)
def test_a_calculation_for_another_model_or_unit_is_refused(
    project: Path, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        render_project_file(project, gating=_gating(**changes), for_print=True)
    assert not _FOR_PRINT.get()


def test_a_scale_that_differs_by_rounding_is_the_same_unit(project: Path) -> None:
    gating = _gating(model_scale_to_m=0.0010000000000000002)
    assert gating.model_scale_to_m != 0.001
    assert "<h2>Gating calculation</h2>" in render_project_file(project, gating=gating)


def test_a_project_without_a_model_cannot_show_a_calculation(tmp_path: Path) -> None:
    path = _save(tmp_path, model=False)
    with pytest.raises(ValueError, match="the project has no casting model"):
        render_project_file(path, gating=_gating())


def test_a_result_of_other_inputs_is_refused(project: Path) -> None:
    other = dataclasses.replace(INPUTS, gating_mass_kg=6.0)
    with pytest.raises(ValueError, match="gating_mass_kg differs"):
        render_project_file(project, gating=_gating(inputs=other, result=_gating().result))


@pytest.mark.parametrize("for_print", [False, True])
def test_text_from_the_calculation_is_escaped(project: Path, for_print: bool) -> None:
    gating = _gating()
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE, message=HOSTILE, quantity="fictitious_quantity"
    )
    report = render_project_file(
        project,
        gating=dataclasses.replace(
            gating,
            input_file=HOSTILE,
            gate_level_source=HOSTILE,
            result=gating.result.with_warnings(warning),
        ),
        for_print=for_print,
    )
    assert "<script" not in report
    # The note and the table name the input file, the table has the source of the gate level and the
    # warning box the message.
    assert report.count(html.escape(HOSTILE, quote=True) + PDF) == 4
    assert report.count(RLO) == report.count(PDF)


def test_docs_report_md_describes_every_row_of_the_first_table(project: Path) -> None:
    section = _section(render_project_file(project, gating=_gating()))
    first = section[: section.index("</table>")]
    rows = re.findall(r"<th[^>]*>(.*?)</th>", first)
    assert len(rows) == 5
    doc = REPORT_DOC.read_text(encoding="utf-8")
    assert "\n### Gating calculation\n" in doc
    assert not [row for row in rows if f"\n| {row} | " not in doc]


def test_a_report_without_a_calculation_does_not_load_the_workflow() -> None:
    """Every command that writes a project report would wait for it."""
    code = "import sys, mrfoundry.report; print('mrfoundry.workflow' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
