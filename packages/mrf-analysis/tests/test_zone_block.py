"""Tests of the thick part of a zone and its warning (``mrfoundry.analysis.zone_block``)."""

from __future__ import annotations

import dataclasses
import itertools

import numpy as np
import pytest
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import (
    HotSpotAnalysis,
    ZoneConnection,
    find_hot_spots,
    zone_moduli,
)
from mrfoundry.analysis.zone_block import (
    MAX_BLOCK_MODULUS_RATIO,
    ZONE_BLOCK_MODULUS_QUANTITY,
    attribute_zones_and_blocks,
    block_moduli,
    block_modulus_warning,
    zone_blocks,
)
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.surface_attribution import attribute_surface
from mrfoundry.mesh.volume_attribution import VolumeMethod, attribute_volume

Box = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]


def _union(boxes: list[Box], angles_deg: tuple[float, float, float] = (0, 0, 0)) -> SurfaceMesh:
    """Closed surface of a union of boxes along the axes (mm), then turned."""
    corners = [((x0, y0, z0), (x1, y1, z1)) for (x0, x1), (y0, y1), (z0, z1) in boxes]
    mesh = t0.boxes_union_mesh(corners)
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True).as_matrix()
    return SurfaceMesh.from_arrays(mesh.vertices @ turn.T / 1e3, mesh.faces, merge_vertices=False)


def _moduli(mesh: SurfaceMesh, spacing_m: float) -> tuple[HotSpotAnalysis, float, float]:
    """The analysis, and the modulus of zone 1 and of its block."""
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, spacing_m)))
    zone = zone_moduli(analysis, mesh)[0].modulus_m
    block = block_moduli(analysis, mesh)[0].modulus_m
    assert zone is not None
    assert block is not None
    return analysis, zone, block


def _boss(plate_mm: float) -> list[Box]:
    """A block of 40 mm on (and through) a plate of 100 x 100 mm; the total height is 40 mm."""
    return [((-50, 50), (-50, 50), (0, plate_mm)), ((-20, 20), (-20, 20), (0, 40))]


POSES = [(0.0, 0.0, 0.0), (17.0, 31.0, 23.0)]


@pytest.mark.parametrize("pose", POSES)
@pytest.mark.parametrize(
    "box",
    [
        ((0, 40), (0, 40), (0, 40)),
        ((0, 100), (0, 100), (0, 12)),
        ((0, 120), (0, 24), (0, 24)),
    ],
    ids=["cube", "plate", "bar"],
)
def test_a_solid_without_a_thin_part_is_its_own_block(
    box: Box, pose: tuple[float, float, float]
) -> None:
    analysis, zone, block = _moduli(_union([box], pose), 2e-3)
    assert len(analysis.hot_spots) == 1
    assert block == pytest.approx(zone, rel=0.005)
    assert block_modulus_warning(1, zone, block) is None


@pytest.mark.parametrize("pose", POSES)
def test_a_boss_on_a_thin_plate_warns_with_both_moduli(pose: tuple[float, float, float]) -> None:
    analysis, zone, block = _moduli(_union(_boss(8), pose), 2e-3)
    assert len(analysis.hot_spots) == 1
    # By hand: the volume and the free surface of the whole.
    volume = 100 * 100 * 8 + 40 * 40 * 32
    area = 2 * 100 * 100 + 4 * 100 * 8 + 4 * 40 * 32
    assert zone == pytest.approx(volume / area / 1e3, rel=0.05)
    # The block alone has 40/6 = 6.67 mm; without the cut through the plate on its four sides as
    # cooling surface 40^3 / (6 * 40^2 - 4 * 40 * 8) = 7.69 mm.
    assert block == pytest.approx(7.69e-3, rel=0.01)
    warning = block_modulus_warning(1, zone, block)
    assert warning is not None
    assert warning.quantity == ZONE_BLOCK_MODULUS_QUANTITY
    assert warning.value == block
    assert f"{zone * 1e3:.2f} mm" in warning.message
    assert f"{block * 1e3:.2f} mm" in warning.message


def test_a_wall_thicker_than_half_the_boss_is_not_split_off() -> None:
    """The documented limit: the half thickness of the plate is above the level of the core."""
    _, zone, block = _moduli(_union(_boss(24)), 2e-3)
    assert block == pytest.approx(zone, rel=0.005)


@pytest.mark.parametrize("pose", POSES)
@pytest.mark.parametrize("bar_mm", [12, 24])
def test_a_block_is_split_from_the_bar_to_its_neck(
    bar_mm: float, pose: tuple[float, float, float]
) -> None:
    """Two equal blocks of 40 mm and a bar: the bar is not in either block. The bar of 24 mm is
    thicker than half of the block; there only the neck radius splits it off."""
    low, high = 20 - bar_mm / 2, 20 + bar_mm / 2
    boxes: list[Box] = [
        ((0, 40), (0, 40), (0, 40)),
        ((40, 100), (low, high), (low, high)),
        ((100, 140), (0, 40), (0, 40)),
    ]
    mesh = _union(boxes, pose)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, 2e-3)))
    assert len(analysis.hot_spots) == 2
    # The cut to the bar is not cooling surface.
    by_hand = 40**3 / (6 * 40**2 - bar_mm**2) / 1e3
    for modulus in block_moduli(analysis, mesh):
        assert modulus.modulus_m == pytest.approx(by_hand, rel=0.05)
        # The bar changes the modulus little, but not the volume.
        assert modulus.volume_m3 == pytest.approx(64e-6, rel=0.08)


def _by_definition(analysis: HotSpotAnalysis) -> tuple[np.ndarray, np.ndarray]:
    """The blocks from the three steps of the module docstring, one voxel at a time, and the voxels
    that rounding decides (as far from a sphere as its radius)."""
    grid, zones = analysis.field.grid, analysis.zones
    spacing = np.array(grid.spacing_m)
    values = analysis.field.values_m
    offsets = [o for o in itertools.product((-1, 0, 1), repeat=3) if o != (0, 0, 0)]
    reach = 0.25 * float(np.linalg.norm(spacing))
    bodies, _ = ndimage.label(grid.mask)  # without a surface mesh: joined through voxel faces
    covered, unsure = np.zeros(zones.shape, dtype=bool), np.zeros(zones.shape, dtype=bool)

    def around(cell: tuple[int, ...]) -> list[tuple[tuple[int, ...], float]]:
        near = [
            (tuple(np.add(cell, o).tolist()), float(np.linalg.norm(o * spacing))) for o in offsets
        ]
        return [(c, w) for c, w in near if min(c) >= 0 and np.all(np.less(c, zones.shape))]

    for spot in analysis.hot_spots:
        necks = [c.neck_radius_m for c in analysis.connections if spot.zone in (c.zone_a, c.zone_b)]
        neck, radius = max(necks, default=0.0), spot.inscribed_radius_m
        level = neck + 0.5 * (radius - neck)
        core: set[tuple[int, ...]] = {spot.peak_index}
        waiting: list[tuple[int, ...]] = [spot.peak_index]
        while waiting:
            for cell, _ in around(waiting.pop()):
                if cell not in core and zones[cell] == spot.zone and values[cell] >= level:
                    core.add(cell)
                    waiting.append(cell)
        centers = np.array(sorted(core))
        own = np.argwhere(zones == spot.zone)
        away = np.linalg.norm((own[:, None] - centers[None]) * spacing, axis=2)
        for sphere in np.linspace(level, radius, 6):
            wide = values[tuple(centers.T)] >= sphere
            if wide.any():
                nearest = away[:, wide].min(axis=1) - (sphere + reach)
                covered[tuple(own[nearest <= 0.0].T)] = True
                unsure[tuple(own[np.abs(nearest) < 1e-6 * reach].T)] = True

    blocks, doubt = np.zeros_like(zones), np.zeros(zones.shape, dtype=bool)
    for start in map(tuple, np.argwhere(zones > 0).tolist()):
        cell = start
        while True:
            doubt[start] |= unsure[cell]
            if covered[cell]:
                blocks[start] = zones[start]
                break
            here = values[cell]
            steps = [
                ((values[c] - here) / w, c) for c, w in around(cell) if bodies[c] == bodies[cell]
            ]
            steepest = max((s for s, _ in steps), default=0.0)
            if steepest < 0.25:
                break
            cell = next(c for s, c in steps if s == steepest)
    return blocks, doubt


@pytest.mark.parametrize("cubic", [True, False])
def test_the_blocks_match_the_definition_on_random_solids(cubic: bool) -> None:
    rng = np.random.default_rng(2527)
    several = partial = 0
    for number in range(40):
        shape = rng.integers(10, 20, 3)
        mask = np.zeros(shape, dtype=bool)
        for _ in range(int(rng.integers(2, 6))):
            low = [int(rng.integers(0, s - 3)) for s in shape]
            mask[tuple(slice(a, a + int(rng.integers(3, 11))) for a in low)] = True
        spacing = (1e-3, 1e-3, 1e-3) if cubic else tuple(rng.choice([0.7e-3, 1e-3, 1.5e-3], 3))
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing)
        field = distance_field_m(grid)
        if number % 2:  # the distance to the surface: about half a voxel less
            values = np.where(mask, np.maximum(field.values_m - min(spacing) / 2, 1e-6), 0.0)
            field = DistanceField(grid, values, reference=DistanceReference.SURFACE)
        analysis = find_hot_spots(field)
        expected, unsure = _by_definition(analysis)
        blocks = zone_blocks(analysis)
        np.testing.assert_array_equal(blocks[~unsure], expected[~unsure])
        several += len(analysis.hot_spots) > 1
        partial += bool(0 < np.count_nonzero(blocks) < np.count_nonzero(mask))
    assert several > 3
    assert partial > 10


def test_the_blocks_stay_in_their_body_where_two_touch_at_a_voxel_edge_or_corner() -> None:
    rng = np.random.default_rng(2485)
    touching = 0
    for _ in range(40):
        mask = np.pad(rng.random((7, 8, 9)) < 0.4, 1)
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1e-3, 1.2e-3, 1.5e-3))
        noise = ndimage.gaussian_filter(rng.random(mask.shape), 0.7)
        values = np.where(mask, 0.5e-3 + 6e-3 * (noise - noise.min()), 0.0)
        analysis = find_hot_spots(DistanceField(grid, values))
        expected, unsure = _by_definition(analysis)
        np.testing.assert_array_equal(zone_blocks(analysis)[~unsure], expected[~unsure])
        faces, corners = ndimage.label(mask)[1], ndimage.label(mask, np.ones((3, 3, 3)))[1]
        touching += faces > corners
    assert touching > 30


def test_the_block_lies_in_its_zone_and_holds_the_peak() -> None:
    analysis, _, _ = _moduli(_union(_boss(8), POSES[1]), 2.5e-3)
    before = analysis.zones.copy()
    blocks = zone_blocks(analysis)
    assert np.array_equal(analysis.zones, before)
    assert np.all((blocks == 0) | (blocks == analysis.zones))
    assert blocks[analysis.hot_spots[0].peak_index] == 1
    assert 0 < np.count_nonzero(blocks) < np.count_nonzero(analysis.zones)


@pytest.mark.parametrize("method", list(VolumeMethod))
def test_zones_and_blocks_take_surface_and_volume_the_same_way(method: VolumeMethod) -> None:
    mesh = _union(_boss(8), POSES[1])
    grid = generate_voxel_grid(mesh, 0.002).grid
    if method is VolumeMethod.VOXEL_COUNT:
        # A second body that crosses the plate in a corner: its cut voxels are undetermined.
        other = _union([((-49, -41), (-49, -41), (-2, 6))], (17.5, 31.0, 23.0))
        faces = np.vstack([mesh.faces, other.faces + len(mesh.vertices_m)])
        vertices = np.vstack([mesh.vertices_m, other.vertices_m])
        mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
        grid = generate_voxel_grid(mesh, 0.002).grid
    analysis = find_hot_spots(distance_field_m(grid))
    parts = attribute_zones_and_blocks(analysis, mesh)
    assert parts.zone_volumes.method is parts.block_volumes.method is method
    # Each equals its own pass.
    assert parts.zone_volumes == attribute_volume(grid, analysis.zones, mesh)
    assert parts.block_volumes == attribute_volume(grid, parts.block_labels, mesh)
    assert parts.zone_surface == attribute_surface(grid, analysis.zones, mesh)
    assert parts.block_surface == attribute_surface(grid, parts.block_labels, mesh)
    # The blocks and the rest make up the whole casting.
    np.testing.assert_array_equal(parts.block_labels > 0, grid.mask)
    assert sum(parts.block_volumes.cells_by_label.values()) == pytest.approx(
        parts.zone_volumes.total_cells
    )


@pytest.mark.parametrize("pose", [*POSES, (40.0, -20.0, 5.0), (0.0, 0.0, 7.0)])
def test_the_modulus_of_the_block_is_that_of_the_boss_in_every_pose(
    pose: tuple[float, float, float],
) -> None:
    # The cube without the strip around it where the plate joins it. With counted voxels, or with
    # the skin of the plate next to the cube, the modulus would be several percent off.
    exact_m = 0.04**3 / (6 * 0.04**2 - 4 * 0.04 * 0.008)
    _, _, block_m = _moduli(_union(_boss(8), pose), 0.002)
    assert block_m == pytest.approx(exact_m, rel=0.01)


def test_a_voxel_just_out_of_reach_of_the_spheres_is_not_rounded_into_the_block() -> None:
    boxes: list[Box] = [
        ((7, 35), (19, 45), (4, 13)),
        ((6, 34), (5, 31), (26, 34)),
        ((12, 28), (10, 33), (0, 21)),
    ]
    grid = generate_voxel_grid(_union(boxes), (1e-3, 2e-3, 2e-3))
    # Compared as float32, 4 more voxels were in the block.
    assert np.count_nonzero(zone_blocks(find_hot_spots(distance_field_m(grid)))) == 3800


def test_the_blocks_do_not_need_the_ascent_of_the_zones() -> None:
    mesh = _union(_boss(8), POSES[1])
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.002)))
    assert analysis.ascent is not None
    np.testing.assert_array_equal(
        zone_blocks(analysis), zone_blocks(dataclasses.replace(analysis, ascent=None))
    )


@pytest.mark.parametrize(("slope", "last"), [(0.25, 31), (0.249, 20)])
def test_a_slope_below_a_quarter_is_the_middle_of_a_wall(slope: float, last: int) -> None:
    """A bar of single voxels of 2**-10 m, with 8 edges of inscribed radius at its first one and
    a field that falls with ``slope`` along it. The core ends at 4 edges, voxel 16, and the
    spheres of the block reach 4.4 edges from there, voxel 20. Every voxel behind climbs to them
    with a slope of 0.25, and none with less."""
    h = 2.0**-10
    grid = VoxelGrid(
        mask=np.ones((32, 1, 1), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(h, h, h)
    )
    values = (8.0 - slope * np.arange(32.0)).reshape(32, 1, 1) * h
    blocks = zone_blocks(find_hot_spots(DistanceField(grid, values)))
    assert np.flatnonzero(blocks).tolist() == list(range(last + 1))


@pytest.mark.parametrize("wide_first", [False, True])
def test_the_core_lies_above_the_widest_neck_of_the_zone(wide_first: bool) -> None:
    """The bar of the test above with necks of 2 and 4 edges. The core ends half way from the
    wider one to the peak, at 6 edges in voxel 8, and its spheres reach 6.4 edges from there."""
    h = 2.0**-10
    grid = VoxelGrid(
        mask=np.ones((32, 1, 1), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(h, h, h)
    )
    values = (8.0 - 0.249 * np.arange(32.0)).reshape(32, 1, 1) * h
    analysis = find_hot_spots(DistanceField(grid, values))
    necks_m = (4 * h, 2 * h) if wide_first else (2 * h, 4 * h)
    necks = tuple(ZoneConnection(1, 2 + i, neck_m) for i, neck_m in enumerate(necks_m))
    blocks = zone_blocks(dataclasses.replace(analysis, connections=necks))
    assert np.flatnonzero(blocks).tolist() == list(range(15))


def test_the_warning_starts_above_the_limit() -> None:
    zone = 4.0e-3
    assert block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 0.999) is None
    warning = block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 1.001)
    assert warning is not None
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO) is None
    assert "the modulus of zone 3, 4.00 mm" in warning.message
    assert "10.1 % more (the program warns above 10 %)" in warning.message
    assert "the volume to feed stays that of the whole zone" in warning.message
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(MAX_BLOCK_MODULUS_RATIO * zone)
    assert block_modulus_warning(1, None, zone) is None
    assert block_modulus_warning(1, zone, None) is None
