"""Memory of grid generation: the bound per cell and the chunked steps (issue #239, finding 4).

Before the fix a plate-like grid needed 76 to 198 bytes per cell in the fill (one large
face triangle was filled in one piece) and 89 to 137 bytes per cell in the thinnest-wall
estimate (every ridge candidate held its own index arrays), far above the 25 bytes per
cell the cell limit was justified with.
"""

import tracemalloc

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh import (
    Alignment,
    GridLayout,
    fill_check,
    generate_voxel_grid,
    layout_voxel_grid,
    resolution,
    voxelization,
)
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
from mrfoundry.mesh.resolution import estimate_thinnest_wall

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
    expected = [voxelization.fill_material(mesh.triangles_m, layout, w) for w in (None, weights)]
    monkeypatch.setattr(voxelization, "_PAIR_CHUNK", chunk)
    for w, reference in zip((None, weights), expected, strict=True):
        filled = voxelization.fill_material(mesh.triangles_m, layout, w)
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
    monkeypatch.setattr(voxelization, "_PAIR_CHUNK", 97)
    for w in (None, weights):
        first = voxelization.fill_material(mesh.triangles_m, layout, w)
        second = voxelization.fill_material(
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

    monkeypatch.setattr(voxelization, "_PAIR_CHUNK", 2048)
    # ``voxelization`` calls ``np.bincount`` through the shared NumPy module, so patching
    # it there counts the calls of the fill.
    monkeypatch.setattr(np, "bincount", counting_bincount)
    voxelization.fill_material(mesh.triangles_m, layout)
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
    monkeypatch.setattr(resolution, "_CANDIDATE_BATCH", batch)
    assert estimate_thinnest_wall(grid) == expected


def _shapes() -> list[tuple[str, SurfaceMesh, float]]:
    """Walls, sections, hidden ridges and tilted solids, coarse and fine."""
    solids = [
        ("thin plate", t0.plate(0.001, 0.04, 0.03).mesh),
        ("plate", t0.plate(0.004, 0.06, 0.05).mesh),
        ("tilted plate", _rotated(t0.plate(0.004, 0.06, 0.05).mesh, 1)),
        ("tilted T", _rotated(t0.t_junction(0.02, 0.1, 0.08, 0.04).mesh, 3)),
        ("tilted L", _rotated(t0.l_junction(0.02, 0.1, 0.04).mesh, 2)),
        ("sphere", t0.sphere(0.03).mesh),
        ("tilted cylinder", _rotated(t0.cylinder(0.02, 0.06, sections=64).mesh, 4)),
    ]
    return [(f"{name} {h}", mesh, h) for name, mesh in solids for h in (0.0011, 0.0023, 0.004)]


@pytest.mark.parametrize(
    ("mesh", "spacing_m"), [pytest.param(m, h, id=name) for name, m, h in _shapes()]
)
def test_the_float32_field_gives_the_estimate_of_the_same_field_in_float64(
    mesh: SurfaceMesh, spacing_m: float
) -> None:
    # Issue #2620: the field computed here stays in float32, a given one is float64.
    grid = generate_voxel_grid(mesh, spacing_m).grid
    field_m = resolution._distance_field(grid)
    assert field_m.dtype == np.float32
    computed = estimate_thinnest_wall(grid)
    assert computed is not None
    assert computed == estimate_thinnest_wall(grid, distance_m=field_m.astype(np.float64))


def _two_equal_walls() -> SurfaceMesh:
    """Two separate walls, both 4 mm thick."""
    wall = t0.plate(0.004, 0.03, 0.02).mesh
    vertices = np.asarray(wall.vertices_m)
    faces = np.asarray(wall.faces)
    return SurfaceMesh.from_arrays(
        np.concatenate((vertices, vertices + np.array([0.0, 0.0, 0.03]))),
        np.concatenate((faces, faces + len(vertices))),
    )


@pytest.mark.parametrize("seed", [None, 1, 2, 3, 4, 5])
def test_ties_between_equal_walls_do_not_depend_on_the_type_of_the_field(seed: int | None) -> None:
    # float32 values are compared with each other only in the maximum filter, and there the order
    # is that of the same values in float64. Everything with a tolerance is computed in float64.
    # Here equal depths differ by the tolerance and a few float32 steps, so that rounding a
    # comparison to float32 changes its outcome.
    mesh = _two_equal_walls()
    grid = generate_voxel_grid(mesh if seed is None else _rotated(mesh, seed), SPACING_M).grid
    field = resolution._distance_field(grid)
    random = np.random.default_rng(7)
    lowered = 1.0 - resolution.DISTANCE_FIELD_RTOL * random.integers(0, 2, size=field.shape)
    steps = random.integers(-2, 3, size=field.shape) * np.spacing(field)
    noisy = np.where(grid.mask, field * lowered + steps, 0.0).astype(np.float32)
    in_float64 = noisy.astype(np.float64)
    for of_float32, of_float64 in zip(
        resolution._sorted_candidates(noisy, grid.mask),
        resolution._sorted_candidates(in_float64, grid.mask),
        strict=True,
    ):
        np.testing.assert_array_equal(of_float32, of_float64)
    assert resolution._ridges(noisy, grid) == resolution._ridges(in_float64, grid)


def test_the_estimate_needs_few_bytes_per_cell_of_the_box(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #2620: the field and a filtered copy of it in float32, and flags. In float64 it
    # was more than 16 bytes per cell and set the peak of the hot spot step.
    monkeypatch.setattr(resolution, "_CANDIDATE_BATCH", SMALL_CHUNK)
    grid = generate_voxel_grid(t0.cube(0.1).mesh, SPACING_M).grid
    estimate_thinnest_wall(grid)  # imports SciPy outside the measurement
    tracemalloc.start()
    try:
        estimate_thinnest_wall(grid)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak <= 10 * grid.mask.size + 1_000_000


def test_peak_bytes_per_cell_is_derived_from_the_array_types() -> None:
    # The ridge test with every cell a candidate: a float64 field and the grid mask, plus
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
    monkeypatch.setattr(voxelization, "_PAIR_CHUNK", SMALL_CHUNK)
    monkeypatch.setattr(resolution, "_CANDIDATE_BATCH", SMALL_CHUNK)
    monkeypatch.setattr(fill_check, "_MIN_SAMPLES", SMALL_CHUNK)
    monkeypatch.setattr(fill_check, "_MAX_SAMPLES", SMALL_CHUNK)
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
