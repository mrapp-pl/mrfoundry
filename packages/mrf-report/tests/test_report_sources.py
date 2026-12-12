"""The sources table never invents a source: keys exist in refs.bib, gaps are explicit."""

from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.core.bibtex import load_bibtex_keys
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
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
OWN = "Our own method, not taken from the literature"


def _project_file(
    tmp_path: Path, *, with_modulus: bool = True, warnings: tuple[AnalysisWarning, ...] = ()
) -> Path:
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
        thinnest_wall_uncertainty_m=0.008,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        warnings=list(warnings),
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
    # Largest distance and modulus have no recorded literature source.
    assert page.count(TODO) == 2
    assert "<th>Literature source</th><th>Method and validation</th>" in page
    assert "<td>mrfoundry.analysis.distance_field v2</td>" in page
    assert "<td>volume_over_area v1</td>" in page
    assert "none recorded" in page


def test_own_method_rows_are_not_a_missing_citation(tmp_path: Path) -> None:
    page = render_project_file(_project_file(tmp_path))
    assert page.count(OWN) == 2
    for quantity in ("Thinnest wall", "Thinnest wall uncertainty"):
        row = next(r for r in page.split("<tr>") if f"<td>{quantity}</td>" in r)
        assert OWN in row
        assert TODO not in row
        assert "mrfoundry.analysis.distance_field v2, thinnest wall estimated" in row
    assert "mrfoundry.mesh.resolution" in page


def test_no_modulus_row_without_a_modulus_record(tmp_path: Path) -> None:
    page = render_project_file(_project_file(tmp_path, with_modulus=False))
    assert page.count(TODO) == 1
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
    assert rows == [("Largest distance", "mrfoundry.analysis.distance_field@2", rows[0][2], False)]
    estimated = record.model_copy(
        update={"thinnest_wall_source": "estimated", "thinnest_wall_uncertainty_m": 0.008}
    )
    found = report_html._method_quantities(estimated)
    assert [method_id for _, method_id, _, _ in found] == [
        "mrfoundry.analysis.distance_field@2",
        "mrfoundry.analysis.distance_field@2:estimated",
        "mrfoundry.analysis.distance_field@2:estimated:uncertainty",
    ]
    assert [own for *_, own in found] == [False, True, True]


def test_a_wall_not_determined_has_no_sources_rows(tmp_path: Path) -> None:
    # An older record still stores an estimate and its uncertainty on a grid that misses part
    # of the solid. The analysis table reads "not determined", so the wall is no method result.
    lost = AnalysisWarning(
        code="out_of_range", message="x", quantity="unresolved_surface_fraction", value=0.5
    )
    page = render_project_file(_project_file(tmp_path, warnings=(lost,)))
    sources = page.split("<h2>Sources and validity")[1].split("<h2>")[0]
    assert "<td>Thinnest wall</td>" not in sources
    assert "<td>Thinnest wall uncertainty</td>" not in sources
    assert OWN not in sources
    assert sources.count(TODO) == 2  # largest distance and modulus stay
