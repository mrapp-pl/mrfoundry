"""Tests of tools/report_number_audit.py on reports of small projects built here.

The projects are an STL block and a STEP plate written in the test, imported and analyzed
with the ``mrf`` CLI, as a user would. No customer file is used.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "report_number_audit.py"

BLOCK_EXTENTS_MM = (40.0, 30.0, 20.0)
"""Edges of the STL block. Test geometry, not a physical constant."""


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("report_number_audit", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _mrf(*argv: str) -> None:
    from mrfoundry.app.cli import main

    assert main(list(argv)) == 0


@pytest.fixture(scope="module")
def block_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    import trimesh

    directory = tmp_path_factory.mktemp("block")
    stl = directory / "block.stl"
    trimesh.creation.box(extents=BLOCK_EXTENTS_MM).export(stl)
    project = directory / "block.mrcast"
    _mrf("import", str(stl), "--unit", "mm", "-o", str(project))
    _mrf("set-mold", str(project), "--top", "+z", "--parting-height", "0")
    _mrf("analyze", str(project))
    return project


@pytest.fixture(scope="module")
def step_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from mrfoundry.cad import make_t0_solid, write_step
    from mrfoundry.core.units import mm_to_m
    from mrfoundry.geometry import t0

    directory = tmp_path_factory.mktemp("step")
    step = directory / "plate.step"
    write_step(make_t0_solid(t0.plate(mm_to_m(20.0), mm_to_m(100.0), mm_to_m(60.0))), step)
    project = directory / "plate.mrcast"
    _mrf("import", str(step), "-o", str(project))
    _mrf("analyze", str(project))
    # A second analysis with a given thinnest wall: an input, not a method result.
    _mrf("analyze", str(project), "--thinnest-wall-mm", "20")
    return project


@pytest.fixture(scope="module")
def t_junction_report(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The HTML report of a STEP T junction, written by ``mrf report`` (default analysis)."""
    from mrfoundry.cad import make_t0_solid, write_step
    from mrfoundry.core.units import mm_to_m
    from mrfoundry.geometry import t0

    directory = tmp_path_factory.mktemp("t_junction")
    step = directory / "t_junction.step"
    solid = t0.t_junction(mm_to_m(20.0), mm_to_m(100.0), mm_to_m(60.0), mm_to_m(80.0))
    write_step(make_t0_solid(solid), step)
    project = directory / "t_junction.mrcast"
    report = directory / "t_junction.html"
    _mrf("import", str(step), "-o", str(project))
    _mrf("analyze", str(project))
    _mrf("report", str(project), "-o", str(report))
    return report


def _audit(project: Path) -> list[Any]:
    return list(tool.audit_html(tool.read_report(project)))


def _by_context(numbers: list[Any], section_prefix: str, context: str) -> list[Any]:
    return [n for n in numbers if n.section.startswith(section_prefix) and n.context == context]


# --- the STL block ----------------------------------------------------------------------


def test_every_number_gets_one_of_the_four_classes(block_project: Path) -> None:
    numbers = _audit(block_project)
    assert numbers
    assert {n.number_class for n in numbers} <= {"a", "b", "c", "d"}
    assert sum(tool.summary(numbers).values()) == len(numbers)
    assert [n.index for n in numbers] == list(range(1, len(numbers) + 1))


def test_method_results_with_a_source_row_are_class_b(block_project: Path) -> None:
    numbers = _audit(block_project)
    largest = _by_context(numbers, "Analysis 1", "Largest distance")
    modulus = _by_context(numbers, "Analysis 1", "Solidification modulus")
    # Half of the 20 mm height, and the value at a voxel center: half a voxel of 0.2941 mm less.
    assert [(n.number_class, n.text) for n in largest] == [("b", "10"), ("b", "9.85294")]
    assert [n.number_class for n in modulus] == ["b"]
    # Without a key in SOURCE_KEYS the report records TODO(source); with one, the key.
    from mrfoundry.report.html import SOURCE_KEYS

    for found in (*largest, modulus[0]):
        keys = [key for key in SOURCE_KEYS.values() if key in found.detail]
        assert keys or "TODO(source)" in found.detail


def test_estimated_wall_and_its_uncertainty_are_own_method_results(block_project: Path) -> None:
    numbers = _audit(block_project)
    wall = _by_context(numbers, "Analysis 1", "Thinnest wall")
    # Value ± uncertainty, then the voxels across: all data-si in the row of the estimate,
    # so the voxel count (the estimate over the spacing) shares the row's own-method source.
    assert [n.number_class for n in wall] == ["b", "b", "b"]
    assert wall[0].detail.startswith("Thinnest wall, analysis 1:")
    assert wall[1].detail.startswith("Thinnest wall uncertainty, analysis 1:")
    assert wall[2].detail.startswith("Thinnest wall, analysis 1:")
    assert all("Our own method" in n.detail for n in wall)


def test_converted_values_without_a_source_row_are_class_a(block_project: Path) -> None:
    numbers = _audit(block_project)
    for context in ("Voxel spacing (x, y, z)", "Modulus volume V", "Modulus cooling area A"):
        found = _by_context(numbers, "Analysis 1", context)
        assert found
        assert {n.number_class for n in found} == {"a"}
        assert all(n.detail.startswith("data-si ") for n in found)
    plane = _by_context(numbers, "Model import", "Parting plane")
    assert [(n.number_class, n.text) for n in plane] == [("a", "0")]


def test_hashes_timestamps_and_versions_are_identifiers(block_project: Path) -> None:
    numbers = _audit(block_project)
    hashes = [n for n in numbers if len(n.text) == 64]
    assert hashes
    assert {n.number_class for n in hashes} == {"c"}
    created = _by_context(numbers, "Project", "Created")
    assert [n.detail for n in created] == ["timestamp"]
    versions = [n for n in numbers if n.section == tool.VERSIONS_SECTION]
    assert versions
    assert {n.number_class for n in versions} == {"c"}


def test_counts_of_the_project_section_carry_data_si(block_project: Path) -> None:
    numbers = _audit(block_project)
    for context in ("Stored analyses", "Warnings in all analyses"):
        found = _by_context(numbers, "Project", context)
        assert [(n.number_class, n.detail) for n in found] == [("a", f"data-si {found[0].text}")]


def test_grid_shape_timings_and_provenance_carry_data_si(block_project: Path) -> None:
    numbers = _audit(block_project)
    grid = _by_context(numbers, "Analysis 1", "Grid")
    assert len(grid) == 3
    assert {n.number_class for n in grid} == {"a"}
    assert {n.number_class for n in _by_context(numbers, "Analysis 1", "Timings")} == {"a"}
    # The grid provenance is a table of named values (#544): the stored spacing is exact.
    spacing = _by_context(numbers, "Analysis 1", "spacing_m")
    assert spacing
    assert all(n.number_class == "a" and n.detail == f"data-si {n.text} m" for n in spacing)
    analysis = [n for n in numbers if n.section.startswith("Analysis 1")]
    assert [n for n in analysis if n.number_class == "d"] == []


def test_attribute_values_are_not_shown_numbers(block_project: Path) -> None:
    report = tool.read_report(block_project)
    numbers = tool.audit_html(report)
    # The data-si value has many digits; in the spacing row (the grid provenance shows the
    # stored spacing exactly) only the converted value is shown.
    assert 'data-si="0.0033333333333333335 m"' in report
    shown = {n.text for n in numbers if n.context == "Voxel spacing (x, y, z)"}
    assert "0.0033333333333333335" not in shown
    assert "0.294118" in shown


def test_a_rendered_html_file_gives_the_same_result(block_project: Path, tmp_path: Path) -> None:
    from mrfoundry.report import render_project_file

    html_file = tmp_path / "report.html"
    html_file.write_text(render_project_file(block_project), encoding="utf-8")
    from_html = tool.audit_html(tool.read_report(html_file))
    from_project = tool.audit_html(tool.read_report(block_project))
    assert [n.number_class for n in from_html] == [n.number_class for n in from_project]


# --- the STEP plate ---------------------------------------------------------------------


def test_step_project_with_a_given_wall(step_project: Path) -> None:
    numbers = _audit(step_project)
    estimated = _by_context(numbers, "Analysis 1", "Thinnest wall")
    given = _by_context(numbers, "Analysis 2", "Thinnest wall")
    assert [n.number_class for n in estimated][:2] == ["b", "b"]
    # A given wall is an input: no source row, so a converted value (class a).
    assert given
    assert given[0].number_class == "a"
    rows = tool.source_rows(tool.read_report(step_project))
    assert (1, "Thinnest wall") in rows
    assert (2, "Thinnest wall") not in rows
    assert (2, "Largest distance") in rows
    cad = _by_context(numbers, "Model import", "CAD solid")
    assert cad
    assert {n.number_class for n in cad} == {"c"}


def test_step_t_junction_has_no_unclassified_project_or_import_number(
    t_junction_report: Path,
) -> None:
    numbers = _audit(t_junction_report)
    for section in ("Project", "Model import"):
        found = [n for n in numbers if n.section == section]
        assert found
        assert [(n.text, n.context) for n in found if n.number_class == "d"] == [], section
    # The import step parameters are still shown, now with their exact value in data-si.
    report = t_junction_report.read_text(encoding="utf-8")
    # A number can be there twice: 16 is also the version of a method.
    shown = {(n.text, n.detail) for n in numbers if n.section == "Model import"}
    for key, si in (("vertex_count", "16"), ("triangle_count", "28"), ("extent_x_m", "0.1 m")):
        assert f'{key}=<span data-si="{si}" title="{si}">{si}</span>' in report, key
        assert (si.split()[0], f"data-si {si}") in shown
    contexts = {n.context for n in numbers if n.section == "Model import"}
    for key in ("scale_to_m", "vertex_count", "triangle_count", "extent_x_m"):
        assert f"import, parameter {key}" in contexts, key


# --- hand-written HTML: edge cases of the extraction ------------------------------------


def _texts(html: str) -> list[tuple[str, str]]:
    return [(n.text, n.number_class) for n in tool.audit_html(html)]


def test_numbers_inside_words_are_not_numbers() -> None:
    html = (
        "<table><tr><th>File results/distance_field_001.npz SHA-256</th>"
        "<td>24 cm3, mrf-app, x64, step2</td></tr></table>"
    )
    assert _texts(html) == [("24", "d")]


def test_style_and_attributes_are_skipped() -> None:
    html = '<style>body{margin:2rem 1 2}</style><p title="7" data-si="8 m">nothing</p>'
    assert _texts(html) == []


def test_signs_exponents_and_ranges() -> None:
    html = (
        "<h2>X</h2><ul><li><strong>w</strong>: m<br>"
        '<span class="note">value -0.5 m; valid range [-inf, 2.5e-05] m</span></li></ul>'
    )
    numbers = tool.audit_html(html)
    assert [(n.text, n.number_class, n.context) for n in numbers] == [
        ("-0.5", "d", "warning item"),
        ("2.5e-05", "d", "warning item"),
    ]


def test_a_count_in_a_heading_is_unclassified_a_numbering_is_an_identifier() -> None:
    html = '<h2 id="analysis-3">Analysis 3: x</h2><h3>Warnings (2)</h3>'
    numbers = tool.audit_html(html)
    assert [(n.text, n.number_class, n.section) for n in numbers] == [
        ("3", "c", "Analysis 3: x"),
        ("2", "d", "Analysis 3: x"),
    ]


def test_a_data_si_value_maps_to_its_source_row_by_analysis_and_quantity() -> None:
    sources = (
        f"<h2>{tool.SOURCES_SECTION}</h2><table>"
        "<tr><th>Analysis</th><th>Quantity</th><th>S</th><th>M</th><th>R</th></tr>"
        "<tr><td>2</td><td>Largest distance</td><td><code>Key2001</code></td>"
        "<td>m v1</td><td>none recorded</td></tr></table>"
    )
    value = '<tr><th>Largest distance</th><td><span data-si="0.01 m">10 mm</span></td></tr>'
    html = (
        f'<h2 id="analysis-1">Analysis 1: m</h2><table>{value}</table>'
        f'<h2 id="analysis-2">Analysis 2: m</h2><table>{value}</table>{sources}'
    )
    shown = [n for n in tool.audit_html(html) if n.text == "10"]
    assert [n.number_class for n in shown] == ["a", "b"]
    assert "Key2001" in shown[1].detail


# --- bibliography and command line ------------------------------------------------------


def test_bibliography_counts_the_entries(tmp_path: Path) -> None:
    from mrfoundry.core.bibtex import load_bibtex_keys
    from mrfoundry.report.html import SOURCE_KEYS

    bib = tmp_path / "refs.bib"
    bib.write_text("@book{Example2001,\n  title = {T},\n}\n", encoding="utf-8")
    assert tool.bibliography(bib).refs_bib_entries == 1
    real = tool.bibliography()
    assert real.refs_bib == "docs/theory/refs.bib"
    assert real.refs_bib_entries == len(load_bibtex_keys(tool.REFS_BIB))
    assert real.report_source_keys == len(SOURCE_KEYS)


def test_main_writes_json_and_markdown(block_project: Path, tmp_path: Path) -> None:
    out_json = tmp_path / "audit.json"
    out_md = tmp_path / "audit.md"
    code = tool.main([str(block_project), "--json", str(out_json), "--markdown", str(out_md)])
    assert code == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert set(payload) == {"classes", "summary", "numbers", "bibliography"}
    assert sum(payload["summary"].values()) == len(payload["numbers"])
    markdown = out_md.read_text(encoding="utf-8")
    assert "| # | Number | Class | Section | Context | Detail |" in markdown
    assert markdown.count("\n| ") >= len(payload["numbers"])


def test_main_prints_markdown_without_outputs(
    block_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main([str(block_project)]) == 0
    assert "| a | measured (data-si) |" in capsys.readouterr().out


def test_main_fails_on_a_missing_or_invalid_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main([str(tmp_path / "missing.mrcast")]) == 1
    broken = tmp_path / "broken.mrcast"
    broken.write_bytes(b"not a zip")
    assert tool.main([str(broken)]) == 1
    assert "cannot read" in capsys.readouterr().err


def _refuse_to_read(path: Path) -> str:
    raise AssertionError(f"the report {path} was read before the outputs were checked")


@pytest.mark.parametrize("option", ["--json", "--markdown"])
@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("missing_folder", "does not exist"),
        ("parent_is_a_file", "is not a directory"),
        ("output_is_a_directory", "is a directory, not a file"),
    ],
)
def test_main_refuses_an_unwritable_output_before_reading_the_report(
    option: str,
    case: str,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    a_file = tmp_path / "a_file.txt"
    a_file.write_text("x", encoding="utf-8")
    out = {
        "missing_folder": tmp_path / "nodir" / "out",
        "parent_is_a_file": a_file / "out",
        "output_is_a_directory": tmp_path,
    }[case]
    good = tmp_path / "good.out"
    other = "--markdown" if option == "--json" else "--json"
    monkeypatch.setattr(tool, "read_report", _refuse_to_read)
    with pytest.raises(SystemExit) as exit_info:
        tool.main([str(tmp_path / "plate.mrcast"), option, str(out), other, str(good)])
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert f"argument {option}:" in err
    assert message in err
    assert "Traceback" not in err
    assert not good.exists()


TINY_REPORT = "<html><body><p>12</p></body></html>"
"""A report with one number: enough to reach the writing of the outputs."""


def _no_space_left(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("option", ["--json", "--markdown"])
def test_main_reports_an_output_it_cannot_write_in_one_line(
    option: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = tmp_path / "report.html"
    report.write_text(TINY_REPORT, encoding="utf-8")
    out = tmp_path / "out.txt"
    monkeypatch.setattr(Path, "write_text", _no_space_left)
    assert tool.main([str(report), option, str(out)]) == 1
    captured = capsys.readouterr()
    assert captured.err == (f"report_number_audit: cannot write {out}: No space left on device\n")
    assert captured.out == ""


def test_main_reports_a_standard_output_it_cannot_write_in_one_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = tmp_path / "report.html"
    report.write_text(TINY_REPORT, encoding="utf-8")

    class FullStdout:
        def write(self, text: str) -> int:
            raise OSError(28, "No space left on device")

        def flush(self) -> None:
            pass

    monkeypatch.setattr(sys, "stdout", FullStdout())
    assert tool.main([str(report)]) == 1
    assert capsys.readouterr().err == (
        "report_number_audit: cannot write <stdout>: No space left on device\n"
    )


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full")
@pytest.mark.parametrize("to_stdout", [False, True])
def test_a_full_device_ends_without_a_traceback(tmp_path: Path, to_stdout: bool) -> None:
    report = tmp_path / "report.html"
    report.write_text(TINY_REPORT, encoding="utf-8")
    command = [sys.executable, str(TOOL), str(report)]
    if to_stdout:
        with Path("/dev/full").open("w", encoding="utf-8") as full:
            result = subprocess.run(
                command, stdout=full, stderr=subprocess.PIPE, text=True, timeout=120
            )
    else:
        command += ["--markdown", "/dev/full"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    target = "<stdout>" if to_stdout else "/dev/full"
    assert result.returncode == 1
    assert result.stderr == f"report_number_audit: cannot write {target}: No space left on device\n"


def test_names_file_names_and_json_versions_are_identifiers() -> None:
    html = (
        "<title>Part 2024 (3)</title><h1>Part 2024 (3)</h1>"
        "<table><tr><th>Project name</th><td>Part 2024</td></tr></table>"
        "<table><tr><td>import</td><td>t</td><td>source_file='cast 2.stl', n=5</td></tr></table>"
        '<pre>{"generator": {"version": "7"}, "inside_cells": 12}</pre>'
    )
    assert _texts(html) == [
        ("2024", "c"),
        ("3", "c"),
        ("2024", "c"),
        ("3", "c"),
        ("2024", "c"),
        ("2", "c"),
        ("5", "d"),
        ("7", "c"),
        ("12", "d"),
    ]


def test_a_data_si_value_after_a_parameter_names_the_parameter() -> None:
    row = (
        "<h2>Model import</h2><table><tr><td>import</td><td>t</td><td>"
        'vertex_count=<span data-si="16" title="16">16</span>, '
        'note=x <span data-si="0.1 m" title="0.1 m">0.1 m</span></td></tr></table>'
    )
    numbers = tool.audit_html(row)
    assert [(n.text, n.number_class, n.context) for n in numbers] == [
        ("16", "a", "import, parameter vertex_count"),
        ("0.1", "a", "t"),
    ]


def test_digits_after_a_hyphen_or_before_letters_are_part_of_a_word() -> None:
    html = "<table><tr><th>X</th><td>rev-2, 10-20, 10mm, 2.0rc1, 7</td></tr></table>"
    assert _texts(html) == [("10", "d"), ("7", "d")]


def test_the_build_identity_is_an_identifier(tmp_path: Path) -> None:
    """The recorded commit and app version are identifiers, not unclassified numbers.

    The commit is all digits here, the worst case: a real commit mixes digits and letters.
    """
    from datetime import UTC, datetime

    from mrfoundry.project import Project, Provenance, save_project
    from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY

    now = datetime(2026, 1, 2, tzinfo=UTC)
    commit = "1234567890" * 4
    provenance = Provenance(
        tool_versions={BUILD_COMMIT_KEY: f"{commit} (modified)", APP_VERSION_KEY: "1.2.3"}
    )
    path = tmp_path / "p.mrcast"
    save_project(
        Project(name="P", created_at=now, modified_at=now), path, {}, provenance=provenance
    )
    numbers = _audit(path)
    build = [n for n in numbers if n.context in ("Build commit", "App version (mrf-app)")]
    assert [(n.text, n.number_class) for n in build] == [(commit, "c"), ("1.2.3", "c")]


def test_the_build_identity_of_a_real_import_is_not_unclassified(block_project: Path) -> None:
    numbers = _audit(block_project)
    build = [n for n in numbers if n.context in ("Build commit", "App version (mrf-app)")]
    assert [n.context for n in build if n.context == "App version (mrf-app)"]
    assert all(n.number_class == "c" for n in build)


# --- the mold top direction -------------------------------------------------------------


def test_the_mold_top_unit_vector_is_an_identifier(block_project: Path) -> None:
    numbers = _by_context(_audit(block_project), "Model import", "Mold top direction")
    assert [(n.text, n.number_class) for n in numbers] == [("0", "c"), ("0", "c"), ("1", "c")]
    assert all("direction in model coordinates" in n.detail for n in numbers)


def test_only_the_unit_vector_of_the_mold_top_row_is_an_identifier() -> None:
    html = (
        "<h2>Model import</h2><table>"
        "<tr><th>Mold top direction</th>"
        "<td>+z axis, unit vector (0, 0, 1) in model coordinates, 7 more</td></tr>"
        "<tr><th>Mold top direction</th><td>tilted 5, unit vector (0.6, 0, 0.8)</td></tr>"
        "<tr><th>Parting plane</th><td>unit vector (0, 0, 1)</td></tr>"
        "</table>"
    )
    assert _texts(html) == [
        ("0", "c"),
        ("0", "c"),
        ("1", "c"),
        ("7", "d"),
        ("5", "d"),
        ("0.6", "c"),
        ("0", "c"),
        ("0.8", "c"),
        ("0", "d"),
        ("0", "d"),
        ("1", "d"),
    ]
