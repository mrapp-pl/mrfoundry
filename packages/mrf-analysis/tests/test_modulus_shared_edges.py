"""Cooling area of overlapping bodies that share complete edges (issue #2192).

The exact areas are those of the union of the boxes, worked out by hand.
"""

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots, zone_moduli
from mrfoundry.analysis.modulus import casting_modulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.surface_attribution import SURFACE_BODIES_QUANTITY

MM = 1e-3
SPACING_M = 2.5 * MM

AREA_RTOL = 0.01
"""Error of a cooling area on this grid: the line where a surface enters another body is
resolved to a voxel. A numerical tolerance, not a physical constant."""

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

CASES: dict[str, tuple[tuple[Box, ...], float]] = {
    # Legs of 60 x 20 mm and 20 x 60 mm, 40 mm high: the L has a perimeter of 240 mm and a
    # plan area of 2000 mm2.
    "l_of_equal_height": (
        (((0, 0, 0), (60, 20, 40)), ((0, 0, 0), (20, 60, 40))),
        240 * 40 + 2 * 2000,
    ),
    "two_identical_cubes": (
        (((0, 0, 0), (60, 60, 60)), ((0, 0, 0), (60, 60, 60))),
        6 * 60 * 60,
    ),
    "box_in_the_corner_of_a_cube": (
        (((0, 0, 0), (60, 60, 60)), ((0, 0, 0), (30, 30, 60))),
        6 * 60 * 60,
    ),
    "riser_on_a_cube": (
        (((0, 0, 0), (60, 60, 60)), ((0, 0, 60), (60, 60, 90))),
        2 * 60 * 60 + 4 * 60 * 90,
    ),
}
"""Boxes in mm and the area of their union in mm2."""


def _bodies(boxes: tuple[Box, ...], *, merged: bool) -> SurfaceMesh:
    parts = [trimesh.creation.box(bounds=np.array(box) * MM) for box in boxes]
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + offset for part, offset in zip(parts, offsets, strict=True)]),
        merge_vertices=merged,
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_bodies_with_vertices_of_their_own_are_kept_apart(name: str) -> None:
    boxes, area_mm2 = CASES[name]
    mesh = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh)
    assert result.cooling_area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)
    assert result.internal_area_m2 + result.cooling_area_m2 == pytest.approx(mesh.area_m2)
    assert result.warnings == ()


@pytest.mark.parametrize("name", sorted(CASES))
def test_bodies_that_cannot_be_told_apart_are_not_silent(name: str) -> None:
    # The same boxes as bare triangles: the right area, or the warning (rule 11).
    boxes, area_mm2 = CASES[name]
    mesh = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)
    if result.cooling_area_m2 != pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL):
        (warning,) = result.warnings
        assert warning.quantity == SURFACE_BODIES_QUANTITY
        assert result.cooling_area_m2 == pytest.approx(mesh.area_m2)


def test_two_identical_cubes_as_triangles_give_the_warning() -> None:
    boxes, _ = CASES["two_identical_cubes"]
    mesh = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    (warning,) = casting_modulus(grid, mesh.triangles_m).warnings
    assert warning.quantity == SURFACE_BODIES_QUANTITY


def test_a_third_body_apart_does_not_hide_the_warning() -> None:
    boxes, _ = CASES["two_identical_cubes"]
    mesh = _bodies((*boxes, ((100, 0, 0), (160, 60, 60))), merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    (warning,) = casting_modulus(grid, mesh.triangles_m).warnings
    assert warning.quantity == SURFACE_BODIES_QUANTITY


def test_a_mesh_with_merged_vertices_is_separated_as_its_triangles_are() -> None:
    # The riser touches the cube with a whole face, and merging joins their vertices.
    boxes, area_mm2 = CASES["riser_on_a_cube"]
    grid = generate_voxel_grid(_bodies(boxes, merged=False), SPACING_M).grid
    mesh = _bodies(boxes, merged=True)
    result = casting_modulus(grid, mesh)
    assert result.cooling_area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)
    assert result == casting_modulus(grid, mesh.triangles_m)


def test_one_body_with_a_turned_triangle_needs_no_warning() -> None:
    # Without a second body no surface can lie inside the casting.
    box = trimesh.creation.box(extents=(60 * MM, 60 * MM, 60 * MM))
    triangles = np.array(box.triangles)
    triangles[0] = triangles[0][::-1]
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    assert casting_modulus(grid, triangles).warnings == ()


def _with_a_turned_triangle(mesh: SurfaceMesh) -> SurfaceMesh:
    faces = np.array(mesh.faces)
    faces[0] = faces[0][::-1]
    return SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)


def test_a_turned_triangle_gives_the_warning_only_when_bodies_can_meet() -> None:
    apart = _bodies((((0, 0, 0), (60, 60, 60)), ((100, 0, 0), (160, 60, 60))), merged=False)
    grid = generate_voxel_grid(apart, SPACING_M).grid
    result = casting_modulus(grid, _with_a_turned_triangle(apart))
    assert result.cooling_area_m2 == pytest.approx(2 * 6 * 3600 * MM**2)
    assert result.warnings == ()

    boxes, _ = CASES["l_of_equal_height"]
    overlapping = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(overlapping, SPACING_M).grid
    (warning,) = casting_modulus(grid, _with_a_turned_triangle(overlapping)).warnings
    assert warning.quantity == SURFACE_BODIES_QUANTITY


def test_zone_moduli_keep_the_bodies_apart() -> None:
    boxes, area_mm2 = CASES["l_of_equal_height"]
    mesh = _bodies(boxes, merged=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M).grid))
    moduli = zone_moduli(analysis, mesh)
    area_m2 = sum(modulus.cooling_area_m2 for modulus in moduli)
    assert area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)
