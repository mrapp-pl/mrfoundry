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
from numpy.typing import NDArray

from mrfoundry.analysis.modulus import attribute_surface, casting_modulus, region_modulus
from mrfoundry.geometry import t0
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid

modulus_module: ModuleType = importlib.import_module("mrfoundry.analysis.modulus")

SPACING_M = 0.001

AREA_RTOL = 1e-9
"""Relative tolerance of a cooling area that must equal the mesh area: floating-point
summation only. A numerical tolerance, not a physical constant."""

BYTES_PER_SAMPLE = 8 + 8 + 1 + 8
"""Bound of the memory per surface sample (module docstring, "Memory"): its area and its
region (8 bytes each), the mask of the unattributed samples (1) and their areas (at most 8
more). While the areas are built, their parts and the joined array take 16."""

BYTES_PER_CELL = 4
"""Bound of the one-byte arrays of the grid that checking the labels and counting the
contact area take at once (module docstring, "Memory")."""

SMALL_CHUNK = 1024
"""Samples attributed at once in the memory test: small, so that the block stays below
``SLACK_BYTES``."""

SLACK_BYTES = 2_000_000
"""Allowance for the block of ``SMALL_CHUNK`` samples (a few hundred bytes each) and Python
objects."""


def _thin_plate(cells_across: int) -> tuple[t0.T0Solid, VoxelGrid]:
    """A plate 4 voxels thick and ``cells_across`` voxels wide and long (the review case)."""
    solid = t0.plate(4 * SPACING_M, cells_across * SPACING_M, cells_across * SPACING_M)
    return solid, generate_voxel_grid(solid.mesh, SPACING_M).grid


def _halves(grid: VoxelGrid) -> NDArray[np.int64]:
    xs = grid.centers_m(0)
    labels: NDArray[np.int64] = np.where(grid.mask, np.where(xs[:, None, None] < 0.0, 1, 2), 0)
    return labels


def test_peak_memory_is_bounded_per_sample_and_cell(monkeypatch: pytest.MonkeyPatch) -> None:
    solid, grid = _thin_plate(150)
    triangles = solid.mesh.triangles_m
    samples = len(modulus_module._SurfaceSamples.of(triangles, SPACING_M).weights)
    assert samples > 2 * grid.mask.size  # a thin plate: more samples than cells
    monkeypatch.setattr(modulus_module, "_CHUNK", SMALL_CHUNK)
    tracemalloc.start()
    try:
        result = casting_modulus(grid, triangles, reference_volume_m3=solid.volume_m3)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    # Before the fix: about 350 bytes per sample (226 MB for 200 x 200 x 4 voxels).
    assert peak <= BYTES_PER_SAMPLE * samples + BYTES_PER_CELL * grid.mask.size + SLACK_BYTES


@pytest.mark.parametrize("chunk", [7, 1000])
def test_attribution_is_the_same_in_any_blocks(monkeypatch: pytest.MonkeyPatch, chunk: int) -> None:
    # Blocks smaller than the sub-triangles of one triangle split it.
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    labels = _halves(grid)
    expected = attribute_surface(grid, labels, solid.mesh.triangles_m)
    assert len(expected.area_by_label_m2) == 2
    monkeypatch.setattr(modulus_module, "_CHUNK", chunk)
    assert attribute_surface(grid, labels, solid.mesh.triangles_m) == expected


def test_coarsened_sampling_keeps_the_area_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    # Above MAX_SURFACE_SAMPLES the subdivision gets coarser: fewer samples, the same total
    # area, and the whole surface still attributed to a casting that owns all of it.
    solid = t0.plate(0.02, 0.12, 0.1)
    grid = generate_voxel_grid(solid.mesh, 0.0032).grid
    triangles = solid.mesh.triangles_m
    full = len(modulus_module._SurfaceSamples.of(triangles, min(grid.spacing_m)).weights)
    cap = full // 20
    monkeypatch.setattr(modulus_module, "MAX_SURFACE_SAMPLES", cap)
    coarse = len(modulus_module._SurfaceSamples.of(triangles, min(grid.spacing_m)).weights)
    assert coarse <= cap
    whole = casting_modulus(grid, triangles, reference_volume_m3=solid.volume_m3)
    assert whole.cooling_area_m2 == pytest.approx(solid.area_m2, rel=AREA_RTOL)
    assert whole.unattributed_area_m2 == 0.0
    assert not whole.warnings
    halves = attribute_surface(grid, _halves(grid), triangles)
    assert math.fsum(halves.area_by_label_m2.values()) == pytest.approx(
        solid.area_m2, rel=AREA_RTOL
    )
    assert halves.unattributed_area_m2 == 0.0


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
