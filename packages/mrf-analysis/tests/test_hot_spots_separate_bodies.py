"""Bodies that share no voxel face are separate: no zone, neck or route joins them (issue #2190).

Voxels that touch only at an edge or a corner are still neighbors within a body. Fictitious solids
and synthetic fields only.
"""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from scipy import ndimage
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.feeding import FEEDING_UNFED_ZONE_QUANTITY, feeding_routes
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
    HotSpot,
    HotSpotAnalysis,
    find_hot_spots,
)
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, VoxelGrid, generate_voxel_grid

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
def test_blocks_that_touch_at_a_voxel_edge_or_corner_are_separate(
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
def test_every_body_gives_the_result_it_gives_alone(levels: int | None, threshold_m: float) -> None:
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
        field = DistanceField(grid, np.where(mask, values, 0.0))
        together = find_hot_spots(field, min_prominence_m=threshold_m)

        labels, count = ndimage.label(mask)
        spots: dict[tuple[int, int, int], dict[str, object]] = {}
        necks: dict[frozenset[tuple[int, int, int]], float] = {}
        zone_peaks = {spot.zone: spot.peak_index for spot in together.hot_spots}
        maxima = 0
        for label in range(1, count + 1):
            own = labels == label
            alone = find_hot_spots(
                DistanceField(
                    VoxelGrid(mask=own, origin_m=grid.origin_m, spacing_m=grid.spacing_m),
                    np.where(own, values, 0.0),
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


def _web_casting(web_voxels: float, rotation: Rotation) -> GeneratedVoxelGrid:
    """One body: two 30 mm blocks joined by a web 15 mm long."""
    solid = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),
            ((0.03, 0.0, 0.014), (0.045, 0.03, 0.014 + web_voxels * H)),
            ((0.045, 0.0, 0.0), (0.075, 0.03, 0.03)),
        ]
    )
    return generate_voxel_grid(_rotated(solid, rotation), H)


@pytest.mark.parametrize("web_voxels", [0.6, 0.9, 1.1, 1.5])
def test_a_thin_tilted_web_can_split_and_the_grid_warns(web_voxels: float) -> None:
    """The side effect stated in the module docstring, "Bodies"."""
    rng = np.random.default_rng(5)
    split = 0
    for _ in range(8):
        generated = _web_casting(web_voxels, Rotation.random(random_state=rng))
        assert generated.warnings  # the web has too few voxels across, split or not
        labels, parts = ndimage.label(generated.grid.mask)
        analysis = find_hot_spots(distance_field_m(generated))
        assert len(analysis.hot_spots) >= parts
        split += parts > 1
        sizes = np.bincount(labels.ravel())
        for spot in analysis.hot_spots:
            if sizes[labels[spot.peak_index]] < 100:  # a fragment, not one of the blocks
                assert HOT_SPOT_VOXELS_ACROSS_QUANTITY in {w.quantity for w in spot.warnings}
    if web_voxels < 1.0:
        assert split > 0


def test_an_island_at_the_corner_of_a_tilted_cube_is_a_hot_spot_that_warns() -> None:
    """The corner of a tilted cube can hold a voxel that no face joins to the rest."""
    cube = t0.cube(0.04).mesh
    # One of the few rotations that give an island: 2 of 171 random ones did.
    rotation = Rotation.from_euler("xyz", (-18, -4, -146), degrees=True)
    mesh = SurfaceMesh.from_arrays(
        rotation.apply(cube.vertices_m), cube.faces, merge_vertices=False
    )
    generated = generate_voxel_grid(mesh, H)
    assert _face_parts(generated.grid) == 3
    first, *islands = find_hot_spots(distance_field_m(generated)).hot_spots
    assert not generated.warnings
    assert not first.warnings
    assert islands
    for island in islands:
        assert island.zone_voxel_count == 1
        assert [w.quantity for w in island.warnings] == [HOT_SPOT_VOXELS_ACROSS_QUANTITY]
