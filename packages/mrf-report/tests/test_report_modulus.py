"""The report shows the stored solidification modulus and the thinnest-wall uncertainty."""

from datetime import UTC, datetime
from pathlib import Path

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    ModulusRecord,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _report(
    tmp_path: Path,
    *,
    modulus: ModulusRecord | None = None,
    uncertainty_m: float | None = None,
    method: str = "volume_over_area",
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
