"""Tests of the feeding-zone background job on small T0 models."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.modulus import MODULUS_VOLUME_DEVIATION_QUANTITY
from mrfoundry.app import analysis_worker
from mrfoundry.app.analysis_resolution import AUTOMATIC
from mrfoundry.app.background_jobs import JobWorker, create_project
from mrfoundry.app.feeding_zone_job import (
    analyze_shown_feeding_zones,
    analyze_stored_feeding_zones,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.model_readers import ReaderRegistryProvider
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.workflow import (
    STAGE_HOT_SPOTS,
    STAGE_ZONE_MODULI,
    analyze_casting_model,
    load_distance_field,
)

H = 0.005
"""Grid spacing in meters."""

_DUMBBELL_BOXES = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
"""Two cubes (60 mm and 40 mm) joined by a 20 mm bar."""


def _surface(trimesh_mesh: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(trimesh_mesh.vertices, trimesh_mesh.faces, merge_vertices=False)


DUMBBELL = _surface(t0.boxes_union_mesh(_DUMBBELL_BOXES))
CUBE = t0.cube(0.04).mesh


class _Stages:
    def __init__(self) -> None:
        self.names: list[str] = []

    def __call__(self, stage: str) -> None:
        self.names.append(stage)


def _shown(mesh: SurfaceMesh) -> ShownAnalysis:
    return ShownAnalysis.from_model_analysis(analyze_casting_model(mesh, H))


def test_two_cubes_with_a_bar_give_two_zones_and_report_both_stages() -> None:
    stages = _Stages()
    result = analyze_shown_feeding_zones(_shown(DUMBBELL), DUMBBELL, None, stages)
    assert len(result.zones) >= 2
    assert len(result.necks) == 1
    assert stages.names == [STAGE_HOT_SPOTS, STAGE_ZONE_MODULI]


def test_a_single_cube_gives_one_zone() -> None:
    result = analyze_shown_feeding_zones(_shown(CUBE), CUBE, None, _Stages())
    assert len(result.zones) == 1
    assert result.necks == ()


def test_the_prominence_threshold_is_passed_on() -> None:
    result = analyze_shown_feeding_zones(_shown(DUMBBELL), DUMBBELL, 0.01, _Stages())
    assert result.requested_min_prominence_m == 0.01


def test_another_mesh_than_the_field_is_an_error_not_a_result() -> None:
    shown = _shown(DUMBBELL)
    far = _surface(t0.boxes_union_mesh((((1.0, 1.0, 1.0), (1.04, 1.04, 1.04)),)))
    with pytest.raises(ValueError, match="not the one the distance field"):
        analyze_shown_feeding_zones(shown, far, None, _Stages())


def test_another_mesh_that_encloses_the_field_gives_a_warning_not_an_error() -> None:
    # The mesh check is only one of bounding boxes: a box around the whole dumbbell holds all
    # its solid voxels, so the job returns zones, and the voxel-volume warning points at it.
    shown = _shown(DUMBBELL)
    big_box = _surface(t0.boxes_union_mesh((((-0.01, -0.01, -0.01), (0.17, 0.07, 0.07)),)))
    result = analyze_shown_feeding_zones(shown, big_box, None, _Stages())
    assert len(result.zones) >= 2
    assert MODULUS_VOLUME_DEVIATION_QUANTITY in {w.quantity for w in result.warnings}
    right = analyze_shown_feeding_zones(shown, DUMBBELL, None, _Stages())
    assert MODULUS_VOLUME_DEVIATION_QUANTITY not in {w.quantity for w in right.warnings}


def test_the_worker_reports_a_value_error_as_a_failure() -> None:
    shown = _shown(DUMBBELL)
    far = _surface(t0.boxes_union_mesh((((1.0, 1.0, 1.0), (1.04, 1.04, 1.04)),)))
    worker = JobWorker(lambda stage: analyze_shown_feeding_zones(shown, far, None, stage))
    results: list[object] = []
    errors: list[BaseException] = []
    worker.succeeded.connect(results.append)
    worker.failed.connect(errors.append)
    worker.run()  # in this thread
    assert results == []
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert "not the one the distance field" in str(errors[0])


def test_the_job_runs_in_the_worker_and_returns_the_result() -> None:
    shown = _shown(DUMBBELL)
    worker = JobWorker(lambda stage: analyze_shown_feeding_zones(shown, DUMBBELL, None, stage))
    results: list[object] = []
    stages: list[str] = []
    worker.succeeded.connect(results.append)
    worker.stage_changed.connect(stages.append)
    worker.run()
    assert stages == [STAGE_HOT_SPOTS, STAGE_ZONE_MODULI]
    (result,) = results
    assert len(result.zones) >= 2  # type: ignore[attr-defined]


def test_stored_field_gives_the_zones_of_the_field_in_memory(tmp_path: Path) -> None:
    stl = tmp_path / "dumbbell.stl"
    DUMBBELL.to_trimesh().export(stl, file_type="stl")
    registry = ReaderRegistryProvider()
    opened = create_project(stl, "m", tmp_path / "d.mrcast", registry, _Stages())
    # The same analysis the window stores: automatic resolution, field stored as float32.
    stored = analysis_worker.analyze_project(
        opened.path, opened.loaded, registry, AUTOMATIC, _Stages()
    )
    record = stored.loaded.project.analyses[0]
    opened_stored = type(opened)(path=opened.path, loaded=stored.loaded, result=opened.result)

    from_file = analyze_stored_feeding_zones(opened_stored, record, None, _Stages())
    in_memory_field: DistanceField = stored.run.analysis.field
    in_memory = analyze_shown_feeding_zones(
        ShownAnalysis.from_record(record, in_memory_field), opened.result.mesh, None, _Stages()
    )

    # float32 distances converted to float64 (load_distance_field) against the float64 field
    # of the run: the voxels are the same, so the zones and hot spots are the same.
    assert load_distance_field(stored.loaded, record).grid.shape == in_memory_field.grid.shape
    assert len(from_file.zones) == len(in_memory.zones) >= 2
    assert np.array_equal(from_file.hot_spots.zones, in_memory.hot_spots.zones)
    for stored_zone, memory_zone in zip(from_file.zones, in_memory.zones, strict=True):
        assert stored_zone.index == memory_zone.index
        assert stored_zone.volume_m3 == memory_zone.volume_m3
        assert stored_zone.inscribed_radius_m == pytest.approx(
            memory_zone.inscribed_radius_m, rel=1e-6
        )
