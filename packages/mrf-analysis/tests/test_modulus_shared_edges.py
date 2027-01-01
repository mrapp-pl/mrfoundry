"""Cooling area of overlapping bodies that share complete edges (issue #2192).

The exact areas are those of the union of the boxes, worked out by hand.
"""

from itertools import pairwise

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.edt_field import DistanceReference, distance_field_m
from mrfoundry.analysis.hot_spots import find_hot_spots, zone_moduli
from mrfoundry.analysis.modulus import (
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    RegionModulus,
    casting_modulus,
)
from mrfoundry.geometry import ImportWarningCode, SurfaceMesh, check_surface_mesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.mesh import VolumeFallback, generate_voxel_grid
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


def _surface_quantities(result: RegionModulus) -> list[str]:
    """Quantities of the warnings about the surface. The one about a volume counted in whole
    voxels must be there exactly when the volume is counted, and is left out."""
    quantities = [warning.quantity for warning in result.warnings]
    if result.volume_fallback is not None:
        quantities.remove(MODULUS_VOLUME_COUNTED_QUANTITIES[result.volume_fallback])
    assert not set(quantities) & set(MODULUS_VOLUME_COUNTED_QUANTITIES.values())
    return quantities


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
        assert _surface_quantities(result) == [SURFACE_BODIES_QUANTITY]
        assert result.volume_fallback is VolumeFallback.OPEN_SURFACE
        assert result.cooling_area_m2 == pytest.approx(mesh.area_m2)


def test_two_identical_cubes_as_triangles_give_the_warning() -> None:
    boxes, _ = CASES["two_identical_cubes"]
    mesh = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)
    assert _surface_quantities(result) == [SURFACE_BODIES_QUANTITY]


def test_a_third_body_apart_does_not_hide_the_warning() -> None:
    boxes, _ = CASES["two_identical_cubes"]
    mesh = _bodies((*boxes, ((100, 0, 0), (160, 60, 60))), merged=False)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)
    assert _surface_quantities(result) == [SURFACE_BODIES_QUANTITY]


def test_a_mesh_with_merged_vertices_is_separated_as_its_triangles_are() -> None:
    # The riser touches the cube with a whole face, and merging joins their vertices.
    boxes, area_mm2 = CASES["riser_on_a_cube"]
    grid = generate_voxel_grid(_bodies(boxes, merged=False), SPACING_M).grid
    mesh = _bodies(boxes, merged=True)
    result = casting_modulus(grid, mesh)
    assert result.cooling_area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)
    assert result == casting_modulus(grid, mesh.triangles_m)


def test_one_body_with_a_turned_triangle_needs_no_warning_about_its_surface() -> None:
    # Without a second body no surface can lie inside the casting.
    box = trimesh.creation.box(extents=(60 * MM, 60 * MM, 60 * MM))
    triangles = np.array(box.triangles)
    triangles[0] = triangles[0][::-1]
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, triangles)
    assert _surface_quantities(result) == []
    assert result.volume_fallback is VolumeFallback.UNKNOWN_ORIENTATION


def _with_a_turned_triangle(mesh: SurfaceMesh) -> SurfaceMesh:
    faces = np.array(mesh.faces)
    faces[0] = faces[0][::-1]
    return SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)


def test_a_turned_triangle_gives_the_warning_only_when_bodies_can_meet() -> None:
    apart = _bodies((((0, 0, 0), (60, 60, 60)), ((100, 0, 0), (160, 60, 60))), merged=False)
    grid = generate_voxel_grid(apart, SPACING_M).grid
    result = casting_modulus(grid, _with_a_turned_triangle(apart))
    assert result.cooling_area_m2 == pytest.approx(2 * 6 * 3600 * MM**2)
    assert _surface_quantities(result) == []

    boxes, _ = CASES["l_of_equal_height"]
    overlapping = _bodies(boxes, merged=False)
    grid = generate_voxel_grid(overlapping, SPACING_M).grid
    result = casting_modulus(grid, _with_a_turned_triangle(overlapping))
    assert _surface_quantities(result) == [SURFACE_BODIES_QUANTITY]


def test_zone_moduli_keep_the_bodies_apart() -> None:
    boxes, area_mm2 = CASES["l_of_equal_height"]
    mesh = _bodies(boxes, merged=False)
    analysis = find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M).grid))
    moduli = zone_moduli(analysis, mesh)
    area_m2 = sum(modulus.cooling_area_m2 for modulus in moduli)
    assert area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)


Loop = list[tuple[float, float, float]]


def _loop(half_mm: float, z_mm: float) -> Loop:
    h = half_mm
    return [(-h, -h, z_mm), (h, -h, z_mm), (h, h, z_mm), (-h, h, z_mm)]


def _lathe(profile: list[tuple[float, float]]) -> list[Loop]:
    """Quads of a square body on the z axis: its profile (half width, z) in mm, counterclockwise."""
    quads = [_loop(*profile[0])[::-1], _loop(*profile[-1])]
    for (h0, z0), (h1, z1) in pairwise(profile):
        low, high = _loop(h0, z0), _loop(h1, z1)
        quads += [[low[i], low[(i + 1) % 4], high[(i + 1) % 4], high[i]] for i in range(4)]
    return quads


def _plate_with_boss_and_cup(cup_half_mm: float) -> tuple[SurfaceMesh, float]:
    """A plate with a boss, and a block with a pocket over the boss; the area in mm2.

    The foot of the boss is also the top edge of the pocket, and both bodies have an inner
    corner there. Joined and separated again, the boss alone becomes one of the bodies.
    """
    boss, plate, c = 20.0, 50.0, cup_half_mm
    bodies = [
        _lathe([(plate, -20.0), (plate, 0.0), (boss, 0.0), (boss, 30.0)]),
        # The bottom cap of this one is the top of the pocket, seen from below.
        _lathe([(boss, 0.0), (boss, -10.0), (c, -10.0), (c, 50.0)]),
    ]
    vertices: list[np.ndarray] = []
    faces: list[np.ndarray] = []
    for quads in bodies:
        # Vertices of its own for each body.
        body = SurfaceMesh.from_arrays(
            np.array(quads).reshape(-1, 3) * MM,
            np.array(
                [[4 * n + k for k in t] for n in range(len(quads)) for t in ((0, 1, 2), (0, 2, 3))]
            ),
        )
        faces.append(body.faces + sum(len(part) for part in vertices))
        vertices.append(body.vertices_m)
    mesh = SurfaceMesh.from_arrays(
        np.concatenate(vertices), np.concatenate(faces), merge_vertices=False
    )
    area = 2 * (2 * plate) ** 2 + 8 * plate * 20.0 + 8 * c * 50.0
    return mesh, area


@pytest.mark.parametrize("inverted", [False, True])
@pytest.mark.parametrize("cup_half_mm", [35.0, 50.0], ids=["narrow", "flush"])
def test_bodies_separated_the_wrong_way_round_keep_the_area(
    cup_half_mm: float, inverted: bool
) -> None:
    # Issue #2461: the area of the joined triangles was 26 % and 18 % too large.
    own, area_mm2 = _plate_with_boss_and_cup(cup_half_mm)
    if inverted:
        own = SurfaceMesh.from_arrays(own.vertices_m, own.faces[:, ::-1], merge_vertices=False)
    grid = generate_voxel_grid(own, SPACING_M).grid
    joined = SurfaceMesh.from_arrays(own.vertices_m, own.faces)
    separated, count = separate_touching_bodies(joined)
    assert count == 4
    # As the reader of an STL file gives it.
    assert separated.is_watertight
    # One of the shells crosses itself, but in CAD the bodies only overlap.
    codes = {warning.code for warning in check_surface_mesh(separated, source_unit="mm")}
    assert ImportWarningCode.SELF_CROSSING not in codes
    for surface in (own, own.triangles_m, joined, separated):
        result = casting_modulus(grid, surface)
        assert result.cooling_area_m2 == pytest.approx(area_mm2 * MM**2, rel=AREA_RTOL)
        assert _surface_quantities(result) == []


def test_bodies_separated_the_wrong_way_round_keep_the_field_and_the_zones() -> None:
    # The shell that crosses itself has to be cut by its own triangles, too: uncut, whole
    # triangles inside the metal stayed and the field was up to 14 mm too small.
    separate, _ = _plate_with_boss_and_cup(35.0)
    wrong, _ = separate_touching_bodies(
        SurfaceMesh.from_arrays(separate.vertices_m, separate.faces)
    )
    analyses = [
        # The generated grid, not the bare one: that has no mesh to measure to.
        find_hot_spots(distance_field_m(generate_voxel_grid(mesh, SPACING_M)))
        for mesh in (separate, wrong)
    ]
    assert analyses[1].field.reference is DistanceReference.SURFACE
    np.testing.assert_allclose(analyses[1].field.values_m, analyses[0].field.values_m, atol=1e-9)
    moduli = [
        [zone.modulus_m for zone in zone_moduli(analysis, mesh)]
        for analysis, mesh in zip(analyses, (separate, wrong), strict=True)
    ]
    assert moduli[1] == pytest.approx(moduli[0], rel=AREA_RTOL)
