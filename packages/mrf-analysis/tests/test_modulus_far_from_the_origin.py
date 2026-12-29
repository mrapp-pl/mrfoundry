"""The modulus and the automatic grid of touching bodies far from the origin (issue #2825)."""

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import StlReader
from mrfoundry.mesh import generate_voxel_grid, surface_attribution


def _read_stl(
    tmp_path: Path, parts: list[trimesh.Trimesh], distance_mm: float, angle_deg: float
) -> SurfaceMesh:
    """The parts, turned and moved away from the origin, read from an STL file in millimeters."""
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts)])
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([part.faces + first for part, first in zip(parts, offsets, strict=False)])
    axis = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    turn = Rotation.from_rotvec(math.radians(angle_deg) * axis).as_matrix()
    moved = vertices @ turn.T + distance_mm * np.array([1.0, -0.7, 0.3])
    path = tmp_path / "model.stl"
    trimesh.Trimesh(moved, faces, process=False).export(path)
    return StlReader().read(path, "mm").mesh


@pytest.mark.parametrize(
    ("distance_mm", "angle_deg"),
    [(0.0, 23.0), (5000.0, 3.0), (5000.0, 23.0), (10000.0, 23.0)],
)
def test_two_touching_cubes_have_the_modulus_of_one_casting(
    tmp_path: Path, distance_mm: float, angle_deg: float
) -> None:
    cubes = [
        trimesh.creation.box(bounds=[[x, 0.0, 0.0], [x + 60.0, 60.0, 60.0]]) for x in (0.0, 60.0)
    ]
    mesh = _read_stl(tmp_path, cubes, distance_mm, angle_deg)
    # The limit only keeps the test short when the contact is taken for a thin wall.
    result = generate_voxel_grid(mesh, max_cells=1_000_000)
    modulus = casting_modulus(result.grid, mesh)

    # The automatic grid resolves the cubes, not the rounding between them (0.2 mm before).
    assert min(result.grid.spacing_m) > 5e-3
    # By hand: V = 432 cm3, A = 360 cm2.
    assert modulus.volume_m3 == pytest.approx(432e-6, rel=1e-3)
    assert modulus.cooling_area_m2 == pytest.approx(360e-4, rel=1e-3)
    assert modulus.modulus_m == pytest.approx(12e-3, rel=1e-3)


@pytest.mark.parametrize(
    ("distance_mm", "angle_deg"),
    [(0.0, 3.0), (300.0, 15.0), (1000.0, 63.0), (3000.0, 3.0), (10000.0, 3.0), (30000.0, 39.0)],
)
def test_a_shared_curved_surface_counts_once(
    tmp_path: Path, distance_mm: float, angle_deg: float
) -> None:
    # Two cylinders of the same radius, one reaching into the other. Rounding tilts the narrow
    # facets of the two far more than those of a model near the origin.
    sections, radius_mm, height_mm = 96, 5.0, 20.0
    cylinders = [
        trimesh.creation.cylinder(radius=radius_mm, height=height_mm, sections=sections)
        for _ in range(2)
    ]
    cylinders[1].apply_translation([0.0, 0.0, 10.0])
    mesh = _read_stl(tmp_path, cylinders, distance_mm, angle_deg)

    modulus = casting_modulus(generate_voxel_grid(mesh, 1.5e-3).grid, mesh)

    half_angle = math.pi / sections
    side_mm2 = 2.0 * sections * radius_mm * math.sin(half_angle) * 30.0
    end_mm2 = sections * radius_mm**2 * math.sin(half_angle) * math.cos(half_angle)
    exact_m2 = (side_mm2 + 2.0 * end_mm2) * 1e-6
    assert modulus.cooling_area_m2 == pytest.approx(exact_m2, rel=2e-3)


@pytest.mark.parametrize("distance_mm", [0.0, 1000.0, 3000.0, 5000.0, 10000.0, 30000.0])
@pytest.mark.parametrize(
    ("sections", "turned_deg"), [((96, 96), 1.3), ((48, 48), 3.7), ((96, 72), 0)]
)
def test_shared_curved_surfaces_with_other_facets_count_once(
    tmp_path: Path, sections: tuple[int, int], turned_deg: float, distance_mm: float
) -> None:
    # Where the tolerance is larger than the gap between the facets, both surfaces are kept, tilted
    # against each other by the angle of a facet. Both counted: 28 % too much area at 5 m.
    cylinders = [
        trimesh.creation.cylinder(radius=5.0, height=20.0, sections=count) for count in sections
    ]
    turn = np.eye(4)
    turn[:3, :3] = Rotation.from_euler("z", turned_deg, degrees=True).as_matrix()
    cylinders[1].apply_transform(turn)
    cylinders[1].apply_translation([0.0, 0.0, 10.0])
    mesh = _read_stl(tmp_path, cylinders, distance_mm, 3.0)

    modulus = casting_modulus(generate_voxel_grid(mesh, 0.7e-3).grid, mesh)

    # The smooth cylinder of 30 mm; its facets take off up to 0.2 %.
    exact_m2 = 2.0 * math.pi * 5.0 * (30.0 + 5.0) * 1e-6
    assert modulus.cooling_area_m2 == pytest.approx(exact_m2, rel=6e-3)


@pytest.mark.parametrize("distance_mm", [0.0, 4000.0, 5000.0])
def test_a_shared_curved_surface_of_long_bars_counts_once(
    tmp_path: Path, distance_mm: float
) -> None:
    # Two bars of 2 m, one reaching 1 m into the other (issue #2976). Less than two diagonals from
    # the origin their contact tolerance is that of a model at the origin, but rounding tilts their
    # facets of 0.33 mm by up to 0.003. Without the tilt the area was 1.4 % too large at 5 m.
    sections, radius_mm = 96, 5.0
    bars = [
        trimesh.creation.cylinder(radius=radius_mm, height=2000.0, sections=sections)
        for _ in range(2)
    ]
    bars[1].apply_translation([0.0, 0.0, 1000.0])
    mesh = _read_stl(tmp_path, bars, distance_mm, 3.0)

    modulus = casting_modulus(generate_voxel_grid(mesh, 4e-3).grid, mesh)

    half_angle = math.pi / sections
    side_mm2 = 2.0 * sections * radius_mm * math.sin(half_angle) * 3000.0
    end_mm2 = sections * radius_mm**2 * math.sin(half_angle) * math.cos(half_angle)
    assert modulus.cooling_area_m2 == pytest.approx((side_mm2 + 2.0 * end_mm2) * 1e-6, rel=1e-4)


@pytest.mark.parametrize("strip_first", [True, False])
@pytest.mark.parametrize("angle_deg", [3.0, 23.0, 63.0])
def test_a_narrow_face_flush_with_a_wide_one_counts_once(
    tmp_path: Path, strip_first: bool, angle_deg: float
) -> None:
    # The wide search is made for the narrow triangles only: here one of each kind form the pair.
    block = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [1000.0, 100.0, 20.0]])
    strip = trimesh.creation.box(bounds=[[100.0, 0.0, 5.0], [900.0, 50.0, 5.05]])
    parts = [strip, block] if strip_first else [block, strip]
    mesh = _read_stl(tmp_path, parts, 1000.0, angle_deg)
    extra_tilt = surface_attribution._extra_tilt_rad(mesh)
    assert extra_tilt.min() == 0.0 < extra_tilt.max()

    modulus = casting_modulus(generate_voxel_grid(mesh, 5e-3).grid, mesh)

    # The block alone; a strip that counts twice adds 40 mm2. With the strip first, the samples of
    # the wide face meet it only roughly: 12 mm2.
    assert modulus.cooling_area_m2 == pytest.approx(244000e-6, abs=15e-6)


def test_the_search_for_shared_surface_widens_only_far_from_the_origin() -> None:
    # A wider search takes longer, so a model near the origin keeps the narrow one.
    def extra_tilt(distance_m: float) -> float:
        box = trimesh.creation.box(bounds=[[distance_m] * 3, [distance_m + 0.1] * 3])
        mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
        return float(surface_attribution._extra_tilt_rad(mesh).max())

    assert extra_tilt(0.0) == extra_tilt(0.15) == 0.0
    assert 0.0 < extra_tilt(1.0) < extra_tilt(10.0) < 1e-3


def test_near_the_origin_only_narrow_triangles_get_a_wider_search() -> None:
    def extra_tilt(width_m: float) -> float:
        box = trimesh.creation.box(bounds=[[1.0] * 3, [2.0, 2.0, 1.0 + width_m]])
        mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
        return float(surface_attribution._extra_tilt_rad(mesh).max())

    # Rounding tilts a triangle by about two steps of 1.2e-7 m times 2 m over its width.
    assert extra_tilt(1e-3) == 0.0
    assert extra_tilt(1e-4) == pytest.approx(4.8e-3 - 0.5e-3, rel=0.05)
    assert extra_tilt(1e-5) == surface_attribution._MAX_ROUNDING_TILT_RAD
