"""Tests of the thick part of a zone and its warning (``mrfoundry.analysis.zone_block``)."""

from __future__ import annotations

import dataclasses
import itertools

import numpy as np
import pytest
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots, zone_moduli
from mrfoundry.analysis.modulus import (
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    RegionModulus,
)
from mrfoundry.analysis.zone_block import (
    MAX_BLOCK_MODULUS_RATIO,
    ZONE_BLOCK_MODULUS_QUANTITY,
    ZONE_BLOCK_ZONES_QUANTITY,
    attribute_zones_and_blocks,
    block_moduli,
    block_modulus_warning,
    blocks_modulus_warning,
    unresolved_walls_zones_warning,
    zone_blocks,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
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


def test_one_warning_for_many_zones_names_the_worst() -> None:
    moduli = {zone: (5e-3, (5.6 + zone / 10) * 1e-3) for zone in range(1, 11)}
    warning = blocks_modulus_warning(moduli)
    assert warning.quantity == ZONE_BLOCK_ZONES_QUANTITY
    assert warning.value == pytest.approx(0.32)
    assert "10 zones (1, 2, 3, 4, 5, 6, 7, 8 and 2 more)" in warning.message
    assert "more than 10 % higher, up to 32 % in zone 10" in warning.message


def _walls_modulus(zone: int, riser_m: float | None) -> RegionModulus:
    """A zone with ``V/A`` = 5 mm that warns about unresolved walls."""
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=MODULUS_UNRESOLVED_WALLS_QUANTITY,
        value=riser_m,
        message="walls",
    )
    return RegionModulus(
        region=zone,
        volume_m3=5e-6,
        voxel_count=1,
        cooling_area_m2=1e-3,
        contact_area_m2=0.0,
        modulus_m=5e-3,
        reference_volume_m3=None,
        unattributed_area_m2=0.0,
        surface_area_m2=1e-3,
        warnings=(warning,),
    )


@pytest.mark.parametrize("finer", [True, False])
def test_one_warning_for_the_unresolved_walls_of_many_zones(finer: bool) -> None:
    moduli = [_walls_modulus(zone, (5.0 + zone / 10) * 1e-3) for zone in range(1, 11)]
    warning = unresolved_walls_zones_warning(moduli, finer_possible=finer)
    assert warning.quantity == MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY
    assert warning.value == pytest.approx(0.2)
    assert "10 zones (1, 2, 3, 4, 5, 6, 7, 8 and 2 more)" in warning.message
    assert "up to 20% above V/A in zone 10" in warning.message
    assert ("give a finer voxel spacing" in warning.message) is finer
    assert len(warning.message) < 500


def test_zones_without_a_modulus_for_a_riser_are_named_apart() -> None:
    moduli = [_walls_modulus(zone, None if zone == 3 else 6e-3) for zone in range(1, 6)]
    warning = unresolved_walls_zones_warning(moduli, finer_possible=True)
    assert "5 zones (1, 2, 3, 4, 5)" in warning.message
    assert "(zones without one: 3)" in warning.message
    none = unresolved_walls_zones_warning([moduli[2]], finer_possible=True)
    assert none.value is None
    assert none.message.startswith("size no riser from the moduli V/A of 1 zones (3): ")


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


@pytest.mark.parametrize("model", ["one_body", "bodies_that_overlap", "voids_that_overlap"])
def test_zones_and_blocks_take_surface_and_volume_the_same_way(model: str) -> None:
    mesh = _union(_boss(8), POSES[1])
    grid = generate_voxel_grid(mesh, 0.002).grid
    others: dict[str, list[tuple[Box, int]]] = {
        "one_body": [],
        # A second body that crosses the plate in a corner.
        "bodies_that_overlap": [(((-49, -41), (-49, -41), (-2, 6)), 1)],
        "voids_that_overlap": [
            (((-9, 3), (-8, 5), (9, 21)), -1),
            (((-3, 8), (-6, 7), (12, 26)), -1),
        ],
    }
    method = VolumeMethod.CUT_CELL_FRACTIONS
    if model == "voids_that_overlap":
        method = VolumeMethod.VOXEL_COUNT
    for box, side in others[model]:
        other = _union([box], (17.5, 31.0, 23.0))
        faces = np.vstack([mesh.faces, other.faces[:, ::side] + len(mesh.vertices_m)])
        vertices = np.vstack([mesh.vertices_m, other.vertices_m])
        mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    if others[model]:
        grid = generate_voxel_grid(mesh, 0.002).grid
    analysis = find_hot_spots(distance_field_m(grid))
    parts = attribute_zones_and_blocks(analysis, mesh)
    assert parts.zone_volumes.method is parts.block_volumes.method is method
    assert bool(parts.zone_volumes.uncertain_by_label) == (model == "bodies_that_overlap")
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


SHARED_VOLUME = (
    "the grid divides thinner parts between zones, so its volume can be too small or too large"
)


def test_the_warning_for_many_zones_says_that_the_grid_divides_their_volume() -> None:
    assert blocks_modulus_warning({1: (3e-3, 4e-3), 2: (3e-3, 5e-3)}).message.endswith(
        SHARED_VOLUME
    )


def test_the_warnings_are_short_enough_to_be_shown_whole_from_a_project() -> None:
    """The assistant cuts a text from a file after 500 characters (``MAX_FILE_TEXT_LENGTH``)."""
    one = block_modulus_warning(29, 0.01234, 0.02345)
    assert one is not None
    assert len(one.message) <= 500
    assert (
        len(blocks_modulus_warning(dict.fromkeys(range(1, 384), (0.01234, 0.02345))).message) <= 500
    )


def test_the_warning_starts_above_the_limit() -> None:
    zone = 4.0e-3
    assert block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 0.999) is None
    warning = block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 1.001)
    assert warning is not None
    assert "the modulus of zone 3, 4.00 mm" in warning.message
    assert "10.1 % more (the program warns above 10 %)" in warning.message
    assert "size it from the thick part's modulus" in warning.message
    assert "feed the whole zone" in warning.message
    assert warning.message.endswith(SHARED_VOLUME)
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(MAX_BLOCK_MODULUS_RATIO * zone)
    assert block_modulus_warning(1, None, zone) is None
    assert block_modulus_warning(1, zone, None) is None
