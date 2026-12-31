"""Tests for running the distance-field analysis on a project and storing its provenance."""

import zipfile
from datetime import UTC, datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    STAGE_INSCRIBED_RADIUS,
)
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VolumeFallback, generate_voxel_grid
from mrfoundry.mesh.fill_check import FINER_NOT_POSSIBLE
from mrfoundry.mesh.generate import _NO_FINER_ONE, CELL_LIMIT_QUANTITY
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.mesh.volume_attribution import count_volume
from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    AnalysisRecord,
    ArchiveTooLargeError,
    Project,
    ProjectFileError,
    load_project,
    save_project,
)
from mrfoundry.workflow import (
    ANALYSIS_STEP_NAME,
    DISTANCE_FIELD_ARRAYS,
    DISTANCE_REFERENCE_ARRAY,
    STAGE_MODEL_IMPORT,
    STAGE_MODULUS,
    STAGE_RESULTS_FILE,
    AnalysisTooLargeToStoreError,
    analyze_casting_model,
    analyze_hot_spots,
    create_project_from_import,
    distance_analysis,
    format_megabytes,
    import_casting_model,
    import_casting_model_from_project,
    load_distance_field,
    read_distance_field,
    run_distance_analysis,
)

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
PLATE_THICKNESS_M = 0.01
PLATE = t0.plate(PLATE_THICKNESS_M, 0.06, 0.04)
MM_PER_M = 1000.0
# A plate thinner than its voxels: 6 mm with 2 mm voxels gives 3 voxels, below the 4 needed.
THIN_PLATE = t0.plate(0.006, 0.06, 0.04)
COARSE_SPACING_M = 0.002


def _plate_project(tmp_path: Path, solid: t0.T0Solid = PLATE, name: str = "plate") -> Path:
    stl = tmp_path / f"{name}.stl"
    mesh = solid.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = tmp_path / f"{name}.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    return project


def test_run_on_a_t0_plate_stores_an_entry_with_si_values(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)

    run = run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)

    loaded = load_project(project_path)
    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION
    assert loaded.project.analyses == [run.record]
    assert loaded.project.modified_at == NOW
    record = run.record
    assert set(type(record).model_fields) <= set(record.model_dump())
    assert record.name == ANALYSIS_NAME
    assert record.version == ANALYSIS_VERSION
    assert record.created_at == NOW
    assert record.input_model.path == "input/plate.stl"
    assert record.input_model.source_unit == "mm"
    assert record.input_model.scale_to_m == pytest.approx(1e-3)
    assert record.input_model.sha256 == run.import_result.sha256
    assert run.analysis.generated is not None
    assert record.grid == run.analysis.generated.to_provenance()
    assert record.grid["kind"] == "voxel_grid"
    assert record.spacing_m == run.analysis.grid.spacing_m
    # Automatic spacing gives the thinnest wall at least 4 voxels.
    assert all(h < PLATE_THICKNESS_M / 4 for h in record.spacing_m)
    assert record.thinnest_wall_source == "estimated"
    assert record.thinnest_wall_m == pytest.approx(PLATE_THICKNESS_M, rel=0.35)
    # Stored with its stated uncertainty, as the analysis carries it.
    assert record.thinnest_wall_uncertainty_m is not None
    assert record.thinnest_wall_uncertainty_m == run.analysis.thinnest_wall_uncertainty_m
    assert record.voxels_across_thinnest_wall is not None
    assert record.voxels_across_thinnest_wall >= record.min_voxels_across_wall
    assert record.max_distance_m == pytest.approx(PLATE_THICKNESS_M / 2, rel=1e-3)
    assert record.sampled_max_distance_m == run.analysis.field.max_m
    assert run.analysis.inscribed is not None
    assert record.max_distance_error_m is not None
    assert record.max_distance_error_m == run.analysis.inscribed.max_error_m
    stored = load_project(run.project_path).project.analyses[-1]
    assert stored.max_distance_error_m == record.max_distance_error_m
    assert set(record.timings_s) == {
        STAGE_MODEL_IMPORT,
        STAGE_GRID_GENERATION,
        STAGE_DISTANCE_FIELD,
        STAGE_INSCRIBED_RADIUS,
        distance_analysis.STAGE_HOT_SPOT_CHECK,
        STAGE_MODULUS,
        STAGE_RESULTS_FILE,
    }
    assert all(seconds >= 0.0 for seconds in record.timings_s.values())
    assert record.warnings == []
    assert record.results_file == "results/distance_field_001.npz"
    assert loaded.provenance.steps[-1].name == ANALYSIS_STEP_NAME
    assert loaded.provenance.steps[-1].outputs == [record.results_file]
    assert "mrf-analysis" in loaded.provenance.tool_versions
    parameters = loaded.provenance.steps[-1].parameters
    assert parameters["modulus_method"] == MODULUS_METHOD
    assert parameters["modulus_method_version"] == MODULUS_METHOD_VERSION


def test_the_modulus_of_the_whole_casting_is_stored(tmp_path: Path) -> None:
    # The plate's faces lie on voxel faces of the automatic grid, so its voxel volume is
    # exact; the cooling area is the area of the surface mesh. M = V/A of the actual slab.
    project_path = _plate_project(tmp_path)
    run = run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)

    modulus = load_project(project_path).project.analyses[0].modulus
    assert modulus is not None
    assert modulus == run.record.modulus
    assert modulus.method == MODULUS_METHOD
    assert modulus.version == MODULUS_METHOD_VERSION
    assert modulus.region == "whole_casting"
    mesh = run.import_result.mesh
    assert modulus.cooling_area_m2 == pytest.approx(mesh.area_m2, rel=1e-9)
    assert modulus.volume_m3 == pytest.approx(run.analysis.grid.volume_m3)
    assert modulus.reference_volume_m3 == pytest.approx(mesh.volume_m3)
    assert modulus.modulus_m == pytest.approx(PLATE.volume_m3 / PLATE.area_m2, rel=1e-6)
    assert modulus.contact_area_m2 == 0.0
    assert modulus.unattributed_area_m2 == 0.0


def test_an_unreliable_modulus_is_stored_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A 20 mm sphere on 8 mm voxels (reduced to 6.7 mm by the alignment), with the volume
    # counted in voxels: the voxel volume is 35 % above the sphere's, beyond the modulus
    # tolerance, so the modulus is stored with a warning (rule 11), not silently.
    project_path = _plate_project(tmp_path, t0.sphere(0.01), "sphere")
    exact = run_distance_analysis(project_path, 0.008, store_field=False, registry=STL_ONLY)
    assert exact.record.modulus is not None
    assert exact.record.modulus.volume_m3 == pytest.approx(
        exact.import_result.mesh.volume_m3, rel=1e-6
    )
    assert MODULUS_VOLUME_DEVIATION_QUANTITY not in {w.quantity for w in exact.record.warnings}
    parameters = load_project(project_path).provenance.steps[-1].parameters
    assert parameters["modulus_volume_method"] == "cut_cell_fractions"
    assert parameters["modulus_volume_fallback"] is None

    monkeypatch.setattr(
        "mrfoundry.workflow.distance_analysis.attribute_volume",
        lambda grid, labels, _: count_volume(grid, labels, VolumeFallback.UNDETERMINED_CELLS),
    )
    run = run_distance_analysis(project_path, 0.008, store_field=False, registry=STL_ONLY)
    parameters = load_project(project_path).provenance.steps[-1].parameters
    assert parameters["modulus_volume_method"] == "voxel_count"
    assert parameters["modulus_volume_fallback"] == "undetermined_cells"

    modulus_warnings = [
        w for w in run.record.warnings if w.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    ]
    assert len(modulus_warnings) == 1
    modulus = run.record.modulus
    assert modulus is not None
    assert modulus.reference_volume_m3 is not None
    deviation = modulus.volume_m3 / modulus.reference_volume_m3 - 1.0
    assert modulus_warnings[0].value == pytest.approx(deviation)
    assert modulus_warnings[0].valid_max == MODULUS_VOLUME_DEVIATION_RTOL


def test_results_file_holds_the_distance_field_in_meters(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    run = run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)

    loaded = load_project(project_path)
    arrays = read_distance_field(loaded, loaded.project.analyses[0])

    assert sorted(arrays) == sorted([*DISTANCE_FIELD_ARRAYS, DISTANCE_REFERENCE_ARRAY])
    assert arrays[DISTANCE_REFERENCE_ARRAY].item() == "surface"
    assert arrays["distance_m"].shape == run.analysis.grid.shape
    np.testing.assert_array_equal(arrays["distance_m"], run.analysis.field.values_m)
    np.testing.assert_array_equal(arrays["spacing_m"], run.analysis.grid.spacing_m)
    np.testing.assert_array_equal(arrays["origin_m"], run.analysis.grid.origin_m)


def test_no_field_and_explicit_spacing_with_a_warning(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path, THIN_PLATE, "thin")

    run = run_distance_analysis(
        project_path, COARSE_SPACING_M, store_field=False, registry=STL_ONLY
    )

    record = run.record
    assert record.results_file is None
    assert STAGE_RESULTS_FILE not in record.timings_s
    generation = record.grid["generation"]
    assert isinstance(generation, dict)
    assert generation["spacing_mode"] == "explicit"
    assert record.spacing_m == pytest.approx((COARSE_SPACING_M,) * 3)
    assert [w.quantity for w in record.warnings] == [VOXELS_ACROSS_WALL_QUANTITY]
    assert record.warnings[0].value == pytest.approx(3.0, abs=1.5)
    assert record.warnings[0].valid_min == record.min_voxels_across_wall
    assert record.created_at.utcoffset() == timedelta(0)
    with zipfile.ZipFile(project_path) as archive:
        assert not [n for n in archive.namelist() if n.startswith("results/")]


def test_entries_accumulate_and_times_are_stored_in_utc(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    local = datetime(2026, 12, 4, 14, 0, tzinfo=timezone(timedelta(hours=2)))

    run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)
    second = run_distance_analysis(project_path, registry=STL_ONLY, now=local)

    analyses = load_project(project_path).project.analyses
    assert [a.results_file for a in analyses] == [
        "results/distance_field_001.npz",
        "results/distance_field_002.npz",
    ]
    assert second.record.created_at == NOW
    assert second.record.created_at.tzinfo == UTC


def test_same_input_gives_the_same_grid_provenance_and_field(tmp_path: Path) -> None:
    first_dir, second_dir = tmp_path / "a", tmp_path / "b"
    first_dir.mkdir()
    second_dir.mkdir()
    first = _analyzed(_plate_project(first_dir))
    second = _analyzed(_plate_project(second_dir))

    assert first.grid == second.grid
    assert first.spacing_m == second.spacing_m
    assert first.thinnest_wall_m == second.thinnest_wall_m
    assert first.max_distance_m == second.max_distance_m
    assert first.input_model == second.input_model
    first_bytes = load_project(first_dir / "plate.mrcast").files[str(first.results_file)]
    second_bytes = load_project(second_dir / "plate.mrcast").files[str(second.results_file)]
    assert first_bytes == second_bytes


def _lowered_limit(monkeypatch: pytest.MonkeyPatch, limit_bytes: int) -> None:
    """Make ``run_distance_analysis`` save with a small size limit (the default stays)."""
    from functools import partial

    from mrfoundry.workflow import distance_analysis

    monkeypatch.setattr(
        distance_analysis, "save_project", partial(save_project, max_uncompressed_bytes=limit_bytes)
    )


def test_analysis_over_the_size_limit_raises_a_distinct_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_path = _plate_project(tmp_path)
    before = project_path.read_bytes()
    limit_bytes = 4_000
    _lowered_limit(monkeypatch, limit_bytes)

    with pytest.raises(AnalysisTooLargeToStoreError) as caught:
        run_distance_analysis(project_path, COARSE_SPACING_M, registry=STL_ONLY, now=NOW)

    error = caught.value
    assert error.limit_bytes == limit_bytes
    assert error.size_bytes > limit_bytes
    assert isinstance(error, ProjectFileError)
    assert isinstance(error.__cause__, ArchiveTooLargeError)
    size_text, limit_text = format_megabytes(error.size_bytes, limit_bytes)
    text = str(error)
    assert text.startswith("the analysis finished, but its result is too large to store")
    assert f"would be {size_text} MB, over the limit of {limit_text} MB" in text
    assert "e+" not in text
    assert project_path.read_bytes() == before  # the project file is unchanged


def test_format_megabytes_never_shows_two_equal_sizes() -> None:
    assert format_megabytes(2_147_483_648, 262_449) == ("2147.5", "0.3")
    assert format_megabytes(2_147_483_649, 2_147_483_648) == ("2147.483649", "2147.483648")


def _analyzed(project_path: Path) -> AnalysisRecord:
    return run_distance_analysis(project_path, registry=STL_ONLY, now=NOW).record


def test_project_without_a_casting_model_is_an_error(tmp_path: Path) -> None:
    from mrfoundry.project import save_project

    path = tmp_path / "empty.mrcast"
    save_project(Project(name="Empty", created_at=NOW, modified_at=NOW), path, {})

    with pytest.raises(ValueError, match="no casting model"):
        run_distance_analysis(path, registry=STL_ONLY)


@pytest.mark.parametrize("spacing_m", [0.0, -0.001, float("nan"), float("inf")])
def test_invalid_spacing_is_rejected(tmp_path: Path, spacing_m: float) -> None:
    with pytest.raises(ValueError, match="spacing_m"):
        run_distance_analysis(tmp_path / "unused.mrcast", spacing_m, registry=STL_ONLY)


def test_stages_are_reported_in_order(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    stages: list[str] = []

    run_distance_analysis(project_path, registry=STL_ONLY, now=NOW, report_stage=stages.append)

    assert stages == [
        STAGE_MODEL_IMPORT,
        STAGE_GRID_GENERATION,
        STAGE_DISTANCE_FIELD,
        STAGE_MODULUS,
        STAGE_RESULTS_FILE,
    ]


def test_analysis_without_a_project_gives_the_stored_values(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    record = run_distance_analysis(project_path, registry=STL_ONLY, now=NOW).record
    mesh = import_casting_model_from_project(load_project(project_path), STL_ONLY).mesh
    stages: list[str] = []

    result = analyze_casting_model(mesh, report_stage=stages.append)

    assert stages == [STAGE_GRID_GENERATION, STAGE_DISTANCE_FIELD, STAGE_MODULUS]
    analysis = result.analysis
    assert analysis.generated is not None
    assert record.grid == analysis.generated.to_provenance()
    assert record.spacing_m == analysis.grid.spacing_m
    assert record.thinnest_wall_m == analysis.thinnest_wall_m
    assert record.max_distance_m == analysis.max_distance_m
    assert record.sampled_max_distance_m == analysis.sampled_max_distance_m
    assert record.voxels_across_thinnest_wall == analysis.voxels_across_thinnest_wall
    assert list(result.warnings) == record.warnings
    assert set(result.timings_s) == {
        STAGE_GRID_GENERATION,
        STAGE_DISTANCE_FIELD,
        STAGE_INSCRIBED_RADIUS,
        distance_analysis.STAGE_HOT_SPOT_CHECK,
        STAGE_MODULUS,
    }
    assert result.modulus_record == record.modulus
    assert result.total_time_s >= 0.0


def test_analysis_without_a_project_rejects_an_invalid_wall() -> None:
    with pytest.raises(ValueError, match="thinnest_wall_m"):
        analyze_casting_model(PLATE.mesh, thinnest_wall_m=0.0)


def test_stored_field_is_read_back_without_recomputing(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    run = run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)
    loaded = load_project(project_path)

    field = load_distance_field(loaded, loaded.project.analyses[0])

    np.testing.assert_array_equal(field.values_m, run.analysis.field.values_m)
    assert field.values_m.dtype == np.float64
    assert field.computed_dtype == run.analysis.field.computed_dtype == np.float32
    assert field.grid.shape == run.analysis.grid.shape
    assert field.grid.origin_m == run.analysis.grid.origin_m
    assert field.grid.spacing_m == run.analysis.grid.spacing_m
    np.testing.assert_array_equal(field.grid.mask, run.analysis.grid.mask)
    assert field.max_m == run.record.sampled_max_distance_m


def test_stored_field_must_exist_and_match_the_record(tmp_path: Path) -> None:
    project_path = _plate_project(tmp_path)
    run_distance_analysis(project_path, store_field=False, registry=STL_ONLY, now=NOW)
    loaded = load_project(project_path)
    with pytest.raises(ValueError, match="no results file"):
        load_distance_field(loaded, loaded.project.analyses[0])

    run_distance_analysis(project_path, registry=STL_ONLY, now=NOW)
    loaded = load_project(project_path)
    stored = loaded.project.analyses[1]
    wrong_shape = stored.model_copy(update={"grid": {**stored.grid, "shape": [1, 1, 1]}})
    with pytest.raises(ValueError, match="shape"):
        load_distance_field(loaded, wrong_shape)


def test_the_modulus_does_not_advise_a_finer_spacing_at_the_cell_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #2681: a block with a fin of 0.2 mm, which the grid cannot hold within the limit."""
    boxes = [((0.0, 0.0, 0.0), (0.06, 0.04, 0.03)), ((0.06, 0.0, 0.01), (0.1, 0.04, 0.0102))]
    fin = t0.boxes_union_mesh(boxes)
    mesh = SurfaceMesh.from_arrays(fin.vertices, fin.faces)
    limited = partial(generate_voxel_grid, max_cells=30_000)
    monkeypatch.setattr(distance_analysis, "generate_voxel_grid", limited)
    for spacing_m, possible in ((None, False), (0.004, True)):
        warnings = {w.quantity: w for w in analyze_casting_model(mesh, spacing_m).warnings}
        assert (CELL_LIMIT_QUANTITY in warnings) != possible
        message = warnings[MODULUS_UNATTRIBUTED_SURFACE_QUANTITY].message
        assert message.endswith("; give a finer voxel spacing") == possible
        assert message.endswith(f"; {FINER_NOT_POSSIBLE}") != possible


FIN = [((0.0, 0.0, 0.0), (0.06, 0.04, 0.03)), ((0.06, 0.0, 0.01), (0.1, 0.04, 0.0102))]
OVERLAP = [((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)), ((0.0291, -0.03, 0.0), (0.0303, 0.07, 0.06))]


@pytest.mark.parametrize("name", ["fin", "overlap"])
def test_the_zones_of_a_grid_at_the_cell_limit_repeat_no_warning_with_other_advice(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2681: the zone moduli have the warning of the whole casting, in the same words, also
    from a stored analysis. No warning at all advises a finer grid."""
    if name == "fin":
        solid: Any = t0.boxes_union_mesh(FIN)
    else:  # two bodies that overlap, counted in voxels as a model without usable fractions
        monkeypatch.setattr(
            "mrfoundry.mesh.volume_attribution._fraction_source",
            lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
        )
        solid = trimesh.util.concatenate([trimesh.creation.box(bounds=box) for box in OVERLAP])
    solid.vertices = solid.vertices * MM_PER_M
    stl = tmp_path / "limit.stl"
    solid.export(stl)
    monkeypatch.setattr(
        distance_analysis, "generate_voxel_grid", partial(generate_voxel_grid, max_cells=30_000)
    )
    project = tmp_path / "limit.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    run_distance_analysis(project, registry=STL_ONLY)
    loaded = load_project(project)
    record = loaded.project.analyses[-1]
    field = load_distance_field(loaded, record)
    assert not field.finer_possible
    mesh = import_casting_model_from_project(loaded, STL_ONLY).mesh
    zones = analyze_hot_spots(field, mesh)
    of_zones = [w.message for zone in zones.zones for w in zone.warnings]
    messages = [w.message for w in (*record.warnings, *zones.warnings)] + of_zones
    advising = [m for m in messages if "finer" in m.replace(FINER_NOT_POSSIBLE, "")]
    assert [m for m in advising if "a finer one is not possible for this model" not in m] == []
    quantity = {
        "fin": MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
        "overlap": MODULUS_VOLUME_DEVIATION_QUANTITY,
    }[name]
    (stored,) = [w.message for w in record.warnings if w.quantity == quantity]
    assert stored.endswith(FINER_NOT_POSSIBLE)
    # A stored analysis of an earlier version keeps its advice, and the zones repeat it.
    old = [
        w.model_copy(update={"message": w.message.removesuffix("; " + _NO_FINER_ONE)})
        for w in record.warnings
    ]
    assert load_distance_field(loaded, record.model_copy(update={"warnings": old})).finer_possible
