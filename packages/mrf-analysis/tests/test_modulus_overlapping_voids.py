"""The cooling area of a casting with voids that overlap or touch (issue #2685)."""

import math

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.modulus import RegionModulus, casting_modulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.generate import locate_grid_quality

Part = tuple[np.ndarray, np.ndarray]
SIDE_MM = 100.0
SPACING_M = 5e-3


def _box(low_mm: ArrayLike, high_mm: ArrayLike) -> Part:
    box = trimesh.creation.box(bounds=np.array([low_mm, high_mm], dtype=np.float64))
    return np.asarray(box.vertices), np.asarray(box.faces)


def _sphere(center_mm: ArrayLike, turned_deg: float = 0.0) -> Part:
    sphere = trimesh.creation.uv_sphere(radius=30.0, count=[48, 48])
    turn = Rotation.from_rotvec([math.radians(turned_deg), 0.0, 0.0]).as_matrix()
    return np.asarray(sphere.vertices) @ turn.T + np.asarray(center_mm), np.asarray(sphere.faces)


def _mesh(*voids: Part, order: int = 1) -> SurfaceMesh:
    """A cube with the voids, as triangles that face into them."""
    vertices, faces = _box([0.0] * 3, [SIDE_MM] * 3)
    all_vertices, all_faces, count = [vertices], [faces], len(vertices)
    for void_vertices, void_faces in voids[::order]:
        all_vertices.append(void_vertices)
        all_faces.append(void_faces[:, ::-1] + count)
        count += len(void_vertices)
    return SurfaceMesh.from_arrays(np.vstack(all_vertices) / 1000.0, np.vstack(all_faces))


def _modulus(*voids: Part, order: int = 1) -> RegionModulus:
    mesh = _mesh(*voids, order=order)
    return casting_modulus(generate_voxel_grid(mesh, SPACING_M).grid, mesh)


# Cooling area in cm2: 600 of the cube and the surface of the union of the voids.
BOXES = {
    "overlap at a corner": (
        (_box([20] * 3, [60] * 3), _box([40] * 3, [80] * 3)),
        600.0 + 2 * 96.0 - 24.0,
    ),
    "overlap with flush sides": (
        (_box([20] * 3, [60] * 3), _box([40, 20, 20], [80, 60, 60])),
        600.0 + 2 * (16.0 + 24.0 + 24.0),
    ),
    "touch at a part of a face": (
        (_box([20] * 3, [50, 60, 60]), _box([50, 25, 25], [80, 55, 55])),
        600.0 + 2 * (16.0 + 12.0 + 12.0) + 4 * 9.0,
    ),
    "one inside the other": (
        (_box([20] * 3, [80] * 3), _box([40] * 3, [60] * 3)),
        600.0 + 216.0,
    ),
}


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("name", BOXES)
def test_the_faces_between_voids_do_not_cool(name: str, order: int) -> None:
    voids, area_cm2 = BOXES[name]

    result = _modulus(*voids, order=order)

    assert result.cooling_area_m2 == pytest.approx(area_cm2 * 1e-4, rel=1e-3)
    assert result.unattributed_area_m2 == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize("order", [1, -1])
def test_two_cores_that_share_a_whole_face_are_one_void(order: int) -> None:
    """Issue #2966, case 3: read from a file, the two were refused as not watertight."""
    voids = (_box([20] * 3, [50, 60, 60]), _box([50, 20, 20], [80, 60, 60]))
    mesh, _ = separate_touching_bodies(_mesh(*voids, order=order))

    result = casting_modulus(generate_voxel_grid(mesh, SPACING_M).grid, mesh)

    assert result.cooling_area_m2 == pytest.approx((600.0 + 2 * 16.0 + 4 * 24.0) * 1e-4, rel=1e-3)
    assert result.volume_m3 == pytest.approx((1000.0 - 96.0) * 1e-6, rel=1e-6)
    assert result.warnings == ()


def test_a_round_void_drawn_twice_counts_once() -> None:
    center = [50.0] * 3
    once = _modulus(_sphere(center))

    twice = _modulus(_sphere(center), _sphere(center, turned_deg=90.0))

    # 825.6 cm2 instead of 713 before.
    assert twice.cooling_area_m2 == pytest.approx(once.cooling_area_m2, rel=1e-3)


def test_two_round_voids_that_overlap_count_as_their_union() -> None:
    result = _modulus(_sphere([40.0, 50.0, 50.0]), _sphere([60.0, 50.0, 50.0]))

    # Each sphere of 3 cm radius keeps a cap that is 4 cm high.
    exact_cm2 = 600.0 + 2.0 * (2.0 * math.pi * 3.0 * 4.0)
    assert result.cooling_area_m2 == pytest.approx(exact_cm2 * 1e-4, rel=2e-3)


def test_voids_with_a_wall_between_them_keep_their_whole_surface() -> None:
    result = _modulus(_box([20] * 3, [45, 80, 80]), _box([55, 20, 20], [80, 80, 80]))

    assert result.cooling_area_m2 == pytest.approx((600.0 + 4 * (36.0 + 30.0)) * 1e-4, rel=1e-3)


@pytest.mark.parametrize("spacing_m", [None, SPACING_M])
@pytest.mark.parametrize("name", BOXES)
def test_the_faces_between_voids_are_no_lost_wall(name: str, spacing_m: float | None) -> None:
    # The automatic grid went to its cell limit, 99 million cells, to find the wall.
    mesh = _mesh(*BOXES[name][0])

    generated = generate_voxel_grid(mesh, spacing_m, max_cells=2_000_000)

    assert np.prod(generated.grid.shape) < 500_000
    assert "unresolved_surface_fraction" not in {w.quantity for w in generated.warnings}


def test_a_thin_wall_between_voids_is_still_reported_as_lost() -> None:
    mesh = _mesh(_box([20] * 3, [49.8, 80, 80]), _box([50.2, 20, 20], [80, 80, 80]))

    generated = generate_voxel_grid(mesh, SPACING_M)

    assert "unresolved_surface_fraction" in {w.quantity for w in generated.warnings}


def _with_a_fin(*voids: Part) -> SurfaceMesh:
    """The block with voids and a fin of 0.4 mm on its side, thinner than any voxel here."""
    parts = [_box([0] * 3, [100] * 3), _box([99, 10, 49.8], [120, 38, 50.2])]
    parts += [(vertices, faces[:, ::-1]) for vertices, faces in voids]
    starts = np.cumsum([0] + [len(vertices) for vertices, _ in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.vstack([vertices for vertices, _ in parts]) / 1000.0,
        np.vstack([faces + start for (_, faces), start in zip(parts, starts, strict=True)]),
    )


def test_voids_that_nearly_coincide_do_not_hide_a_lost_fin() -> None:
    # The faces between the voids were left out of the lost surface, but not out of the total.
    one = _with_a_fin(_box([10] * 3, [80, 90, 90]))
    two = _with_a_fin(_box([10] * 3, [78, 90, 90]), _box([12, 10.01, 10.01], [80, 89.9, 89.9]))

    as_one, as_two = (generate_voxel_grid(mesh, max_cells=1_000_000) for mesh in (one, two))

    assert "unresolved_surface_fraction" in {w.quantity for w in as_two.warnings}
    assert as_one.fill_check is not None
    assert as_two.fill_check is not None
    share = as_two.fill_check.unresolved_surface_fraction
    assert share == pytest.approx(as_one.fill_check.unresolved_surface_fraction, rel=0.1)
    assert locate_grid_quality(two, as_two).unresolved_surface_fraction == share


def test_faces_of_near_voids_in_a_second_body_stay_in_the_total() -> None:
    # Two balls that do not touch, but whose boxes meet, partly inside a second body: their faces
    # there have metal on both sides. Without them in the total the share of a fin that is lost
    # was above the tolerance only because the voids are near each other.
    def share(center_mm: float) -> float:
        parts = [_box([0] * 3, [100] * 3), _box([2] * 3, [98, 98, 60])]
        parts.append(_box([99, 10, 49.8], [127, 31, 50.2]))
        for at in (100.0 - center_mm, center_mm):
            ball = trimesh.creation.uv_sphere(radius=18.0, count=[32, 32])
            center = np.array([at, at, 50.0])
            parts.append((np.asarray(ball.vertices) + center, np.asarray(ball.faces)))
        starts = np.cumsum([0] + [len(vertices) for vertices, _ in parts[:-1]])
        faces = [f if k < 3 else f[:, ::-1] for k, (_, f) in enumerate(parts)]
        mesh = SurfaceMesh.from_arrays(
            np.vstack([vertices for vertices, _ in parts]) / 1000.0,
            np.vstack([f + start for f, start in zip(faces, starts, strict=True)]),
        )
        check = generate_voxel_grid(mesh, SPACING_M).fill_check
        assert check is not None
        return check.unresolved_surface_fraction

    boxes_meet, boxes_apart = share(64.0), share(72.0)

    assert boxes_meet == pytest.approx(boxes_apart, rel=0.02)
