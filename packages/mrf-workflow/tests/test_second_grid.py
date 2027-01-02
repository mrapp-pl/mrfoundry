"""A second, finer automatic grid where the first one leaves hot spots open."""

import time
import weakref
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
    STAGE_GRID_GENERATION,
    STAGE_MODULUS,
    analyze_casting_model,
    analyze_hot_spots,
    create_project_from_import,
    distance_analysis,
    import_casting_model,
    run_distance_analysis,
)
from mrfoundry.workflow.distance_analysis import FINER_GRID_MEMORY_QUANTITY, STAGE_FINER_GRID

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


@pytest.mark.parametrize(
    "step", ["generate_voxel_grid", "analyze_distance_field", "attribute_volume", "find_hot_spots"]
)
def test_too_little_memory_keeps_the_first_result(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Whatever step of the second pass, or the check before it, runs out of memory."""
    alone = analyze_casting_model(RESOLVED, 0.0017)
    real = getattr(distance_analysis, step)
    calls = 0

    def with_little_memory(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        # Before the finer grid replaces the first one, the volume is needed only for the finer one.
        if calls == (1 if step in {"attribute_volume", "find_hot_spots"} else 2):
            raise MemoryError
        return real(*args, **kwargs)

    fields: list[weakref.ref[Any]] = []
    analyze = getattr(distance_analysis, "analyze_distance_field")  # noqa: B009

    def remembered(*args: Any, **kwargs: Any) -> Any:
        analysis = analyze(*args, **kwargs)
        fields.append(weakref.ref(analysis.field))
        return analysis

    monkeypatch.setattr(distance_analysis, "analyze_distance_field", remembered)
    if step == "analyze_distance_field":
        real = remembered

    modulus = getattr(distance_analysis, "casting_modulus")  # noqa: B009

    def with_one_field(*args: Any, **kwargs: Any) -> Any:
        # The field of the finer grid is gone before the first result is finished.
        assert sum(field() is not None for field in fields) == 1
        return modulus(*args, **kwargs)

    monkeypatch.setattr(distance_analysis, "casting_modulus", with_one_field)
    monkeypatch.setattr(distance_analysis, step, with_little_memory)
    result = analyze_casting_model(RESOLVED)
    assert result.first_grid is None
    assert result.analysis.grid.cell_count <= FIRST_CELLS
    assert result.modulus.modulus_m == pytest.approx(alone.modulus.modulus_m, rel=1e-6)
    (warning,) = [w for w in result.warnings if w.quantity == FINER_GRID_MEMORY_QUANTITY]
    assert warning.value == result.analysis.grid.cell_count
    assert "not enough memory" in warning.message
    monkeypatch.undo()
    quantities = {w.quantity for w in analyze_hot_spots(result, RESOLVED).warnings}
    assert HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY in quantities


def test_an_analysis_with_enough_memory_has_no_warning_about_it() -> None:
    for mesh in (RESOLVED, CLEAR):
        warnings = analyze_casting_model(mesh).warnings
        assert FINER_GRID_MEMORY_QUANTITY not in {w.quantity for w in warnings}


def test_a_barely_finer_grid_is_not_made(monkeypatch: pytest.MonkeyPatch) -> None:
    first = analyze_casting_model(RESOLVED).first_grid
    assert first is not None
    for factor, refined in ((1.9, False), (2.1, True)):
        monkeypatch.setattr(distance_analysis, "REFINED_GRID_CELLS", int(factor * first.cell_count))
        stages: list[str] = []
        result = analyze_casting_model(RESOLVED, report_stage=stages.append)
        assert (STAGE_FINER_GRID in stages) == refined
        assert (result.first_grid is not None) == refined


def test_the_timings_hold_a_dropped_second_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    pause_s = 0.3
    calls = 0

    def slow_and_out_of_memory(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            time.sleep(pause_s)
            raise MemoryError
        return generate_voxel_grid(*args, **kwargs)

    monkeypatch.setattr(distance_analysis, "generate_voxel_grid", slow_and_out_of_memory)
    result = analyze_casting_model(RESOLVED)
    assert result.first_grid is None
    assert result.timings_s[STAGE_GRID_GENERATION] > pause_s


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
    # The grid record is plain JSON: a value that is no length in millimeters is no first grid.
    unusable: list[Any] = [None, [], [0.0], [-1.0], [float("inf")], [1e308], ["1"], [True], 0.001]
    for value in unusable:
        changed = {**record.grid, "first_grid": {**stored, "spacing_m": value}}
        assert record.model_copy(update={"grid": changed}).first_grid_spacing_m is None
