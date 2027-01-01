"""The report shows the stored solidification modulus and the thinnest-wall uncertainty."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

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
from mrfoundry.report import html, render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _report(
    tmp_path: Path,
    *,
    modulus: ModulusRecord | None = None,
    uncertainty_m: float | None = None,
    method: str = "volume_over_area",
    warnings: tuple[AnalysisWarning, ...] = (),
) -> str:
    if modulus is not None and method != modulus.method:
        modulus = modulus.model_copy(update={"method": method})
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
        thinnest_wall_uncertainty_m=uncertainty_m,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        modulus=modulus,
        warnings=list(warnings),
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    path = tmp_path / "p.mrcast"
    save_project(
        project, path, {"input/part.stl": b"solid x\nendsolid x\n"}, provenance=Provenance()
    )
    return render_project_file(path)


def _modulus(**changes: object) -> ModulusRecord:
    values: dict[str, object] = {
        "method": "volume_over_area",
        "version": "1",
        "modulus_m": 0.007,
        "volume_m3": 2.0e-4,
        "cooling_area_m2": 2.8e-2,
        "contact_area_m2": 1.0e-3,
        "unattributed_area_m2": 2.0e-3,
        "reference_volume_m3": 1.9e-4,
    }
    values.update(changes)
    return ModulusRecord(**values)  # type: ignore[arg-type]


def test_modulus_is_shown_as_stored(tmp_path: Path) -> None:
    report = _report(tmp_path, modulus=_modulus())
    assert (
        "<th>Solidification modulus</th>"
        '<td><span data-si="0.007 m" title="0.007 m">7 mm</span></td>'
    ) in report
    assert 'data-si="0.0002 m3" title="0.0002 m3">200 cm3</span>' in report
    assert 'data-si="0.028 m2" title="0.028 m2">280 cm2</span>' in report
    assert "volume_over_area v1, whole_casting" in report
    assert 'data-si="0.00019 m3" title="0.00019 m3">190 cm3</span>' in report
    assert "not computed (analysis stored before the modulus)" not in report


def test_undefined_modulus_and_missing_reference(tmp_path: Path) -> None:
    report = _report(tmp_path, modulus=_modulus(modulus_m=None, reference_volume_m3=None))
    assert "<th>Solidification modulus</th><td>undefined</td>" in report
    assert "<th>Model volume (reference)</th><td>not stored</td>" in report


def test_no_volume_method_without_a_voxel_in_the_casting(tmp_path: Path) -> None:
    method = "<th>Modulus volume method</th><td>exact, from the part of every voxel that is metal"
    # Version 8 is the first with an exact volume.
    assert method in _report(tmp_path, modulus=_modulus(version="8"))
    for version in ("7", "8"):
        empty = _modulus(version=version, modulus_m=None, volume_m3=0.0, cooling_area_m2=0.0)
        report = _report(tmp_path, modulus=empty)
        assert "<th>Modulus volume V</th>" in report
        assert "Modulus volume method" not in report


OVERLAP = AnalysisWarning(code="overlapping_shells", message="overlap", quantity="import")
COUNTED = AnalysisWarning(
    code="low_confidence",
    message="counted",
    quantity="modulus_volume_counted_undetermined_cells",
)
ESTIMATED = " (estimated on the voxel grid, because bodies overlap)"


def _reference_row(report: str) -> str:
    row = re.search(r"<th>Model volume \(reference\)</th><td>(.*?)</td>", report)
    assert row is not None
    return re.sub(r"<[^>]+>", "", row[1])


@pytest.mark.parametrize(
    ("volume_m3", "warnings", "row"),
    [
        # Issue #2582: one plate with a rib and a block that overlap it, on 15, 8 and 5 mm voxels.
        (3.404e-3, (OVERLAP, COUNTED), "3404 cm3" + ESTIMATED),
        (3.3784e-3, (OVERLAP, COUNTED), "3378.4 cm3" + ESTIMATED),
        (3.384e-3, (OVERLAP,), "3384 cm3"),
        # Counted for another reason: without an overlap the reference is the mesh volume.
        (3.384e-3, (COUNTED,), "3384 cm3"),
        (3.384e-3, (), "3384 cm3"),
    ],
)
def test_reference_volume_of_overlapping_bodies_is_estimated_where_v_is_counted(
    tmp_path: Path, volume_m3: float, warnings: tuple[AnalysisWarning, ...], row: str
) -> None:
    modulus = _modulus(version="8", reference_volume_m3=volume_m3)
    assert _reference_row(_report(tmp_path, modulus=modulus, warnings=warnings)) == row


@pytest.mark.parametrize(
    ("version", "warnings", "row"),
    [
        # Versions 5 to 7 always counted V, without a warning about it.
        ("7", (OVERLAP,), "190 cm3" + ESTIMATED),
        ("5", (OVERLAP,), "190 cm3" + ESTIMATED),
        ("7", (), "190 cm3"),
        # Up to version 4 the reference can be the sum of the bodies; the record does not tell.
        ("4", (OVERLAP,), "190 cm3"),
        ("1", (OVERLAP,), "190 cm3"),
    ],
)
def test_reference_volume_of_an_older_method_version(
    tmp_path: Path, version: str, warnings: tuple[AnalysisWarning, ...], row: str
) -> None:
    report = _report(tmp_path, modulus=_modulus(version=version), warnings=warnings)
    assert _reference_row(report) == row


def test_reference_volume_of_overlapping_bodies_without_a_voxel(tmp_path: Path) -> None:
    empty = _modulus(version="8", modulus_m=None, volume_m3=0.0, cooling_area_m2=0.0)
    report = _report(tmp_path, modulus=empty, warnings=(OVERLAP, COUNTED))
    assert _reference_row(report) == "190 cm3" + ESTIMATED


def test_the_overlap_code_is_a_known_import_warning() -> None:
    # A test in mrf-app keeps these keys equal to the codes of the import.
    assert html._OVERLAPPING_SHELLS_CODE in html._IMPORT_WARNING_SENTENCES


def test_a_missing_reference_volume_is_not_estimated(tmp_path: Path) -> None:
    modulus = _modulus(version="8", reference_volume_m3=None)
    report = _report(tmp_path, modulus=modulus, warnings=(OVERLAP, COUNTED))
    assert _reference_row(report) == "not stored"


def test_absent_modulus_in_an_older_project(tmp_path: Path) -> None:
    report = _report(tmp_path)
    assert (
        "<th>Solidification modulus</th><td>not computed (analysis stored before the modulus)</td>"
    ) in report
    assert "Modulus method" not in report


def test_wall_uncertainty_is_shown_when_stored(tmp_path: Path) -> None:
    report = _report(tmp_path, uncertainty_m=0.006)
    assert (
        '<span data-si="0.04 m" title="0.04 m">40 mm</span> ± '
        '<span data-si="0.006 m" title="0.006 m">6 mm</span> (estimated, '
        '<span data-si="10.0" title="10.0">10</span> voxels across)'
    ) in report


def test_an_estimated_wall_is_rounded_to_its_uncertainty(tmp_path: Path) -> None:
    # Six digits ("32.7273 mm") suggested an accuracy that the estimate does not have (#3076).
    report = _report(tmp_path, uncertainty_m=0.0327273)
    span = '<span data-si="0.0327273 m" title="0.0327273 m">33 mm</span>'
    assert f'<span data-si="0.04 m" title="0.04 m">40 mm</span> ± {span} (estimated, ' in report
    assert f"<td>estimated, uncertainty ± {span}</td>" in report


def test_wall_without_uncertainty_has_no_plus_minus(tmp_path: Path) -> None:
    report = _report(tmp_path)
    assert "±" not in report
    assert (
        '40 mm</span> (estimated, <span data-si="10.0" title="10.0">10</span> voxels across)'
        in report
    )


def test_modulus_text_is_escaped(tmp_path: Path) -> None:
    report = _report(tmp_path, modulus=_modulus(), method="<script>x</script>")
    assert "<script>" not in report
    assert "&lt;script&gt;x&lt;/script&gt; v1" in report


def test_output_is_deterministic(tmp_path: Path) -> None:
    first = _report(tmp_path, modulus=_modulus(), uncertainty_m=0.006)
    second = _report(tmp_path, modulus=_modulus(), uncertainty_m=0.006)
    assert first == second


def test_report_has_no_older_method_note_without_a_current_version(tmp_path: Path) -> None:
    assert "Modulus note" not in _report(tmp_path, modulus=_modulus(version="1"))


def test_report_has_no_newer_method_note_without_a_current_version(tmp_path: Path) -> None:
    assert "newer version of mrFOUNDRY" not in _report(tmp_path, modulus=_modulus(version="99"))
