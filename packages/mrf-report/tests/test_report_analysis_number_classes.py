"""Numbers of the analysis section carry ``data-si`` or an identifier class (#544).

The analysis record below is the one a STEP import of a T junction (``mrf import``, then
``mrf analyze`` with its defaults) stored, with two of its four grid passes, so the test
needs no CAD reader or mesh code. The report is classified with
``tools/report_number_audit.py``: no number of the analysis section may stay unclassified
(class d), and every stored number must still be shown, in the HTML and in print.
"""

import hashlib
import importlib.util
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    ModulusRecord,
    Project,
    load_project,
    save_project,
)
from mrfoundry.report import render_html

AUDIT_TOOL = Path(__file__).resolve().parents[3] / "tools" / "report_number_audit.py"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
MODEL_PATH = "input/t_junction.step"
SECTION = "Analysis 1: mrfoundry.analysis.distance_field"
SPACING_M = 0.0035714285714285718

# Test data: the values one run stored (see the module docstring), not physical constants.
FILL_CHECK: dict[str, Any] = {
    "mesh_volume_m3": 0.00036000000000000024,
    "resolved": True,
    "sections_resolved": True,
    "thin_section_fraction": 0.0,
    "thin_section_m": 0.014285714285714287,
    "thin_section_target_m": None,
    "unresolved_gap_fraction": 0.0,
    "unresolved_surface_fraction": 0.0,
    "volume_deviation": 0.0629251700680269,
    "voxel_volume_m3": 0.00038265306122448994,
}
GRID: dict[str, Any] = {
    "alignment": {"bounding_box": True, "kind": "bounding_box", "planes": []},
    "generation": {
        "estimate_passes": [
            {
                "change_voxels": None,
                "fill_check": {**FILL_CHECK, "thin_section_m": 0.05},
                "hidden_thickness_m": None,
                "selected": False,
                "shape": [10, 10, 10],
                "spacing_m": 0.0125,
                "thinnest_wall_m": 0.02500000037252903,
            },
            {
                "change_voxels": 0.3999997675418853,
                "fill_check": FILL_CHECK,
                "hidden_thickness_m": None,
                "selected": True,
                "shape": [30, 30, 30],
                "spacing_m": SPACING_M,
                "thinnest_wall_m": 0.02142857201397419,
            },
        ],
        "estimate_stable": True,
        "fill_check": FILL_CHECK,
        "max_cells": 100000000,
        "min_voxels_across_wall": 4.0,
        "requested_spacing_m": [0.003600000283122062] * 3,
        "spacing_mode": "auto",
        "thinnest_wall_m": 0.02142857201397419,
        "thinnest_wall_source": "estimated",
        "thinnest_wall_uncertainty_m": 0.0071428571428571435,
        "voxels_across_thinnest_wall": 6.000000163912772,
        "warnings": [],
    },
    "generator": {
        "name": "mrfoundry.mesh.voxel_center_material_count",
        "package": "mrf-mesh",
        "package_version": "0.0.0",
        "version": "7",
    },
    "inside_cells": 8400,
    "kind": "voxel_grid",
    "mask_sha256": "72ef2c03cee535299eccfe33c5f7ae79ee3519dadd9041a4b69d7c5298e3dcea",
    "origin_m": [-0.053571428571428575, -0.0035714285714285718, -0.0035714285714285718],
    "padding_voxels": 1,
    "shape": [30, 30, 30],
    "spacing_m": [SPACING_M] * 3,
}
TIMINGS_S = {
    "model_import": 0.014334515999991027,
    "grid_generation": 0.22599908400000857,
    "distance_field": 0.03788704699999812,
    "modulus": 0.012650492000005897,
    "results_file": 0.0006355490000089503,
}
# SI unit of every numeric grid key above ("" for unit 1).
EXPECTED_UNITS = {
    "mesh_volume_m3": "m3",
    "voxel_volume_m3": "m3",
    "thin_section_m": "m",
    "thinnest_wall_m": "m",
    "thinnest_wall_uncertainty_m": "m",
    "spacing_m": "m",
    "requested_spacing_m": "m",
    "origin_m": "m",
    "thin_section_fraction": "",
    "unresolved_gap_fraction": "",
    "unresolved_surface_fraction": "",
    "volume_deviation": "",
    "change_voxels": "",
    "max_cells": "",
    "inside_cells": "",
    "padding_voxels": "",
    "min_voxels_across_wall": "",
    "voxels_across_thinnest_wall": "",
    "shape": "",
}


def _load_audit_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("report_number_audit", AUDIT_TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


audit = _load_audit_tool()


def _record(grid: dict[str, Any] = GRID) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=MODEL_PATH, sha256=MODEL_SHA, source_unit="mm", scale_to_m=0.001
        ),
        grid=grid,
        spacing_m=(SPACING_M, SPACING_M, SPACING_M),
        max_distance_m=0.014285714365541935,
        thinnest_wall_m=0.02142857201397419,
        thinnest_wall_source="estimated",
        thinnest_wall_uncertainty_m=0.0071428571428571435,
        voxels_across_thinnest_wall=6.000000163912772,
        min_voxels_across_wall=4.0,
        timings_s=TIMINGS_S,
        warnings=[],
        modulus=ModulusRecord(
            method="mrfoundry.analysis.modulus.region_volume_over_cooling_area",
            version="2",
            region="whole_casting",
            modulus_m=0.008107056381876004,
            volume_m3=0.00038265306122448994,
            cooling_area_m2=0.047199999999992914,
            contact_area_m2=0.0,
            unattributed_area_m2=0.0,
            reference_volume_m3=0.00036000000000000024,
        ),
    )


def _report(tmp_path: Path, *, grid: dict[str, Any] = GRID, for_print: bool = False) -> str:
    project = Project(
        name="T junction",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[_record(grid)],
    )
    path = tmp_path / "t_junction.mrcast"
    save_project(project, path, {MODEL_PATH: MODEL_BYTES})
    return render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)


def _leaves(value: object, key: str = "") -> list[tuple[str, int | float]]:
    """Every stored number ``(key, value)`` of a JSON value (bools are not numbers)."""
    if isinstance(value, dict):
        return [leaf for k, v in value.items() for leaf in _leaves(v, k)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in _leaves(item, key)]
    if isinstance(value, int | float) and not isinstance(value, bool):
        return [(key, value)]
    return []


def _data_si(value: float, unit: str) -> str:
    si = f"{value!r} {unit}" if unit else repr(value)
    return f'data-si="{si}"'


def test_no_unclassified_number_in_the_analysis_section(tmp_path: Path) -> None:
    numbers = [n for n in audit.audit_html(_report(tmp_path)) if n.section == SECTION]
    assert len(numbers) > 100  # the grid provenance is in the section
    assert [(n.text, n.context) for n in numbers if n.number_class == "d"] == []


def test_every_grid_number_is_shown_with_the_unit_of_its_key(tmp_path: Path) -> None:
    report = _report(tmp_path)
    leaves = _leaves(GRID)
    assert {key for key, _ in leaves} == set(EXPECTED_UNITS)
    for key, value in leaves:
        assert _data_si(value, EXPECTED_UNITS[key]) in report, key


def test_the_grid_provenance_is_a_table_of_named_values(tmp_path: Path) -> None:
    report = _report(tmp_path)
    assert "<pre>" not in report
    block = report.split("<summary>Grid provenance (stored, SI)</summary>")[1]
    block = block.split("</details>")[0]
    assert "<th>generation.estimate_passes[1].fill_check.mesh_volume_m3</th><td><span " in block
    assert "<th>generator.version</th><td>7</td>" in block
    assert "<th>generation.thinnest_wall_source</th><td>estimated</td>" in block
    assert "<th>generation.estimate_passes[0].change_voxels</th><td>null</td>" in block
    assert "<th>alignment.planes</th><td>[]</td>" in block
    assert "<th>alignment.bounding_box</th><td>true</td>" in block
    shape = '<span data-si="30" title="30">30</span>'
    assert f"<th>shape</th><td>[{shape}, {shape}, {shape}]</td>" in block


def test_timings_and_the_grid_line_keep_their_text(tmp_path: Path) -> None:
    report = _report(tmp_path)
    for stage, seconds in TIMINGS_S.items():
        si = f"{seconds!r} s"
        assert f'{stage} <span data-si="{si}" title="{si}">{seconds:.3f} s</span>' in report
    shape = '<span data-si="30" title="30">30</span>'
    assert f"<th>Grid</th><td>{shape} x {shape} x {shape} voxels</td>" in report
    assert "(scale to meters <span data-si=" in report
    assert 'data-si="6.000000163912772" title="6.000000163912772">6</span> voxels across)' in report
    assert re.search(r"Voxels required across the wall</th><td><span [^>]*>4</span>", report)


def test_print_shows_every_number(tmp_path: Path) -> None:
    report = _report(tmp_path, for_print=True)
    assert "data-si" not in report
    assert "<h4>Grid provenance (stored, SI)</h4><table" in report
    for key, value in _leaves(GRID):
        unit = EXPECTED_UNITS[key]
        assert (f"{value!r} {unit}" if unit else repr(value)) in report, key
    for stage, seconds in TIMINGS_S.items():
        assert f"{stage} {seconds:.3f} s ({seconds!r} s)" in report


def test_a_grid_warning_value_takes_the_unit_of_its_quantity(tmp_path: Path) -> None:
    warnings = [
        {"code": "c", "quantity": "hidden_section_thickness_m", "value": 0.0125, "message": "m"},
        {"code": "c", "quantity": "voxel_volume_deviation", "value": 0.25, "message": "m"},
    ]
    grid = {**GRID, "generation": {**GRID["generation"], "warnings": warnings}}
    report = _report(tmp_path, grid=grid)
    assert '<th>generation.warnings[0].value</th><td><span data-si="0.0125 m"' in report
    assert '<th>generation.warnings[1].value</th><td><span data-si="0.25"' in report


def test_a_number_under_an_unknown_key_gets_no_unit(tmp_path: Path) -> None:
    report = _report(tmp_path, grid={**GRID, "new_setting": 2.5})
    # Shown as stored; the audit then still counts it as unclassified instead of a unit
    # being guessed for it.
    assert "<th>new_setting</th><td>2.5</td>" in report
    numbers = [n for n in audit.audit_html(report) if n.section == SECTION]
    assert [(n.text, n.context) for n in numbers if n.number_class == "d"] == [
        ("2.5", "new_setting")
    ]


def test_no_unclassified_number_in_the_whole_report(tmp_path: Path) -> None:
    # The Assumptions row "Voxels required across the wall" was the last class-d number (#550).
    numbers = audit.audit_html(_report(tmp_path))
    assert [(n.section, n.text, n.context) for n in numbers if n.number_class == "d"] == []


def test_the_assumptions_row_of_the_required_voxels_has_its_exact_value(tmp_path: Path) -> None:
    span = '<span data-si="4.0" title="4.0">4</span>'
    row = f"<td>Voxels required across the wall</td><td>{span}</td>"
    assert row in _report(tmp_path).split("<h2>Assumptions</h2>")[1]
    printed = _report(tmp_path, for_print=True).split("<h2>Assumptions</h2>")[1]
    assert "<td>Voxels required across the wall</td><td>4 (4.0)</td>" in printed


# The empty key as its row label shows it: "" (HTML-escaped).
EMPTY = "&quot;&quot;"


def _grid_rows(report: str) -> list[str]:
    block = report.split("<summary>Grid provenance (stored, SI)</summary>")[1]
    return re.findall(r"<tr>(.*?)</tr>", block.split("</details>")[0])


def test_an_empty_object_under_an_empty_key_has_a_row(tmp_path: Path) -> None:
    # #1177: the empty key was taken for the top level, so its empty object had no row.
    assert _grid_rows(_report(tmp_path, grid={"": {}})) == [f"<th>{EMPTY}</th><td>{{}}</td>"]
    one = '<span data-si="1" title="1">1</span>'
    assert _grid_rows(_report(tmp_path, grid={"": {}, "shape": [1]})) == [
        f"<th>{EMPTY}</th><td>{{}}</td>",
        f"<th>shape</th><td>[{one}]</td>",
    ]


def test_a_value_under_an_empty_key_is_not_labeled_as_a_top_level_value(tmp_path: Path) -> None:
    # #1177: {"": {"shape": ...}} was labeled "shape", the same as the top-level shape.
    report = _report(tmp_path, grid={"shape": [30], "": {"shape": [1], "": 2.5}, "a": {"": 3}})
    one = '<span data-si="1" title="1">1</span>'
    thirty = '<span data-si="30" title="30">30</span>'
    assert _grid_rows(report) == [
        f"<th>{EMPTY}.{EMPTY}</th><td>2.5</td>",
        f"<th>{EMPTY}.shape</th><td>[{one}]</td>",
        f"<th>a.{EMPTY}</th><td>3</td>",
        f"<th>shape</th><td>[{thirty}]</td>",
    ]


def test_a_key_with_a_quote_cannot_read_as_the_empty_key(tmp_path: Path) -> None:
    grid = {'""': 1.5, '"".x': 2.5, "": {"x": 3.5}, 'a.""': 4.5, "a": {"": 5.5}}
    report = _report(tmp_path, grid=grid)
    labels = [re.findall(r"<th>(.*?)</th>", row)[0] for row in _grid_rows(report)]
    assert len(labels) == len(set(labels)) == 5
    assert f"<th>a.{EMPTY}</th><td>5.5</td>" in _grid_rows(report)
    assert f"<th>{EMPTY}.x</th><td>3.5</td>" in _grid_rows(report)


def _grid_labels(report: str) -> list[str]:
    return [re.findall(r"<th>(.*?)</th>", row)[0] for row in _grid_rows(report)]


# A row label in the report quotes a key that holds a quote, a dot or a bracket (HTML-escaped).
NOTE = "A key in double quotes is one stored key, written as a JSON string"


def test_a_key_with_a_dot_cannot_read_as_a_nested_key(tmp_path: Path) -> None:
    # #1260: {"a.b": 1, "a": {"b": 2}} gave two rows labeled a.b.
    report = _report(tmp_path, grid={"a.b": 1.5, "a": {"b": 2.5}})
    assert _grid_rows(report) == [
        "<th>a.b</th><td>2.5</td>",
        "<th>&quot;a.b&quot;</th><td>1.5</td>",
    ]
    assert NOTE in report


def test_a_key_with_brackets_cannot_read_as_a_list_index(tmp_path: Path) -> None:
    # #1260: the key "a[0]" with an object in it read like the first item of the list a.
    grid = {"a[0]": {"b": 1.5}, "a": [{"b": 2.5}], "c]": {"[d": 3.5}}
    report = _report(tmp_path, grid=grid)
    assert _grid_rows(report) == [
        "<th>a[0].b</th><td>2.5</td>",
        "<th>&quot;a[0]&quot;.b</th><td>1.5</td>",
        "<th>&quot;c]&quot;.&quot;[d&quot;</th><td>3.5</td>",
    ]
    labels = _grid_labels(report)
    assert len(labels) == len(set(labels))


def test_dotted_paths_and_quoted_keys_give_distinct_labels(tmp_path: Path) -> None:
    grid = {
        "a.b.c": 1.5,
        "a.b": {"c": 2.5},
        "a": {"b.c": 3.5, "b": {"c": 4.5}},
        '"a.b"': 5.5,
    }
    labels = _grid_labels(_report(tmp_path, grid=grid))
    assert len(labels) == len(set(labels)) == 5


def test_ordinary_keys_are_not_quoted_and_get_no_note(tmp_path: Path) -> None:
    grid = {"shape": [30], "a": {"b_m": 0.5, "c": [{"d": 1.5}]}}
    report = _report(tmp_path, grid=grid)
    assert _grid_labels(report) == ["a.b_m", "a.c[0].d", "shape"]
    assert "&quot;" not in "".join(_grid_rows(report))
    assert NOTE not in report


def test_the_note_explains_the_empty_key_too(tmp_path: Path) -> None:
    assert NOTE in _report(tmp_path, grid={"": {}})


def test_keys_with_bidi_controls_keep_distinct_labels(tmp_path: Path) -> None:
    # Closing the scope of "x<RLO>" gave the label of the stored key "x<RLO><PDF>".
    rlo, pdf, rli, pdi = "\u202e", "\u202c", "\u2067", "\u2069"
    grid = {f"x{rlo}": 1.5, f"x{rlo}{pdf}": 2.5, f"x{rli}": 3.5, f"x{rli}{pdi}": 4.5}
    labels = _grid_labels(_report(tmp_path, grid=grid))
    assert labels == [
        "&quot;x\\u202e&quot;",
        "&quot;x\\u202e\\u202c&quot;",
        "&quot;x\\u2067&quot;",
        "&quot;x\\u2067\\u2069&quot;",
    ]


def test_an_escape_written_in_a_key_differs_from_an_escaped_control(tmp_path: Path) -> None:
    grid = {"x\u202e": 1.5, "x\\u202e": 2.5}
    labels = _grid_labels(_report(tmp_path, grid=grid))
    assert len(labels) == len(set(labels)) == 2
