"""Tests of the thick part of a zone and its warning (``mrfoundry.analysis.zone_block``)."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import HotSpotAnalysis, find_hot_spots, zone_moduli
from mrfoundry.analysis.zone_block import (
    MAX_BLOCK_MODULUS_RATIO,
    ZONE_BLOCK_MODULUS_QUANTITY,
    block_moduli,
    block_modulus_warning,
    zone_blocks,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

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
    assert 40e-3 / 6 < block < 7.69e-3
    warning = block_modulus_warning(1, zone, block)
    assert warning is not None
    assert warning.quantity == ZONE_BLOCK_MODULUS_QUANTITY
    assert warning.value == pytest.approx(block / zone)
    assert f"{zone * 1e3:.2f} mm" in warning.message
    assert f"{block * 1e3:.2f} mm" in warning.message


def test_a_wall_thicker_than_half_the_boss_is_not_split_off() -> None:
    """The documented limit: the half thickness of the plate is above the level of the core."""
    _, zone, block = _moduli(_union(_boss(24)), 2e-3)
    assert block == pytest.approx(zone, rel=0.005)


@pytest.mark.parametrize("pose", POSES)
def test_a_block_is_split_from_the_bar_to_its_neck(pose: tuple[float, float, float]) -> None:
    """Two equal blocks of 40 mm and a bar of 12 mm: the bar is not in either block."""
    boxes: list[Box] = [
        ((0, 40), (0, 40), (0, 40)),
        ((40, 100), (14, 26), (14, 26)),
        ((100, 140), (0, 40), (0, 40)),
    ]
    mesh = _union(boxes, pose)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, 2e-3)))
    assert len(analysis.hot_spots) == 2
    # The cut to the bar is not cooling surface.
    by_hand = 40**3 / (6 * 40**2 - 12**2) / 1e3
    for modulus in block_moduli(analysis, mesh):
        assert modulus.modulus_m == pytest.approx(by_hand, rel=0.05)


def test_the_block_lies_in_its_zone_and_holds_the_peak() -> None:
    analysis, _, _ = _moduli(_union(_boss(8), POSES[1]), 2.5e-3)
    before = analysis.zones.copy()
    blocks = zone_blocks(analysis)
    assert np.array_equal(analysis.zones, before)
    assert np.all((blocks == 0) | (blocks == analysis.zones))
    assert blocks[analysis.hot_spots[0].peak_index] == 1
    assert 0 < np.count_nonzero(blocks) < np.count_nonzero(analysis.zones)


def test_the_warning_starts_above_the_limit() -> None:
    zone = 4.0e-3
    assert block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 0.999) is None
    warning = block_modulus_warning(3, zone, zone * MAX_BLOCK_MODULUS_RATIO * 1.001)
    assert warning is not None
    assert "the modulus of zone 3, 4.00 mm" in warning.message
    assert "10.1 % more (at most 10 % allowed)" in warning.message
    assert block_modulus_warning(1, None, zone) is None
    assert block_modulus_warning(1, zone, None) is None
