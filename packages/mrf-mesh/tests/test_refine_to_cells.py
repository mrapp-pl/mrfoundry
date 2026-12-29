"""A grid with few cells is refined to a number of cells, in one step from the settled wall."""

from itertools import pairwise

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.generate import finer_spacing_possible
from mrfoundry.mesh.resolution import MIN_VOXELS_ACROSS_WALL

CELLS = 100_000


def _box(*size_m: float) -> SurfaceMesh:
    box = trimesh.creation.box(size_m)
    return SurfaceMesh.from_arrays(box.vertices, box.faces)


@pytest.mark.parametrize(
    "size_m", [(0.1, 0.07, 0.03), (0.002, 0.002, 0.002), (3.0, 0.04, 0.04), (0.4, 0.4, 0.05)]
)
def test_a_small_grid_gets_the_cells(size_m: tuple[float, float, float]) -> None:
    surface = _box(*size_m)
    plain = generate_voxel_grid(surface)
    refined = generate_voxel_grid(surface, refine_to_cells=CELLS)
    assert plain.grid.cell_count < 0.5 * CELLS
    assert 0.8 * CELLS < refined.grid.cell_count <= CELLS
    assert refined.spacing_mode == "auto"
    assert refined.thinnest_wall_source == "estimated"
    assert not refined.warnings
    # The wall is still the one of the grid that the search settled on.
    assert refined.estimate_passes == plain.estimate_passes
    assert refined.thinnest_wall_m == plain.thinnest_wall_m
    assert refined.thinnest_wall_uncertainty_m == plain.thinnest_wall_uncertainty_m
    assert refined.wall_estimate == plain.wall_estimate
    assert refined.voxels_across_thinnest_wall is not None
    assert refined.voxels_across_thinnest_wall == pytest.approx(
        min(size_m) / refined.grid.max_spacing_m, rel=0.02
    )
    assert refined.to_provenance()["generation"]["refined_to_cells"] == CELLS


def test_more_cells_never_give_a_coarser_grid() -> None:
    surface = _box(0.1, 0.07, 0.03)
    edges_m = [
        generate_voxel_grid(surface, refine_to_cells=cells).grid.max_spacing_m
        for cells in (1, 1_000, 10_000, 30_000, 100_000, 300_000)
    ]
    assert edges_m[0] == generate_voxel_grid(surface).grid.max_spacing_m
    assert all(finer <= coarser for coarser, finer in pairwise(edges_m))
    assert edges_m[-1] < edges_m[0]


def test_a_grid_that_the_wall_needs_finer_is_kept() -> None:
    surface = _box(0.1, 0.07, 0.03)
    plain = generate_voxel_grid(surface)
    kept = generate_voxel_grid(surface, refine_to_cells=plain.grid.cell_count // 2)
    assert np.array_equal(kept.grid.mask, plain.grid.mask)
    assert kept.estimate_passes == plain.estimate_passes
    assert kept.refined_to_cells is None


def test_the_cell_limit_stays_the_limit() -> None:
    surface = _box(0.1, 0.07, 0.03)
    refined = generate_voxel_grid(surface, max_cells=50_000, refine_to_cells=CELLS)
    assert 40_000 < refined.grid.cell_count <= 50_000
    # The wall has its voxels, so there is nothing to warn of.
    assert refined.voxels_across_thinnest_wall is not None
    assert refined.voxels_across_thinnest_wall > MIN_VOXELS_ACROSS_WALL
    assert not refined.warnings
    # A wall that the limit leaves too few voxels: the warning is the same with the number.
    thin = _box(0.4, 0.4, 0.002)
    limited = generate_voxel_grid(thin, max_cells=20_000, refine_to_cells=CELLS)
    assert limited.grid.cell_count <= 20_000
    assert not finer_spacing_possible(limited.warnings)
    assert limited.warnings == generate_voxel_grid(thin, max_cells=20_000).warnings


def test_a_given_wall_is_refined_too_and_a_given_spacing_is_not() -> None:
    surface = _box(0.1, 0.07, 0.03)
    given = generate_voxel_grid(surface, thinnest_wall_m=0.03, refine_to_cells=CELLS)
    assert 0.8 * CELLS < given.grid.cell_count <= CELLS
    assert given.thinnest_wall_m == 0.03
    explicit = generate_voxel_grid(surface, 0.005, refine_to_cells=CELLS)
    assert np.array_equal(explicit.grid.mask, generate_voxel_grid(surface, 0.005).grid.mask)


def test_a_wall_far_thicker_than_the_model_is_taken() -> None:
    surface = _box(0.1, 0.07, 0.03)
    absurd = generate_voxel_grid(surface, thinnest_wall_m=1e305, refine_to_cells=CELLS)
    assert absurd.thinnest_wall_m == 1e305
    assert absurd.has_warnings


@pytest.mark.parametrize(("cells", "error"), [(0, ValueError), (1.5, TypeError), (True, TypeError)])
def test_a_number_that_is_no_count_is_refused(cells: int, error: type[Exception]) -> None:
    with pytest.raises(error, match="refine_to_cells"):
        generate_voxel_grid(_box(0.1, 0.07, 0.03), refine_to_cells=cells)
