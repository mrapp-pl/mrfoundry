"""Tests of the convergence and feeding-route jobs on a small T0 model."""

from __future__ import annotations

import pytest

from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.app import feeding_zone_extras_job
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_FEEDING_ROUTES,
    STAGE_HOT_SPOT_CONVERGENCE,
    convergence_cell_limit_error,
    run_feeding_routes,
    run_hot_spot_convergence,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    DEFAULT_ALIGNMENT,
    MAX_CELLS,
    CellLimitError,
    generate_voxel_grid,
    layout_voxel_grid,
)
from mrfoundry.workflow import analyze_casting_model

H = 0.01
"""Coarse spacing in meters; h/2 is about 8 times more voxels, so keep it large."""

H_ROUTES = 0.005
"""Spacing at which the model splits into two or more zones (no h/2 here)."""

_BOXES = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
"""Two cubes joined by a bar."""

_MESH = t0.boxes_union_mesh(_BOXES)
MESH = SurfaceMesh.from_arrays(_MESH.vertices, _MESH.faces, merge_vertices=False)


class _Stages:
    def __init__(self) -> None:
        self.names: list[str] = []

    def __call__(self, stage: str) -> None:
        self.names.append(stage)


def _shown(h: float = H) -> ShownAnalysis:
    return ShownAnalysis.from_model_analysis(analyze_casting_model(MESH, h))


def test_convergence_at_5_mm_ends_without_warnings() -> None:
    shown = _shown(H_ROUTES)
    stages = _Stages()
    result = run_hot_spot_convergence(shown, MESH, None, stages)
    assert stages.names == [STAGE_HOT_SPOT_CONVERGENCE]
    assert result.coarse.field.grid.shape == shown.shape
    assert result.fine.field.grid.inside_count > result.coarse.field.grid.inside_count
    assert (result.comparison.coarse_count, result.comparison.fine_count) == (2, 2)
    assert result.comparison.agrees
    assert not result.has_warnings


def _box_and_spacing(spacing_m: float) -> tuple[SurfaceMesh, tuple[float, float, float], int]:
    """The box of issue #3065 (100 x 80 x 60 mm), its spacing at h and its cells at h."""
    box = t0.boxes_union_mesh([((0.0, 0.0, 0.0), (0.1, 0.08, 0.06))])
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces, merge_vertices=False)
    layout = layout_voxel_grid(mesh.bounds_m, spacing_m, DEFAULT_ALIGNMENT)
    return mesh, layout.spacing_m, layout.cell_count


def test_a_check_over_the_cell_limit_is_known_from_the_layout() -> None:
    """The numbers of issue #3065: 108 950 880 cells at h/2, not 8 x 13 794 480 = 110 355 840."""
    mesh, spacing_m, cells = _box_and_spacing(0.00033)
    assert cells == 13_794_480
    error = convergence_cell_limit_error(mesh, spacing_m)
    assert isinstance(error, CellLimitError)
    assert str(error) == (
        "the grid would have 108950880 cells, more than max_cells=100000000; "
        "use a coarser spacing or raise max_cells"
    )


def test_a_check_just_below_the_cell_limit_is_not_refused() -> None:
    """99 896 448 cells at h/2 fit, although 8 times the cells at h are more than the limit."""
    mesh, spacing_m, cells = _box_and_spacing(0.000339)
    assert 8 * cells > MAX_CELLS
    assert convergence_cell_limit_error(mesh, spacing_m) is None


def test_the_cell_limit_of_the_check_is_that_of_the_grid_generator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same grid size, the same limit and the same text as the generator of the check."""
    shown = _shown()
    half_m = [step / 2 for step in shown.spacing_m]
    cells = generate_voxel_grid(MESH, half_m).grid.cell_count
    monkeypatch.setattr(feeding_zone_extras_job, "MAX_CELLS", cells)
    assert convergence_cell_limit_error(MESH, shown.spacing_m) is None
    monkeypatch.setattr(feeding_zone_extras_job, "MAX_CELLS", cells - 1)
    error = convergence_cell_limit_error(MESH, shown.spacing_m)
    with pytest.raises(CellLimitError) as raised:
        generate_voxel_grid(MESH, half_m, max_cells=cells - 1)
    assert str(error) == str(raised.value)


def test_convergence_at_10_mm_warns_that_the_hot_spot_count_changes() -> None:
    # At h = 10 mm the bar is not resolved: one hot spot on the coarse grid, two on the
    # fine one. The comparison must say so (rule 11), not stay silent.
    result = run_hot_spot_convergence(_shown(), MESH, None, _Stages())
    assert (result.comparison.coarse_count, result.comparison.fine_count) == (1, 2)
    assert not result.comparison.agrees
    assert result.has_warnings


def test_convergence_rejects_an_invalid_threshold() -> None:
    with pytest.raises(ValueError, match="min_prominence_m"):
        run_hot_spot_convergence(_shown(), MESH, -1.0, _Stages())


def test_feeding_routes_for_chosen_riser_zone() -> None:
    analysis = find_hot_spots(_shown(H_ROUTES).field)
    count = len(analysis.hot_spots)
    assert count >= 2
    stages = _Stages()
    result = run_feeding_routes(analysis, [1], stages)
    assert stages.names == [STAGE_FEEDING_ROUTES]
    assert result.route(1) is None
    assert all(result.route(z) is not None for z in range(2, count + 1))


@pytest.mark.parametrize("bad", [0, 99, -1])
def test_unknown_riser_zone_raises_before_any_work(bad: int) -> None:
    analysis = find_hot_spots(_shown(H_ROUTES).field)
    stages = _Stages()
    with pytest.raises(ValueError, match="not a zone label"):
        run_feeding_routes(analysis, [1, bad], stages)
    assert stages.names == []


def test_convergence_passes_the_number_of_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def study(mesh: SurfaceMesh, spacing_m: object, **options: object) -> None:
        parallel = options["parallel"]
        assert isinstance(parallel, int)
        seen.append(parallel)

    monkeypatch.setattr(feeding_zone_extras_job, "hot_spot_convergence", study)
    monkeypatch.setattr(feeding_zone_extras_job, "analysis_threads", lambda: 7)
    shown = _shown()
    run_hot_spot_convergence(shown, MESH, None, _Stages(), threads=3)
    run_hot_spot_convergence(shown, MESH, None, _Stages())  # all available, as mrf hot-spots
    assert seen == [3, 7]
