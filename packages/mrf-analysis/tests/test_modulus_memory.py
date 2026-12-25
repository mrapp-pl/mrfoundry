"""Memory of the modulus step and its sampling paths (issue #241, finding 8).

Before the fix the surface attribution built the labels and coordinates of the 27 voxels
around every sampled voxel at once and the label array was copied three times as int64:
about 320 bytes per surface sample, 504 MB for a plate of 300 x 300 x 4 voxels.
"""

import importlib
import math
import tracemalloc
from types import ModuleType

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.analysis.modulus import attribute_surface, casting_modulus, region_modulus
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid, volume_fractions
from mrfoundry.mesh.surface_attribution import SURFACE_BORDER_WIDTH_QUANTITY

attribution_module: ModuleType = importlib.import_module("mrfoundry.mesh.surface_attribution")

SPACING_M = 0.001

AREA_RTOL = 1e-9
"""Relative tolerance of a cooling area that must equal the mesh area: floating-point
summation only. A numerical tolerance, not a physical constant."""

BYTES_PER_CELL = 4
"""Bound of the one-byte arrays of the grid that checking the labels and counting the
contact area take at once (module docstring, "Memory")."""

SMALL_CHUNK = 1024
"""Samples attributed at once in the memory test: small, so that the block stays below
``SLACK_BYTES``."""

SMALL_PAIR_CHUNK = 512
"""(Triangle, column) pairs of the volume fractions at once (about 1.7 kB each), as
``SMALL_CHUNK``."""

SMALL_TILE_CELLS = 1 << 13
"""Cells of a tile of the volume fractions (at most about 115 bytes each), as ``SMALL_CHUNK``."""

SLACK_BYTES = 2_000_000
"""Allowance for the block of ``SMALL_CHUNK`` samples (a few hundred bytes each) or of
``SMALL_PAIR_CHUNK`` pairs, the tile of ``SMALL_TILE_CELLS`` cells and Python objects."""


def _thin_plate(cells_across: int) -> tuple[t0.T0Solid, VoxelGrid]:
    """A plate 4 voxels thick and ``cells_across`` voxels wide and long (the review case)."""
    solid = t0.plate(4 * SPACING_M, cells_across * SPACING_M, cells_across * SPACING_M)
    return solid, generate_voxel_grid(solid.mesh, SPACING_M).grid


def _bodies(*boxes_m: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    """Boxes as separate bodies of one surface mesh, imported like an STL file (equal
    vertices merged, touching bodies separated)."""
    parts = [trimesh.creation.box(bounds=np.array(box)) for box in boxes_m]
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + offset for part, offset in zip(parts, offsets, strict=True)]),
    )
    separated, _ = separate_touching_bodies(mesh)
    return separated


def _sample_count(triangles_m: NDArray[np.float64], edge_m: float) -> int:
    samples = attribution_module._SurfaceSamples.of(triangles_m, edge_m)
    return sum(len(block.points) for block in samples.blocks(SMALL_CHUNK))


def _small_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Small blocks for the surface and for the volume, so that what grows with the grid
    dominates the memory of these small grids."""
    monkeypatch.setattr(attribution_module, "_CHUNK", SMALL_CHUNK)
    monkeypatch.setattr(volume_fractions, "_PAIR_CHUNK", SMALL_PAIR_CHUNK)
    monkeypatch.setattr(volume_fractions, "_TILE_CELLS", SMALL_TILE_CELLS)


def _halves(grid: VoxelGrid) -> NDArray[np.int64]:
    xs = grid.centers_m(0)
    labels: NDArray[np.int64] = np.where(grid.mask, np.where(xs[:, None, None] < 0.0, 1, 2), 0)
    return labels


def test_peak_memory_is_bounded_per_cell(monkeypatch: pytest.MonkeyPatch) -> None:
    solid, grid = _thin_plate(150)
    triangles = solid.mesh.triangles_m
    samples = _sample_count(triangles, SPACING_M)
    assert samples > grid.mask.size  # a thin plate: more samples than cells
    _small_blocks(monkeypatch)
    tracemalloc.start()
    try:
        result = casting_modulus(grid, triangles, reference_volume_m3=solid.volume_m3)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    # Before the fix: about 350 bytes per sample (226 MB for 200 x 200 x 4 voxels).
    assert peak <= BYTES_PER_CELL * grid.mask.size + SLACK_BYTES


def test_peak_memory_of_touching_bodies_is_bounded_per_cell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The thin plate split into two bodies: the internal-surface test runs block by block
    # too, and the faces where the halves touch are internal.
    half = 75 * SPACING_M
    thickness = 4 * SPACING_M
    mesh = _bodies(
        ((-half, -half, 0.0), (0.0, half, thickness)), ((0.0, -half, 0.0), (half, half, thickness))
    )
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    triangles = mesh.triangles_m
    assert _sample_count(triangles, SPACING_M) > grid.mask.size
    _small_blocks(monkeypatch)
    tracemalloc.start()
    try:
        result = casting_modulus(grid, triangles, reference_volume_m3=mesh.volume_m3)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.internal_area_m2 == pytest.approx(2 * thickness * 2 * half, rel=AREA_RTOL)
    assert result.cooling_area_m2 == pytest.approx(
        mesh.area_m2 - result.internal_area_m2, rel=AREA_RTOL
    )
    assert peak <= BYTES_PER_CELL * grid.mask.size + SLACK_BYTES


@pytest.mark.parametrize("chunk", [7, 97])
def test_internal_surface_is_the_same_in_any_blocks(
    monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    # A riser off the voxel borders on the top face of a cube: the samples of one triangle
    # in one voxel share one boundary test, also where small blocks split the triangle.
    mm = 1e-3
    mesh = _bodies(
        ((0.0, 0.0, 0.0), (100 * mm, 100 * mm, 100 * mm)),
        ((25.3 * mm, 24.1 * mm, 100 * mm), (75.7 * mm, 75.2 * mm, 150 * mm)),
    )
    grid = generate_voxel_grid(mesh, 5 * mm).grid
    expected = attribute_surface(grid, grid.mask, mesh.triangles_m)
    assert expected.internal_area_m2 > 0.0
    monkeypatch.setattr(attribution_module, "_CHUNK", chunk)
    assert attribute_surface(grid, grid.mask, mesh.triangles_m) == expected


@pytest.mark.parametrize("chunk", [7, 1000])
def test_attribution_is_the_same_in_any_blocks(monkeypatch: pytest.MonkeyPatch, chunk: int) -> None:
    # Blocks smaller than the sub-triangles of one triangle split it.
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    labels = _halves(grid)
    expected = attribute_surface(grid, labels, solid.mesh.triangles_m)
    assert len(expected.area_by_label_m2) == 2
    monkeypatch.setattr(attribution_module, "_CHUNK", chunk)
    assert attribute_surface(grid, labels, solid.mesh.triangles_m) == expected


def test_coarsened_sampling_keeps_the_area_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    # Above MAX_SURFACE_SAMPLES the samples get larger: fewer of them, the same total area, and
    # the whole surface still attributed to a casting that owns all of it.
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    triangles = solid.mesh.triangles_m
    full = _sample_count(triangles, min(grid.spacing_m))
    cap = full // 20
    monkeypatch.setattr(attribution_module, "MAX_SURFACE_SAMPLES", cap)
    coarse = _sample_count(triangles, min(grid.spacing_m))
    assert 0.5 * cap < coarse <= cap + len(triangles)
    whole = casting_modulus(grid, triangles, reference_volume_m3=solid.volume_m3)
    assert whole.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    assert whole.unattributed_area_m2 == 0.0
    assert not whole.warnings
    halves = attribute_surface(grid, _halves(grid), triangles)
    assert math.fsum(halves.area_by_label_m2.values()) == pytest.approx(
        solid.area_m2, rel=AREA_RTOL
    )
    assert halves.unattributed_area_m2 == 0.0
    # A part of the surface has a border, so the larger samples give a warning (rule 11).
    assert halves.border_width_voxels > 1.0
    (warning,) = region_modulus(grid, _halves(grid), 1, triangles).warnings
    assert warning.quantity == SURFACE_BORDER_WIDTH_QUANTITY
    assert warning.value == halves.border_width_voxels


def test_the_warning_does_not_depend_on_the_samples_hitting_a_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A region of one voxel column that the large samples can miss: the labels have a border.
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    monkeypatch.setattr(attribution_module, "MAX_SURFACE_SAMPLES", 10)
    for column in ((3, 3), (10, 12), (17, 8)):
        labels = grid.mask.astype(np.int64)
        labels[column[0], column[1]] *= 2
        result = region_modulus(grid, labels, 1, solid.mesh.triangles_m)
        assert SURFACE_BORDER_WIDTH_QUANTITY in {w.quantity for w in result.warnings}


@pytest.mark.parametrize("void", [True, False])
def test_only_a_second_body_makes_large_samples_uncertain(
    monkeypatch: pytest.MonkeyPatch, void: bool
) -> None:
    # The surface of a void in the one body is all cooling surface, whatever the samples.
    outer = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
    inner = trimesh.creation.box(extents=(0.05, 0.05, 0.05))
    if void:
        inner.invert()
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([outer.vertices, inner.vertices]),
        np.concatenate([outer.faces, inner.faces + len(outer.vertices)]),
    )
    grid = generate_voxel_grid(mesh, 0.005).grid
    monkeypatch.setattr(attribution_module, "MAX_SURFACE_SAMPLES", 500)
    quantities = {w.quantity for w in casting_modulus(grid, mesh.triangles_m).warnings}
    assert (SURFACE_BORDER_WIDTH_QUANTITY in quantities) == (not void)


@pytest.mark.parametrize("dtype", [np.bool_, np.uint8, np.int16, np.int32, np.uint64])
def test_labels_of_any_integer_type_give_the_same_modulus(dtype: type) -> None:
    # The label array is used without a copy in its own type (bool as 0 and 1).
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    triangles = solid.mesh.triangles_m
    labels = grid.mask if dtype is np.bool_ else _halves(grid)
    expected = region_modulus(grid, labels.astype(np.int64), 1, triangles)
    assert region_modulus(grid, labels.astype(dtype), 1, triangles) == expected


def test_uint64_labels_beyond_int64_are_rejected() -> None:
    solid = t0.cube(0.1)
    grid = generate_voxel_grid(solid.mesh, 0.01).grid
    labels = np.where(grid.mask, np.uint64(np.iinfo(np.int64).max) + np.uint64(1), 0)
    with pytest.raises(ValueError, match="64-bit signed"):
        region_modulus(grid, labels.astype(np.uint64), 1, solid.mesh.triangles_m)
