"""Tests of hot spots and feeding zones (ADR 0011, proposed)."""

from __future__ import annotations

import json
import math
import tracemalloc

import numpy as np
import pytest
from scipy import ndimage

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    DEFAULT_MIN_PROMINENCE_DIAGONALS,
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    UNRESOLVED_PROMINENCE_FRACTION,
    HotSpotAnalysis,
    find_hot_spots,
    zone_moduli,
)
from mrfoundry.analysis.modulus import (
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    casting_modulus,
)
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY

H = 0.0025
"""Grid spacing of most tests, in meters."""

_STRUCTURE_26 = np.ones((3, 3, 3), dtype=bool)


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _analyze(mesh: SurfaceMesh, spacing_m: float | None = H, **kwargs: float) -> HotSpotAnalysis:
    grid = generate_voxel_grid(mesh, spacing_m).grid
    return find_hot_spots(distance_field_m(grid), **kwargs)


# Two cubes (100 mm and 60 mm) joined by a 20 mm x 20 mm bar: two hot spots, one neck.
DUMBBELL = _boxes(
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)
# Two separate cubes: two bodies.
TWO_BODIES = _boxes(((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.1, 0.0, 0.0), (0.14, 0.04, 0.04)))
# A 60 mm block with a 20 mm plate attached: the plate's mid-plane is a plateau that drains
# into the block, so there is one hot spot.
BLOCK_AND_PLATE = _boxes(
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.0, 0.02), (0.2, 0.06, 0.04)),
)

T0_SOLIDS = {
    "cube": t0.cube(0.1),
    "sphere": t0.sphere(0.05),
    "cylinder": t0.cylinder(0.05, 0.2),
    "plate": t0.plate(0.02, 0.2, 0.2),
    "l_junction": t0.l_junction(0.02, 0.1, 0.1),
    "t_junction": t0.t_junction(0.02, 0.2, 0.1, 0.1),
    "x_junction": t0.x_junction(0.02, 0.2, 0.1),
}


def _assert_partition(analysis: HotSpotAnalysis) -> None:
    """Every inside voxel has one zone, every zone is connected and holds its hot spot."""
    grid = analysis.field.grid
    zones = analysis.zones
    assert zones.dtype == np.int32
    assert not zones.flags.writeable
    np.testing.assert_array_equal(zones > 0, grid.mask)
    labels = [spot.zone for spot in analysis.hot_spots]
    assert labels == list(range(1, len(labels) + 1))
    assert sum(spot.zone_voxel_count for spot in analysis.hot_spots) == grid.inside_count
    for spot in analysis.hot_spots:
        region = zones == spot.zone
        assert int(region.sum()) == spot.zone_voxel_count
        _, components = ndimage.label(region, structure=_STRUCTURE_26)
        assert components == 1
        assert zones[spot.index] == spot.zone
        assert zones[spot.peak_index] == spot.zone
        assert analysis.field.values_m[spot.peak_index] == spot.inscribed_radius_m
        assert spot.zone_volume_m3 == pytest.approx(spot.zone_voxel_count * grid.voxel_volume_m3)
    radii = [spot.inscribed_radius_m for spot in analysis.hot_spots]
    assert radii == sorted(radii, reverse=True)


@pytest.mark.parametrize("name", sorted(T0_SOLIDS))
@pytest.mark.parametrize("spacing_m", [None, 0.005, H])
def test_t0_solids_have_one_hot_spot(name: str, spacing_m: float | None) -> None:
    solid = T0_SOLIDS[name]
    analysis = _analyze(solid.mesh, spacing_m)

    assert len(analysis.hot_spots) == 1
    spot = analysis.hot_spots[0]
    assert spot.prominence_m is None
    assert analysis.connections == ()
    _assert_partition(analysis)
    assert spot.inscribed_radius_m == analysis.field.max_m


@pytest.mark.parametrize("name", ["cube", "sphere", "cylinder"])
def test_compact_solids_have_the_hot_spot_at_the_center(name: str) -> None:
    solid = T0_SOLIDS[name]
    analysis = _analyze(solid.mesh)
    spot = analysis.hot_spots[0]
    center = (
        np.asarray(solid.mesh.vertices_m).min(axis=0) / 2
        + np.asarray(solid.mesh.vertices_m).max(axis=0) / 2
    )
    h = analysis.field.grid.max_spacing_m
    # The reported voxel is the core voxel nearest the core centroid: within half a voxel
    # diagonal of the center when the core is symmetric about it.
    assert np.linalg.norm(np.asarray(spot.position_m) - center) <= math.sqrt(3) / 2 * h + 1e-12
    assert np.linalg.norm(np.asarray(spot.core_centroid_m) - center) <= h
    assert solid.inscribed_radius_m is not None
    # The grid is not aligned with the center, so the nearest voxel center can miss it by
    # half a voxel diagonal.
    assert abs(spot.inscribed_radius_m - solid.inscribed_radius_m) <= math.sqrt(3) / 2 * h


def test_plate_core_is_the_mid_plane() -> None:
    analysis = _analyze(T0_SOLIDS["plate"].mesh)
    spot = analysis.hot_spots[0]
    # The mid-plane of a plate is flat: the core spans most of it, its centroid is the
    # center of the plate.
    assert spot.core_voxel_count > 0.5 * (0.2 / H) ** 2
    np.testing.assert_allclose(spot.core_centroid_m, (0.0, 0.0, 0.0), atol=H)


def test_x_junction_hot_spot_is_in_the_crossing() -> None:
    analysis = _analyze(T0_SOLIDS["x_junction"].mesh)
    spot = analysis.hot_spots[0]
    x, y, _ = spot.position_m
    # The crossing of the two 20 mm plates is the square |x|, |y| <= 10 mm.
    assert abs(x) <= 0.01 + H
    assert abs(y) <= 0.01 + H
    # The inscribed radius at the crossing is larger than in a plate (10 mm).
    assert spot.inscribed_radius_m > 0.01 + H / 2


def test_dumbbell_has_two_hot_spots_and_one_neck() -> None:
    analysis = _analyze(DUMBBELL)
    big, small = analysis.hot_spots
    h = analysis.field.grid.max_spacing_m

    assert big.prominence_m is None
    assert abs(big.inscribed_radius_m - 0.05) <= h / 2
    assert abs(small.inscribed_radius_m - 0.03) <= h / 2
    assert 0.0 <= big.position_m[0] <= 0.1
    assert 0.2 <= small.position_m[0] <= 0.26
    (neck,) = analysis.connections
    assert (neck.zone_a, neck.zone_b) == (1, 2)
    assert abs(neck.neck_radius_m - 0.01) <= h / 2
    assert small.prominence_m == pytest.approx(small.inscribed_radius_m - neck.neck_radius_m)
    _assert_partition(analysis)


def test_dumbbell_zone_moduli_exclude_the_neck() -> None:
    analysis = _analyze(DUMBBELL)
    big, small = zone_moduli(analysis, DUMBBELL.triangles_m)

    assert big.region == 1
    assert small.region == 2
    assert big.modulus_m is not None
    assert small.modulus_m is not None
    assert big.modulus_m > small.modulus_m
    # The neck is the 20 mm x 20 mm section of the bar, counted from voxel faces.
    assert big.contact_area_m2 == pytest.approx(0.02 * 0.02)
    assert small.contact_area_m2 == pytest.approx(0.02 * 0.02)
    # The zones share the whole casting surface.
    total = big.cooling_area_m2 + small.cooling_area_m2
    assert total == pytest.approx(DUMBBELL.area_m2)


def test_prominence_threshold_selects_the_hot_spots() -> None:
    grid = generate_voxel_grid(DUMBBELL, H).grid
    field = distance_field_m(grid)
    prominence = find_hot_spots(field).hot_spots[1].prominence_m
    assert prominence is not None

    below = find_hot_spots(field, min_prominence_m=prominence * 0.99)
    at = find_hot_spots(field, min_prominence_m=prominence)
    assert len(below.hot_spots) == 2
    # A maximum needs a prominence strictly larger than the threshold.
    assert len(at.hot_spots) == 1
    assert at.connections == ()
    _assert_partition(at)


def test_separate_bodies_each_have_a_hot_spot() -> None:
    analysis = _analyze(TWO_BODIES)

    assert len(analysis.hot_spots) == 2
    assert all(spot.prominence_m is None for spot in analysis.hot_spots)
    assert analysis.connections == ()
    first, second = analysis.hot_spots
    assert first.position_m[0] < 0.05 < 0.1 < second.position_m[0]
    _assert_partition(analysis)


def test_a_plateau_that_drains_is_not_a_hot_spot() -> None:
    analysis = _analyze(BLOCK_AND_PLATE)

    assert len(analysis.hot_spots) == 1
    assert analysis.regional_maxima == 1
    assert analysis.hot_spots[0].position_m[0] <= 0.06
    _assert_partition(analysis)


def _bar_between_cubes(first: int, second: int, bar: int = 40, width: int = 8) -> VoxelGrid:
    """Two cubes of ``first`` and ``second`` voxels joined along x by a square bar."""
    size = max(first, second)
    mask = np.zeros((first + bar + second, size, size), dtype=bool)
    middle = size // 2
    for start, length, side in (
        (0, first, first),
        (first, bar, width),
        (first + bar, second, second),
    ):
        low = middle - side // 2
        mask[start : start + length, low : low + side, low : low + side] = True
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))


def _mirrored(grid: VoxelGrid) -> VoxelGrid:
    return VoxelGrid(
        mask=np.ascontiguousarray(grid.mask[::-1]), origin_m=grid.origin_m, spacing_m=grid.spacing_m
    )


def test_plateau_between_two_sections_splits_by_proximity() -> None:
    # The ridge of the bar is a plateau with an exit at each cube: it drains to the nearer
    # one, not as a whole through one exit.
    grid = _bar_between_cubes(24, 24)
    analysis = find_hot_spots(distance_field_m(grid))
    first, second = analysis.hot_spots
    assert first.zone_voxel_count == second.zone_voxel_count
    zones = analysis.zones
    np.testing.assert_array_equal(zones[:44][grid.mask[:44]], 1)
    np.testing.assert_array_equal(zones[44:][grid.mask[44:]], 2)
    _assert_partition(analysis)


@pytest.mark.parametrize(("first", "second"), [(24, 24), (40, 24), (24, 40)])
def test_zones_do_not_depend_on_mirroring(first: int, second: int) -> None:
    grid = _bar_between_cubes(first, second)
    analysis = find_hot_spots(distance_field_m(grid))
    mirror = find_hot_spots(distance_field_m(_mirrored(grid)))

    assert [s.zone_voxel_count for s in analysis.hot_spots] == [
        s.zone_voxel_count for s in mirror.hot_spots
    ]
    # The same partition, mirrored; with equal cubes the labels swap (ties go to the lower
    # voxel index).
    relabel = {1: 2, 2: 1} if first == second else {1: 1, 2: 2}
    mirrored_zones = mirror.zones[::-1]
    for label, other in relabel.items():
        np.testing.assert_array_equal(analysis.zones == label, mirrored_zones == other)


def test_dumbbell_zone_moduli_do_not_depend_on_mirroring() -> None:
    mirror_mesh = _boxes(
        ((0.16, 0.0, 0.0), (0.26, 0.1, 0.1)),
        ((0.06, 0.04, 0.04), (0.16, 0.06, 0.06)),
        ((0.0, 0.02, 0.02), (0.06, 0.08, 0.08)),
    )
    analysis = _analyze(DUMBBELL)
    mirror = _analyze(mirror_mesh)
    moduli = zone_moduli(analysis, DUMBBELL.triangles_m)
    mirror_moduli = zone_moduli(mirror, mirror_mesh.triangles_m)

    for spot, other in zip(analysis.hot_spots, mirror.hot_spots, strict=True):
        assert spot.zone_voxel_count == other.zone_voxel_count
    for modulus, other_modulus in zip(moduli, mirror_moduli, strict=True):
        assert modulus.modulus_m is not None
        assert other_modulus.modulus_m == pytest.approx(modulus.modulus_m, rel=1e-9)


# Two 30 mm cubes joined by a 25 mm x 25 mm bar, 60 mm long. The second cube is a real hot
# spot with a prominence of 2.5 mm: one voxel edge at H, below the default threshold of one
# diagonal (4.33 mm), but resolved at H / 2.
TWIN_CUBES = _boxes(
    ((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),
    ((0.03, 0.0025, 0.0025), (0.09, 0.0275, 0.0275)),
    ((0.09, 0.0, 0.0), (0.12, 0.03, 0.03)),
)


def test_unresolved_maximum_warns() -> None:
    coarse = _analyze(TWIN_CUBES)
    fine = _analyze(TWIN_CUBES, H / 2)

    (spot,) = coarse.hot_spots
    assert coarse.regional_maxima == 2
    (warning,) = coarse.warnings
    assert spot.warnings == (warning,)
    assert warning.code == WarningCode.OUT_OF_RANGE
    assert warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
    assert warning.value == pytest.approx(0.0025, abs=1e-8)
    assert warning.valid_range is not None
    assert warning.valid_range.max == pytest.approx(
        UNRESOLVED_PROMINENCE_FRACTION * coarse.min_prominence_m
    )
    assert "(40, 6, 6)" in warning.message
    _assert_partition(coarse)

    # The finer grid resolves both cubes, without the warning.
    assert len(fine.hot_spots) == 2
    assert not fine.has_warnings


def test_unresolved_maximum_does_not_pull_the_position_into_the_neck() -> None:
    (spot,) = _analyze(TWIN_CUBES).hot_spots
    # The core stops at the saddle of the second cube, so the position stays in the first
    # cube (center at 15 mm) instead of the middle of the bar (60 mm).
    center = np.array([0.015, 0.015, 0.015])
    assert np.linalg.norm(np.asarray(spot.position_m) - center) <= 0.01
    assert np.linalg.norm(np.asarray(spot.core_centroid_m) - center) <= 0.01
    assert spot.position_m[0] < 0.03


def test_no_warning_below_half_the_threshold() -> None:
    field = distance_field_m(generate_voxel_grid(TWIN_CUBES, H).grid)
    # Prominence 2.5 mm: at or below half of a 5 mm threshold, so no warning.
    assert not find_hot_spots(field, min_prominence_m=0.005).has_warnings
    assert find_hot_spots(field, min_prominence_m=0.0049).has_warnings


def test_peak_memory_per_inside_voxel() -> None:
    # Regression test for the memory of the method (module docstring "Memory and time"):
    # well below the 180 bytes per inside voxel of the first version.
    cells = 80
    centers = np.arange(cells) - cells / 2 + 0.5
    x, y, z = np.meshgrid(centers, centers, centers, indexing="ij", sparse=True)
    mask = x**2 + y**2 + z**2 < (0.45 * cells) ** 2
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    field = distance_field_m(grid)

    tracemalloc.start()
    try:
        find_hot_spots(field)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak <= 64 * grid.inside_count + 16 * mask.size


def _tilted_cylinder(spacing_m: float = 0.002, cells: int = 80) -> DistanceField:
    """Distance field of a cylinder whose axis is not aligned with the grid."""
    centers = (np.arange(cells) + 0.5) * spacing_m - cells * spacing_m / 2
    points = np.stack(np.meshgrid(centers, centers, centers, indexing="ij"), axis=-1)
    axis = np.array([1.0, 0.37, 0.21])
    axis /= np.linalg.norm(axis)
    along = points @ axis
    radial = np.linalg.norm(points - along[..., None] * axis, axis=-1)
    mask = (radial < 0.012) & (np.abs(along) < 0.07)
    origin = -cells * spacing_m / 2
    grid = VoxelGrid(mask=mask, origin_m=(origin,) * 3, spacing_m=(spacing_m,) * 3)
    return distance_field_m(grid)


def test_spurious_maxima_of_a_tilted_cylinder_merge() -> None:
    field = _tilted_cylinder()
    every = find_hot_spots(field, min_prominence_m=0.0)
    default = find_hot_spots(field)

    # The voxel staircase gives the axis many small maxima, all less than a voxel high.
    assert every.regional_maxima > 1
    assert len(every.hot_spots) == every.regional_maxima
    h = field.grid.max_spacing_m
    for spot in every.hot_spots[1:]:
        # Below half the default threshold, where the unresolved-maximum warning starts
        # (measured, module docstring "Threshold").
        assert spot.prominence_m is not None
        assert 0.0 < spot.prominence_m <= math.sqrt(3) / 2 * h
    _assert_partition(every)
    assert not every.has_warnings

    assert default.min_prominence_m == pytest.approx(
        DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3) * h
    )
    assert len(default.hot_spots) == 1
    assert default.regional_maxima == every.regional_maxima
    _assert_partition(default)
    assert not default.has_warnings


def test_necks_are_the_highest_passes_between_zones() -> None:
    analysis = find_hot_spots(_tilted_cylinder(), min_prominence_m=0.0)
    values = analysis.field.values_m
    zones = analysis.zones
    for connection in analysis.connections:
        assert connection.zone_a < connection.zone_b
        a = zones == connection.zone_a
        b = zones == connection.zone_b
        # Largest min(d_u, d_v) over 26-neighbors u in a, v in b, by brute force.
        best = -1.0
        for shift in np.ndindex(3, 3, 3):
            offset = tuple(s - 1 for s in shift)
            if offset == (0, 0, 0):
                continue
            moved_b = np.roll(b, offset, axis=(0, 1, 2))
            moved_v = np.roll(values, offset, axis=(0, 1, 2))
            pair = a & moved_b
            if pair.any():
                best = max(best, float(np.minimum(values, moved_v)[pair].max()))
        assert connection.neck_radius_m == best


def test_result_is_deterministic() -> None:
    # Two equal cubes joined by a bar: equal peaks, the tie goes to the lower voxel index.
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.02), (0.1, 0.04, 0.04)),
        ((0.1, 0.0, 0.0), (0.16, 0.06, 0.06)),
    )
    first = _analyze(mesh)
    second = _analyze(mesh)

    assert len(first.hot_spots) == 2
    assert first.hot_spots == second.hot_spots
    np.testing.assert_array_equal(first.zones, second.zones)
    assert first.hot_spots[0].position_m[0] < first.hot_spots[1].position_m[0]
    assert first.hot_spots[1].prominence_m is not None


def test_anisotropic_spacing() -> None:
    plate = T0_SOLIDS["plate"]
    grid = generate_voxel_grid(plate.mesh, (0.005, 0.005, H)).grid
    analysis = find_hot_spots(distance_field_m(grid))

    assert len(analysis.hot_spots) == 1
    assert analysis.min_prominence_m == pytest.approx(math.sqrt(0.005**2 + 0.005**2 + H**2))
    _assert_partition(analysis)


def test_unresolved_hot_spot_warns() -> None:
    plate = T0_SOLIDS["plate"]
    coarse = _analyze(plate.mesh, 0.008)
    fine = _analyze(plate.mesh, H)

    (warning,) = coarse.warnings
    assert warning.code == WarningCode.OUT_OF_RANGE
    assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    assert warning.value is not None
    assert warning.value < 4.0
    assert coarse.hot_spots[0].warnings == (warning,)
    assert coarse.has_warnings
    assert not fine.has_warnings


def test_exactly_resolved_hot_spot_does_not_warn() -> None:
    # 20 mm plate, 5 mm voxels: the inscribed diameter is exactly 4 voxels.
    analysis = _analyze(T0_SOLIDS["plate"].mesh, 0.005)
    assert not analysis.has_warnings


WALL_VOXEL_H = 0.005
"""Voxel edge of the wall tests, in meters: the faces of the plates lie on voxel faces."""


@pytest.mark.parametrize("voxels", [3, 4, 5])
def test_voxels_across_a_wall_count_like_the_thinnest_wall_estimate(voxels: int) -> None:
    # Review #241 finding 6: the field is the distance to the nearest outside voxel center,
    # so a wall of 3 voxels has 2 d_peak = 4 h and gave no warning, while the thinnest-wall
    # check of the grid warned for the same wall.
    plate = t0.plate(voxels * WALL_VOXEL_H, 0.1, 0.1)
    generated = generate_voxel_grid(plate.mesh, WALL_VOXEL_H)
    analysis = find_hot_spots(distance_field_m(generated.grid))

    (spot,) = analysis.hot_spots
    # The stored radius is the field value, not corrected: ceil(n / 2) voxels.
    assert spot.inscribed_radius_m == pytest.approx(math.ceil(voxels / 2) * WALL_VOXEL_H)
    grid_warns = VOXELS_ACROSS_WALL_QUANTITY in {w.quantity for w in generated.warnings}
    if voxels < 4:
        (warning,) = spot.warnings
        assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
        assert warning.value == pytest.approx(voxels)
    else:
        assert not spot.warnings
    assert grid_warns == bool(spot.warnings)


def test_voxels_across_use_the_largest_edge() -> None:
    # 3 voxels of 5 mm across the plate, along the finest axis of an anisotropic grid
    # whose largest edge is 7.5 mm: 2 voxels of the largest edge.
    plate = t0.plate(3 * WALL_VOXEL_H, 0.15, 0.15)
    spacing = (1.5 * WALL_VOXEL_H, 1.5 * WALL_VOXEL_H, WALL_VOXEL_H)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(plate.mesh, spacing).grid))
    (warning,) = analysis.warnings
    assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    assert warning.value == pytest.approx(2.0)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1e-3])
def test_invalid_field_values_are_rejected(bad: float) -> None:
    # Review #241 finding 10: NaN crashed deep inside, inf gave an infinite radius and a
    # provenance that is not JSON, a negative value a negative radius.
    grid = VoxelGrid(
        mask=np.ones((4, 4, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    values = np.full(grid.shape, H)
    values[1, 1, 1] = bad
    with pytest.raises(ValueError, match="finite and >= 0"):
        find_hot_spots(DistanceField(grid=grid, values_m=values))
    # A value outside the solid is not read.
    mask = np.ones(grid.shape, dtype=bool)
    mask[1, 1, 1] = False
    outside = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    assert find_hot_spots(DistanceField(grid=outside, values_m=values)).hot_spots


SPHERE_COARSE_H = 0.1 / 6
"""Voxel edge of the coarse sphere: 6 voxels across the 100 mm sphere, the review case of
``modulus.py`` (voxel volume +20.5 %)."""


def test_zone_moduli_warn_about_the_voxel_volume() -> None:
    # Review #241 finding 4: the zone modulus of the sphere at 6 voxels across was 20.5 %
    # too large without a warning, while casting_modulus warned for the same grid.
    sphere = T0_SOLIDS["sphere"]
    grid = generate_voxel_grid(sphere.mesh, SPHERE_COARSE_H).grid
    analysis = find_hot_spots(distance_field_m(grid))
    casting = casting_modulus(
        grid, sphere.mesh.triangles_m, reference_volume_m3=sphere.mesh.volume_m3
    )
    expected = casting.volume_deviation
    assert expected is not None
    assert expected > MODULUS_VOLUME_DEVIATION_RTOL

    (zone,) = zone_moduli(
        analysis, sphere.mesh.triangles_m, reference_volume_m3=sphere.mesh.volume_m3
    )
    assert zone.modulus_m == pytest.approx(casting.modulus_m)
    (warning,) = zone.warnings
    assert warning.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    assert warning.value == pytest.approx(expected, rel=1e-12)
    assert warning.valid_range is not None
    assert (warning.valid_range.min, warning.valid_range.max) == (
        -MODULUS_VOLUME_DEVIATION_RTOL,
        MODULUS_VOLUME_DEVIATION_RTOL,
    )
    assert "zone moduli are unreliable" in warning.message
    # The reference is the whole casting, not the zone.
    assert zone.reference_volume_m3 is None
    record = json.loads(json.dumps(zone.to_provenance(), allow_nan=False))
    assert [w["quantity"] for w in record["warnings"]] == [MODULUS_VOLUME_DEVIATION_QUANTITY]
    # Without a reference volume nothing is checked.
    (unchecked,) = zone_moduli(analysis, sphere.mesh.triangles_m)
    assert not unchecked.warnings
    for bad in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="reference volume"):
            zone_moduli(analysis, sphere.mesh.triangles_m, reference_volume_m3=bad)


def test_every_zone_gets_the_voxel_volume_warning() -> None:
    # The dumbbell at 12 mm voxels: the voxel volume of the zones together is 9.2 % too
    # small; on a fine grid no zone warns.
    coarse = _analyze(DUMBBELL, 0.012)
    moduli = zone_moduli(coarse, DUMBBELL.triangles_m, reference_volume_m3=DUMBBELL.volume_m3)
    assert len(moduli) == 2
    total = sum(m.volume_m3 for m in moduli)
    deviation = total / DUMBBELL.volume_m3 - 1.0
    assert abs(deviation) > MODULUS_VOLUME_DEVIATION_RTOL
    warnings = {w for m in moduli for w in m.warnings}
    (warning,) = warnings
    assert warning.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    assert warning.value == pytest.approx(deviation)

    fine = zone_moduli(
        _analyze(DUMBBELL), DUMBBELL.triangles_m, reference_volume_m3=DUMBBELL.volume_m3
    )
    assert not any(m.warnings for m in fine)


def test_provenance_records_the_warnings() -> None:
    # Review #241 finding 9: the provenance dropped the rule-11 warnings.
    analysis = _analyze(T0_SOLIDS["plate"].mesh, 0.008)
    (warning,) = analysis.warnings
    expected = {
        "code": warning.code.value,
        "quantity": warning.quantity,
        "value": warning.value,
        "message": warning.message,
    }
    record = json.loads(json.dumps(analysis.to_provenance(), allow_nan=False))
    assert record["warnings"] == [expected]
    assert record["hot_spots"][0]["warnings"] == [expected]
    clean = _analyze(T0_SOLIDS["plate"].mesh, H).to_provenance()
    assert clean["warnings"] == []
    assert clean["hot_spots"][0]["warnings"] == []


def test_provenance_is_json() -> None:
    analysis = _analyze(DUMBBELL)
    record = json.loads(json.dumps(analysis.to_provenance()))

    assert record["method"] == HOT_SPOT_METHOD
    assert record["version"] == HOT_SPOT_METHOD_VERSION
    assert record["min_prominence_m"] == analysis.min_prominence_m
    assert len(record["hot_spots"]) == 2
    assert record["hot_spots"][0]["prominence_m"] is None
    assert record["connections"] == [
        {"zones": [1, 2], "neck_radius_m": analysis.connections[0].neck_radius_m}
    ]


def test_invalid_input() -> None:
    field = distance_field_m(generate_voxel_grid(T0_SOLIDS["cube"].mesh, 0.01).grid)
    with pytest.raises(TypeError, match="DistanceField"):
        find_hot_spots(field.values_m)  # type: ignore[arg-type]
    for bad in (-1e-3, math.nan, math.inf):
        with pytest.raises(ValueError, match="min_prominence_m"):
            find_hot_spots(field, min_prominence_m=bad)
    empty = VoxelGrid(
        mask=np.zeros((3, 3, 3), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H)
    )
    with pytest.raises(ValueError, match="no voxel inside"):
        find_hot_spots(distance_field_m(empty))


def _random_solid(rng: np.random.Generator, kind: str, cells: int = 90) -> DistanceField:
    """A cylinder, sphere or plate with random orientation, size and offset to the grid."""
    h = 0.002
    shift = rng.uniform(-h / 2, h / 2)
    centers = (np.arange(cells) + 0.5) * h - cells * h / 2 + shift
    points = np.stack(np.meshgrid(centers, centers, centers, indexing="ij"), axis=-1)
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    radius = rng.uniform(2.0, 20.0) * h
    along = points @ axis
    if kind == "cylinder":
        radial = np.linalg.norm(points - along[..., None] * axis, axis=-1)
        mask = (radial < radius) & (np.abs(along) < 0.35 * cells * h)
    elif kind == "sphere":
        mask = np.linalg.norm(points, axis=-1) < radius
    else:
        mask = (np.abs(along) < radius) & (np.abs(points).max(axis=-1) < 0.4 * cells * h)
    origin = -cells * h / 2 + shift
    grid = VoxelGrid(mask=mask, origin_m=(origin,) * 3, spacing_m=(h, h, h))
    return distance_field_m(grid)


@pytest.mark.slow
def test_spurious_prominence_stays_below_the_default_threshold() -> None:
    # The measurement quoted in the module docstring ("Threshold"): 120 solids.
    rng = np.random.default_rng(1)
    worst = 0.0
    for kind in ("cylinder", "sphere", "plate"):
        for _ in range(40):
            field = _random_solid(rng, kind)
            every = find_hot_spots(field, min_prominence_m=0.0)
            h = field.grid.max_spacing_m
            for spot in every.hot_spots:
                if spot.prominence_m is not None:
                    worst = max(worst, spot.prominence_m / h)
            default = find_hot_spots(field)
            assert len(default.hot_spots) == 1
            assert not default.has_warnings
    assert worst < UNRESOLVED_PROMINENCE_FRACTION * DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3)
    assert worst == pytest.approx(0.78, abs=0.01)
