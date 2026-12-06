"""The sources table never invents a source: keys exist in refs.bib, gaps are explicit."""

from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.core.bibtex import load_bibtex_keys
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    ModulusRecord,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import html as report_html
from mrfoundry.report import render_project_file

REFS_BIB = Path(__file__).resolve().parents[3] / "docs" / "theory" / "refs.bib"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TODO = "TODO(source): no source recorded"


def _project_file(tmp_path: Path, *, with_modulus: bool = True) -> Path:
    modulus = ModulusRecord(
        method="volume_over_area",
        version="1",
        modulus_m=0.01,
        volume_m3=1e-3,
        cooling_area_m2=0.1,
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        warnings=[],
        modulus=modulus if with_modulus else None,
    )
    project = Project(
        name="p",
        created_at=NOW,
        modified_at=NOW,
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        analyses=[record],
    )
    path = tmp_path / "p.mrcast"
    save_project(
        project, path, {"input/part.stl": b"solid x\nendsolid x\n"}, provenance=Provenance()
    )
    return path


def test_every_cited_source_key_exists_in_refs_bib() -> None:
    keys = load_bibtex_keys(REFS_BIB)
    assert set(report_html.SOURCE_KEYS.values()) <= keys


def test_missing_source_is_explicit_not_invented(tmp_path: Path) -> None:
    page = render_project_file(_project_file(tmp_path))
    assert page.count(TODO) == 3
    assert "volume_over_area v1" in page
    assert "<td>Largest distance</td>" in page
    assert "none recorded" in page


def test_no_modulus_row_without_a_modulus_record(tmp_path: Path) -> None:
    page = render_project_file(_project_file(tmp_path, with_modulus=False))
    assert page.count(TODO) == 2
    assert "<td>Solidification modulus</td>" not in page


def test_method_ids_are_stable_identifiers_and_given_wall_has_no_row() -> None:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        warnings=[],
    )
    rows = report_html._method_quantities(record)
    assert rows == [("Largest distance", "mrfoundry.analysis.distance_field@2", rows[0][2])]
    estimated = record.model_copy(update={"thinnest_wall_source": "estimated"})
    ids = [method_id for _, method_id, _ in report_html._method_quantities(estimated)]
    assert ids == [
        "mrfoundry.analysis.distance_field@2",
        "mrfoundry.analysis.distance_field@2:estimated",
    ]
