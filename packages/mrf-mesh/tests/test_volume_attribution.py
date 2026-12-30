"""Tests of :mod:`mrfoundry.mesh.volume_attribution`: the volume of the regions of a grid."""

import math
import tracemalloc
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.geometry.shells import Shell, ShellRole, ShellStructure, find_shells
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    Alignment,
    GridLayout,
    VolumeAttribution,
    VolumeFallback,
    VolumeMethod,
    VoxelGrid,
    attribute_surface,
    attribute_volume,
    cut_cell_fractions,
    generate_voxel_grid,
    volume_attribution,
    volume_fractions,
)
from mrfoundry.mesh.volume_attribution import attribute_volumes, count_volume
from mrfoundry.mesh.volume_fractions import _tiles, cut_cell_fractions_of_triangles

RTOL = 1e-9
"""Rounding of sums and coordinates. A numerical tolerance, not a physical constant."""


def _box(low_mm: tuple[float, ...], high_mm: tuple[float, ...]) -> SurfaceMesh:
    cube = t0.cube(1.0).mesh
    low, high = np.asarray(low_mm) / 1e3, np.asarray(high_mm) / 1e3
    vertices = low + (cube.vertices_m - cube.bounds_m[0]) * (high - low)
    return SurfaceMesh.from_arrays(vertices, cube.faces, merge_vertices=False)


def _flipped(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1], merge_vertices=False)


def _joined(*parts: SurfaceMesh) -> SurfaceMesh:
    """One mesh in which every part keeps vertices of its own."""
    counts = [len(part.vertices_m) for part in parts]
    first = np.cumsum([0, *counts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices_m for part in parts]),
        np.concatenate([part.faces + k for part, k in zip(parts, first, strict=True)]),
        merge_vertices=False,
    )


def _turned(mesh: SurfaceMesh, seed: int) -> SurfaceMesh:
    """The mesh in a random orientation, away from the origin."""
    rng = np.random.default_rng(seed)
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    if np.linalg.det(q) < 0.0:
        q[:, 0] *= -1.0
    vertices = mesh.vertices_m @ q.T + rng.uniform(-0.2, 0.2, size=3)
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


BLOCK = _box((0, 0, 0), (60, 50, 30))
RISER = _box((10, 10, 30), (30, 30, 80))
VOID = _box((40, 20, 10), (50, 30, 20))
MODELS_CM3 = {
    "block": (BLOCK, 90.0),
    "inverted_block": (_flipped(BLOCK), 90.0),
    "block_with_a_void": (_joined(BLOCK, _flipped(VOID)), 89.0),
    "inverted_block_with_a_void": (_joined(_flipped(BLOCK), VOID), 89.0),
    "touching_riser": (_joined(BLOCK, RISER), 110.0),
    "bodies_apart": (_joined(BLOCK, _box((10, 10, 40), (30, 30, 80))), 106.0),
    "body_deep_inside_another": (_joined(BLOCK, _box((25, 20, 12), (32, 28, 18))), 90.0),
}
"""Models with their closed-form volume. Test geometry in millimeters."""


def _bands(grid: VoxelGrid, count: int) -> NDArray[np.int64]:
    """Regions 1 to ``count``, one after the other along x."""
    x = np.arange(grid.shape[0]) * count // grid.shape[0] + 1
    labels: NDArray[np.int64] = np.where(grid.mask, x[:, None, None], 0)
    return labels


def _attributed_cells(volumes: VolumeAttribution) -> float:
    return math.fsum(volumes.cells_by_label.values())


@pytest.mark.parametrize("seed", [None, 1, 2, 3], ids=lambda s: f"turn={s}")
@pytest.mark.parametrize("name", MODELS_CM3)
def test_the_regions_add_up_to_the_closed_form_volume(name: str, seed: int | None) -> None:
    mesh, volume_cm3 = MODELS_CM3[name]
    if seed is not None:
        mesh = _turned(mesh, seed)
    grid = generate_voxel_grid(mesh, 0.0037).grid
    volumes = attribute_volume(grid, _bands(grid, 3), mesh)
    assert volumes.method is VolumeMethod.CUT_CELL_FRACTIONS
    assert volumes.fallback is None
    assert sorted(volumes.cells_by_label) == [1, 2, 3]
    assert volumes.unattributed_cells == 0.0
    # The sum over the regions, the total summed on its own, and the model.
    total_m3 = math.fsum(volumes.region_volume_m3(k) for k in (1, 2, 3))
    assert total_m3 == pytest.approx(volume_cm3 * 1e-6, rel=RTOL)
    assert volumes.attributed_volume_m3 == pytest.approx(volume_cm3 * 1e-6, rel=RTOL)
    # Counted in voxels, the turned models are off.
    if seed is not None:
        assert abs(grid.volume_m3 / (volume_cm3 * 1e-6) - 1.0) > 1e3 * RTOL


def test_the_overlap_of_nested_bodies_is_exact() -> None:
    mesh = MODELS_CM3["body_deep_inside_another"][0]
    grid = generate_voxel_grid(mesh, 0.0037).grid
    volumes = attribute_volume(grid, grid.mask, mesh)
    assert volumes.overlap_volume_m3 == pytest.approx(0.007 * 0.008 * 0.006, rel=RTOL)


def _brute_force(
    grid: VoxelGrid, labels: NDArray[np.int64], mesh: SurfaceMesh
) -> tuple[dict[int, float], int]:
    """The rule for the voxels, one at a time, and how many lie far from the mask."""
    layout = GridLayout(
        grid.origin_m, grid.spacing_m, grid.shape, grid.alignment, grid.padding_voxels
    )
    fractions = cut_cell_fractions(mesh, layout).fractions
    inside = np.argwhere(grid.mask)
    sums: dict[int, float] = {}
    far = 0
    for index in np.argwhere(fractions > 0.0):
        voxel = tuple(index)
        nearest = voxel
        if not grid.mask[voxel]:
            steps = np.abs(inside - index)
            squares = np.sort((steps * np.asarray(grid.spacing_m) * 1e3) ** 2, axis=1).sum(axis=1)
            around = steps.max(axis=1) <= 1
            if around.any():
                squares[~around] = np.inf
            best = int(np.argmin(squares))  # the first of equal ones
            nearest = tuple(inside[best])
            if steps[best].max() > 1:
                far += 1
                ties = inside[squares <= squares[best] * (1.0 + RTOL)]
                assert len({int(labels[tuple(t)]) for t in ties}) == 1, "ambiguous test case"
        label = int(labels[nearest])
        sums[label] = sums.get(label, 0.0) + float(fractions[voxel])
    return sums, far


@pytest.mark.parametrize("seed", [4, 5])
@pytest.mark.parametrize("spacing_mm", [(4.1, 4.1, 4.1), (3.0, 4.0, 5.5)], ids=str)
def test_a_cut_voxel_belongs_to_the_region_of_the_nearest_voxel(
    spacing_mm: tuple[float, float, float], seed: int
) -> None:
    mesh = _turned(MODELS_CM3["touching_riser"][0], seed)
    grid = generate_voxel_grid(mesh, np.asarray(spacing_mm) / 1e3).grid
    labels = _bands(grid, 4)
    expected, _ = _brute_force(grid, labels, mesh)
    volumes = attribute_volume(grid, labels, mesh)
    assert volumes.cells_by_label.keys() == expected.keys()
    for label, cells in expected.items():
        assert volumes.cells_by_label[label] == pytest.approx(cells, rel=RTOL)


def _wedge(length_mm: float, height_mm: float, width_mm: float) -> SurfaceMesh:
    """A block whose height falls to nothing along x."""
    x, y, z = length_mm / 1e3, width_mm / 1e3, height_mm / 1e3
    vertices = np.array([(0, 0, 0), (x, 0, 0), (0, 0, z), (0, y, 0), (x, y, 0), (0, y, z)])
    faces = np.array(
        [(0, 1, 2), (3, 5, 4), (0, 3, 4), (0, 4, 1), (1, 4, 5), (1, 5, 2), (0, 2, 5), (0, 5, 3)]
    )
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def test_metal_far_from_every_voxel_inside_is_not_lost() -> None:
    # The tip of a 6 degree wedge: no voxel center lies inside its last 24 mm.
    mesh = _wedge(100.0, 10.0, 30.0)
    assert mesh.is_watertight
    assert mesh.volume_m3 > 0.0
    grid = generate_voxel_grid(mesh, 0.005).grid
    labels = _bands(grid, 5)
    expected, far = _brute_force(grid, labels, mesh)
    assert far > 0
    volumes = attribute_volume(grid, labels, mesh)
    assert volumes.cells_by_label == pytest.approx(expected, rel=RTOL)
    total = _attributed_cells(volumes) * grid.voxel_volume_m3
    assert total == pytest.approx(0.1 * 0.01 * 0.03 / 2, rel=RTOL)


@pytest.mark.parametrize(
    ("slab_cells", "tree_voxels"), [(1 << 20, 1 << 20), (1 << 20, 3), (60, 1 << 20), (60, 3)]
)
def test_the_nearest_voxel_is_found_in_every_part_of_the_mask(
    monkeypatch: pytest.MonkeyPatch, slab_cells: int, tree_voxels: int
) -> None:
    # Voxels of different edges, and a mask searched in slabs and in several trees. Every voxel
    # has a label of its own, so the label tells the voxel; the last one is far from the points.
    monkeypatch.setattr(volume_attribution, "_SLAB_CELLS", slab_cells)
    monkeypatch.setattr(volume_attribution, "_TREE_VOXELS", tree_voxels)
    spacing_m = (0.001, 0.0025, 0.004)
    mask = np.random.default_rng(1).random((24, 10, 6)) < 0.02
    mask[-1, -1, -1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)
    labels = np.where(mask, np.arange(1, mask.size + 1).reshape(mask.shape), 0)
    points = np.argwhere(~mask)[::7]
    found = volume_attribution._nearest_labels(grid, labels, points)
    voxels = np.stack(np.unravel_index(found - 1, mask.shape), axis=1)
    assert mask[tuple(voxels.T)].all()
    distances = np.linalg.norm((voxels - points) * spacing_m, axis=1)
    steps = (np.argwhere(mask)[None] - points[:, None]) * spacing_m
    assert distances == pytest.approx(np.linalg.norm(steps, axis=2).min(axis=1), rel=RTOL)


def test_the_volume_and_the_surface_of_a_voxel_go_to_the_same_region() -> None:
    # A tie: the voxel in the middle is as far from region 1 as from region 2. The surface
    # attribution takes the first in the order of the axes, and so does the volume.
    mask = np.zeros((3, 1, 1), dtype=bool)
    mask[[0, 2]] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.1, 0.2, 0.3), spacing_m=(0.01, 0.01, 0.01))
    labels = np.array([2, 0, 1]).reshape(3, 1, 1)
    offsets = volume_attribution._offsets_by_distance(grid.spacing_m)
    first = next(o for o in offsets if 0 <= 1 + o[0] < 3 and mask[tuple(np.array([1, 0, 0]) + o)])
    center_m = np.array([0.115, 0.205, 0.305])
    e = 1e-6
    triangle = center_m + e * np.array([(0, -1, -1), (0, 2, -1), (0, -1, 2)])
    (region,) = attribute_surface(grid, labels, triangle[None]).area_by_label_m2
    assert labels[tuple(np.array([1, 0, 0]) + first)] == region == 2


def test_offsets_come_by_distance_and_then_in_the_order_of_the_axes() -> None:
    offsets = volume_attribution._offsets_by_distance((0.3, 0.3, 0.3)).tolist()
    assert len(offsets) == 26
    assert offsets[:6] == [[-1, 0, 0], [0, -1, 0], [0, 0, -1], [0, 0, 1], [0, 1, 0], [1, 0, 0]]
    flat = volume_attribution._offsets_by_distance((0.1, 0.3, 0.3)).tolist()
    assert flat[:2] == [[-1, 0, 0], [1, 0, 0]]


def test_the_skin_of_a_part_without_a_region_is_unattributed() -> None:
    # Only the first of two bands is a region. The metal around the other one must not go to it.
    mesh = _turned(BLOCK, 6)
    grid = generate_voxel_grid(mesh, 0.004).grid
    both = attribute_volume(grid, _bands(grid, 2), mesh)
    labels = np.where(_bands(grid, 2) == 1, 1, 0)
    one = attribute_volume(grid, labels, mesh)
    assert one.cells_by_label == pytest.approx({1: both.cells_by_label[1]}, rel=RTOL)
    assert one.unattributed_cells == pytest.approx(both.cells_by_label[2], rel=RTOL)
    assert one.attributed_volume_m3 == pytest.approx(one.region_volume_m3(1), rel=RTOL)
    assert one.region_volume_m3(2) == 0.0


def test_labels_too_large_for_one_bin_each() -> None:
    mesh = _turned(BLOCK, 6)
    grid = generate_voxel_grid(mesh, 0.004).grid
    small = _bands(grid, 3)
    large = np.where(small == 3, 2**40, small)
    expected = attribute_volume(grid, small, mesh).cells_by_label
    found = attribute_volume(grid, large, mesh).cells_by_label
    assert list(found) == [1, 2, 2**40]
    assert list(found.values()) == pytest.approx(list(expected.values()), rel=RTOL)


# -- Where the fractions cannot be used ------------------------------------------------


@pytest.mark.parametrize("far_voxels", [1, 10**6])
@pytest.mark.parametrize("opened", [False, True])
def test_two_label_arrays_give_the_volumes_of_two_calls(
    opened: bool, far_voxels: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mrfoundry.mesh.volume_attribution._FAR_VOXELS", far_voxels)
    wedge = _wedge(100.0, 10.0, 30.0)  # its tip is far from every voxel inside
    grid = generate_voxel_grid(wedge, 0.005).grid
    arrays = (_bands(grid, 5), _bands(grid, 2))
    surface = _open(wedge) if opened else wedge
    first, second = attribute_volumes(grid, arrays, surface)
    assert first == attribute_volume(grid, arrays[0], surface)
    assert second == attribute_volume(grid, arrays[1], surface)
    assert first.cells_by_label != second.cells_by_label
    assert (first.method is VolumeMethod.VOXEL_COUNT) is opened


def _open(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[1:], merge_vertices=False)


def _one_triangle_flipped(mesh: SurfaceMesh) -> SurfaceMesh:
    faces = mesh.faces.copy()
    faces[0] = faces[0, ::-1]
    return SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)


FALLBACKS = {
    VolumeFallback.OPEN_SURFACE: _open(BLOCK),
    VolumeFallback.UNKNOWN_ORIENTATION: _one_triangle_flipped(BLOCK),
    VolumeFallback.UNDETERMINED_CELLS: _joined(BLOCK, _box((11, 11, 21), (29, 29, 80))),
    VolumeFallback.OTHER_SOLID: _box((0, 0, 0), (60, 50, 20)),
}


@pytest.mark.parametrize("reason", FALLBACKS)
def test_a_surface_without_usable_fractions_keeps_the_voxel_count(reason: VolumeFallback) -> None:
    surface = FALLBACKS[reason]
    source = surface if reason is VolumeFallback.UNDETERMINED_CELLS else BLOCK
    grid = generate_voxel_grid(source, 0.004).grid
    labels = _bands(grid, 3)
    volumes = attribute_volume(grid, labels, surface)
    assert volumes.method is VolumeMethod.VOXEL_COUNT
    assert volumes.fallback is reason
    assert volumes.overlap_cells is None
    assert volumes.overlap_volume_m3 is None
    # Bit for bit the volume of before.
    for region in (1, 2, 3):
        count = int(np.count_nonzero(labels == region))
        assert volumes.region_volume_m3(region) == count * grid.voxel_volume_m3
    assert volumes.attributed_volume_m3 == grid.volume_m3
    assert volumes == count_volume(grid, labels, reason)


@pytest.mark.parametrize(
    "change",
    [(1000.0, 0.0), (0.8, 0.0), (1.0, 0.005), (1.0, 1.0)],
    ids=["millimeters", "smaller", "shifted", "far_away"],
)
def test_another_solid_than_that_of_the_grid_is_noticed(change: tuple[float, float]) -> None:
    grid = generate_voxel_grid(BLOCK, 0.004).grid
    factor, shift_m = change
    vertices = BLOCK.vertices_m * factor + shift_m
    other = SurfaceMesh.from_arrays(vertices, BLOCK.faces, merge_vertices=False)
    assert attribute_volume(grid, grid.mask, other).fallback is VolumeFallback.OTHER_SOLID


def test_a_tilted_contact_face_rounded_by_the_file_keeps_the_exact_volume() -> None:
    # The coordinates of a binary STL file are float32, so the two faces of the contact cross by
    # the rounding. Up to issue #2681 that counted as an overlap, and the voxels were counted.
    flat = MODELS_CM3["touching_riser"][0]
    for mesh, rounded in ((flat, True), (_turned(flat, 1), False), (_turned(flat, 1), True)):
        vertices = mesh.vertices_m.astype(np.float32) if rounded else mesh.vertices_m
        stored = SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)
        grid = generate_voxel_grid(stored, 0.0037).grid
        volume = attribute_volume(grid, grid.mask, stored)
        assert volume.fallback is None
        assert volume.attributed_volume_m3 == pytest.approx(stored.volume_m3, rel=1e-6)


@pytest.mark.parametrize("x_mm", [-220.0, 200.0])
def test_a_body_beyond_the_grid_is_noticed(x_mm: float) -> None:
    # Every voxel of the grid is right, and the volume of the second body would be missing.
    grid = generate_voxel_grid(BLOCK, 0.004).grid
    both = _joined(BLOCK, _box((x_mm, 0, 0), (x_mm + 20, 20, 20)))
    assert attribute_volume(grid, grid.mask, both).fallback is VolumeFallback.OTHER_SOLID


def test_a_larger_solid_within_the_grid_is_noticed() -> None:
    # Every voxel of the mask is full, so only the full voxels outside it tell.
    mask = generate_voxel_grid(BLOCK, 0.005).grid.mask.copy()
    grid = generate_voxel_grid(BLOCK, 0.005).grid
    mask[np.flatnonzero(mask.any(axis=(1, 2)))[-1]] = False
    smaller = VoxelGrid(mask=mask, origin_m=grid.origin_m, spacing_m=grid.spacing_m)
    assert attribute_volume(grid, grid.mask, BLOCK).fallback is None
    assert attribute_volume(smaller, mask, BLOCK).fallback is VolumeFallback.OTHER_SOLID


def test_a_count_other_than_0_or_1_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two equal bodies that are not told apart count every voxel twice.
    twice = _joined(BLOCK, BLOCK)
    grid = generate_voxel_grid(BLOCK, 0.004).grid
    monkeypatch.setattr(volume_attribution, "overlapping_shells", lambda *_: ())
    volumes = attribute_volume(grid, grid.mask, twice)
    assert volumes.fallback is VolumeFallback.COUNT_OUT_OF_RANGE


def test_a_shell_that_counts_twice_among_overlapping_ones_is_noticed() -> None:
    # Bodies that overlap are counted one by one, each with its own check, and each count is
    # clipped to 0 to 1. The first shell here holds two equal blocks, so its count is 2.
    mesh = _joined(BLOCK, BLOCK, _box((5, 5, 5), (20, 20, 20)))
    grid = generate_voxel_grid(BLOCK, 0.004).grid
    layout = GridLayout(
        grid.origin_m, grid.spacing_m, grid.shape, grid.alignment, grid.padding_voxels
    )
    first, second, inner = find_shells(mesh).shells
    twice = Shell(
        face_indices=np.concatenate([first.face_indices, second.face_indices]),
        volume_m3=first.volume_m3 + second.volume_m3,
        role=ShellRole.BODY,
    )
    for shells, out_of_range in (((first, inner), False), ((twice, inner), True)):
        structure = ShellStructure(
            shells=shells, face_shell=np.zeros(len(mesh.faces), dtype=np.int64), oriented=True
        )
        result = cut_cell_fractions_of_triangles(mesh.triangles_m, layout, structure, (0, 1))
        assert result.count_out_of_range is out_of_range


def _bodies_of_the_cubes(cut_mm: float) -> SurfaceMesh:
    """The two cubes and the bar of issue #2481 as three bodies, the bar ``cut_mm`` into them."""
    return _joined(
        _box((0, 0, 0), (60, 60, 60)),
        _box((60 - cut_mm, 18, 18), (140 + cut_mm, 42, 42)),
        _box((140, 0, 0), (201, 61, 61)),
    )


@pytest.mark.parametrize("weight", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("seed", [None, 1, 2])
def test_undetermined_cells_can_be_taken_between_their_bounds(
    monkeypatch: pytest.MonkeyPatch, seed: int | None, weight: float
) -> None:
    # Prepared and not used: the value of these cells is not decided (issue #1070), so the
    # volume is a voxel count. With a weight it lies between the volumes of the two bounds.
    mesh = _bodies_of_the_cubes(3.0)
    if seed is not None:
        mesh = _turned(mesh, seed)
    volume_m3 = (60**3 + 61**3 + 24 * 24 * 80) * 1e-9
    grid = generate_voxel_grid(mesh, 0.004).grid
    counted = attribute_volume(grid, _bands(grid, 3), mesh)
    assert volume_attribution._UNDETERMINED_WEIGHT is None
    assert counted.fallback is VolumeFallback.UNDETERMINED_CELLS

    layout = GridLayout(
        grid.origin_m, grid.spacing_m, grid.shape, grid.alignment, grid.padding_voxels
    )
    bounds = cut_cell_fractions(mesh, layout)
    monkeypatch.setattr(volume_attribution, "_UNDETERMINED_WEIGHT", weight)
    volumes = attribute_volume(grid, _bands(grid, 3), mesh)
    assert volumes.method is VolumeMethod.CUT_CELL_FRACTIONS
    low_m3, high_m3 = bounds.volume_m3, bounds.upper_volume_m3
    assert low_m3 * (1.0 - RTOL) <= volume_m3 <= high_m3 * (1.0 + RTOL)
    taken_m3 = volumes.attributed_volume_m3
    assert taken_m3 == pytest.approx(low_m3 + weight * (high_m3 - low_m3), rel=RTOL)
    # The overlap is taken the same way: the reference volume stays that of the casting.
    assert volumes.overlap_volume_m3 is not None
    assert taken_m3 + volumes.overlap_volume_m3 == pytest.approx(
        sum(shell.volume_m3 for shell in find_shells(mesh).shells), rel=RTOL
    )


def test_bare_triangles_give_the_volume_of_the_mesh() -> None:
    for name, (mesh, volume_cm3) in MODELS_CM3.items():
        grid = generate_voxel_grid(mesh, 0.0037).grid
        volumes = attribute_volume(grid, grid.mask, mesh.triangles_m)
        assert volumes.fallback is None, name
        assert volumes.attributed_volume_m3 == pytest.approx(volume_cm3 * 1e-6, rel=RTOL), name


# -- Tiles and memory ------------------------------------------------------------------


@pytest.mark.parametrize("shape", [(7, 5, 3), (1, 9, 4), (9, 1, 4), (3, 8, 50)])
@pytest.mark.parametrize("cells", [1, 12, 40, 10**6])
def test_the_tiles_cover_every_column_once(shape: tuple[int, int, int], cells: int) -> None:
    seen = np.zeros(shape[:2], dtype=int)
    for columns in _tiles(shape, cells):
        seen[columns] += 1
        assert seen[columns].size * shape[2] <= max(cells, shape[2])
    assert np.all(seen == 1)


@pytest.mark.parametrize("cells", [1, 700, 5000])
@pytest.mark.parametrize("name", MODELS_CM3)
def test_the_size_of_the_tiles_does_not_change_the_volume(
    monkeypatch: pytest.MonkeyPatch, name: str, cells: int
) -> None:
    mesh = _turned(MODELS_CM3[name][0], 7)
    grid = generate_voxel_grid(mesh, 0.0061).grid
    labels = _bands(grid, 3)
    whole = attribute_volume(grid, labels, mesh)
    monkeypatch.setattr(volume_fractions, "_TILE_CELLS", cells)
    monkeypatch.setattr(volume_attribution, "_SLAB_CELLS", cells)
    tiled = attribute_volume(grid, labels, mesh)
    assert tiled.fallback is whole.fallback is None
    assert tiled.cells_by_label == pytest.approx(whole.cells_by_label, rel=RTOL)
    assert tiled.overlap_cells == pytest.approx(whole.overlap_cells, abs=RTOL)


def _peak_bytes(grid: VoxelGrid, mesh: SurfaceMesh) -> int:
    attribute_volume(grid, grid.mask, mesh)  # imports and caches
    tracemalloc.start()
    try:
        attribute_volume(grid, grid.mask, mesh)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_metal_far_from_the_mask_is_not_collected_for_the_whole_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Thin sheets between the layers of voxel centers, on a post: nearly all metal is far.
    solid = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.006, 0.12, 0.024)),
            *(
                ((0.006, 0.0, (4 * i + 2.6) / 1e3), (0.12, 0.12, (4 * i + 2.9) / 1e3))
                for i in range(6)
            ),
        ]
    )
    mesh = SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)
    grid = generate_voxel_grid(mesh, 0.001).grid
    labels = _bands(grid, 4)
    monkeypatch.setattr(volume_fractions, "_TILE_CELLS", 1 << 15)
    looked_up: list[int] = []
    nearest_labels = volume_attribution._nearest_labels

    def counted(*args: Any) -> NDArray[np.integer[Any]]:
        looked_up.append(len(args[2]))
        return nearest_labels(*args)

    monkeypatch.setattr(volume_attribution, "_nearest_labels", counted)
    at_once = attribute_volume(grid, labels, mesh)
    (far,) = looked_up
    assert far > 50_000
    looked_up.clear()
    monkeypatch.setattr(volume_attribution, "_FAR_VOXELS", 1 << 13)
    in_parts = attribute_volume(grid, labels, mesh)
    assert sum(looked_up) == far
    assert max(looked_up) < (1 << 13) + (1 << 15)
    assert in_parts.cells_by_label == pytest.approx(at_once.cells_by_label, rel=RTOL)
    assert in_parts.total_cells == pytest.approx(mesh.volume_m3 / grid.voxel_volume_m3, rel=RTOL)


def test_the_memory_does_not_grow_with_the_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    # Nested bodies, the case that takes the most memory per cell. Eight times the cells.
    monkeypatch.setattr(volume_fractions, "_TILE_CELLS", 1 << 15)
    monkeypatch.setattr(volume_fractions, "_PAIR_CHUNK", 1 << 9)
    mesh = _joined(BLOCK, _box((2, 2, 2), (58, 48, 28)))
    grids = [
        generate_voxel_grid(mesh, h, alignment=Alignment(bounding_box=True)).grid
        for h in (0.001, 0.0005)
    ]
    assert grids[1].cell_count > 7 * grids[0].cell_count
    small, large = (_peak_bytes(grid, mesh) for grid in grids)
    assert large < 1.5 * small
    assert large < 41 * grids[1].cell_count
