"""The blocks of the zones against the version that they replaced, bit for bit.

That version took a distance transform for every radius of every zone. It is kept here. The cases
are those in which rounding decides: a voxel lies on a sphere as nearly as the numbers can tell.
"""

from __future__ import annotations

from typing import Any

import edt
import numpy as np
import pytest
from numpy.typing import NDArray
from scipy import ndimage

from mrfoundry.analysis import zone_block
from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    _FLAT,
    _OFFSETS,
    _STRUCTURE_26,
    HotSpot,
    HotSpotAnalysis,
    _body_grid,
    _steepest_ascent_codes,
    find_hot_spots,
)
from mrfoundry.analysis.zone_block import (
    CORE_LEVEL,
    SPHERE_LEVELS,
    WALL_SLOPE,
    _bounds,
    _Box,
    _inside,
    _widened,
    _within,
    zone_blocks,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid


def blocks_by_transforms(analysis: HotSpotAnalysis) -> NDArray[np.int32]:
    """The blocks with a distance transform for every radius of every zone."""
    field = analysis.field
    grid = field.grid
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    # A sphere covers a voxel whose center it misses by a quarter of a voxel diagonal: the
    # centers of the spheres are voxel centers too.
    reach_m = 0.25 * float(np.linalg.norm(spacing))
    necks_m: dict[int, float] = {}
    for neck in analysis.connections:
        for zone in (neck.zone_a, neck.zone_b):
            necks_m[zone] = max(necks_m.get(zone, 0.0), neck.neck_radius_m)

    # The core of each zone with the cells around it that a sphere can reach.
    cores: list[tuple[HotSpot, float, _Box, NDArray[np.bool_]]] = []
    covered = np.zeros(grid.shape, dtype=bool)
    boxes = ndimage.find_objects(analysis.zones)
    for spot in analysis.hot_spots:
        box = boxes[spot.zone - 1]
        radius = spot.inscribed_radius_m
        neck_m = necks_m.get(spot.zone, 0.0)
        level = neck_m + CORE_LEVEL * (radius - neck_m)
        parts, _ = ndimage.label(
            (analysis.zones[box] == spot.zone) & (field.values_m[box] >= level),
            structure=_STRUCTURE_26,
        )
        peak = tuple(i - along.start for i, along in zip(spot.peak_index, box, strict=True))
        core = parts == parts[peak]
        near = _widened(_bounds(core), radius + reach_m, spacing, core.shape)
        core = core[near]
        place = _inside(box, near)
        cores.append((spot, level, place, core))
        covered[place] |= _within(core, level + reach_m, grid.spacing_m) & (
            analysis.zones[place] == spot.zone
        )

    # The other spheres matter only for the voxels that do not climb to the first ones: when all
    # voxels of a zone do, its block is the whole zone. Every voxel on the way of such a voxel
    # is one too, so the others need no second look.
    ascent = analysis.ascent
    if ascent is None:
        ascent = _steepest_ascent_codes(field, _body_grid(field))
    solid = grid.mask.ravel()
    cells = np.flatnonzero(solid & ~covered.ravel())
    codes = ascent[~covered[grid.mask]]
    out = _not_climbing(field, cells, codes, covered)
    cells, codes = cells[out], codes[out]
    left = np.zeros(grid.shape, dtype=bool)
    left.ravel()[cells] = True
    for spot, level, place, core in cores:
        rest = left[place] & (analysis.zones[place] == spot.zone)
        if not rest.any():
            continue
        radius = spot.inscribed_radius_m
        values = field.values_m[place]
        for sphere_m in np.linspace(level, radius, SPHERE_LEVELS)[1:]:
            reach = sphere_m + reach_m
            centers = core & (values >= sphere_m)
            if not centers.any():  # the last radius, when it is rounded above the peak
                continue
            # Only the voxels that a sphere can reach, and only the centers that reach them.
            near = _widened(_bounds(centers), reach, spacing, core.shape)
            if not rest[near].any():
                continue
            near = _inside(near, _bounds(rest[near]))
            wide = _widened(near, reach, spacing, core.shape)
            covered[place][wide] |= rest[wide] & _within(centers[wide], reach, grid.spacing_m)

    out = _not_climbing(field, cells, codes, covered)
    blocks = np.where(grid.mask, analysis.zones, 0).astype(np.int32)
    blocks.ravel()[cells[out]] = 0
    return blocks


def _not_climbing(
    field: DistanceField,
    cells: NDArray[np.int64],
    codes: NDArray[np.uint8],
    covered: NDArray[np.bool_],
) -> NDArray[np.bool_]:
    """Which of ``cells`` do not meet ``covered`` on their steepest ascent before the middle of
    a wall.

    ``cells`` are flat grid indices in ascending order with their ``codes`` of the ascent. The
    way of each stays in ``cells`` until it meets ``covered`` or stops. It never leaves the
    zone: it stays in one basin of the watershed.
    """
    shape = field.grid.shape
    if not cells.size:
        return np.zeros(0, dtype=bool)
    index_dtype = np.int32 if covered.size < np.iinfo(np.int32).max else np.int64
    offsets = np.array([*_OFFSETS, (0, 0, 0)], dtype=np.int64)
    lengths = np.linalg.norm(offsets * np.asarray(field.grid.spacing_m), axis=1)
    lengths[-1] = np.inf  # no higher neighbor: slope 0
    steps = offsets @ np.array([shape[1] * shape[2], shape[2], 1], dtype=np.int64)
    code = np.where(codes == _FLAT, len(_OFFSETS), codes)
    values, taken = field.values_m.ravel(), covered.ravel()
    hit = taken[cells]
    target = cells + steps[code]
    climbs = ~hit & ((values[target] - values[cells]) / lengths[code] >= WALL_SLOPE)
    met = climbs & taken[target]
    climbs &= ~met
    hit |= met
    # Positions in ``cells``; a voxel that stops or has met a sphere points to itself.
    pointer: NDArray[np.integer[Any]] = np.arange(cells.size, dtype=index_dtype)
    position = np.zeros(covered.size, dtype=index_dtype)
    position[cells] = pointer
    pointer[climbs] = position[target[climbs]]
    del target, position
    while True:
        following = pointer[pointer]
        if np.array_equal(following, pointer):
            missed: NDArray[np.bool_] = ~hit[pointer]
            return missed
        pointer = following


@pytest.fixture
def decided(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The number of voxels for which the transform was asked, for each search that asked it."""
    counts: list[int] = []
    decide = zone_block._decide

    def counted(*args: Any) -> None:
        counts.append(int(np.count_nonzero(args[3])))
        decide(*args)

    monkeypatch.setattr(zone_block, "_decide", counted)
    return counts


@pytest.mark.parametrize(
    ("block_voxels", "bar_voxels"),
    [
        (30.0746458293797, 8.9253541706203),
        (30.08175160926686, 11.91824839073314),
        (30.10102639432599, 6.89897360567401),
    ],
)
def test_a_voxel_of_a_bar_on_a_sphere_gives_the_same_block(
    block_voxels: float, bar_voxels: float, decided: list[int]
) -> None:
    # A square block of 25 voxels with a bar. The transform puts nine voxels of the bar out of the
    # block, and in a box of one row of voxels it would put them into it.
    voxel_m, edge = 0.0025, 0.9797500521122412
    middle, half = 12.5 * edge, 1.5 * edge
    boxes = [
        ((0.0, 0.0, 0.0), (block_voxels, 25 * edge, 25 * edge)),
        (
            (block_voxels, middle - half, middle - half),
            (block_voxels + bar_voxels, middle + half, middle + half),
        ),
    ]
    mesh = t0.boxes_union_mesh(boxes)
    surface = SurfaceMesh.from_arrays(mesh.vertices * voxel_m, mesh.faces, merge_vertices=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(surface, voxel_m)))
    np.testing.assert_array_equal(zone_blocks(analysis), blocks_by_transforms(analysis))
    assert decided


def test_the_error_of_a_long_distance_is_in_the_band(decided: list[int]) -> None:
    # The transform is 1.5e-5 off in the square of a distance of 568 voxels along z.
    spacing_m = (0.019722881666332116, 0.019722881666332116, 0.0007414672351026945)
    mask = np.zeros((43, 43, 1195), dtype=bool)
    mask[1:-1, 1:-1, 1:1126] = True
    mask[21, 21, 1126:-1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)
    analysis = find_hot_spots(distance_field_m(grid))
    np.testing.assert_array_equal(zone_blocks(analysis), blocks_by_transforms(analysis))
    assert decided


def test_the_error_of_a_short_distance_is_in_the_band() -> None:
    # The voxel edges for which a search over 700,000 of them found the largest error.
    edges_m = np.array([0.0009854609962485661, 0.0009850050141425215, 0.0009854935937271966])
    centers = np.ones((2, 2, 2), dtype=bool)
    centers[0, 0, 0] = False
    found_m = edt.edt(centers, anisotropy=tuple(edges_m), black_border=False)[1, 0, 1]
    exact_m2 = float(edges_m[0] ** 2 + edges_m[2] ** 2)
    error = abs(float(found_m) ** 2 / exact_m2 - 1.0)
    band = zone_block._distance_doubt(float(np.sqrt(exact_m2)), edges_m)
    assert 0.5 * band < error < 0.6 * band


def test_a_radius_is_in_question_within_the_band() -> None:
    # One center of each of three radii in a row, and a voxel four cells from the second.
    largest = np.zeros((1, 1, 9), dtype=np.uint8)
    largest[0, 0, :3] = [3, 2, 1]
    here = np.zeros(largest.shape, dtype=bool)
    here[0, 0, 5] = True
    edges_m = np.full(3, 1e-3)

    def asked(second_m: float) -> list[int]:
        reaches_m = np.array([1e-3, second_m, 4.5e-3])
        return zone_block._radii_in_question(largest, reaches_m, here, edges_m)

    assert asked(4e-3) == [1]
    assert asked(4e-3 * (1.0 - 1e-7)) == [1]
    assert asked(4e-3 * (1.0 - 1e-5)) == []


def test_the_transform_decides_the_same_for_many_voxels(
    decided: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    # With a wide band it is asked for many voxels that are not near a sphere at all.
    monkeypatch.setattr(zone_block, "_distance_doubt", lambda *_: 0.05)
    rng = np.random.default_rng(3066)
    several = 0
    for spacing_m in [(1e-3, 1e-3, 1e-3), (1e-3, 1.2e-3, 1.5e-3), (3e-3, 4e-3, 12e-3)] * 15:
        mask = np.pad(ndimage.gaussian_filter(rng.random((14, 15, 16)), 1.5) > 0.49, 1)
        noise = ndimage.gaussian_filter(rng.random(mask.shape), 1.5)
        values = np.where(mask, min(spacing_m) * (0.5 + 40 * (noise - noise.min())), 0.0)
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)
        analysis = find_hot_spots(DistanceField(grid, values))
        several += len(analysis.hot_spots) > 1
        np.testing.assert_array_equal(zone_blocks(analysis), blocks_by_transforms(analysis))
    assert several > 10
    assert len(decided) > 20
