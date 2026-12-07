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
from mrfoundry.report.html import default_constants_dir

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"solid fake\nendsolid fake\n"
RESULTS_BYTES = b"fake distance field"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
RESULTS_PATH = "results/distance_field_001.npz"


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
    assert "m per original unit" in report
    assert project_sha in report


def test_one_analysis_shows_millimeters_and_si(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [_record(results_file=RESULTS_PATH)])
    report = render_project_file(path)
    assert "Analysis 1: mrfoundry.analysis.distance_field" in report
    assert "Analysis 2" not in report
    assert "4 mm</span> x" in report  # spacing 0.004 m
    assert 'data-si="0.004 m"' in report
    assert 'data-si="0.04 m"' in report  # thinnest wall
    assert "30 x 20 x 10 voxels" in report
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
    assert "Warnings in all analyses</th><td>1</td>" in report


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
    assert "-0" not in plane
    assert 'data-si="0.0 m"' in plane


def test_orientation_with_tiny_component_is_not_in_exponent_notation(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [], orientation=MoldOrientation(up=(1e-12, 0.0, 1.0)))
    report = render_project_file(path)
    orientation = _row(report, "Mold top direction")
    assert "unit vector (0.000000000001, 0, 1)" in orientation
    assert "e-" not in orientation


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
    assert report.count(sha) == 2  # the import section and the Integrity section


def test_report_without_cad_files_has_no_cad_rows(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    report = render_project_file(path)
    assert "CAD solid" not in report
    assert "cad/" not in report


def test_integrity_section_is_last_and_has_project_and_file_hashes(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    report = render_project_file(path, constants_dir=tmp_path)
    assert report.rindex("<h2>") == report.index("<h2>Integrity</h2>")
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    assert f".mrcast) SHA-256</th><td><code>{expected}</code>" in report


def test_integrity_says_so_when_there_are_no_constants(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    empty = tmp_path / "constants"
    empty.mkdir()
    (empty / "README.md").write_text("not a constants file")
    report = render_project_file(path, constants_dir=empty)
    assert "no constants: this installation has no" in report
    assert "no constant was used" not in report
    assert "Constants SHA-256 (this installation)</th><td><code>" not in report


def test_integrity_constants_hash_follows_the_documented_definition(tmp_path: Path) -> None:
    path, _ = _save(tmp_path, [])
    constants = tmp_path / "constants"
    constants.mkdir()
    (constants / "b.toml").write_bytes(b"# b\r\n")
    (constants / "a.toml").write_bytes(b"# a\n")
    digest = hashlib.sha256()
    for name, content in (("a.toml", b"# a\n"), ("b.toml", b"# b\n")):  # sorted, CRLF as LF
        digest.update(name.encode() + b"\x00" + str(len(content)).encode() + b"\x00" + content)
    report = render_project_file(path, constants_dir=constants)
    assert f"<code>{digest.hexdigest()}</code> (2 files)" in report


def test_integrity_constants_directory_missing_or_not_given(tmp_path: Path) -> None:
    path, sha = _save(tmp_path, [])
    loaded = load_project(path)
    assert "not checked (no constants directory given)" in render_html(loaded, project_sha256=sha)
    missing = render_html(loaded, project_sha256=sha, constants_dir=tmp_path / "nope")
    assert "not checked (constants directory not found)" in missing


def _module_file(root: Path) -> Path:
    return root / "packages" / "mrf-report" / "src" / "mrfoundry" / "report" / "html.py"


def test_default_constants_dir_found_in_a_source_checkout(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    (tmp_path / "data" / "constants").mkdir(parents=True)
    assert default_constants_dir(_module_file(tmp_path)) == (tmp_path / "data" / "constants")


def test_default_constants_dir_none_for_a_shallow_install_path() -> None:
    anchor = Path(Path.cwd().anchor)
    assert default_constants_dir(anchor / "html.py") is None
    assert default_constants_dir(anchor / "app" / "_internal" / "html.py") is None


def test_default_constants_dir_none_without_the_workspace_marker(tmp_path: Path) -> None:
    (tmp_path / "data" / "constants").mkdir(parents=True)
    assert default_constants_dir(_module_file(tmp_path)) is None
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "other"\n')
    assert default_constants_dir(_module_file(tmp_path)) is None


def test_default_constants_dir_of_this_repository_is_the_checkout() -> None:
    found = default_constants_dir()
    assert found is not None
    assert found.parts[-2:] == ("data", "constants")


def test_unreadable_constants_directory_is_reported_not_raised(tmp_path: Path) -> None:
    path, sha = _save(tmp_path, [])
    constants = tmp_path / "constants"
    (constants / "sub.toml").mkdir(parents=True)  # a directory named like a constants file
    report = render_html(load_project(path), project_sha256=sha, constants_dir=constants)
    assert "not checked (constants directory unreadable:" in report


def test_mold_top_vector_residue_is_shown_as_zero(tmp_path: Path) -> None:
    path, _ = _save(
        tmp_path, [], orientation=MoldOrientation(up=(6.123233995736766e-17, -0.0, 1.0))
    )
    row = _row(render_project_file(path), "Mold top direction")
    assert "unit vector (0, 0, 1)" in row
    assert "e-" not in row
