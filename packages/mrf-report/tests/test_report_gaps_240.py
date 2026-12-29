"""Report gaps of #240: import warnings, model hash mismatch, unit ``1``, ``None`` in text."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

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

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"solid fake\nendsolid fake\n"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()


def _count(number: int) -> str:
    """A count cell as the report shows it: the stored number, its exact value in data-si."""
    return f'<span data-si="{number}" title="{number}">{number}</span></td>'


def _record(
    *,
    input_sha: str = MODEL_SHA,
    shape: list[object] | None = None,
    warnings: tuple[AnalysisWarning, ...] = (),
    input_path: str = "input/part.stl",
) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=input_path, sha256=input_sha, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1] if shape is None else shape},  # type: ignore[dict-item]
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=None,
        thinnest_wall_source=None,
        voxels_across_thinnest_wall=None,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=list(warnings),
    )


def _report(
    tmp_path: Path,
    analyses: list[AnalysisRecord],
    *,
    import_parameters: dict[str, str | int | float | bool | None] | None = None,
) -> str:
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=analyses,
    )
    steps = (
        []
        if import_parameters is None
        else [ProvenanceStep(name="import", timestamp=NOW, parameters=import_parameters)]
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {"input/part.stl": MODEL_BYTES}, provenance=Provenance(steps=steps))
    return render_html(load_project(path), project_sha256="0" * 64)


def test_import_warnings_are_shown_in_a_block_and_counted(tmp_path: Path) -> None:
    report = _report(tmp_path, [], import_parameters={"warnings": "unit_unknown,degenerate"})
    assert "Import warnings (2)" in report
    assert "<strong>unit_unknown</strong>" in report
    assert "<strong>degenerate</strong>" in report
    assert 'class="warnings"' in report
    assert "Import warnings</th><td>" + _count(2) in report


def test_the_number_of_triangles_turned_at_import_is_shown(tmp_path: Path) -> None:
    parameters: dict[str, str | int | float | bool | None] = {
        "warnings": "triangles_turned,unit_unknown",
        "reader_triangles_turned": 17,
    }
    report = _report(tmp_path, [], import_parameters=parameters)
    assert "metal for a cavity. Triangles turned: 17.</li>" in report
    assert report.count("Triangles turned: ") == 1


def test_no_import_warnings_leaves_the_report_without_the_block(tmp_path: Path) -> None:
    cases: list[dict[str, str | int | float | bool | None] | None] = [
        None,
        {"warnings": ""},
        {"reader": "stl"},
    ]
    for parameters in cases:
        report = _report(tmp_path, [], import_parameters=parameters)
        assert "Import warnings" not in report


def test_a_different_model_hash_is_flagged(tmp_path: Path) -> None:
    other = "b" * 64
    report = _report(tmp_path, [_record(input_sha=other)])
    assert "Model hash differs (1)" in report
    assert "model_hash_mismatch" in report
    assert f"<code>{other}</code>" in report
    assert f"<code>{MODEL_SHA}</code>" in report
    assert "Analyses with a different model hash</th><td>" + _count(1) in report


def test_a_matching_model_hash_is_not_flagged(tmp_path: Path) -> None:
    report = _report(tmp_path, [_record()])
    assert "model_hash_mismatch" not in report
    assert "different model hash" not in report


def test_a_different_input_path_is_not_compared(tmp_path: Path) -> None:
    report = _report(tmp_path, [_record(input_sha="b" * 64, input_path="input/other.stl")])
    assert "model_hash_mismatch" not in report


def test_a_dimensionless_unit_is_not_printed(tmp_path: Path) -> None:
    warning = AnalysisWarning(
        code="resolution",
        message="few voxels",
        quantity="voxels_across_wall",
        value=2.5,
        valid_min=4.0,
        unit="1",
    )
    report = _report(tmp_path, [_record(warnings=(warning,))])
    assert "value 2.5; valid range [4, +inf]</span>" in report
    assert "value 2.5 1" not in report


def test_a_real_unit_is_still_printed(tmp_path: Path) -> None:
    warning = AnalysisWarning(code="w", message="m", value=2.5, unit="m")
    assert "value 2.5 m</span>" in _report(tmp_path, [_record(warnings=(warning,))])


def test_a_boolean_in_the_grid_shape_is_unknown(tmp_path: Path) -> None:
    report = _report(tmp_path, [_record(shape=[3, True, 1])])
    assert "unknown voxels" in report


def test_unit_ignored_without_a_requested_unit_has_no_none(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        [],
        import_parameters={"reader": "step", "requested_unit": None, "warnings": "unit_ignored"},
    )
    assert "the requested unit was ignored" in report
    # The raw step parameters in the workflow table are a stored dump; the sentence is not.
    assert "requested unit None" not in report


def test_unit_ignored_with_a_requested_unit_names_it(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        [],
        import_parameters={"reader": "step", "requested_unit": "in", "warnings": "unit_ignored"},
    )
    assert "the requested unit in was ignored" in report


def test_a_known_import_warning_code_has_its_sentence_and_an_unknown_one_stays_bare(
    tmp_path: Path,
) -> None:
    report = _report(
        tmp_path, [], import_parameters={"warnings": "not_watertight,unit_unknown,degenerate"}
    )
    assert "Import warnings (3)" in report
    assert (
        "<li><strong>not_watertight</strong>: The surface is not watertight, so it does not "
        "enclose a volume; repair the model in CAD before the analysis. If the model has "
        "several separate bodies, overlaps between them were not checked.</li>"
    ) in report
    assert (
        "<li><strong>unit_unknown</strong>: The file declares no length unit or inconsistent "
        "units; an assumption was made.</li>"
    ) in report
    assert "<li><strong>degenerate</strong></li>" in report


def test_inconsistent_winding_says_that_overlaps_were_not_checked(tmp_path: Path) -> None:
    report = _report(tmp_path, [], import_parameters={"warnings": "inconsistent_winding"})
    assert (
        "<li><strong>inconsistent_winding</strong>: Neighboring triangles have opposite "
        "orientation; the volume is unreliable. Where bodies overlap, the voxel grid is empty; "
        "repair the orientation in CAD. If the model has several separate bodies, "
        "overlaps between them were not checked.</li>"
    ) in report


def test_an_unknown_import_warning_code_is_escaped(tmp_path: Path) -> None:
    report = _report(tmp_path, [], import_parameters={"warnings": "<b>x</b>"})
    assert "<li><strong>&lt;b&gt;x&lt;/b&gt;</strong></li>" in report


def test_outdated_advice_of_a_stored_import_warning_is_replaced(tmp_path: Path) -> None:
    """Issue #2642: the analysis kept advice of an older version that the import contradicts."""
    old = AnalysisWarning(
        code="overlapping_shells",
        message="fictitious old text; merge the bodies in CAD if they form one casting",
        quantity="import",
    )
    size = AnalysisWarning(code="implausible_size", message="fictitious <kept>", quantity="import")
    other = AnalysisWarning(code="overlapping_shells", message="fictitious other", quantity="x")
    report = _report(
        tmp_path,
        [_record(warnings=(old, size, other))],
        import_parameters={"warnings": "overlapping_shells"},
    )
    assert "Warnings (3)" in report
    assert "fictitious old text" not in report
    sentence = (
        "<li><strong>overlapping_shells</strong>: Separate bodies of the model overlap; the "
        "analysis uses the union of the bodies"
    )
    assert report.count(sentence) == 2  # under the import and under the analysis
    assert report.count("do not merge it. Merge the other bodies in CAD") == 2
    # A code whose advice was not corrected and a warning of another step keep their stored text.
    assert "<li><strong>implausible_size</strong>: fictitious &lt;kept&gt;" in report
    assert "<li><strong>overlapping_shells</strong>: fictitious other" in report


def test_a_stored_import_warning_with_the_corrected_advice_keeps_its_figures(
    tmp_path: Path,
) -> None:
    message = "fictitious 2 of 2 shells, 0.000224 m3; the analysis uses the union of the bodies"
    stored = AnalysisWarning(code="overlapping_shells", message=message, quantity="import")
    report = _report(tmp_path, [_record(warnings=(stored,))])
    assert f"<li><strong>overlapping_shells</strong>: {message}" in report
