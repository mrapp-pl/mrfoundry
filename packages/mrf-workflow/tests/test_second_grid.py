"""A second, finer automatic grid where the first one leaves hot spots open."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.analysis.hot_spots import HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    STAGE_DISTANCE_FIELD,
    STAGE_FINER_GRID,
    STAGE_GRID_GENERATION,
    STAGE_MODULUS,
    analyze_casting_model,
    analyze_hot_spots,
    create_project_from_import,
    distance_analysis,
    import_casting_model,
    run_distance_analysis,
)

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
FIRST_CELLS = 20_000
SECOND_CELLS = 400_000


def _bar_with_waist(length_m: float, step_m: float) -> SurfaceMesh:
    """Two cubes of 30 mm joined by a bar that is lower than they are by ``step_m``: two hot
    spots, with a pass between them that is little narrower than the cubes."""
    edge = 0.03
    end = edge + length_m
    union = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (edge, edge, edge)),
            ((edge, 0.0, 0.0), (end, edge, edge - step_m)),
            ((end, 0.0, 0.0), (end + edge, edge, edge)),
        ]
    )
    return SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)


RESOLVED = _bar_with_waist(0.020, 0.004)
"""The second grid shows both hot spots."""
STILL_OPEN = _bar_with_waist(0.028, 0.002)
"""The second grid leaves them open too."""
CLEAR = _bar_with_waist(0.020, 0.008)
"""The first grid shows both hot spots."""


@pytest.fixture(autouse=True)
def _small_grids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(distance_analysis, "ANALYSIS_GRID_CELLS", FIRST_CELLS)
    monkeypatch.setattr(distance_analysis, "REFINED_GRID_CELLS", SECOND_CELLS)


def _open_zones(mesh: SurfaceMesh, spacing_m: float | None = None) -> tuple[int, int]:
    """The number of hot spots, and of warnings about maxima that the grid leaves open."""
    result = analyze_casting_model(mesh, spacing_m)
    zones = analyze_hot_spots(result, mesh)
    quantities = [w.quantity for w in zones.warnings]
    return len(zones.hot_spots.hot_spots), quantities.count(HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY)


def test_open_maxima_get_a_second_grid() -> None:
    stages: list[str] = []
    result = analyze_casting_model(RESOLVED, report_stage=stages.append)
    first = result.first_grid
    assert first is not None
    assert first.cell_count <= FIRST_CELLS
    assert first.open_zones == 1
    assert 0.9 * SECOND_CELLS < result.analysis.grid.cell_count <= SECOND_CELLS
    assert max(first.spacing_m) > 2.0 * result.analysis.grid.max_spacing_m
    assert stages == [
        STAGE_GRID_GENERATION,
        STAGE_DISTANCE_FIELD,
        STAGE_FINER_GRID,
        STAGE_DISTANCE_FIELD,
        STAGE_MODULUS,
    ]
    # The first grid alone finds one hot spot and warns; the second one finds both.
    assert _open_zones(RESOLVED, max(first.spacing_m)) == (1, 1)
    assert _open_zones(RESOLVED) == (2, 0)


def test_there_is_one_refinement_and_the_warning_stays() -> None:
    stages: list[str] = []
    result = analyze_casting_model(STILL_OPEN, report_stage=stages.append)
    assert stages.count(STAGE_FINER_GRID) == 1
    assert result.first_grid is not None
    assert _open_zones(STILL_OPEN) == (1, 1)


def test_a_clear_first_grid_is_kept() -> None:
    stages: list[str] = []
    result = analyze_casting_model(CLEAR, report_stage=stages.append)
    assert STAGE_FINER_GRID not in stages
    assert result.first_grid is None
    assert result.analysis.grid.cell_count <= FIRST_CELLS


def test_a_given_spacing_is_never_refined() -> None:
    stages: list[str] = []
    result = analyze_casting_model(RESOLVED, 0.0017, report_stage=stages.append)
    assert STAGE_FINER_GRID not in stages
    assert result.first_grid is None


def test_a_given_wall_gets_the_second_grid_too() -> None:
    result = analyze_casting_model(RESOLVED, thinnest_wall_m=0.026)
    assert result.first_grid is not None
    assert result.analysis.thinnest_wall_m == 0.026


def test_too_little_memory_keeps_the_first_result(monkeypatch: pytest.MonkeyPatch) -> None:

    def with_little_memory(*args: Any, **kwargs: Any) -> Any:
        if kwargs["refine_to_cells"] == SECOND_CELLS:
            raise MemoryError
        return generate_voxel_grid(*args, **kwargs)

    monkeypatch.setattr(distance_analysis, "generate_voxel_grid", with_little_memory)
    result = analyze_casting_model(RESOLVED)
    assert result.first_grid is None
    assert result.analysis.grid.cell_count <= FIRST_CELLS
    warnings = analyze_hot_spots(result, RESOLVED).warnings
    assert HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY in {w.quantity for w in warnings}


@pytest.mark.parametrize(("mesh", "refined"), [(RESOLVED, True), (CLEAR, False)])
def test_the_project_says_that_there_was_a_second_grid(
    tmp_path: Path, mesh: SurfaceMesh, refined: bool
) -> None:
    registry = ReaderRegistry([StlReader()])
    stl = tmp_path / "bar.stl"
    mesh.to_trimesh().export(stl, file_type="stl")
    path = tmp_path / "bar.mrcast"
    imported = import_casting_model(stl, "m", registry=registry, now=NOW)
    create_project_from_import(imported, path, now=NOW)
    run_distance_analysis(path, registry=registry, now=NOW)
    (record,) = load_project(path).project.analyses
    stored: Any = record.grid.get("first_grid")
    if not refined:
        assert stored is None
        return
    assert stored["refined_because_of"] == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
    assert stored["cell_count"] <= FIRST_CELLS
    assert stored["open_zones"] == 1
    first_m = record.first_grid_spacing_m
    assert first_m is not None
    assert first_m == max(stored["spacing_m"])
    assert first_m > 2.0 * max(record.spacing_m)
