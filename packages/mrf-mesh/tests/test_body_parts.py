"""Tests of :mod:`mrfoundry.mesh.body_parts`: metal and surface stay with their body (#2598)."""

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import (
    VolumeFallback,
    VolumeMethod,
    VoxelGrid,
    attribute_surface,
    attribute_volume,
    generate_voxel_grid,
)
from mrfoundry.mesh.body_parts import body_parts
from mrfoundry.mesh.surface_attribution import attribute_label_arrays
from mrfoundry.mesh.volume_attribution import attribute_volumes

RTOL = 1e-9
"""Rounding of sums and coordinates. A numerical tolerance, not a physical constant."""

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]
"""Lowest and highest corner in millimeters. Fictitious geometry."""

BLOCK: Box = ((0, 0, 0), (60, 60, 60))


def _box(box: Box) -> SurfaceMesh:
    cube = t0.cube(1.0).mesh
    low, high = np.asarray(box[0]) / 1e3, np.asarray(box[1]) / 1e3
    vertices = low + (cube.vertices_m - cube.bounds_m[0]) * (high - low)
    return SurfaceMesh.from_arrays(vertices, cube.faces, merge_vertices=False)


def _model(*boxes: Box, flipped: tuple[int, ...] = ()) -> SurfaceMesh:
    vertices, faces, first = [], [], 0
    for index, box in enumerate(boxes):
        mesh = _box(box)
        vertices.append(mesh.vertices_m)
        faces.append((mesh.faces[:, ::-1] if index in flipped else mesh.faces) + first)
        first += len(mesh.vertices_m)
    return SurfaceMesh.from_arrays(
        np.concatenate(vertices), np.concatenate(faces), merge_vertices=False
    )


def _turn(seed: int) -> NDArray[np.float64]:
    q, r = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    if np.linalg.det(q) < 0.0:
        q[:, 0] *= -1.0
    turn: NDArray[np.float64] = q
    return turn


def _turned(mesh: SurfaceMesh, turn: NDArray[np.float64]) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m @ turn.T, mesh.faces, merge_vertices=False)


def _volume_m3(box: Box) -> float:
    return math.prod((b - a) / 1e3 for a, b in zip(*box, strict=True))


def _area_m2(box: Box) -> float:
    x, y, z = ((b - a) / 1e3 for a, b in zip(*box, strict=True))
    return 2.0 * (x * y + y * z + z * x)


def _regions(
    grid: VoxelGrid, boxes: tuple[Box, ...], turn: NDArray[np.float64] | None = None
) -> NDArray[np.int64]:
    """Region ``k`` is the voxels with their center in box ``k``, counted from 1."""
    centers = np.stack(np.meshgrid(*(grid.centers_m(a) for a in range(3)), indexing="ij"), axis=-1)
    if turn is not None:
        centers = centers @ turn
    labels = np.zeros(grid.shape, dtype=np.int64)
    for number, (low, high) in enumerate(boxes, start=1):
        inside = (centers > np.asarray(low) / 1e3) & (centers < np.asarray(high) / 1e3)
        labels[grid.mask & inside.all(axis=-1)] = number
    return labels


APART: dict[str, tuple[tuple[Box, ...], float]] = {
    "equal_0.5_mm_apart": ((BLOCK, ((60.5, 0, 0), (120.5, 60, 60))), 8.6),
    "smaller_3_mm_apart": ((BLOCK, ((63, 15, 15), (93, 45, 45))), 5.5),
    "smaller_1_mm_apart": ((BLOCK, ((61, 5, 5), (101, 45, 40))), 4.0),
    "three_in_one_voxel": (
        (BLOCK, ((61, 0, 0), (121, 60, 60)), ((0, 0, 61), (121, 60, 101))),
        8.0,
    ),
}


@pytest.mark.parametrize("name", APART)
def test_every_body_keeps_its_volume_and_its_surface(name: str) -> None:
    boxes, spacing_mm = APART[name]
    mesh = _model(*boxes)
    grid = generate_voxel_grid(mesh, spacing_mm / 1e3).grid
    labels = _regions(grid, boxes)
    volumes = attribute_volume(grid, labels, mesh)
    surface = attribute_surface(grid, labels, mesh)
    assert volumes.method is VolumeMethod.CUT_CELL_FRACTIONS
    found = [
        (volumes.region_volume_m3(k), surface.area_by_label_m2[k]) for k in range(1, len(boxes) + 1)
    ]
    expected = [(_volume_m3(box), _area_m2(box)) for box in boxes]
    np.testing.assert_allclose(found, expected, rtol=RTOL)
    assert volumes.unattributed_cells == 0.0
    assert surface.unattributed_area_m2 == 0.0


@pytest.mark.parametrize("seed", [2, 5, 7, 9])
def test_a_gap_at_an_angle_to_the_grid(seed: int) -> None:
    boxes: tuple[Box, ...] = (BLOCK, ((61, 5, 5), (101, 45, 40)))
    turn = _turn(seed)
    mesh = _turned(_model(*boxes), turn)
    grid = generate_voxel_grid(mesh, 0.006).grid
    labels = _regions(grid, boxes, turn)
    volumes, surface = attribute_volume(grid, labels, mesh), attribute_surface(grid, labels, mesh)
    found = [(volumes.region_volume_m3(k), surface.area_by_label_m2[k]) for k in (1, 2)]
    expected = [(_volume_m3(box), _area_m2(box)) for box in boxes]
    np.testing.assert_allclose(found, expected, rtol=RTOL)


def test_a_void_belongs_to_its_body_and_a_body_in_the_void_does_not() -> None:
    # A hollow block, and a loose core piece in its cavity, 2 mm from the wall.
    boxes: tuple[Box, ...] = (BLOCK, ((14, 14, 14), (46, 46, 46)), ((16, 16, 16), (44, 44, 44)))
    mesh = _model(*boxes, flipped=(1,))
    grid = generate_voxel_grid(mesh, 0.005).grid
    outer, void, inner = (_volume_m3(box) for box in boxes)
    parts = body_parts(grid, [_bands(grid)], mesh)
    assert [len(part.surface.faces) for part in parts] == [24, 12]
    labels = np.zeros(grid.shape, dtype=np.int64)
    for number, part in enumerate(parts, start=1):
        labels[part.cells][part.grid.mask] = number
    volumes, surface = attribute_volume(grid, labels, mesh), attribute_surface(grid, labels, mesh)
    assert volumes.region_volume_m3(1) == pytest.approx(outer - void, rel=RTOL)
    assert volumes.region_volume_m3(2) == pytest.approx(inner, rel=RTOL)
    areas = [_area_m2(box) for box in boxes]
    assert surface.area_by_label_m2[1] == pytest.approx(areas[0] + areas[1], rel=RTOL)
    assert surface.area_by_label_m2[2] == pytest.approx(areas[2], rel=RTOL)


def _bands(grid: VoxelGrid) -> NDArray[np.int64]:
    """Two regions, one after the other along x."""
    x = np.arange(grid.shape[0]) * 2 // grid.shape[0] + 1
    labels: NDArray[np.int64] = np.where(grid.mask, x[:, None, None], 0)
    return labels


def test_bodies_that_touch_are_one_and_one_region_needs_no_parts() -> None:
    touching = _model(BLOCK, ((60, 10, 10), (100, 50, 50)))
    grid = generate_voxel_grid(touching, 0.005).grid
    assert body_parts(grid, [_bands(grid)], touching) == ()
    apart = _model(BLOCK, ((61, 10, 10), (100, 50, 50)))
    grid = generate_voxel_grid(apart, 0.005).grid
    assert body_parts(grid, [grid.mask.astype(np.int64)], apart) == ()
    assert len(body_parts(grid, [_bands(grid)], apart)) == 2


def test_a_part_covers_only_the_cells_around_its_body() -> None:
    # Otherwise time and memory grow with the number of bodies times the cells of the whole grid.
    boxes: tuple[Box, ...] = (BLOCK, ((61, 0, 0), (121, 60, 60)), ((0, 0, 200), (30, 30, 230)))
    mesh = _model(*boxes)
    grid = generate_voxel_grid(mesh, 0.005).grid
    parts = body_parts(grid, [_bands(grid)], mesh)
    for part, (low, high) in zip(parts, boxes, strict=True):
        cells = [math.ceil((b - a) / 5.0) + 3 for a, b in zip(low, high, strict=True)]
        assert all(n <= most for n, most in zip(part.grid.shape, cells, strict=True))
        assert part.grid.shape == grid.mask[part.cells].shape


@pytest.mark.parametrize("gap_um", [0.0, 1.0])
def test_the_inner_faces_of_a_separate_body_stay_inside(gap_um: float) -> None:
    # The second body is two shells that touch. A gap of 1 um counts as contact in a model of this
    # length, and so it must for its bodies one by one.
    joint_mm = 30.0 + gap_um / 1e3
    boxes: tuple[Box, ...] = (
        ((0, 0, 0), (1500, 60, 60)),
        ((1510, 0, 0), (1540, 30, 30)),
        ((1510, 0, joint_mm), (1540, 30, 60)),
    )
    mesh = _model(*boxes)
    grid = generate_voxel_grid(mesh, 0.006).grid
    labels = _regions(grid, boxes)
    labels[labels == 3] = 2
    surface = attribute_surface(grid, labels, mesh)
    joint_m2 = 0.03 * 0.03
    areas = [_area_m2(box) for box in boxes]
    assert surface.internal_area_m2 == pytest.approx(2 * joint_m2, rel=1e-6)
    assert surface.total_area_m2 == pytest.approx(sum(areas), rel=RTOL)
    assert surface.area_by_label_m2[1] == pytest.approx(areas[0], rel=RTOL)
    assert surface.area_by_label_m2[2] == pytest.approx(
        areas[1] + areas[2] - 2 * joint_m2, rel=1e-6
    )
    assert surface.bodies_known


def test_a_body_without_a_voxel_of_its_own_is_unattributed() -> None:
    # The sheet lies between two layers of voxel centers.
    sheet: Box = ((61, 0, 0), (61.5, 60, 60))
    other: Box = ((63, 0, 0), (120, 60, 60))
    mesh = _model(BLOCK, sheet, other)
    grid = generate_voxel_grid(mesh, 0.010).grid
    labels = _regions(grid, (BLOCK, other))
    volumes, surface = attribute_volume(grid, labels, mesh), attribute_surface(grid, labels, mesh)
    lost_m3 = volumes.unattributed_cells * volumes.cell_volume_m3
    assert lost_m3 == pytest.approx(_volume_m3(sheet), rel=1e-6)
    assert surface.unattributed_area_m2 == pytest.approx(_area_m2(sheet), rel=RTOL)
    total_m3 = lost_m3 + volumes.attributed_volume_m3
    assert total_m3 == pytest.approx(mesh.volume_m3, rel=RTOL)
    # Labels that do not divide the casting count it as a whole, also beside labels that do.
    whole = grid.mask.astype(np.int64)
    assert attribute_volumes(grid, (labels, whole), mesh) == (
        volumes,
        attribute_volume(grid, whole, mesh),
    )
    assert attribute_label_arrays(grid, (whole, labels), mesh) == (
        attribute_surface(grid, whole, mesh),
        surface,
    )
    assert attribute_volume(grid, whole, mesh).unattributed_cells == 0.0


def test_one_body_without_usable_fractions_counts_all_of_them_in_voxels() -> None:
    # The second body has two voids that overlap; the first one is simple.
    mesh = _model(
        BLOCK,
        ((70, 0, 0), (110, 60, 60)),
        ((76, 10, 10), (90, 40, 40)),
        ((82, 15, 15), (104, 50, 50)),
        flipped=(2, 3),
    )
    mesh = _turned(mesh, _turn(3))
    grid = generate_voxel_grid(mesh, 0.005).grid
    labels = _bands(grid)
    assert len(body_parts(grid, [labels], mesh)) == 2
    volumes = attribute_volume(grid, labels, mesh)
    assert volumes.fallback is VolumeFallback.UNDETERMINED_CELLS
    assert volumes.total_cells == grid.inside_count


def test_a_surface_that_is_not_that_of_the_grid_has_no_parts() -> None:
    mesh = _model(BLOCK, ((61, 10, 10), (100, 50, 50)))
    grid = generate_voxel_grid(mesh, 0.005).grid
    larger = _model(BLOCK, ((61, 5, 5), (100, 55, 55)))
    assert body_parts(grid, [_bands(grid)], larger) == ()
    assert attribute_volume(grid, _bands(grid), larger).fallback is VolumeFallback.OTHER_SOLID


def test_bare_triangles_and_several_label_arrays_give_the_same() -> None:
    boxes, spacing_mm = APART["smaller_3_mm_apart"]
    mesh = _model(*boxes)
    grid = generate_voxel_grid(mesh, spacing_mm / 1e3).grid
    labels = _regions(grid, boxes)
    alone = attribute_volume(grid, labels, mesh)
    assert attribute_volume(grid, labels, mesh.triangles_m) == alone
    assert attribute_volumes(grid, (_bands(grid), labels), mesh)[1] == alone
    triangles = attribute_surface(grid, labels, mesh.triangles_m)
    assert triangles == attribute_surface(grid, labels, mesh)


def test_an_edge_through_voxel_centers_along_the_shift_of_the_fill_keeps_the_parts() -> None:
    # The fill moves the centers in this direction. Whether an edge along it passes a center on the
    # left or on the right depends on the rounding, and that on the box of cells.
    angle = math.atan2(math.sqrt(3.0), math.sqrt(2.0))
    cos, sin = math.cos(angle), math.sin(angle)
    turn = np.array([[cos, -sin, 0.0], [sin, cos, 0.0], [0.0, 0.0, 1.0]])
    frame: tuple[Box, ...] = (((0, 0, 0), (40, 40, 40)), ((0, 0, 45), (150, 120, 55)))
    rest = _model(*frame)
    bar = _box(((0, 0, 0), (30, 20, 25)))
    for x_mm in (72.5, 77.5, 82.5):
        for y_mm in np.arange(42.5, 80.0, 5.0):
            vertices = bar.vertices_m @ turn.T + np.array([x_mm, y_mm, 5.0]) / 1e3
            mesh = SurfaceMesh.from_arrays(
                np.concatenate([rest.vertices_m, vertices]),
                np.concatenate([rest.faces, bar.faces + len(rest.vertices_m)]),
                merge_vertices=False,
            )
            grid = generate_voxel_grid(mesh, 0.005).grid
            parts = body_parts(grid, [_bands(grid)], mesh)
            assert len(parts) == 3


def test_the_whole_casting_and_its_zones_never_mix_the_two_ways_to_take_the_volume() -> None:
    # Each block has a second body inside it. Two of these pairs meet in one voxel, which only the
    # calculation of the whole casting cannot take apart.
    pairs: tuple[Box, ...] = (
        BLOCK,
        ((20, 20, 20), (40, 40, 40)),
        ((61, 0, 0), (121, 60, 60)),
        ((81, 20, 20), (101, 40, 40)),
    )
    mesh = _model(*pairs)
    grid = generate_voxel_grid(mesh, 0.005).grid
    zones = _regions(grid, (pairs[0], pairs[2]))
    alone = attribute_volume(grid, zones, mesh)
    assert alone.method is VolumeMethod.CUT_CELL_FRACTIONS
    assert [alone.region_volume_m3(k) for k in (1, 2)] == pytest.approx(
        [_volume_m3(BLOCK)] * 2, rel=RTOL
    )
    assert alone.overlap_volume_m3 == pytest.approx(2 * _volume_m3(pairs[1]), rel=1e-6)
    together = attribute_volumes(grid, (zones, grid.mask.astype(np.int64)), mesh)
    # The voxels that both blocks cut are sampled there, for the zones and the casting alike.
    assert [volumes.method for volumes in together] == [VolumeMethod.CUT_CELL_FRACTIONS] * 2
    assert all(volumes.uncertain_by_label for volumes in together)
    totals = [volumes.total_cells for volumes in together]
    assert totals[0] == totals[1]
    assert together[1].region_volume_m3(1) == pytest.approx(2 * _volume_m3(BLOCK), rel=1e-3)
