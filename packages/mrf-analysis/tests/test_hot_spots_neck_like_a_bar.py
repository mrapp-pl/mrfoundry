"""A neck about as thin as a bar elsewhere still keeps the metal behind it in its own zone.

The bar and the neck are then divided in one step (``_split_at_narrowest_stretch``). Before the
repair the bar behind the neck lost 4 to 27 % of its metal to the block in these poses.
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
NECK_END_Y_M = 0.056

# Fictitious. Two cubes of 50 mm, joined along x by a bar of 24 mm. On the second one a neck,
# 20.9 mm thick and 31 mm long, leads along y to a bar of 27.5 mm with a hot spot of its own.
TWO_CUBES = (
    ((-0.025, -0.025, -0.025), (0.025, 0.025, 0.025)),
    ((0.065, -0.025, -0.025), (0.115, 0.025, 0.025)),
    ((0.015, -0.012, -0.012), (0.075, 0.012, 0.012)),
    ((0.07955, 0.024, -0.01045), (0.10045, 0.057, 0.01045)),
    ((0.07625, NECK_END_Y_M, -0.01375), (0.10375, 0.216, 0.01375)),
)
# A third cube, on a bar of 21.1 mm.
THREE_CUBES = (
    *TWO_CUBES,
    ((0.155, -0.025, -0.025), (0.205, 0.025, 0.025)),
    ((0.105, -0.01055, -0.01055), (0.165, 0.01055, 0.01055)),
)


@pytest.mark.parametrize(
    ("boxes", "angles_deg"),
    [
        (TWO_CUBES, (7.0, 11.0, 15.0)),
        (TWO_CUBES, (25.0, -40.0, 33.0)),
        (THREE_CUBES, (25.0, -40.0, 33.0)),
    ],
)
def test_a_neck_about_as_thin_as_a_bar_keeps_its_far_side(
    boxes: tuple[tuple[tuple[float, float, float], tuple[float, float, float]], ...],
    angles_deg: tuple[float, float, float],
) -> None:
    solid = t0.boxes_union_mesh(boxes)
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(turn.apply(solid.vertices), solid.faces, merge_vertices=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M)))

    grid = analysis.field.grid
    centers_m = np.asarray(grid.origin_m) + (np.argwhere(grid.mask) + 0.5) * np.asarray(
        grid.spacing_m
    )
    behind = turn.inv().apply(centers_m)[:, 1] > NECK_END_Y_M + float(
        np.linalg.norm(grid.spacing_m)
    )
    of_the_bar = [
        spot.zone
        for spot in analysis.hot_spots
        if turn.inv().apply(np.asarray(spot.position_m))[1] > NECK_END_Y_M
    ]
    assert of_the_bar, "the bar has no hot spot, so this casting tests nothing"
    lost = ~np.isin(analysis.zones[grid.mask], of_the_bar)[behind]
    assert not lost.any(), f"{lost.mean():.1%} of the bar went to another zone"
