"""A neck about as thin as a bar still keeps the metal behind it in its own zone.

``_split_at_narrowest_stretch`` divides bars and necks of nearly the same radius in one step. With
steps of half a voxel diagonal the bar behind the neck lost 4 to 27 % of its metal to the block in
the first three poses.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots, zone_moduli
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


@pytest.mark.parametrize("angles_deg", [(0.0, 0.0, 0.0), (7.0, 11.0, 15.0), (25.0, -40.0, 33.0)])
@pytest.mark.parametrize(("side_mm", "step_mm"), [(20.0, 0.25), (8.0, 0.25), (30.0, 0.35)])
def test_a_neck_a_tenth_of_a_voxel_thinner_than_its_bar_is_the_border(
    side_mm: float, step_mm: float, angles_deg: tuple[float, float, float]
) -> None:
    """``step_mm``: radius of the bar minus that of its neck. With 2 mm voxels metal crossed the
    neck up to 0.15 mm, and from 0.2 mm on no longer for necks of 2 mm and more."""
    block, neck, half = 1.1 * side_mm, side_mm / 2 - step_mm, side_mm / 2
    ends = np.cumsum([2.2 * side_mm, 6.0, 4.0 * side_mm, 2.0 * side_mm])
    parts = [
        (0.0, ends[0], block),
        (ends[0] - 1, ends[1] + 1, neck),
        (ends[1], ends[2] + 1, half),
        (ends[2], ends[3], side_mm),
    ]
    solid = t0.boxes_union_mesh(
        [
            ((-h / 1e3, low / 1e3, -h / 1e3), (h / 1e3, high / 1e3, h / 1e3))
            for low, high, h in parts
        ]
    )
    turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
    mesh = SurfaceMesh.from_arrays(turn.apply(solid.vertices), solid.faces, merge_vertices=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M)))

    grid = analysis.field.grid
    assert len(analysis.hot_spots) == 2
    centers_m = np.asarray(grid.origin_m) + (np.argwhere(grid.mask) + 0.5) * np.asarray(
        grid.spacing_m
    )
    along_mm = turn.inv().apply(centers_m)[:, 1] * 1e3
    peaks_mm = turn.inv().apply([spot.position_m for spot in analysis.hot_spots])[:, 1] * 1e3
    diagonal_mm = 1e3 * float(np.linalg.norm(grid.spacing_m))
    zones = analysis.zones[grid.mask]
    for spot, peak_mm in zip(analysis.hot_spots, peaks_mm, strict=True):
        if peak_mm < ends[0]:
            assert np.all(zones[along_mm < ends[0] - diagonal_mm] == spot.zone)
        else:
            assert np.all(zones[along_mm > ends[1] + diagonal_mm] == spot.zone)


def test_the_border_beside_a_web_does_not_depend_on_the_pose() -> None:
    """A throw of a crankshaft. Its first border lies in the web, where its pass is too high, so
    the borders have to be drawn more than once (they gave moduli up to 4.9 % apart)."""
    x_mm = np.cumsum([0.0, 30.0, 40.0, 14.0, 30.0, 28.0])
    sections_mm = [  # y, z and the height of the middle
        (46.0, 46.0, 0.0),
        (20.0, 20.0, 0.0),
        (36.0, 74.0, 15.0),
        (20.0, 20.0, 30.0),
        (44.0, 44.0, 30.0),
    ]
    solid = t0.boxes_union_mesh(
        [
            (
                (low / 1e3, -y / 2e3, (z - height / 2) / 1e3),
                (high / 1e3, y / 2e3, (z + height / 2) / 1e3),
            )
            for low, high, (y, height, z) in zip(x_mm[:-1], x_mm[1:], sections_mm, strict=True)
        ]
    )
    moduli = []
    for angles_deg in ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), (0.0, 2.0, 1.0)):
        turn = Rotation.from_euler("xyz", angles_deg, degrees=True)
        mesh = SurfaceMesh.from_arrays(
            turn.apply(solid.vertices), solid.faces, merge_vertices=False
        )
        analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M)))
        found = zone_moduli(analysis, mesh)
        order = np.argsort([turn.inv().apply(s.position_m)[0] for s in analysis.hot_spots])
        moduli.append([found[i].modulus_m for i in order])
    spread = np.max(moduli, axis=0) / np.min(moduli, axis=0) - 1.0
    assert spread.max() < 0.01
