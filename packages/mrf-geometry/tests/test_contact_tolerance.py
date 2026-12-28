"""Tests of the contact tolerance: bodies that touch, far from the origin (issue #2825).

An STL file stores single-precision numbers, whose rounding grows with the distance from the
origin. A tolerance that follows only the size of the model falls below it some meters away.
"""

import math

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.surface_mesh import CONTACT_FRACTION, contact_tolerance_m

# Direction in which the models are moved away from the origin: no coordinate stays small.
AWAY = np.array([1.0, -0.7, 0.3])
AXIS = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
SIDE_M = 0.06
# 5 m, 3 deg and 10 m, 23 deg came apart; 5 m and 7 m, 23 deg were not watertight.
PLACES = [(0.0, 3.0), (1.0, 23.0), (5.0, 3.0), (5.0, 23.0), (7.0, 23.0), (10.0, 23.0), (10.0, 45.0)]


def _boxes(
    gap_m: float, distance_m: float, angle_deg: float, second_side_m: float = SIDE_M
) -> SurfaceMesh:
    """Two boxes ``gap_m`` apart in x, turned and moved, with the coordinates of an STL file."""
    start = SIDE_M + gap_m
    boxes = [
        trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [SIDE_M] * 3]),
        trimesh.creation.box(
            bounds=[[start, 0.0, 0.0], [start + second_side_m, second_side_m, second_side_m]]
        ),
    ]
    vertices = np.vstack([box.vertices for box in boxes])
    faces = np.vstack([boxes[0].faces, boxes[1].faces + len(boxes[0].vertices)])
    turn = Rotation.from_rotvec(math.radians(angle_deg) * AXIS).as_matrix()
    # An STL file in millimeters.
    stored = (1000.0 * (vertices @ turn.T + distance_m * AWAY)).astype(np.float32)
    corners = stored.astype(np.float64) / 1000.0
    merged, index = np.unique(corners, axis=0, return_inverse=True)
    mesh, _ = separate_touching_bodies(SurfaceMesh.from_arrays(merged, index.reshape(-1)[faces]))
    return mesh


def _area_m2(mesh: SurfaceMesh) -> float:
    corners = material_surface(mesh).triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    return 0.5 * float(np.linalg.norm(normals, axis=1).sum())


@pytest.mark.parametrize(("distance_m", "angle_deg"), PLACES)
def test_touching_bodies_stay_one_body_far_from_the_origin(
    distance_m: float, angle_deg: float
) -> None:
    mesh = _boxes(0.0, distance_m, angle_deg)

    assert mesh.is_watertight
    assert set(separate_bodies(mesh)) == {0}
    # Ten faces of the two cubes; the two at the contact are inside the metal.
    assert _area_m2(mesh) == pytest.approx(10.0 * SIDE_M**2, rel=1e-3)


@pytest.mark.parametrize("angle_deg", [3.0, 23.0, 45.0, 87.0])
def test_a_contact_on_a_part_of_a_face_is_found_far_from_the_origin(angle_deg: float) -> None:
    small_m = 0.025

    mesh = _boxes(0.0, 30.0, angle_deg, second_side_m=small_m)

    assert set(separate_bodies(mesh)) == {0}
    assert _area_m2(mesh) == pytest.approx(6.0 * SIDE_M**2 + 4.0 * small_m**2, rel=2e-3)


@pytest.mark.parametrize("angle_deg", [3.0, 23.0, 45.0, 87.0])
def test_bodies_with_a_gap_stay_apart_far_from_the_origin(angle_deg: float) -> None:
    mesh = _boxes(50e-6, 10.0, angle_deg)

    assert set(separate_bodies(mesh)) == {0, 1}
    assert _area_m2(mesh) == pytest.approx(12.0 * SIDE_M**2, rel=1e-3)


def test_an_exact_model_kilometers_away_keeps_its_gap() -> None:
    # Coordinates of a plant or a map; the limit of the tolerance is a thousandth of the diagonal.
    boxes = [
        trimesh.creation.box(bounds=[[x, 0.0, 0.0], [x + SIDE_M, SIDE_M, SIDE_M]])
        for x in (0.0, SIDE_M + 2e-3)
    ]
    vertices = np.vstack([box.vertices for box in boxes]) + 5000.0 * AWAY
    faces = np.vstack([boxes[0].faces, boxes[1].faces + len(boxes[0].vertices)])

    assert set(separate_bodies(SurfaceMesh.from_arrays(vertices, faces))) == {0, 1}


def test_near_the_origin_the_tolerance_follows_the_size_of_the_model() -> None:
    mesh = _boxes(0.0, 0.0, 23.0)

    assert mesh.contact_tolerance_m == CONTACT_FRACTION * mesh.diagonal_m


def test_far_from_the_origin_the_tolerance_is_above_the_rounding_of_an_stl_file() -> None:
    corners = np.array([[10.0, -7.0, 3.0], [10.1, -6.9, 3.1]])

    # Two faces that touched come at most the length of the rounding of three coordinates apart.
    rounding_m = math.sqrt(3.0) * float(np.spacing(np.float32(10.1)))
    assert rounding_m < contact_tolerance_m(corners) < 10e-6
    assert contact_tolerance_m(-corners) == contact_tolerance_m(corners)


def test_the_tolerance_grows_with_the_distance_up_to_a_thousandth_of_the_diagonal() -> None:
    corners = np.array([[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]])
    tolerances_m = [contact_tolerance_m(corners + d) for d in (0.0, 1.0, 10.0, 100.0, 1e3, 1e4)]

    assert tolerances_m == sorted(tolerances_m)
    diagonal_m = float(np.linalg.norm(corners[1]))
    assert tolerances_m[3] < 0.5e-3 * diagonal_m
    assert tolerances_m[-1] == pytest.approx(1e-3 * diagonal_m, rel=1e-6)
