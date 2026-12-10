"""Gap-closing tests of the HTML report: escaping of every stored string, self-containment,
determinism and the report's own number formatting. Projects are built from stored records.
"""

import hashlib
import html
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.core.units import m_to_mm
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.report import render_html, render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
# Markup, an attribute breaker, an entity-looking text, both quote kinds and an ampersand.
PAYLOAD = "<script>alert('x')</script>\"><img src=x onerror=alert(1)> &amp; & '"
ESCAPED_PAYLOAD = html.escape(PAYLOAD, quote=True)
REPORT_TAGS = {
    "html", "head", "meta", "title", "style", "body", "h1", "h2", "h3", "p", "code",
    "table", "tr", "th", "td", "span", "br", "div", "ul", "li", "strong", "details",
    "summary", "pre",
}  # fmt: skip


def _count(number: int) -> str:
    """A count cell as the report shows it: the stored number, its exact value in data-si."""
    return f'<span data-si="{number}" title="{number}">{number}</span></td>'


def _record(
    *,
    name: str = "mrfoundry.analysis.distance_field",
    spacing_m: float = 0.004,
    wall_m: float | None = 0.04,
    warnings: tuple[AnalysisWarning, ...] = (),
    results_file: str | None = None,
    input_path: str = "input/part.stl",
    grid: dict[str, object] | None = None,
    timings: dict[str, float] | None = None,
) -> AnalysisRecord:
    return AnalysisRecord(
        name=name,
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=input_path, sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]} if grid is None else grid,  # type: ignore[arg-type]
        spacing_m=(spacing_m, spacing_m, spacing_m),
        max_distance_m=0.02,
        thinnest_wall_m=wall_m,
        thinnest_wall_source="estimated" if wall_m is not None else None,
        voxels_across_thinnest_wall=10.0 if wall_m is not None else None,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5} if timings is None else timings,
        warnings=list(warnings),
        results_file=results_file,
    )


def _save(
    tmp_path: Path,
    analyses: list[AnalysisRecord],
    *,
    name: str = "Bracket",
    model_path: str = "input/part.stl",
    alloy_id: str | None = None,
    provenance: Provenance | None = None,
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    project = Project(
        name=name,
        casting_model=CastingModelRef(path=model_path, original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=analyses,
        alloy_id=alloy_id,
    )
    files = {model_path: b"solid x\nendsolid x\n"}
    files.update(extra_files or {})
    path = tmp_path / "p.mrcast"
    save_project(project, path, files, provenance=provenance or Provenance())
    return path


def test_every_user_string_is_escaped(tmp_path: Path) -> None:
    hostile_model = "input/<b>&\"'.stl"
    hostile_results = "results/<i>&\"'.npz"
    warning = AnalysisWarning(
        code=f"code {PAYLOAD}",
        message=f"msg {PAYLOAD}",
        quantity=f"quantity {PAYLOAD}",
        value=1.5,
        unit=f"unit {PAYLOAD}",
    )
    record = _record(
        name=f"analysis {PAYLOAD}",
        warnings=(warning,),
        results_file=hostile_results,
        input_path=hostile_model,
        grid={"shape": [3, 2, 1], "note": PAYLOAD},
        timings={f"stage {PAYLOAD}": 0.25},
    )
    provenance = Provenance(
        tool_versions={f"tool {PAYLOAD}": f"ver {PAYLOAD}"},
        steps=[
            ProvenanceStep(
                name=f"step {PAYLOAD}",
                timestamp=NOW,
                parameters={f"key {PAYLOAD}": f"val {PAYLOAD}"},
                outputs=[f"out {PAYLOAD}"],
            )
        ],
    )
    path = _save(
        tmp_path,
        [record],
        name=f"project {PAYLOAD}",
        model_path=hostile_model,
        alloy_id=f"alloy {PAYLOAD}",
        provenance=provenance,
        extra_files={hostile_results: b"results"},
    )
    report = render_project_file(path)
    assert PAYLOAD not in report
    for fragment in (hostile_model, hostile_results):
        assert fragment not in report
        assert html.escape(fragment, quote=True) in report
    for prefix in (
        "project ",
        "alloy ",
        "analysis ",
        "code ",
        "msg ",
        "quantity ",
        "unit ",
        "stage ",
        "tool ",
        "ver ",
        "step ",
        "out ",
    ):
        assert html.escape(prefix + PAYLOAD, quote=True) in report, prefix
    # Parameters are shown through repr(), then escaped.
    assert html.escape(repr(f"val {PAYLOAD}"), quote=True) in report
    # The grid provenance is shown as JSON, then escaped.
    assert html.escape(PAYLOAD, quote=True) in report
    # The only tags are the report's own: no stored string introduced a tag.
    assert set(re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)", report)) <= REPORT_TAGS


def test_hostile_names_cannot_inject_markup_or_break_attributes(tmp_path: Path) -> None:
    report = render_project_file(_save(tmp_path, [_record(name=PAYLOAD)], name=PAYLOAD))
    assert "<script" not in report
    assert "<img" not in report
    assert "onerror=alert(1)>" not in report
    assert ESCAPED_PAYLOAD in report
    assert set(re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)", report)) <= REPORT_TAGS


def test_report_is_self_contained(tmp_path: Path) -> None:
    warning = AnalysisWarning(code="c", message="m", quantity="q", value=1.0, valid_max=2.0)
    path = _save(tmp_path, [_record(warnings=(warning,)), _record()])
    report = render_project_file(path)
    assert not re.search(r"https?:|//[a-z0-9.-]+\.[a-z]{2,}|ftp:|file:", report, re.IGNORECASE)
    assert not re.search(r"<(script|link|iframe|img|object|embed|video|audio|source)\b", report)
    assert not re.search(r"\b(src|href|srcset|action)\s*=", report, re.IGNORECASE)
    assert "@import" not in report
    assert "url(" not in report
    assert report.count("<style>") == 1


def test_output_is_byte_identical_for_the_same_project(tmp_path: Path) -> None:
    warning = AnalysisWarning(code="c", message="m", value=0.1 + 0.2, valid_min=1 / 3)
    provenance = Provenance(
        tool_versions={"zlib": "1", "numpy": "2"},
        steps=[ProvenanceStep(name="s", timestamp=NOW, parameters={"b": 1, "a": 2})],
    )
    path = _save(
        tmp_path,
        [_record(warnings=(warning,)), _record(spacing_m=0.002, wall_m=None)],
        provenance=provenance,
    )
    constants = tmp_path / "constants"  # fixed directory: the default one may change with the repo
    constants.mkdir()
    (constants / "a.toml").write_text("# test\n")
    first = render_project_file(path, constants_dir=constants).encode()
    assert render_project_file(path, constants_dir=constants).encode() == first
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    rendered = render_html(load_project(path), project_sha256=sha, constants_dir=constants)
    assert rendered.encode() == first
    # Tool versions are listed in sorted order, whatever the stored order.
    text = first.decode()
    assert text.index("Tool: numpy") < text.index("Tool: zlib")


def test_project_without_casting_model(tmp_path: Path) -> None:
    project = Project(name="Empty", created_at=NOW, modified_at=NOW)
    path = tmp_path / "e.mrcast"
    save_project(project, path, {}, provenance=Provenance())
    report = render_project_file(path)
    assert "No casting model is imported." in report
    assert "No analysis is stored" in report
    assert "Alloy</th><td>not set</td>" in report
    assert "Stored analyses</th><td>" + _count(0) in report
    assert "Warnings in all analyses</th><td>" + _count(0) in report
    assert "Constants hash recorded in the project</th><td>not recorded</td>" in report


def test_several_analyses_with_and_without_warnings(tmp_path: Path) -> None:
    two = (
        AnalysisWarning(code="w1", message="first", quantity="q", value=3.0),
        AnalysisWarning(code="w2", message="second", valid_min=1.0, valid_max=2.5, unit="m"),
    )
    path = _save(tmp_path, [_record(), _record(warnings=two), _record(warnings=two[:1])])
    report = render_project_file(path)
    assert report.count("<h2 id=") == 3
    assert report.count("No warnings.") == 1
    assert "Warnings (2)" in report
    assert "Warnings (1)" in report
    assert "Warnings in all analyses</th><td>" + _count(3) in report
    assert "Stored analyses</th><td>" + _count(3) in report
    for number in (1, 2, 3):
        assert f"Analysis {number} version" in report
    # Sections keep the stored order: the warning-free analysis is the first one.
    assert report.index('id="analysis-1"') < report.index("No warnings.")
    assert report.index("No warnings.") < report.index('id="analysis-2"')
    assert "valid range [1, 2.5] m" in report
    assert "quantity q; value 3" in report


def test_warning_open_ranges_and_missing_fields(tmp_path: Path) -> None:
    warnings = (
        AnalysisWarning(code="a", message="only max", valid_max=0.000123456789, unit="m"),
        AnalysisWarning(code="b", message="bare"),
        AnalysisWarning(code="c", message="value", value=1234567.0),
    )
    report = render_project_file(_save(tmp_path, [_record(warnings=warnings)]))
    assert "valid range [-inf, 0.000123457] m" in report  # .6g
    assert "value 1234570" in report  # 6 significant digits, no exponent, no unit
    assert "<strong>b</strong>: bare</li>" in report  # no extra values for a bare warning


def test_numbers_match_stored_values(tmp_path: Path) -> None:
    spacing = 0.0031415926535
    record = _record(
        spacing_m=spacing,
        wall_m=0.0123456789,
        timings={"distance_field": 0.12345, "mesh": 2.0},
    )
    report = render_project_file(_save(tmp_path, [record]))
    # Lengths: millimeters with 6 significant digits, exact SI value in data-si.
    assert f"{m_to_mm(spacing):.6g} mm" in report
    assert report.count(f'data-si="{spacing!r} m"') == 3
    assert f"{m_to_mm(0.0123456789):.6g} mm" in report
    assert 'data-si="0.0123456789 m"' in report
    assert f"{m_to_mm(0.02):.6g} mm" in report  # largest distance
    assert '(estimated, <span data-si="10.0" title="10.0">10</span> voxels across)' in report
    assert (
        'Voxels required across the wall</th><td><span data-si="4.0" title="4.0">4</span></td>'
    ) in report
    assert (
        'distance_field <span data-si="0.12345 s" title="0.12345 s">0.123 s</span>, '
        'mesh <span data-si="2.0 s" title="2.0 s">2.000 s</span>'
    ) in report
    assert (
        'scale to meters <span data-si="0.001 m" title="0.001 m">0.001 m</span> per original unit)'
    ) in report
    assert (
        '<span data-si="3" title="3">3</span> x <span data-si="2" title="2">2</span> x '
        '<span data-si="1" title="1">1</span> voxels'
    ) in report
    assert "<code>input/part.stl</code>" in report


def test_wall_not_found_and_unknown_grid_shape(tmp_path: Path) -> None:
    record = _record(wall_m=None, grid={"shape": "bad"}, timings={})
    report = render_project_file(_save(tmp_path, [record]))
    assert "Thinnest wall</th><td>not found</td>" in report
    assert "unknown voxels" in report
    assert "Timings</th><td>none recorded</td>" in report
    assert "Results file</th><td>none</td>" in report


def test_missing_results_file_is_reported_as_not_available(tmp_path: Path) -> None:
    path = _save(
        tmp_path,
        [_record(results_file="results/r.npz")],
        extra_files={"results/r.npz": b"data"},
    )
    loaded = load_project(path)
    stripped = LoadedProject(
        project=loaded.project,
        provenance=loaded.provenance,
        files={k: v for k, v in loaded.files.items() if k != "results/r.npz"},
    )
    report = render_html(stripped, project_sha256="0" * 64)
    assert "SHA-256 <code>" not in report.split("Results file")[1].split("</table>")[0]
    assert "not available" in report
    assert "<code>results/r.npz</code>" in report


def test_missing_file_gives_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        render_project_file(tmp_path / "nope.mrcast")


def test_generator_version_unknown_when_package_metadata_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from importlib import metadata

    def _missing(_name: str) -> str:
        raise metadata.PackageNotFoundError

    monkeypatch.setattr("mrfoundry.report.html.metadata.version", _missing)
    report = render_project_file(_save(tmp_path, []))
    assert "Report generator (mrf-report)</th><td>unknown</td>" in report
