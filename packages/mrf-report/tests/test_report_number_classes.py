"""Numbers of the Project and Model import sections carry ``data-si`` (#525).

The project is written here with the import step parameters a STEP import records (the keys
of ``mrfoundry.workflow.model_import``), so the test needs no CAD reader. The report is
classified with ``tools/report_number_audit.py``: no number of the two sections may stay
unclassified (class d), and every stored number must still be shown.
"""

import hashlib
import importlib.util
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.report import render_html

AUDIT_TOOL = Path(__file__).resolve().parents[3] / "tools" / "report_number_audit.py"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
MODEL_PATH = "input/t_junction.step"

# The parameters a STEP import of a T junction (flange 100 mm, web 60 mm, wall 20 mm, depth
# 80 mm) stored in a project built with ``mrf import``. Test data, not physical constants.
IMPORT_PARAMETERS: dict[str, str | int | float | bool | None] = {
    "source_file": "t_junction.step",
    "source_sha256": MODEL_SHA,
    "reader": "step",
    "requested_unit": None,
    "source_unit": "mm",
    "scale_to_m": 0.001,
    "reader_linear_deflection_m": 0.0001509970330838325,
    "reader_angular_deflection_rad": 0.5,
    "reader_relative_linear_deflection": 0.001,
    "reader_collapsed_triangles_removed": 0,
    "reader_touching_body_edges_separated": 0,
    "vertex_count": 16,
    "triangle_count": 28,
    "extent_x_m": 0.1,
    "extent_y_m": 0.08,
    "extent_z_m": 0.08,
    "warnings": "",
}
ANALYSIS_PARAMETERS: dict[str, str | int | float | bool | None] = {
    "analysis": "mrfoundry.analysis.distance_field",
    "analysis_version": "4",
    "input_model": MODEL_PATH,
    "requested_spacing_m": None,
    "given_thinnest_wall_m": 0.02,
    "store_field": True,
}
CHECKED_SECTIONS = ("Project", "Model import")


def _load_audit_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("report_number_audit", AUDIT_TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


audit = _load_audit_tool()


def _record(warnings: tuple[AnalysisWarning, ...] = ()) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=MODEL_PATH, sha256=MODEL_SHA, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=None,
        thinnest_wall_source=None,
        voxels_across_thinnest_wall=None,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=list(warnings),
    )


def _report(tmp_path: Path, *, for_print: bool = False) -> str:
    warning = AnalysisWarning(code="c", message="m")
    project = Project(
        name="T junction",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[_record(), _record((warning,))],
    )
    steps = [
        ProvenanceStep(name="import", timestamp=NOW, parameters=IMPORT_PARAMETERS),
        ProvenanceStep(name="analysis", timestamp=NOW, parameters=ANALYSIS_PARAMETERS),
    ]
    path = tmp_path / "t_junction.mrcast"
    save_project(project, path, {MODEL_PATH: MODEL_BYTES}, provenance=Provenance(steps=steps))
    return render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)


def _numbers(report: str, section: str) -> list[tuple[str, str, str]]:
    return [
        (n.text, n.number_class, n.context)
        for n in audit.audit_html(report)
        if n.section == section
    ]


def test_no_unclassified_number_in_the_project_and_import_sections(tmp_path: Path) -> None:
    report = _report(tmp_path)
    for section in CHECKED_SECTIONS:
        numbers = _numbers(report, section)
        assert numbers
        assert [n for n in numbers if n[1] == "d"] == [], section


def test_counts_of_the_project_section_keep_their_value(tmp_path: Path) -> None:
    numbers = _numbers(_report(tmp_path), "Project")
    assert ("2", "a", "Stored analyses") in numbers
    assert ("1", "a", "Warnings in all analyses") in numbers


def test_every_import_parameter_is_still_shown_with_its_unit(tmp_path: Path) -> None:
    report = _report(tmp_path)
    expected = {
        "reader_linear_deflection_m": "0.0001509970330838325 m",
        "reader_angular_deflection_rad": "0.5 rad",
        "reader_relative_linear_deflection": "0.001",
        "reader_collapsed_triangles_removed": "0",
        "reader_touching_body_edges_separated": "0",
        "vertex_count": "16",
        "triangle_count": "28",
        "extent_x_m": "0.1 m",
        "extent_y_m": "0.08 m",
        "extent_z_m": "0.08 m",
        "given_thinnest_wall_m": "0.02 m",
    }
    for key, si in expected.items():
        assert f'{key}=<span data-si="{si}" title="{si}">{si}</span>' in report, key
    # The stored import scale is a ratio, not a length: same unit text as the Model import table.
    assert (
        'scale_to_m=<span data-si="0.001 m" title="0.001 m">0.001 m</span> per original unit'
    ) in report
    # Text values, None and bools stay as stored.
    assert "source_file=&#x27;t_junction.step&#x27;" in report
    assert "requested_spacing_m=None" in report
    assert "store_field=True" in report
    assert "analysis_version=&#x27;4&#x27;" in report


def test_scale_to_meters_keeps_its_text(tmp_path: Path) -> None:
    report = _report(tmp_path)
    assert (
        '<th>Scale to meters</th><td><span data-si="0.001 m" title="0.001 m">0.001 m</span>'
        " per original unit</td>"
    ) in report


def test_print_shows_each_exact_value_once(tmp_path: Path) -> None:
    report = _report(tmp_path, for_print=True)
    assert "data-si" not in report
    assert "vertex_count=16, triangle_count=28, extent_x_m=0.1 m," in report
    assert re.search(r">Stored analyses</th><td>2</td>", report)
    assert ">Scale to meters</th><td>0.001 m per original unit</td>" in report
