"""Memory of grid generation: the bound per cell and the chunked steps (issue #239, finding 4).

Before the fix a plate-like grid needed 76 to 198 bytes per cell in the fill (one large
face triangle was filled in one piece) and 89 to 137 bytes per cell in the thinnest-wall
estimate (every ridge candidate held its own index arrays), far above the 25 bytes per
cell the cell limit was justified with.
"""

import importlib
import tracemalloc
from types import ModuleType

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh import Alignment, GridLayout, generate_voxel_grid, layout_voxel_grid
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
from mrfoundry.mesh.resolution import estimate_thinnest_wall

# ``mrfoundry.mesh.voxelize`` is also the name of a function the package re-exports, so the
# attribute path gives the function: take the modules themselves.
voxelize_module: ModuleType = importlib.import_module("mrfoundry.mesh.voxelize")
resolution_module: ModuleType = importlib.import_module("mrfoundry.mesh.resolution")
fill_check_module: ModuleType = importlib.import_module("mrfoundry.mesh.fill_check")

SPACING_M = 0.001

SMALL_CHUNK = 4096
"""Pairs, ridge candidates and fill-check samples per step in the memory test: small, so
that the working memory that does not grow with the grid stays below ``SLACK_BYTES``."""

SLACK_BYTES = 4_000_000
"""Allowance for the parts that do not grow with the grid in the memory test: the chunks of
``SMALL_CHUNK`` elements (a few hundred bytes each, about 1 MB each step) and Python
objects."""


def _rotated(mesh: SurfaceMesh, seed: int) -> SurfaceMesh:
    rotation = Rotation.random(random_state=np.random.default_rng(seed)).as_matrix()
    return SurfaceMesh.from_arrays(np.asarray(mesh.vertices_m) @ rotation.T, mesh.faces)


def _layout(mesh: SurfaceMesh, spacing_m: float) -> GridLayout:
    corners = mesh.triangles_m.reshape(-1, 3)
    bounds = np.stack([corners.min(axis=0), corners.max(axis=0)])
    return layout_voxel_grid(bounds, (spacing_m,) * 3, Alignment.none(), padding_voxels=1)


@pytest.mark.parametrize(
    ("mesh", "spacing_m"),
    [
        (t0.plate(0.004, 0.06, 0.05).mesh, SPACING_M),
        (_rotated(t0.sphere(0.03).mesh, 1), 0.002),
        (_rotated(t0.l_junction(0.02, 0.1, 0.04).mesh, 2), 0.003),
    ],
)
@pytest.mark.parametrize("chunk", [1, 7, 1000])
def test_fill_is_the_same_in_any_chunks(
    monkeypatch: pytest.MonkeyPatch, mesh: SurfaceMesh, spacing_m: float, chunk: int
) -> None:
    # Chunks smaller than a triangle split its columns (a plate face spans the grid).
    layout = _layout(mesh, spacing_m)
    weights = find_shells(mesh).face_weights
    expected = [voxelize_module.fill_material(mesh.triangles_m, layout, w) for w in (None, weights)]
    monkeypatch.setattr(voxelize_module, "_PAIR_CHUNK", chunk)
    for w, reference in zip((None, weights), expected, strict=True):
        filled = voxelize_module.fill_material(mesh.triangles_m, layout, w)
        np.testing.assert_array_equal(filled.grid.mask, reference.grid.mask)
        assert filled.stacked_volume_m3 == reference.stacked_volume_m3
        assert filled.grid.inside_count > 0


def _fine_shuffled_plate(subdivisions: int) -> SurfaceMesh:
    """A one-voxel plate split into many small triangles, stored in random order."""
    plate = t0.plate(SPACING_M, 0.06, 0.05).mesh
    fine = trimesh.Trimesh(np.asarray(plate.vertices_m), np.asarray(plate.faces), process=False)
    for _ in range(subdivisions):
        fine = fine.subdivide()
    faces = np.asarray(fine.faces)
    order = np.random.default_rng(5).permutation(len(faces))
    return SurfaceMesh.from_arrays(np.asarray(fine.vertices), faces[order])


def test_fill_does_not_depend_on_the_face_order(monkeypatch: pytest.MonkeyPatch) -> None:
    mesh = _fine_shuffled_plate(4)
    layout = _layout(mesh, SPACING_M)
    weights = find_shells(mesh).face_weights
    order = np.random.default_rng(6).permutation(len(mesh.faces))
    reordered = SurfaceMesh.from_arrays(np.asarray(mesh.vertices_m), np.asarray(mesh.faces)[order])
    monkeypatch.setattr(voxelize_module, "_PAIR_CHUNK", 97)
    for w in (None, weights):
        first = voxelize_module.fill_material(mesh.triangles_m, layout, w)
        second = voxelize_module.fill_material(
            reordered.triangles_m, layout, None if w is None else w[order]
        )
        np.testing.assert_array_equal(first.grid.mask, second.grid.mask)
        assert first.stacked_volume_m3 == second.stacked_volume_m3
        assert first.grid.inside_count > 0


def test_fill_chunks_of_small_triangles_touch_compact_ranges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Review of issue #239, finding 4: with the faces in random order, a chunk of many
    # small triangles from all over the part spanned the whole crossing array, and every
    # chunk binned (and added) all of it. Ordered by their first column, a chunk touches
    # the x rows of its own triangles and the few rows they reach into, so with chunks of
    # several rows the chunks bin about the crossing array once in all.
    mesh = _fine_shuffled_plate(4)
    layout = _layout(mesh, SPACING_M)
    nx, ny, nz = layout.shape
    crossing_cells = nx * ny * (nz + 1)
    binned: list[int] = []
    bincount = np.bincount

    def counting_bincount(x: object, weights: object = None, minlength: int = 0) -> object:
        binned.append(minlength)
        return bincount(x, weights=weights, minlength=minlength)  # type: ignore[call-overload]

    monkeypatch.setattr(voxelize_module, "_PAIR_CHUNK", 2048)
    monkeypatch.setattr(voxelize_module.np, "bincount", counting_bincount)
    voxelize_module.fill_material(mesh.triangles_m, layout)
    assert len(binned) >= 4
    assert sum(binned) <= 2 * crossing_cells


@pytest.mark.parametrize(
    ("mesh", "spacing_m"),
    [
        (t0.plate(0.004, 0.08, 0.06).mesh, SPACING_M),
        (_rotated(t0.t_junction(0.02, 0.1, 0.08, 0.04).mesh, 3), 0.003),
        (_rotated(t0.cylinder(0.02, 0.06, sections=64).mesh, 4), 0.002),
    ],
)
@pytest.mark.parametrize("batch", [1, 7, 1000])
def test_wall_estimate_is_the_same_in_any_batches(
    monkeypatch: pytest.MonkeyPatch, mesh: SurfaceMesh, spacing_m: float, batch: int
) -> None:
    grid = generate_voxel_grid(mesh, spacing_m).grid
    expected = estimate_thinnest_wall(grid)
    monkeypatch.setattr(resolution_module, "_CANDIDATE_BATCH", batch)
    assert estimate_thinnest_wall(grid) == expected


def test_peak_bytes_per_cell_is_derived_from_the_array_types() -> None:
    # The ridge test with every cell a candidate: the float64 field and the grid mask, plus
    # four 8-byte arrays of the candidates while they are sorted (module docstring).
    assert PEAK_BYTES_PER_CELL == 8 + 1 + 4 * 8


@pytest.mark.parametrize(
    ("solid", "cells"),
    [
        # One voxel thick: the plate faces span the whole grid (worst case of the fill).
        (t0.plate(0.001, 0.6, 0.6), (602, 602, 3)),
        # Four voxels thick: a third of the cells are ridge candidates.
        (t0.plate(0.004, 0.4, 0.4), (402, 402, 6)),
        (t0.cube(0.1), (102, 102, 102)),
    ],
)
def test_peak_memory_is_bounded_per_cell(
    monkeypatch: pytest.MonkeyPatch, solid: t0.T0Solid, cells: tuple[int, int, int]
) -> None:
    # The memory that grows with the grid stays within PEAK_BYTES_PER_CELL per cell; the
    # parts that do not are made small, so the bound shows on a grid of about a million
    # cells. Before the fix the one-voxel plate took 198 bytes per cell in the fill and the
    # four-voxel plate 133 in the estimate.
    monkeypatch.setattr(voxelize_module, "_PAIR_CHUNK", SMALL_CHUNK)
    monkeypatch.setattr(resolution_module, "_CANDIDATE_BATCH", SMALL_CHUNK)
    monkeypatch.setattr(fill_check_module, "_MIN_SAMPLES", SMALL_CHUNK)
    monkeypatch.setattr(fill_check_module, "_MAX_SAMPLES", SMALL_CHUNK)
    mesh = solid.mesh
    tracemalloc.start()
    try:
        generated = generate_voxel_grid(mesh, SPACING_M)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert generated.grid.shape == cells
    assert generated.wall_estimate is not None
    assert peak <= PEAK_BYTES_PER_CELL * generated.grid.mask.size + SLACK_BYTES
