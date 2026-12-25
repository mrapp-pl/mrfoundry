"""A feeding zone must not take metal from the other side of a neck (issue #2557).

This holds for any way of drawing the borders between zones. A trial that divided more metal by
nearness kept all neck radii, but gave up to a third of a bar to the block on the other side of
a neck.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid

SPACING_M = 0.002
NECK_START_Y_M = 0.020
NECK_END_Y_M = 0.030

# Fictitious. Three 40 mm cubes in a row along x, joined by a bar of 24 mm (right) and one of
# 21 mm (left). On the right cube a neck, 19.8 mm thick and 10 mm long, leads along y to a bar of
# 27.5 mm, 120 mm long, with a hot spot of its own. The bars of 24 and 21 mm are little thicker
# than the neck: metal that is thick enough to be divided between the cubes is found behind it too.
CUBES_AND_A_BAR_BEHIND_A_NECK = (
    ((-0.100, -0.020, -0.020), (-0.060, 0.020, 0.020)),
    ((-0.020, -0.020, -0.020), (0.020, 0.020, 0.020)),
    ((0.060, -0.020, -0.020), (0.100, 0.020, 0.020)),
    ((-0.060, -0.0105, -0.0105), (-0.020, 0.0105, 0.0105)),
    ((0.020, -0.012, -0.012), (0.060, 0.012, 0.012)),
    ((0.0701, NECK_START_Y_M, -0.0099), (0.0899, NECK_END_Y_M, 0.0099)),
    ((0.06625, NECK_END_Y_M, -0.01375), (0.09375, 0.150, 0.01375)),
)


# Poses in which the trial failed: the cube got 13 to 31 % of the bar. It failed in about a third
# of all poses, so several are needed to see such a change.
@pytest.mark.parametrize(
    "angles_deg",
    [
        (25.0, -40.0, 33.0),
        (-172.6, 57.0, 39.3),
        (100.0, 28.0, -46.0),
        (134.0, 74.0, 125.0),
        (-89.0, -28.0, -47.0),
        (-91.0, -14.0, 151.0),
    ],
)
def test_a_zone_does_not_take_metal_behind_a_neck(angles_deg: tuple[float, float, float]) -> None:
    solid = t0.boxes_union_mesh(CUBES_AND_A_BAR_BEHIND_A_NECK)
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(turn.apply(solid.vertices), solid.faces, merge_vertices=False)
    # With the surface: on a bare grid the trial changed nothing.
    field = distance_field_m(generate_voxel_grid(mesh, SPACING_M))
    analysis = find_hot_spots(field)

    grid = field.grid
    centers_m = np.asarray(grid.origin_m) + (np.argwhere(grid.mask) + 0.5) * np.asarray(
        grid.spacing_m
    )
    y_m = turn.inv().apply(centers_m)[:, 1]
    # The border may lie anywhere in the neck, and one voxel diagonal past its ends.
    diagonal_m = float(np.linalg.norm(grid.spacing_m))
    behind = y_m > NECK_END_Y_M + diagonal_m
    before = y_m < NECK_START_Y_M - diagonal_m
    of_the_bar = [
        spot.zone
        for spot in analysis.hot_spots
        if turn.inv().apply(np.asarray(spot.position_m))[1] > NECK_END_Y_M
    ]
    assert of_the_bar, "the bar has no hot spot, so this casting tests nothing"
    in_the_bar_zone = np.isin(analysis.zones[grid.mask], of_the_bar)
    lost = ~in_the_bar_zone[behind]
    assert not lost.any(), f"{lost.mean():.1%} of the bar went to another zone"
    assert not in_the_bar_zone[before].any(), "the zone of the bar took metal of the cubes"
