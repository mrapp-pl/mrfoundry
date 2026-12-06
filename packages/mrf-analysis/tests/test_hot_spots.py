"""Tests of hot spots and feeding zones (ADR 0011, proposed)."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from scipy import ndimage

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    DEFAULT_MIN_PROMINENCE_DIAGONALS,
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    HotSpotAnalysis,
    find_hot_spots,
    zone_moduli,
)
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid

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
        # Below the half-diagonal bound of the distance error (module docstring).
        assert spot.prominence_m is not None
        assert 0.0 < spot.prominence_m <= math.sqrt(3) / 2 * h
    _assert_partition(every)

    assert default.min_prominence_m == pytest.approx(
        DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3) * h
    )
    assert len(default.hot_spots) == 1
    assert default.regional_maxima == every.regional_maxima
    _assert_partition(default)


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
            assert len(find_hot_spots(field).hot_spots) == 1
    assert worst < DEFAULT_MIN_PROMINENCE_DIAGONALS * math.sqrt(3)
    assert worst == pytest.approx(0.78, abs=0.01)
