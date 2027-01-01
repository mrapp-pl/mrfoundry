"""Tests of the HTML report. Projects are built from stored records; nothing is analyzed."""

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    MoldOrientation,
    PartingPlane,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.report import render_html, render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"solid fake\nendsolid fake\n"
RESULTS_BYTES = b"fake distance field"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
RESULTS_PATH = "results/distance_field_001.npz"


def _count(number: int) -> str:
    """A count cell as the report shows it: the stored number, its exact value in data-si."""
    return f'<span data-si="{number}" title="{number}">{number}</span></td>'


def _record(
    *,
    spacing_m: float = 0.004,
    wall_m: float | None = 0.04,
    warnings: tuple[AnalysisWarning, ...] = (),
    results_file: str | None = None,
) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256=MODEL_SHA, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [30, 20, 10]},
        spacing_m=(spacing_m, spacing_m, spacing_m),
        max_distance_m=0.02,
        thinnest_wall_m=wall_m,
        thinnest_wall_source="estimated" if wall_m is not None else None,
        voxels_across_thinnest_wall=10.0 if wall_m is not None else None,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=list(warnings),
        results_file=results_file,
    )


def _save(
    tmp_path: Path,
    analyses: list[AnalysisRecord],
    *,
    name: str = "Bracket",
    orientation: MoldOrientation | None = None,
    plane: PartingPlane | None = None,
) -> tuple[Path, str]:
    project = Project(
        name=name,
        casting_model=CastingModelRef(
            path="input/part.stl",
            original_units="mm",
            scale_to_m=0.001,
            mold_orientation=orientation,
            parting_plane=plane,
        ),
        created_at=NOW,
        modified_at=NOW,
        analyses=analyses,
    )
    files = {"input/part.stl": MODEL_BYTES}
    if any(a.results_file for a in analyses):
        files[RESULTS_PATH] = RESULTS_BYTES
    provenance = Provenance(
        tool_versions={"numpy": "9.9.9"},
        steps=[ProvenanceStep(name="import", timestamp=NOW, parameters={"unit": "mm"})],
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, files, provenance=provenance)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_project_without_analyses(tmp_path: Path) -> None:
    path, project_sha = _save(tmp_path, [])
    report = render_project_file(path)
    assert report.startswith("<!DOCTYPE html>")
    assert "<h1>Bracket</h1>" in report
    assert "No analysis is stored" in report
    assert "Analysis 1" not in report
    assert "input/part.stl" in report
    assert "numpy" in report
    assert "9.9.9" in report
    assert "mm per original unit" not in report  # the scale is in meters per unit
    assert 'data-si="0.001 m" title="0.001 m">0.001 m</span> per original unit' in report
    assert project_sha in report


def test_one_analysis_shows_millimeters_and_si(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_project_file(path)
    assert "Analysis 1: mrfoundry.analysis.distance_field" in report
    assert "Analysis 2" not in report
    assert "4 mm</span> x" in report  # spacing 0.004 m
    assert 'data-si="0.004 m"' in report
    assert 'data-si="0.04 m"' in report  # thinnest wall
    assert (
        '<span data-si="30" title="30">30</span> x <span data-si="20" title="20">20</span> x '
        '<span data-si="10" title="10">10</span> voxels'
    ) in report
    assert "No warnings." in report
    assert hashlib.sha256(RESULTS_BYTES).hexdigest() in report
    assert MODEL_SHA in report


def test_two_analyses_get_two_sections(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record(), _record(spacing_m=0.002, wall_m=None)])
    report = render_project_file(path)
    assert report.count("<h2 id=") == 2
    assert 'id="analysis-1"' in report
    assert 'id="analysis-2"' in report
    assert 'data-si="0.002 m"' in report
    assert "not found" in report  # no thinnest wall in the second record


def test_warnings_are_shown_prominently(tmp_path: Path) -> None:
    warning = AnalysisWarning(
        code="resolution",
        message="only 2.5 voxels across the wall",
        quantity="voxels_across_wall",
        value=2.5,
        valid_min=4.0,
        unit="1",
    )
    path, _ = _save(tmp_path, [_record(warnings=(warning,))])
    report = render_project_file(path)
    assert 'class="warnings"' in report
    assert "Warnings (1)" in report
    assert "only 2.5 voxels across the wall" in report
    assert "valid range [4, +inf]" in report
    assert "No warnings." not in report
    assert "Warnings in all analyses</th><td>" + _count(1) in report


def test_project_hash_matches_sha256_of_the_file(tmp_path: Path) -> None:
    path, project_sha = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    assert project_sha == hashlib.sha256(path.read_bytes()).hexdigest()
    report = render_project_file(path)
    assert re.search(rf"\.mrcast\) SHA-256</th><td><code>{project_sha}</code>", report)
    # render_html takes the hash as given.
    html = render_html(load_project(path), project_sha256="0" * 64)
    assert "0" * 64 in html
    assert project_sha not in html


def test_report_is_self_contained(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record()])
    report = render_project_file(path)
    assert "<script" not in report
    assert "http://" not in report
    assert "https://" not in report
    assert "<link" not in report


def test_report_is_deterministic(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record()])
    assert render_project_file(path) == render_project_file(path)


@pytest.mark.parametrize(
    "name", ['<script>alert("x")</script>', '"><img src=x onerror=alert(1)>', "a & b <i>"]
)
def test_project_name_is_escaped(tmp_path: Path, name: str) -> None:
    warning = AnalysisWarning(code="<b>c</b>", message="<script>boom()</script>")
    path, _ = _save(tmp_path, [_record(warnings=(warning,))], name=name)
    report = render_project_file(path)
    assert "<script" not in report
    assert "<img" not in report
    assert "<b>" not in report
    assert "<i>" not in report
    assert "&lt;script&gt;boom()&lt;/script&gt;" in report
    assert name not in report
    import html as html_module

    assert html_module.escape(name) in report


def test_default_html_is_the_screen_variant_not_the_print_one(tmp_path: Path) -> None:
    # Structural on purpose, not a hash of the whole report: the report grows with every
    # feature and the project schema version changes, but the default must stay the screen
    # variant (data-si attributes, <details>) and equal for_print=False.
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    loaded = load_project(path)
    report = render_html(loaded, project_sha256="0" * 64)
    assert report == render_html(loaded, project_sha256="0" * 64, for_print=False)
    assert report != render_html(loaded, project_sha256="0" * 64, for_print=True)
    assert report.startswith("<!DOCTYPE html>")
    assert "data-si" in report
    assert "<details" in report
    assert "printed in parentheses" not in report


def test_browser_units_note_names_millimeters_cm2_and_cm3(tmp_path: Path) -> None:
    # The browser report shows areas in cm2 and volumes in cm3 too (#865), so its note must
    # name them and the SI units of the data-si values, as the print note does.
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_html(load_project(path), project_sha256="0" * 64)
    assert (
        "Lengths are shown in millimeters, areas in cm2 and volumes in cm3; the exact SI "
        "value (m, m2 or m3) is in the <code>data-si</code> attribute and the tooltip of "
        "each value." in report
    )


@pytest.mark.parametrize("for_print", [False, True])
def test_units_note_names_the_values_shown_in_si_unconverted(
    tmp_path: Path, for_print: bool
) -> None:
    # The workflow steps, the warning values and the grid provenance show stored values in SI,
    # unconverted (#525), while the rest of the report shows millimeters. The note under the
    # title must say so in both variants, or the same length reads in two units unexplained.
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)
    assert (
        "The parameters of the workflow steps, the values of the warnings and the grid "
        "provenance are stored values and are shown in SI, unconverted." in report
    )


@pytest.mark.parametrize("for_print", [False, True])
@pytest.mark.parametrize(
    "sizes",
    ["estimated 40 mm, voxel 30 mm", "estimated 0.04 m, voxel 0.03 m"],
    ids=["since #3050", "before #3050"],
)
def test_units_note_leaves_the_units_of_a_warning_message_to_the_message(
    tmp_path: Path, sizes: str, for_print: bool
) -> None:
    # A message is shown as stored: this one is in millimeters since #3050 and was in meters
    # before. The note must be true for both, so it gives no unit for the message.
    warning = AnalysisWarning(
        code="out_of_range",
        message=f"only about 1.33 voxels across the thinnest wall ({sizes})",
        quantity="voxels_across_thinnest_wall",
        value=4 / 3,
        valid_min=4.0,
        unit="1",
    )
    path, _ = _save(tmp_path, [_record(warnings=(warning,))])
    report = render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)
    assert f"across the thinnest wall ({sizes})<br>" in report
    assert "unconverted. The message of a warning names its own units.</p>" in report
    assert "messages and values" not in report


def test_for_print_prints_si_inline_and_drops_details_and_data_si(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_html(load_project(path), project_sha256="0" * 64, for_print=True)
    assert "data-si" not in report
    assert "<details" not in report
    assert "<summary" not in report
    assert "<h4>Grid provenance (stored, SI)</h4>" in report
    assert "4 mm (0.004 m)" in report
    assert "40 mm (0.04 m)" in report
    assert "printed in parentheses" in report
    assert 'cellpadding="4"' in report


def _row(report: str, label: str) -> str:
    match = re.search(rf"<tr><th>{label}</th><td>(.*?)</td></tr>", report)
    assert match is not None, label
    return match.group(1)


def test_casting_setup_is_shown(tmp_path: Path) -> None:
    path, _ = _save(
        tmp_path,
        [],
        orientation=MoldOrientation.from_axis("+z"),
        plane=PartingPlane(offset_m=0.0125),
    )
    report = render_project_file(path)
    assert "+z axis, unit vector (0, 0, 1) in model coordinates" in _row(
        report, "Mold top direction"
    )
    plane = _row(report, "Parting plane")
    assert "12.5 mm" in plane
    assert 'data-si="0.0125 m"' in plane
    assert report == render_project_file(path)
    assert "http://" not in report
    assert "https://" not in report


def test_casting_setup_not_set(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    report = render_project_file(path)
    assert _row(report, "Mold top direction") == "not set"
    assert _row(report, "Parting plane") == "not set"


def test_only_orientation_set(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [], orientation=MoldOrientation.from_axis("-x"))
    report = render_project_file(path)
    assert "-x axis, unit vector (-1, 0, 0)" in _row(report, "Mold top direction")
    assert _row(report, "Parting plane") == "not set"


def test_casting_setup_does_not_print_negative_zero(tmp_path: Path) -> None:
    path, _ = _save(
        tmp_path,
        [],
        orientation=MoldOrientation(up=(-0.0, 0.0, 1.0)),
        plane=PartingPlane(offset_m=-0.0),
    )
    report = render_project_file(path)
    orientation = _row(report, "Mold top direction")
    assert "unit vector (0, 0, 1)" in orientation
    assert "-0" not in orientation
    plane = _row(report, "Parting plane")
    assert ">0 mm</span>" in plane
    assert 'data-si="-0.0 m"' in plane  # the stored value; only the shown text is zeroed


@pytest.mark.parametrize(("offset_m", "si"), [(-0.0, "-0.0 m"), (1e-13, "1e-13 m")])
def test_parting_plane_offset_keeps_the_stored_value_in_data_si(
    tmp_path: Path, offset_m: float, si: str
) -> None:
    path, _ = _save(
        tmp_path,
        [],
        orientation=MoldOrientation.from_axis("+z"),
        plane=PartingPlane(offset_m=offset_m),
    )
    plane = _row(render_project_file(path), "Parting plane")
    assert plane.startswith(f'flat, <span data-si="{si}" title="{si}">0 mm</span> from')
    printed = render_project_file(path, for_print=True)
    assert f"<td>flat, 0 mm ({si}) from the model origin" in printed


@pytest.mark.parametrize(
    ("offset_m", "text"),
    [
        (12.34567, "12345.67"),  # six significant digits would read 12345.7
        (1234.56789, "1234567.89"),
        (0.0123456, "12.35"),  # six significant digits would read 12.3456
        (12.0, "12000"),
        # Exact ties: away from zero, as Qt rounds them in the app.
        (2.512125, "2512.13"),
        (-2.512125, "-2512.13"),
        (-0.000001, "0"),  # rounds to zero: no minus sign
        (1e297, "1e+300"),
    ],
)
def test_parting_plane_offset_has_two_decimals(tmp_path: Path, offset_m: float, text: str) -> None:
    path, _ = _save(
        tmp_path,
        [],
        orientation=MoldOrientation.from_axis("+z"),
        plane=PartingPlane(offset_m=offset_m),
    )
    si = f"{offset_m!r} m"
    plane = _row(render_project_file(path), "Parting plane")
    assert plane.startswith(f'flat, <span data-si="{si}" title="{si}">{text} mm</span> from')
    printed = render_project_file(path, for_print=True)
    assert f"<td>flat, {text} mm ({si}) from the model origin" in printed


def test_orientation_with_tiny_component_is_not_in_exponent_notation(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [], orientation=MoldOrientation(up=(1e-12, 0.0, 1.0)))
    report = render_project_file(path)
    orientation = _row(report, "Mold top direction")
    assert "unit vector (0.000000000001, 0, 1)" in orientation
    assert "e-" not in orientation


# SHA-256 of the default report of the fixture below, taken before ``for_print`` existed. The
# version of mrf-report and the project file hash are masked; everything else is pinned.
# Re-taken after merging main's sources table (#134) and Assumptions section (#184): main's
# own html.py renders the same fixture to this hash, so for_print still changes nothing here.
# Re-taken again after merging main's mold top and parting plane rows (#114, "not set" here):
# main's html.py at 4b4d8f1 renders the fixture to this hash too.
# Re-taken after the counts and the scale to meters got a data-si span (#525): a diff of the
# rendered fixture against main showed those three cells as the only change.
# Re-taken after the build identity rows of the versions table (#533): a diff of the rendered
# fixture against main showed the two new rows ("Build commit" and "App version (mrf-app)",
# both "not recorded" here) as the only change.
# Re-taken after the analysis numbers got a data-si span and the grid provenance became a
# table (#544): a diff of the rendered fixture against main showed the scale to meters (now
# "0.001 m per original unit", as in the import section), the grid shape, the voxels across
# the wall, the voxels required, the timings and the grid provenance cells as the only change.
# Re-taken after the Assumptions row "Voxels required across the wall" got a data-si span
# (#550): a diff of the rendered fixture against main showed that cell as the only change.
# Re-taken after the body style got ``overflow-wrap:anywhere`` and narrow screens a label
# column of automatic width (#608): a diff of the rendered fixture against main showed those
# two style lines as the only change.
# Re-taken after the browser units note named cm2 and cm3 (#865): a diff of the rendered
# fixture against main showed the note under the title as the only change.
# Re-taken after the browser variant got an ``@media print`` rule that keeps table rows, warning
# blocks and headings together (#886): a diff of the rendered fixture against main showed that
# style line as the only change; the print variant of the fixture is byte-identical to main.
# Re-taken after the units note named the workflow steps, the warnings and the grid provenance
# as stored SI values shown unconverted (#1287): a diff of the rendered fixture against main
# showed the note under the title as the only change.
# Re-taken after the note under the title named what the project does not store (#3076): a diff of
# the rendered fixture against main showed that note as the only change.
# Re-taken after a browser's print could break a warning block and repeated the header row of
# a table (#3167): a diff of the rendered fixture against main showed the ``@media print`` line and
# a ``<thead>`` around three header rows as the only change; the print variant of the fixture is
# byte-identical to main.
# Re-taken after the labels and their values got a minimum width on a narrow screen (#3201): a
# diff of the rendered fixture with the old and the new rule showed that style line as the only
# change; the print variant does not have it.
# Re-taken after the units note left the units of a warning message to the message (#3246): a
# diff of the rendered fixture against main showed the note under the title as the only change.
# Not re-taken for the Remarks section (#277): the test takes that one line out, which shows that
# it is the only change.
_DEFAULT_REPORT_SHA256 = "6a9c2782349e57644b36d6c4c8d9c51c352c36648f235abd47bd1fcdabc21aab"
_NO_REMARKS = "<h2>Remarks</h2><p>No remarks of the caster are stored in this project.</p>\n"


def test_default_html_is_byte_identical_to_the_version_before_for_print(tmp_path: Path) -> None:
    from mrfoundry.report.html import _own_version

    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_html(load_project(path), project_sha256="0" * 64)
    assert report == render_html(load_project(path), project_sha256="0" * 64, for_print=False)
    assert report.count(_NO_REMARKS) == 1
    masked = report.replace(_NO_REMARKS, "").replace(_own_version(), "VERSION")
    # The project schema version changes with the project format (2 when the hash was taken);
    # with it set back to 2 the report hashed to the value below, so only it is masked.
    masked = re.sub(r"(schema version</t[hd]><td>)\d+", r"\g<1>SCHEMA", masked, flags=re.I)
    assert hashlib.sha256(masked.encode()).hexdigest() == _DEFAULT_REPORT_SHA256


def test_cad_files_are_listed_and_hashed_from_the_stored_bytes(tmp_path: Path) -> None:
    cad = b"ISO-10303-21; fake solid"
    reference = CastingModelRef(path="input/part.step", original_units="mm", scale_to_m=0.001)
    project = Project(name="Cad", casting_model=reference, created_at=NOW, modified_at=NOW)
    path = tmp_path / "cad.mrcast"
    save_project(project, path, {"input/part.step": MODEL_BYTES, "cad/part.step": cad})
    report = render_project_file(path)
    sha = hashlib.sha256(cad).hexdigest()
    assert f"<code>cad/part.step</code><br>SHA-256 <code>{sha}</code>" in report
    assert "File cad/part.step SHA-256" in report
    assert report.count(sha) == 2  # the import section and the Hashes section


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("cad/part.step", "CAD solid"),
        ("cad/part.STEP", "CAD solid"),
        ("cad/part.stp", "CAD solid"),
        ("cad/part.Stp", "CAD solid"),
        ("cad/notes.txt", "CAD file"),
        ("cad/part.stl", "CAD file"),
        ("cad/part.step.bak", "CAD file"),
        ("cad/step", "CAD file"),
    ],
)
def test_only_a_step_file_under_cad_is_labeled_a_solid(
    tmp_path: Path, name: str, label: str
) -> None:
    content = b"some bytes"
    reference = CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001)
    project = Project(name="Cad", casting_model=reference, created_at=NOW, modified_at=NOW)
    path = tmp_path / "cad.mrcast"
    save_project(project, path, {"input/part.stl": MODEL_BYTES, name: content})
    report = render_project_file(path)
    sha = hashlib.sha256(content).hexdigest()
    rows = re.findall(r"<tr><th>(CAD [^<]*)</th><td>(.*?)</td></tr>", report)
    assert rows == [(label, f"<code>{name}</code><br>SHA-256 <code>{sha}</code>")]


def test_the_step_suffixes_are_those_of_mrf_cad() -> None:
    """The report calls a solid what mrf-cad stores as one and what its STEP reader reads.

    The Workflow steps panel has its own set, which a test of mrf-app compares with the reader.
    """
    from mrfoundry.cad import STEP_SUFFIXES, StepReader
    from mrfoundry.report.html import _STEP_SUFFIXES

    assert _STEP_SUFFIXES == STEP_SUFFIXES
    assert StepReader.suffixes == _STEP_SUFFIXES


def test_report_without_cad_files_has_no_cad_rows(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    report = render_project_file(path)
    assert "CAD solid" not in report
    assert "CAD file" not in report
    assert "cad/" not in report


def test_mold_top_vector_residue_is_shown_as_zero(tmp_path: Path) -> None:
    path, _ = _save(
        tmp_path, [], orientation=MoldOrientation(up=(6.123233995736766e-17, -0.0, 1.0))
    )
    row = _row(render_project_file(path), "Mold top direction")
    assert "unit vector (0, 0, 1)" in row
    assert "e-" not in row


@pytest.mark.parametrize("shape", [[], [30, "20", 10], [30, True, 10], "30 x 20 x 10"])
def test_a_grid_shape_the_report_cannot_show_reads_unknown(
    tmp_path: Path, shape: list[object] | str
) -> None:
    record = _record().model_copy(update={"grid": {"shape": shape}})
    report = render_project_file(_save(tmp_path, [record])[0])
    assert _row(report, "Grid") == "unknown voxels"


def _wall_row(report: str) -> str:
    match = re.search(r"Thinnest wall</th>\s*<td[^>]*>(.*?)</td>", report, re.S)
    assert match, "no thinnest wall row"
    return match.group(1)


@pytest.mark.parametrize(
    "quantity",
    [
        "voxel_volume_deviation",
        "unresolved_surface_fraction",
        "unresolved_gap_fraction",
        "near_body_pairs",
    ],
)
def test_an_estimate_lost_on_an_unresolved_grid_reads_not_determined(
    tmp_path: Path, quantity: str
) -> None:
    lost = AnalysisWarning(code="out_of_range", message="x", quantity=quantity, value=0.5)
    record = _record(wall_m=None, warnings=(lost,)).model_copy(
        update={"thinnest_wall_source": "estimated"}
    )
    row = _wall_row(render_project_file(_save(tmp_path, [record])[0]))
    assert "not determined" in row
    assert "not found" not in row


def test_a_wall_found_next_to_near_bodies_is_shown(tmp_path: Path) -> None:
    near = AnalysisWarning(code="out_of_range", message="x", quantity="near_body_pairs", value=1.0)
    record = _record(wall_m=0.004, warnings=(near,)).model_copy(
        update={"thinnest_wall_source": "estimated"}
    )
    row = _wall_row(render_project_file(_save(tmp_path, [record])[0]))
    assert "4 mm" in row
    assert "not determined" not in row


def test_no_wall_without_such_a_warning_reads_not_found(tmp_path: Path) -> None:
    other = AnalysisWarning(code="out_of_range", message="x", quantity="spacing_m", value=0.5)
    record = _record(wall_m=None, warnings=(other,)).model_copy(
        update={"thinnest_wall_source": "estimated"}
    )
    row = _wall_row(render_project_file(_save(tmp_path, [record])[0]))
    assert "not found" in row
    assert "not determined" not in row


def test_a_wall_without_a_stored_source_reads_not_recorded(tmp_path: Path) -> None:
    record = _record(wall_m=0.004).model_copy(update={"thinnest_wall_source": None})
    report = render_project_file(_save(tmp_path, [record])[0])
    row = _wall_row(report)
    assert "(not recorded, " in row
    assert "voxels across)" in row
    assert re.search(r"\bNone\b", report) is None


BUILD_COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _versions_report(tmp_path: Path, tool_versions: dict[str, str]) -> str:
    project = Project(name="Bracket", created_at=NOW, modified_at=NOW)
    path = tmp_path / "v.mrcast"
    save_project(project, path, {}, provenance=Provenance(tool_versions=tool_versions))
    return render_project_file(path)


def test_versions_table_shows_the_recorded_build_identity(tmp_path: Path) -> None:
    report = _versions_report(
        tmp_path,
        {"build commit": f"{BUILD_COMMIT} (modified)", "app version": "1.2.3", "numpy": "2"},
    )
    assert f"<th>Build commit</th><td><code>{BUILD_COMMIT} (modified)</code></td>" in report
    assert "<th>App version (mrf-app)</th><td>1.2.3</td>" in report
    # The identity has its own rows, not "Tool:" rows; the other tools keep theirs.
    assert "Tool: build commit" not in report
    assert "Tool: app version" not in report
    assert "<th>Tool: numpy</th><td>2</td>" in report


def test_versions_table_shows_an_unknown_commit(tmp_path: Path) -> None:
    report = _versions_report(tmp_path, {"build commit": "unknown", "app version": "unknown"})
    assert "<th>Build commit</th><td><code>unknown</code></td>" in report
    assert "<th>App version (mrf-app)</th><td>unknown</td>" in report


def test_versions_table_of_a_project_without_a_build_identity(tmp_path: Path) -> None:
    report = _versions_report(tmp_path, {"numpy": "2"})
    assert "<th>Build commit</th><td>not recorded</td>" in report
    assert "<th>App version (mrf-app)</th><td>not recorded</td>" in report


def test_long_unbroken_text_may_wrap_anywhere_in_the_browser(tmp_path: Path) -> None:
    # A long name without a break opportunity (project, analysis, timing stage, step parameter)
    # must wrap inside its heading or cell instead of widening the page (#608). Measured in
    # Chromium with a 300-character project name: the page scrolled sideways by about 6000 px
    # without the rule and fit 1000 px and 390 px viewports with it. Qt's PDF ignores it.
    path, _ = _save(tmp_path, [_record()], name="X" * 300)
    report = render_html(load_project(path), project_sha256="0" * 64)
    body_rule = re.search(r"\bbody\{([^}]*)\}", report)
    assert body_rule is not None
    declarations = [d.strip() for d in body_rule.group(1).split(";")]
    assert "overflow-wrap:anywhere" in declarations
    # With text that may wrap anywhere, a fixed 16rem label column would squeeze the value
    # column on a phone (83 px value cells at 390 px in Chromium); there it gets an automatic
    # width instead. A long value then squeezed the labels until they broke inside a word (70 px at
    # 380 px), so a label, the only <th> of its row, keeps a minimum (#3201), and its value one
    # too, or a number breaks between its digits ("17.573" and "6 cm2"). Both still may wrap
    # anywhere: in the table of the hashes it holds a file name.
    narrow_rule = (
        "@media screen and (max-width:40rem){th{width:auto}"
        "th:only-of-type{min-width:7.5rem}td:only-of-type{min-width:5rem}}"
    )
    assert narrow_rule in report
    # Qt's QTextDocument applies a screen media rule without its width test, so the print
    # variant (the source of the PDF) leaves it out and its layout stays as before.
    printed = render_html(load_project(path), project_sha256="0" * 64, for_print=True)
    assert "overflow-wrap:anywhere" in printed
    assert narrow_rule not in printed


def test_browser_print_keeps_rows_warnings_and_headings_together(tmp_path: Path) -> None:
    # A browser's own "Print" of the HTML report must not split a table row or a single warning
    # across pages, and must not leave a heading alone at the bottom of a page (#886). A red
    # warning block goes on over the next page: moved as a whole, it left the page before it
    # nearly empty (#3167).
    warning = AnalysisWarning(code="resolution", message="only 2.5 voxels across the wall")
    path, _ = _save(tmp_path, [_record(warnings=(warning,))])
    report = render_html(load_project(path), project_sha256="0" * 64)
    style = re.search(r"<style>(.*?)</style>", report, flags=re.S)
    assert style is not None
    media = re.search(r"@media print\{(.*)\}", style.group(1))
    assert media is not None
    rules = {
        selector.strip(): {d.strip() for d in body.split(";") if d.strip()}
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", media.group(1))
    }
    avoid_inside = {"break-inside:avoid", "page-break-inside:avoid"}
    avoid_after = {"break-after:avoid", "page-break-after:avoid"}
    assert avoid_inside <= rules["tr,.warnings li"]
    assert avoid_after <= rules["h1,h2,h3,h4"]
    # The block is a table with one row, so the rule of the rows must not hold for it.
    assert {"break-inside:auto", "page-break-inside:auto"} <= rules[".warnings tr"]
    assert not any(".warnings" in selector.split(",") for selector in rules)
    assert re.search(r'<table class="warnings"[^>]*><tr><td[^>]*><h3>[^<]*</h3><ul><li>', report)
    # The print variant (the source of the PDF through Qt) has no print media rule.
    printed = render_html(load_project(path), project_sha256="0" * 64, for_print=True)
    assert "@media print" not in printed


def test_a_browser_repeats_the_header_row_of_a_table_on_the_next_page(tmp_path: Path) -> None:
    # A browser repeats a <thead> on each printed page, but not a plain first row (#3167).
    path, _ = _save(tmp_path, [_record()])
    screen, printed = (
        render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)
        for for_print in (False, True)
    )
    headers = (
        "<tr><th>Step</th><th>Time</th><th>Details</th></tr>",
        "<tr><th>Applies to</th><th>Assumption</th><th>Value</th><th>Stored field</th></tr>",
        "<tr><th>Analysis</th><th>Quantity</th><th>Literature source</th>"
        "<th>Method and validation</th><th>Validity range</th></tr>",
    )
    for header in headers:
        assert screen.count(f"<table><thead>{header}</thead>") == 1, header
        assert printed.count(header) == 1, header
    assert screen.count("<thead>") == len(headers)
    # The print variant (the source of the PDF) stays as it was.
    assert "<thead>" not in printed


STORED_FIXTURES = Path(__file__).parents[2] / "mrf-project" / "tests" / "data"


def _schema_version_cells(report: str) -> list[str]:
    """The "Schema version" (summary) and "Project schema version" (versions) cells."""
    return re.findall(r"<th>(?:Project s|S)chema version</th><td>([^<]*)</td>", report)


@pytest.mark.parametrize(
    ("fixture", "stored"), [("v1_cube_import.mrcast", "1"), ("v2_with_analysis.mrcast", "2")]
)
def test_schema_version_is_the_one_stored_in_the_file(fixture: str, stored: str) -> None:
    # An older file is migrated to the current schema on loading; the report must still
    # name the version the file itself declares (docs/report.md), not the migrated one.
    report = render_project_file(STORED_FIXTURES / fixture)
    assert _schema_version_cells(report) == [stored, stored]


def test_schema_version_of_a_current_file_is_the_current_one(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    report = render_project_file(path)
    current = str(Project(name="x", created_at=NOW, modified_at=NOW).schema_version)
    assert _schema_version_cells(report) == [current, current]
