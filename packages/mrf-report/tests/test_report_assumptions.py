"""The Assumptions section lists only stored fields and says so when a field is missing."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    Project,
    Provenance,
    ProvenanceStep,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _record(
    *,
    wall_source: str | None = "estimated",
    wall_m: float | None = 0.04,
    uncertainty_m: float | None = 0.008,
    grid: dict[str, Any] | None = None,
    warnings: tuple[AnalysisWarning, ...] = (),
) -> AnalysisRecord:
    return AnalysisRecord.model_validate(
        {
            "name": "mrfoundry.analysis.distance_field",
            "version": "2",
            "created_at": NOW,
            "input_model": AnalysisInputRef(
                path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
            ),
            "grid": grid if grid is not None else {"shape": [3, 2, 1]},
            "spacing_m": (0.004, 0.004, 0.004),
            "max_distance_m": 0.02,
            "thinnest_wall_m": wall_m,
            "thinnest_wall_source": wall_source,
            "thinnest_wall_uncertainty_m": uncertainty_m,
            "min_voxels_across_wall": 4.0,
            "warnings": list(warnings),
        }
    )


def _page(
    tmp_path: Path,
    *,
    analyses: list[AnalysisRecord],
    step: dict[str, Any] | None,
    unit: str = "mm",
    model: bool = True,
) -> str:
    steps = []
    if step is not None:
        steps.append(ProvenanceStep(name="import", timestamp=NOW, parameters=step))
    project = Project(
        name="p",
        created_at=NOW,
        modified_at=NOW,
        casting_model=(
            CastingModelRef(path="input/part.stl", original_units=unit, scale_to_m=0.001)
            if model
            else None
        ),
        analyses=analyses,
    )
    path = tmp_path / "p.mrcast"
    files = {"input/part.stl": b"solid x\nendsolid x\n"} if model else {}
    save_project(project, path, files, provenance=Provenance(steps=steps))
    return render_project_file(path)


def _section(page: str) -> str:
    return page.split("<h2>Assumptions</h2>")[1].split("<h2>")[0]


def test_stl_unit_chosen_by_user_and_given_wall(tmp_path: Path) -> None:
    grid = {"generation": {"spacing_mode": "explicit"}}
    record = _record(wall_source="given", uncertainty_m=None, grid=grid)
    page = _page(
        tmp_path,
        analyses=[record],
        step={"reader": "stl", "requested_unit": "cm", "warnings": ""},
        unit="cm",
    )
    text = _section(page)
    assert "an STL file has no unit; the import was run with cm" in text
    assert "chosen by the user" not in text
    assert "<td>Thinnest wall: given or estimated</td><td>given</td>" in text
    assert "<td>Voxel spacing source</td><td>explicit (given)</td>" in text
    assert (
        '<td>Voxels required across the wall</td><td><span data-si="4.0" title="4.0">4</span></td>'
        in text
    )
    assert "grid.generation.spacing_mode" in text
    assert page.index("<h2>Assumptions</h2>") < page.index("<h2>Sources and validity")


def test_step_declared_assumed_and_ignored_unit(tmp_path: Path) -> None:
    base: dict[str, Any] = {"reader": "step", "requested_unit": None}
    declared = _page(tmp_path, analyses=[], step={**base, "warnings": ""})
    assert "declared in the STEP file" in _section(declared)
    assumed = _page(tmp_path, analyses=[], step={**base, "warnings": "unit_unknown"})
    assert "warning unit_unknown was recorded" in _section(assumed)
    assert "declared in the STEP file" not in _section(assumed)
    ignored = _page(
        tmp_path,
        analyses=[],
        step={"reader": "step", "requested_unit": "in", "warnings": "unit_ignored"},
    )
    assert "the requested unit in was ignored" in _section(ignored)


def test_step_without_a_unit_read_in_the_requested_unit(tmp_path: Path) -> None:
    # A STEP file without a unit is read in the unit given at import (#242, finding 6).
    base: dict[str, Any] = {"reader": "step", "warnings": "unit_unknown"}
    assumed = _section(_page(tmp_path, analyses=[], step={**base, "requested_unit": None}))
    assert "millimeters were assumed" in assumed
    given = _section(_page(tmp_path, analyses=[], step={**base, "requested_unit": "in"}))
    assert "the requested unit in was used" in given
    assert "millimeters were assumed" not in given
    partly = _section(
        _page(
            tmp_path,
            analyses=[],
            step={
                "reader": "step",
                "requested_unit": "in",
                "warnings": "unit_unknown,unit_ignored",
            },
        )
    )
    assert "some parts only" in partly
    assert "was used" not in partly
    assert "the requested unit in was ignored" in partly


def test_estimated_wall_auto_spacing_shows_uncertainty(tmp_path: Path) -> None:
    grid = {"generation": {"spacing_mode": "auto"}}
    text = _section(_page(tmp_path, analyses=[_record(grid=grid)], step=None))
    assert "estimated, uncertainty ± " in text
    assert "<td>Voxel spacing source</td><td>automatic</td>" in text


def test_a_second_automatic_grid_is_named(tmp_path: Path) -> None:
    grid = {
        "generation": {"spacing_mode": "auto"},
        "first_grid": {"spacing_m": [0.0015, 0.0014, 0.0014], "cell_count": 900_000},
    }
    text = _section(_page(tmp_path, analyses=[_record(grid=grid)], step=None))
    assert "automatic, refined once for the hot spots from a first grid of " in text


def test_missing_fields_read_not_recorded(tmp_path: Path) -> None:
    record = _record(wall_source=None, wall_m=0.04, uncertainty_m=None)
    text = _section(_page(tmp_path, analyses=[record], step=None))
    assert "<td>Where the unit comes from</td><td>not recorded</td>" in text
    assert "<td>Thinnest wall: given or estimated</td><td>not recorded</td>" in text
    assert "<td>Voxel spacing source</td><td>not recorded</td>" in text
    unfound = _record(wall_source=None, wall_m=None, uncertainty_m=None)
    assert "no thinnest wall determined" in _section(_page(tmp_path, analyses=[unfound], step=None))
    for step in (
        {"reader": "other", "requested_unit": None},
        {"reader": "stl", "requested_unit": None},
    ):
        other = _section(_page(tmp_path, analyses=[], step=step))
        assert "<td>Where the unit comes from</td><td>not recorded</td>" in other


def test_empty_project_and_escaping(tmp_path: Path) -> None:
    text = _section(_page(tmp_path, analyses=[], step=None, model=False))
    assert "No casting model and no analysis" in text
    page = _page(
        tmp_path,
        analyses=[],
        step={"reader": "stl", "requested_unit": "<b>x</b>", "warnings": ""},
    )
    assert "<b>x</b>" not in _section(page)
    assert "&lt;b&gt;x&lt;/b&gt;" in _section(page)


def test_millimeter_default_is_named_only_for_the_millimeter_unit(tmp_path: Path) -> None:
    step = {"reader": "stl", "warnings": ""}
    mm = _section(_page(tmp_path, analyses=[], step={**step, "requested_unit": "mm"}))
    assert "the import was run with mm (given with --unit or in the app, or the millimeter" in mm
    assert "millimeter default of mrf import)" in mm

    cm = _section(_page(tmp_path, analyses=[], step={**step, "requested_unit": "cm"}, unit="cm"))
    assert "the import was run with cm (given with --unit or in the app)" in cm
    assert "millimeter default" not in cm


def test_an_assumed_unit_is_named_only_when_the_import_step_says_so(tmp_path: Path) -> None:
    step = {"reader": "stl", "requested_unit": "mm", "warnings": ""}
    assumed = _section(_page(tmp_path, analyses=[], step={**step, "unit_assumed": True}))
    assert "<td>mm, assumed: an STL file has no unit, and mrf import ran without --unit" in assumed
    assert "<code>import step: reader, requested_unit, unit_assumed</code>" in assumed
    assert "given with --unit" not in assumed

    # Without the parameter (an older project) and with any other value: the text of before.
    for other in ({}, {"unit_assumed": False}, {"unit_assumed": "yes"}):
        text = _section(_page(tmp_path, analyses=[], step={**step, **other}))
        assert (
            "<td>an STL file has no unit; the import was run with mm (given with --unit or in "
            "the app, or the millimeter default of mrf import)</td>"
            "<td><code>import step: reader, requested_unit, warnings</code></td>"
        ) in text


def _unresolved(quantity: str = "unresolved_surface_fraction") -> AnalysisWarning:
    return AnalysisWarning(code="out_of_range", message="x", quantity=quantity, value=0.5)


def test_an_estimate_not_determined_shows_no_uncertainty(tmp_path: Path) -> None:
    # An older record: the grid misses part of the solid, but a wall and its uncertainty
    # are still stored. The analysis table reads "not determined", and so does this row.
    record = _record(uncertainty_m=0.003, warnings=(_unresolved(),))
    text = _section(_page(tmp_path, analyses=[record], step=None))
    assert "<td>Thinnest wall: given or estimated</td><td>estimated, not determined</td>" in text
    assert "±" not in text


def test_a_current_record_not_determined_reads_the_same(tmp_path: Path) -> None:
    record = _record(wall_m=None, uncertainty_m=None, warnings=(_unresolved(),))
    text = _section(_page(tmp_path, analyses=[record], step=None))
    assert "<td>Thinnest wall: given or estimated</td><td>estimated, not determined</td>" in text


def test_a_given_wall_is_never_not_determined(tmp_path: Path) -> None:
    record = _record(wall_source="given", uncertainty_m=None, warnings=(_unresolved(),))
    text = _section(_page(tmp_path, analyses=[record], step=None))
    assert "<td>Thinnest wall: given or estimated</td><td>given</td>" in text
