"""No zone, neck or route joins two bodies through the mold, and one casting stays whole (#2190).

Voxels that touch only at an edge or a corner are neighbors when the surface mesh has them in one
body. Without a mesh they are not. Fictitious solids and synthetic fields only.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
import trimesh
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis import hot_spots
from mrfoundry.analysis import hot_spots as hot_spots_module
from mrfoundry.analysis.edt_field import DistanceField, DistanceReference, distance_field_m
from mrfoundry.analysis.feeding import FEEDING_UNFED_ZONE_QUANTITY, feeding_routes
from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence, position_regions_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    HotSpot,
    HotSpotAnalysis,
    find_hot_spots,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.surface_distance import surface_distance

H = 0.002
"""Grid spacing of the generated grids, in meters."""


def _rotated(mesh: trimesh.Trimesh, rotation: Rotation) -> SurfaceMesh:
    vertices = rotation.apply(np.asarray(mesh.vertices))
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _two_cubes(gap_m: float, rotation: Rotation) -> SurfaceMesh:
    """A 40 mm and a 30 mm cube with ``gap_m`` of mold between two parallel faces."""
    large = trimesh.creation.box((0.04, 0.04, 0.04))
    small = trimesh.creation.box((0.03, 0.03, 0.03))
    small.apply_translation((0.035 + gap_m, 0.0, 0.0))
    both = trimesh.util.concatenate([large, small])
    assert isinstance(both, trimesh.Trimesh)
    return _rotated(both, rotation)


def _face_parts(grid: VoxelGrid) -> int:
    return int(ndimage.label(grid.mask)[1])


def _corner_parts(grid: VoxelGrid) -> int:
    return int(ndimage.label(grid.mask, structure=np.ones((3, 3, 3)))[1])


def _assert_two_separate_bodies(analysis: HotSpotAnalysis) -> None:
    assert len(analysis.hot_spots) == 2
    assert [spot.prominence_m for spot in analysis.hot_spots] == [None, None]
    assert analysis.connections == ()
    feeding = feeding_routes(analysis, [1])
    assert feeding.unfed_zones == (2,)
    assert [w.quantity for w in feeding.warnings] == [FEEDING_UNFED_ZONE_QUANTITY]


@pytest.mark.parametrize("spacing_m", [None, 0.001])
def test_two_cubes_with_a_gap_have_no_neck(spacing_m: float | None) -> None:
    mesh = _two_cubes(0.0016, Rotation.from_euler("z", 45, degrees=True))
    generated = generate_voxel_grid(mesh, spacing_m)
    assert _face_parts(generated.grid) == 2
    if spacing_m is None:
        assert _corner_parts(generated.grid) == 1  # the bodies touch at voxel edges
    _assert_two_separate_bodies(find_hot_spots(distance_field_m(generated)))


def test_two_tilted_cubes_have_no_neck_when_no_voxel_face_joins_them() -> None:
    rng = np.random.default_rng(2190)
    touching = 0
    for gap_voxels in np.linspace(0.8, 1.35, 8):
        mesh = _two_cubes(gap_voxels * H, Rotation.random(random_state=rng))
        generated = generate_voxel_grid(mesh, H)
        if _face_parts(generated.grid) != 2:
            continue
        touching += _corner_parts(generated.grid) == 1
        _assert_two_separate_bodies(find_hot_spots(distance_field_m(generated)))
    assert touching >= 3  # the case of the issue does occur


@pytest.mark.parametrize("offset", [(5, 5, 0), (5, 5, 5)], ids=["edge", "corner"])
def test_without_a_mesh_blocks_that_touch_at_a_voxel_edge_or_corner_are_separate(
    offset: tuple[int, int, int],
) -> None:
    mask = np.zeros((12, 12, 12), dtype=bool)
    mask[1:6, 1:6, 1:6] = True
    i, j, k = (1 + o for o in offset)
    mask[i : i + 5, j : j + 5, k : k + 5] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))
    _assert_two_separate_bodies(find_hot_spots(distance_field_m(grid)))


def _record(spot: HotSpot) -> dict[str, object]:
    """The hot spot without its label and its messages, which name the label."""
    record = spot.to_provenance()
    del record["zone"], record["warnings"]
    record["warned"] = [(w.quantity, w.value) for w in spot.warnings]
    return record


def _by_peak(analysis: HotSpotAnalysis) -> dict[tuple[int, int, int], dict[str, object]]:
    return {spot.peak_index: _record(spot) for spot in analysis.hot_spots}


def _necks_by_peak(analysis: HotSpotAnalysis) -> dict[frozenset[tuple[int, int, int]], float]:
    peak = {spot.zone: spot.peak_index for spot in analysis.hot_spots}
    return {
        frozenset((peak[c.zone_a], peak[c.zone_b])): c.neck_radius_m for c in analysis.connections
    }


@pytest.mark.parametrize("levels", [1, 3, 6, None])
@pytest.mark.parametrize("threshold_m", [0.0, 0.0015])
@pytest.mark.parametrize("reference", list(DistanceReference))
def test_every_body_gives_the_result_it_gives_alone(
    levels: int | None, threshold_m: float, reference: DistanceReference
) -> None:
    """Random fields on random masks of many bodies that touch at voxel edges and corners. The
    few levels give plateaus that reach from one body to another, also two parts of one body
    that only a second body joins."""
    rng = np.random.default_rng([2190, levels or 0])
    bodies_seen = 0
    for _ in range(6):
        mask = np.pad(rng.random((9, 10, 11)) < 0.35, 1)
        values = 1.0 + rng.random(mask.shape)
        if levels is not None:
            values = rng.integers(1, levels + 1, mask.shape).astype(np.float64)
        values *= 1e-3
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.001, 0.0012, 0.0015))
        field = DistanceField(grid, np.where(mask, values, 0.0), reference=reference)
        together = find_hot_spots(field, min_prominence_m=threshold_m)

        labels, count = ndimage.label(mask)
        spots: dict[tuple[int, int, int], dict[str, object]] = {}
        necks: dict[frozenset[tuple[int, int, int]], float] = {}
        zone_peaks = {spot.zone: spot.peak_index for spot in together.hot_spots}
        assert all(spot.core_voxel_count > 0 for spot in together.hot_spots)
        maxima = 0
        for label in range(1, count + 1):
            own = labels == label
            alone = find_hot_spots(
                DistanceField(
                    VoxelGrid(mask=own, origin_m=grid.origin_m, spacing_m=grid.spacing_m),
                    np.where(own, values, 0.0),
                    reference=reference,
                ),
                min_prominence_m=threshold_m,
            )
            spots |= _by_peak(alone)
            necks |= _necks_by_peak(alone)
            maxima += alone.regional_maxima
            for spot in alone.hot_spots:
                (zone,) = np.unique(together.zones[alone.zones == spot.zone])
                assert zone_peaks[int(zone)] == spot.peak_index
        assert _by_peak(together) == spots
        assert _necks_by_peak(together) == necks
        assert together.regional_maxima == maxima
        bodies_seen += count
    assert bodies_seen > 60


class _CentersOnly:
    """In place of ``CellDistance``: a made-up field has no surface to measure to."""

    def search_m(self, centers_m: np.ndarray, distance_m: np.ndarray) -> np.ndarray:
        return distance_m

    def is_above(self, centers_m: np.ndarray, distance_m: np.ndarray, limit_m: float) -> np.ndarray:
        return distance_m > limit_m


@pytest.fixture
def borders_drawn_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Draw the borders again on made-up fields too (``hot_spots``, step 4)."""
    monkeypatch.setattr(
        hot_spots,
        "_cell_distance",
        lambda field, parallel: (
            _CentersOnly() if field.reference is DistanceReference.SURFACE else None
        ),
    )


def _smooth_body(rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """A random solid and a smooth field on it, both with an empty border."""
    noise = ndimage.gaussian_filter(rng.random((14, 15, 16)), 1.0)
    mask = np.pad(noise > np.quantile(noise, 0.5), 1)
    values = ndimage.gaussian_filter(rng.random(mask.shape), 0.8)
    values = (values - values.min()) / np.ptp(values) * 0.012 + 0.0005
    return mask, np.where(mask, values, 0.0)


@pytest.mark.usefixtures("borders_drawn_again")
@pytest.mark.parametrize("reference", list(DistanceReference))
def test_bodies_that_do_not_touch_do_not_change_each_other(reference: DistanceReference) -> None:
    """The passes of one body must not decide the steps in which another one is divided."""
    rng = np.random.default_rng(2209)
    for _ in range(12):
        bodies = [_smooth_body(rng) for _ in range(2)]
        both = VoxelGrid(
            mask=np.concatenate([mask for mask, _ in bodies]),
            origin_m=(0.0, 0.0, 0.0),
            spacing_m=(0.001, 0.001, 0.001),
        )
        values = np.concatenate([value for _, value in bodies])
        together = find_hot_spots(
            DistanceField(both, values, reference=reference), min_prominence_m=5e-4
        )
        for number, (mask, value) in enumerate(bodies):
            grid = replace(both, mask=mask)
            alone = find_hot_spots(
                DistanceField(grid, value, reference=reference), min_prominence_m=5e-4
            )
            zones = together.zones[number * len(mask) :][: len(mask)]
            pairs = np.unique(np.stack([zones[mask], alone.zones[mask]]), axis=1)
            assert pairs.shape[1] == len(alone.hot_spots)


@pytest.mark.usefixtures("borders_drawn_again")
def test_the_position_region_keeps_a_peak_below_a_saddle_of_its_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A border drawn again can give a zone a maximum whose saddle is above its own peak. The
    core and the position region are then the peak alone, not everything outside the region."""
    # With wide steps this happens often enough to be found on random fields.
    monkeypatch.setattr(hot_spots, "_SAME_PASS_DIAGONALS", 0.5)
    rng = np.random.default_rng(2)
    seen = 0
    for _ in range(40):
        mask, values = _smooth_body(rng)
        grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.001, 0.0012, 0.0015))
        field = DistanceField(grid, values, reference=DistanceReference.SURFACE)
        analysis = find_hot_spots(field, min_prominence_m=0.0005)
        regions = position_regions_m(analysis)
        for spot, region in zip(analysis.hot_spots, regions, strict=True):
            saddle_m = spot.unresolved_saddle_m
            if saddle_m is not None and saddle_m >= spot.inscribed_radius_m:
                seen += 1
                assert len(region) == spot.core_voxel_count == 1
    assert seen > 0


def _joined_everywhere(field: DistanceField) -> HotSpotAnalysis:
    """The analysis with every voxel a neighbor of its 26 (method version 3)."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hot_spots, "_body_grid", lambda field: None)
        return find_hot_spots(field)


def _assert_same(analysis: HotSpotAnalysis, expected: HotSpotAnalysis) -> None:
    assert analysis.to_provenance() == expected.to_provenance()
    np.testing.assert_array_equal(analysis.zones, expected.zones)


def _web_casting(web_voxels: float, *, merged: bool, rotation: Rotation) -> SurfaceMesh:
    """Two 30 mm blocks joined by a web 15 mm long: one shell, or three that overlap by 1 mm."""
    top = 0.014 + web_voxels * H
    blocks = [((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)), ((0.045, 0.0, 0.0), (0.075, 0.03, 0.03))]
    if merged:
        solid: object = t0.boxes_union_mesh([*blocks, ((0.03, 0.0, 0.014), (0.045, 0.03, top))])
    else:
        boxes = [*blocks, ((0.029, 0.001, 0.014), (0.046, 0.029, top))]
        solid = trimesh.util.concatenate([trimesh.creation.box(bounds=box) for box in boxes])
    assert isinstance(solid, trimesh.Trimesh)
    return _rotated(solid, rotation)


@pytest.mark.parametrize("merged", [True, False], ids=["one_shell", "overlapping_shells"])
@pytest.mark.parametrize("web_voxels", [0.6, 0.9])
def test_a_thin_tilted_web_does_not_split_the_casting(web_voxels: float, merged: bool) -> None:
    rng = np.random.default_rng(5)
    split = 0
    for _ in range(6):
        mesh = _web_casting(web_voxels, merged=merged, rotation=Rotation.random(random_state=rng))
        generated = generate_voxel_grid(mesh, H)
        field = distance_field_m(generated)
        split += _face_parts(generated.grid) > 1
        _assert_same(find_hot_spots(field), _joined_everywhere(field))
    assert split > 0  # the voxel faces alone do split it


def test_a_corner_voxel_of_a_tilted_cube_belongs_to_the_cube() -> None:
    """The corner of a tilted cube can hold a voxel that no face joins to the rest."""
    # One of the few rotations that give one: 2 of 171 random ones did.
    rotation = Rotation.from_euler("xyz", (-18, -4, -146), degrees=True)
    mesh = _rotated(t0.cube(0.04).mesh.to_trimesh(), rotation)
    generated = generate_voxel_grid(mesh, H)
    assert _face_parts(generated.grid) == 3
    field = distance_field_m(generated)
    analysis = find_hot_spots(field)
    assert len(analysis.hot_spots) == 1
    assert analysis.warnings == ()
    _assert_same(analysis, _joined_everywhere(field))
    assert hot_spot_convergence(mesh, H).comparison.agrees

    # Without the mesh nothing tells the corner from another body: it warns.
    first, *islands = find_hot_spots(replace(field, surface_mesh=None)).hot_spots
    assert not first.warnings
    assert islands
    for island in islands:
        assert [w.quantity for w in island.warnings] == [HOT_SPOT_VOXELS_ACROSS_QUANTITY]


def test_a_body_in_the_cavity_of_another_is_separate() -> None:
    wall, cavity, core = (
        trimesh.creation.box((edge, edge, edge)) for edge in (0.06, 0.03 + 2 * 1.1 * H, 0.03)
    )
    cavity.invert()
    both = trimesh.util.concatenate([wall, cavity, core])
    assert isinstance(both, trimesh.Trimesh)
    mesh = _rotated(both, Rotation.from_euler("xyz", (20, 33, 41), degrees=True))
    generated = generate_voxel_grid(mesh, H)
    parts, count = ndimage.label(generated.grid.mask)
    assert count == 2
    assert _corner_parts(generated.grid) == 1
    analysis = find_hot_spots(distance_field_m(generated))
    assert [spot.prominence_m for spot in analysis.hot_spots] == [None, None]
    assert analysis.connections == ()
    for spot in analysis.hot_spots:
        assert len(np.unique(parts[analysis.zones == spot.zone])) == 1


def test_the_stored_and_the_fresh_field_tell_the_bodies_apart_alike() -> None:
    """Without nearest triangles they are looked up where bodies touch. The field of bodies this
    close has none (it is not measured to the surface), nor has a stored field."""
    mesh = _two_cubes(0.0016, Rotation.from_euler("z", 45, degrees=True))
    field = distance_field_m(generate_voxel_grid(mesh))
    assert field.triangle is None
    known = surface_distance(field.grid, mesh).triangle
    _assert_same(find_hot_spots(replace(field, triangle=known)), find_hot_spots(field))


def test_the_record_says_what_told_the_bodies_apart() -> None:
    mesh = t0.cube(0.04).mesh
    field = distance_field_m(generate_voxel_grid(mesh, 0.004))
    opened = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[1:], merge_vertices=False)
    for given, rule in ((mesh, "surface_mesh"), (opened, "voxel_faces"), (None, "voxel_faces")):
        analysis = find_hot_spots(replace(field, surface_mesh=given))
        assert analysis.to_provenance()["body_rule"] == rule


def test_an_open_mesh_does_not_tell_bodies_apart() -> None:
    mesh = _two_cubes(0.0016, Rotation.from_euler("z", 45, degrees=True))
    field = distance_field_m(generate_voxel_grid(mesh))
    opened = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[1:], merge_vertices=False)
    _assert_same(
        find_hot_spots(replace(field, surface_mesh=opened)),
        find_hot_spots(replace(field, surface_mesh=None)),
    )


def test_a_neck_does_not_get_the_voxels_of_zones_without_a_neck() -> None:
    """Zones 1 and 7 of two bodies touch without a neck; only the necks of the list count."""
    zones = np.zeros((3, 3, 9), dtype=np.int32)
    zones[1, 1, [1, 2, 5, 6]] = [1, 7, 2, 3]
    values = np.where(zones > 0, 1.0, 0.0)
    pair = hot_spots_module._neck_voxels(zones, values, {(2, 3): 1.0})[(2, 3)]
    assert [int(zones.ravel()[voxel]) for voxel in pair] == [2, 3]
