"""One thinnest-wall value for the desktop app and the ``mrf`` command (QA, wave 3).

The STEP solid is a 100 x 80 x 50 mm box with a cylinder of 40 mm diameter and height on top,
generated with ``mrfoundry.cad`` in ``tmp_path`` (no CAD file is committed). Its thinnest
relevant wall is the cylinder, 40 mm. Before the automatic spacing refined the grid, the
default grid (9.1 mm voxels) reported 62.6 mm without a warning, and the desktop app showed
a different value (55 mm) from the ``mrf analyze`` command.

Wave 5 (finding F1): with a 60 mm tall cylinder the default path reported 32.19 mm
(1.14 voxels below 40 mm), "settled", without a warning: a coarser grid replaced the finer
one it was checked against. Both heights are now estimated within one voxel and within the
stated uncertainty that every estimate carries.
"""

from pathlib import Path

import pytest

from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.cad import make_box_with_cylinder, write_step
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.workflow import (
    ImportResult,
    analyze_casting_model,
    create_project_from_import,
    import_casting_model,
    run_distance_analysis,
)

CYLINDER_D_M = 0.04
CYLINDER_HEIGHTS_M = (0.04, 0.06)
"""The cylinder as tall as its diameter (wave 3) and 60 mm tall (wave-5 finding F1)."""
CURVED_WALL_TOLERANCE_VOXELS = 2.0
"""Accuracy bound of the estimate on a curved wall (see ``mrfoundry.mesh.generate``)."""


@pytest.fixture(scope="module")
def step_import(tmp_path_factory: pytest.TempPathFactory) -> ImportResult:
    path = tmp_path_factory.mktemp("step") / "box_with_cylinder.step"
    write_step(make_box_with_cylinder(cylinder_d_m=CYLINDER_D_M, cylinder_h_m=CYLINDER_D_M), path)
    return import_casting_model(path, registry=build_reader_registry())


@pytest.fixture(scope="module")
def step_mesh(step_import: ImportResult) -> SurfaceMesh:
    return step_import.mesh


def test_default_path_estimates_the_cylinder_within_tolerance(step_mesh: SurfaceMesh) -> None:
    analysis = analyze_casting_model(step_mesh).analysis
    assert analysis.thinnest_wall_source == "estimated"
    assert analysis.thinnest_wall_m is not None
    assert analysis.wall_estimate is not None
    h = analysis.wall_estimate.spacing_m
    assert abs(analysis.thinnest_wall_m - CYLINDER_D_M) <= CURVED_WALL_TOLERANCE_VOXELS * h
    assert analysis.generated is not None
    assert analysis.generated.estimate_stable is True
    assert not analysis.warnings
    count = analysis.voxels_across_thinnest_wall
    assert count is not None
    assert count >= analysis.min_voxels_across_wall


@pytest.mark.parametrize("height_m", CYLINDER_HEIGHTS_M, ids=["h40mm", "h60mm"])
def test_default_path_estimates_the_cylinder_within_one_voxel_and_its_uncertainty(
    height_m: float, tmp_path: Path
) -> None:
    path = tmp_path / "box_with_cylinder.step"
    write_step(make_box_with_cylinder(cylinder_d_m=CYLINDER_D_M, cylinder_h_m=height_m), path)
    mesh = import_casting_model(path, registry=build_reader_registry()).mesh
    analysis = analyze_casting_model(mesh).analysis
    assert analysis.thinnest_wall_source == "estimated"
    assert analysis.thinnest_wall_m is not None
    assert analysis.thinnest_wall_uncertainty_m is not None
    assert not analysis.warnings
    # The voxels that the wall was estimated on; the analyzed grid is finer.
    assert analysis.wall_estimate is not None
    h = analysis.wall_estimate.spacing_m
    assert h > analysis.grid.max_spacing_m
    error_m = abs(analysis.thinnest_wall_m - CYLINDER_D_M)
    assert error_m <= h
    assert error_m <= analysis.thinnest_wall_uncertainty_m


def test_app_and_command_report_the_same_thinnest_wall(
    step_import: ImportResult, step_mesh: SurfaceMesh, tmp_path: Path
) -> None:
    project = tmp_path / "casting.mrcast"
    create_project_from_import(step_import, project)
    record = run_distance_analysis(project, registry=build_reader_registry()).record

    # Without a project the window runs the same workflow analysis, unstored.
    app = analyze_casting_model(step_mesh).analysis

    assert record.grid["shape"] == list(app.grid.shape)
    assert record.spacing_m == app.grid.spacing_m
    assert record.thinnest_wall_m == app.thinnest_wall_m
    assert record.thinnest_wall_source == app.thinnest_wall_source
    assert record.voxels_across_thinnest_wall == app.voxels_across_thinnest_wall
    assert record.thinnest_wall_uncertainty_m == app.thinnest_wall_uncertainty_m
    assert record.max_distance_m == pytest.approx(app.max_distance_m, rel=1e-12)
    # The generator decided the value; the analysis carried it unchanged.
    assert app.generated is not None
    assert app.thinnest_wall_m == app.generated.thinnest_wall_m


def test_a_given_wall_is_used_as_given(step_import: ImportResult, tmp_path: Path) -> None:
    project = tmp_path / "given.mrcast"
    create_project_from_import(step_import, project)
    record = run_distance_analysis(
        project, registry=build_reader_registry(), thinnest_wall_m=CYLINDER_D_M
    ).record
    assert record.thinnest_wall_m == CYLINDER_D_M
    assert record.thinnest_wall_source == "given"
    assert record.thinnest_wall_uncertainty_m is None
    assert max(record.spacing_m) <= CYLINDER_D_M / record.min_voxels_across_wall
    generation = record.grid["generation"]
    assert isinstance(generation, dict)
    assert generation["estimate_passes"] == []
    assert record.warnings == []
