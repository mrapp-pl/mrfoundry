"""The cooling area of a model with several bodies leaves out their internal surface.

Review of issue #242, finding 1: once separate bodies that touch are imported as watertight,
the surface mesh holds the faces where they touch twice, once per body. Those faces, and the
faces of a body that reach into another body, are not casting surface, so they must not
enter the cooling area A of the modulus V/A. The reference is the same shape as one fused
body.

The boxes are aligned with the voxel faces of a 5 mm grid, so the voxel volume is exact and
the modulus depends on the cooling area alone.
"""

import importlib
import json
import math
from types import ModuleType

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.modulus import (
    RegionModulus,
    attribute_surface,
    casting_modulus,
    region_modulus,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.surface_attribution import joined_surface

attribution_module: ModuleType = importlib.import_module("mrfoundry.mesh.surface_attribution")

MM = 1e-3
SPACING_M = 5 * MM
CM2 = 1e-4

AREA_RTOL = 1e-9
"""Relative tolerance of a cooling area that must equal an exact area: floating-point
summation only (the contact faces lie wholly inside or outside another body). A numerical
tolerance, not a physical constant."""

STRIP_BOUND_M2 = 1 * CM2
"""Bound on the error of the cooling area of the flush riser: well below the 10 cm2 of the
strip counted twice, above the summation and the voxel border of the footprint on the
casting top (0.6 cm2 for the inset riser of the same size). A test tolerance, not a
physical constant."""


def _joined(parts: list[trimesh.Trimesh]) -> SurfaceMesh:
    """The parts as separate bodies of one surface mesh, equal vertices merged."""
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    vertices = np.concatenate([part.vertices for part in parts])
    faces = np.concatenate(
        [part.faces + offset for part, offset in zip(parts, offsets, strict=True)]
    )
    return SurfaceMesh.from_arrays(vertices, faces)


def _mesh(*boxes_mm: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    """Boxes as separate bodies, imported like an STL file: vertices merged, touching bodies
    separated."""
    parts = [trimesh.creation.box(bounds=np.array(box) * MM) for box in boxes_mm]
    mesh, _ = separate_touching_bodies(_joined(parts))
    assert mesh.is_watertight
    return mesh


def _modulus(mesh: SurfaceMesh) -> RegionModulus:
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    return casting_modulus(grid, mesh.triangles_m, reference_volume_m3=mesh.volume_m3)


CASTING = ((0.0, 0.0, 0.0), (100.0, 100.0, 100.0))


def test_a_riser_with_the_footprint_of_the_casting_gives_the_modulus_of_the_fused_block() -> None:
    # A 100 mm cube and a 100 x 100 x 50 mm riser on top, as two bodies: the branch gave
    # A = 1000 cm2 (M = 15 mm), the fused 100 x 100 x 150 mm block has A = 800 cm2.
    stack = _modulus(_mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0))))
    fused = _modulus(_mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 150.0))))

    assert stack.cooling_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert stack.internal_area_m2 == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert stack.surface_area_m2 == pytest.approx(1000 * CM2, rel=AREA_RTOL)
    assert stack.unattributed_area_m2 == 0.0
    assert stack.volume_m3 == pytest.approx(fused.volume_m3)
    assert stack.modulus_m == pytest.approx(fused.modulus_m)
    assert stack.modulus_m == pytest.approx(18.75 * MM)
    assert stack.warnings == ()
    assert fused.internal_area_m2 == 0.0


def test_a_plate_split_into_two_bodies_gives_the_modulus_of_the_whole_plate() -> None:
    split = _modulus(
        _mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 20.0)), ((100.0, 0.0, 0.0), (200.0, 100.0, 20.0)))
    )
    whole = _modulus(_mesh(((0.0, 0.0, 0.0), (200.0, 100.0, 20.0))))

    assert split.cooling_area_m2 == pytest.approx(whole.cooling_area_m2, rel=AREA_RTOL)
    assert split.internal_area_m2 == pytest.approx(2 * 20 * CM2, rel=AREA_RTOL)
    assert split.modulus_m == pytest.approx(whole.modulus_m)


def test_the_void_surface_of_a_wholly_inverted_model_cools_the_casting() -> None:
    # Issue #1612: a 100 mm cube with a 60 mm void has A = 600 + 216 = 816 cm2, whichever way
    # all its normals point. With the normals reversed the void was taken for a body, so its
    # surface was internal and the void counted as metal.
    void = trimesh.creation.box(bounds=np.array(((20.0,) * 3, (80.0,) * 3)) * MM)
    void.invert()
    correct = _joined([trimesh.creation.box(bounds=np.array(CASTING) * MM), void])
    inverted = SurfaceMesh.from_arrays(correct.vertices_m, correct.faces[:, ::-1])
    grid = generate_voxel_grid(inverted, SPACING_M).grid
    result = casting_modulus(grid, inverted.triangles_m, reference_volume_m3=correct.volume_m3)

    assert result.cooling_area_m2 == pytest.approx(816 * CM2, rel=AREA_RTOL)
    assert result.internal_area_m2 == 0.0
    assert result.modulus_m == pytest.approx(_modulus(correct).modulus_m)
    assert result.modulus_m == pytest.approx(784.0 / 816.0 * 10 * MM)
    assert result.warnings == ()


def test_a_riser_inside_the_top_face_leaves_out_its_footprint() -> None:
    # Pre-existing case of the review: a 50 mm cube riser on the middle of the top face of a
    # 100 mm cube. The union has 600 + 4 * 25 = 700 cm2; both copies of the 25 cm2 footprint
    # are internal. The top face is cut along the border of the footprint, so the areas are
    # exact.
    result = _modulus(_mesh(CASTING, ((25.0, 25.0, 100.0), (75.0, 75.0, 150.0))))

    assert result.cooling_area_m2 == pytest.approx(700 * CM2, rel=AREA_RTOL)
    assert result.internal_area_m2 == pytest.approx(50 * CM2, rel=AREA_RTOL)
    assert result.cooling_area_m2 + result.internal_area_m2 == pytest.approx(result.surface_area_m2)


def test_the_part_of_an_overlapping_riser_inside_the_casting_is_internal() -> None:
    # The riser reaches 20 mm into the casting, its footprint on a voxel border: the union
    # has 500 (sides and bottom of the casting) + 75 (rest of the top face) + 100 (riser
    # sides above the casting) + 25 (riser top) = 700 cm2. Internal: the riser sides inside
    # the casting (40 cm2), its bottom (25 cm2) and the casting top under it (25 cm2).
    result = _modulus(_mesh(CASTING, ((25.0, 25.0, 80.0), (75.0, 75.0, 150.0))))

    assert result.cooling_area_m2 == pytest.approx(700 * CM2, rel=AREA_RTOL)
    assert result.internal_area_m2 == pytest.approx(90 * CM2, rel=AREA_RTOL)


def test_the_surface_of_a_void_stays_cooling_surface() -> None:
    # A 100 mm cube with a 40 mm cubic void: both shells bound the material.
    outer = trimesh.creation.box(bounds=np.array(CASTING) * MM)
    inner = trimesh.creation.box(bounds=np.array(((30.0, 30.0, 30.0), (70.0, 70.0, 70.0))) * MM)
    inner = trimesh.Trimesh(inner.vertices, inner.faces[:, ::-1], process=False)
    result = _modulus(_joined([outer, inner]))

    assert result.internal_area_m2 == 0.0
    assert result.cooling_area_m2 == pytest.approx((600 + 96) * CM2, rel=AREA_RTOL)


def test_zones_of_touching_bodies_share_only_the_outer_surface() -> None:
    # The casting and the riser of the stack as two regions: the contact face is neither
    # the cooling surface of the one nor of the other.
    mesh = _mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0)))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    labels = grid.mask.astype(np.int64)
    centers_z = grid.origin_m[2] + (np.arange(grid.shape[2]) + 0.5) * grid.spacing_m[2]
    labels[:, :, centers_z > 100 * MM] *= 2

    attribution = attribute_surface(grid, labels, mesh.triangles_m)
    casting = region_modulus(grid, labels, 1, mesh.triangles_m, attribution=attribution)
    riser = region_modulus(grid, labels, 2, mesh.triangles_m, attribution=attribution)

    assert attribution.internal_area_m2 == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert attribution.casting_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert casting.cooling_area_m2 == pytest.approx(500 * CM2, rel=AREA_RTOL)
    assert riser.cooling_area_m2 == pytest.approx(300 * CM2, rel=AREA_RTOL)
    assert casting.contact_area_m2 == pytest.approx(100 * CM2, rel=AREA_RTOL)


def test_the_internal_area_is_recorded() -> None:
    result = _modulus(_mesh(CASTING, ((0.0, 0.0, 100.0), (100.0, 100.0, 150.0))))

    record = json.loads(json.dumps(result.to_provenance()))

    assert record["internal_area_m2"] == pytest.approx(200 * CM2, rel=AREA_RTOL)
    assert record["version"] == "18"


# A 50 x 50 mm riser flush with the x = 0 side of the casting, reaching 20 mm into it.
FLUSH_RISER = ((0.0, 25.0, 80.0), (50.0, 75.0, 150.0))


@pytest.mark.parametrize("riser_first", [False, True])
def test_a_riser_flush_with_a_side_of_the_casting_counts_the_shared_strip_once(
    riser_first: bool,
) -> None:
    # Found in review: where the flush side of the riser overlaps the side of the casting
    # (a 50 x 20 mm strip at x = 0), both copies of the face lie on the boundary of the
    # material, and both were counted: A = 710 cm2, without a warning. The union has
    # 600 - 25 (casting top under the riser) + 100 (riser sides above the casting) + 25
    # (riser top) = 700 cm2. The strip and the footprint lie on voxel borders, so only the
    # summation and the border of the footprint on the casting top remain.
    boxes = [CASTING, FLUSH_RISER]
    if riser_first:
        boxes.reverse()
    mesh = _mesh(*boxes)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)
    fused_volume_m3 = (100 * 100 * 100 + 50 * 50 * 50) * MM**3

    assert abs(result.cooling_area_m2 - 700 * CM2) <= STRIP_BOUND_M2
    assert result.cooling_area_m2 + result.internal_area_m2 == pytest.approx(
        result.surface_area_m2, rel=AREA_RTOL
    )
    assert result.volume_m3 == pytest.approx(fused_volume_m3)
    assert result.warnings == ()


def test_a_riser_overlapping_the_casting_with_all_sides_flush_gives_the_fused_area() -> None:
    # The riser has the footprint of the casting and reaches 50 mm into it: the four sides
    # of the casting and of the riser coincide from z = 50 to 100 mm. Both copies were
    # counted: A = 1000 cm2 (M = 15 mm) against 800 cm2 (M = 18.75 mm) of the fused block.
    mesh = _mesh(CASTING, ((0.0, 0.0, 50.0), (100.0, 100.0, 150.0)))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)

    # Internal: the casting top and the riser bottom (100 cm2 each) and one copy of the
    # shared sides (4 x 50 cm2).
    assert result.cooling_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    assert result.internal_area_m2 == pytest.approx(400 * CM2, rel=AREA_RTOL)
    assert result.modulus_m == pytest.approx(18.75 * MM)


@pytest.mark.parametrize("spacing_mm", [2.5, 5.0, 10.0, 16.7])
@pytest.mark.parametrize("sunk_mm", [3.0, 20.0, 23.0, 41.7])
def test_the_depth_of_a_flush_riser_and_the_spacing_do_not_change_the_area(
    sunk_mm: float, spacing_mm: float
) -> None:
    # Issue #3014: a sample point decided for its whole sub-triangle whether it is a second copy, so
    # the area was up to 1.7 % off where the depth did not fit the samples.
    mesh = _mesh(CASTING, ((0.0, 0.0, 100.0 - sunk_mm), (100.0, 100.0, 150.0)))
    result = casting_modulus(generate_voxel_grid(mesh, spacing_mm * MM).grid, mesh)

    # By hand: 2 x 100 cm2 and 4 x 150 cm2.
    assert result.cooling_area_m2 == pytest.approx(800 * CM2, rel=AREA_RTOL)
    # The casting top, the riser bottom and one copy of the four shared strips.
    assert result.internal_area_m2 == pytest.approx((200 + 4 * sunk_mm) * CM2, rel=AREA_RTOL)
    assert result.modulus_m == pytest.approx(18.75 * MM, rel=1e-6)


@pytest.mark.parametrize("single_precision", [False, True])
@pytest.mark.parametrize("seed", range(4))
def test_flush_plates_in_a_row_count_every_copy_once_in_any_orientation(
    seed: int, single_precision: bool
) -> None:
    # Twelve plates, each 23.7 mm long and 20 mm after the one before, flush on four sides.
    boxes = [((20.0 * k, 0.0, 0.0), (20.0 * k + 23.7, 30.0, 9.0)) for k in range(12)]
    parts = [trimesh.creation.box(bounds=np.array(box) * MM) for box in boxes]
    turn = trimesh.transformations.random_rotation_matrix(np.random.default_rng(seed).random(3))
    vertices = np.concatenate([part.vertices for part in parts]) @ turn[:3, :3].T
    if single_precision:  # as in an STL file in millimeters
        vertices = (vertices / MM).astype(np.float32).astype(np.float64) * MM
    faces = np.concatenate([part.faces + 8 * k for k, part in enumerate(parts)])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    result = casting_modulus(generate_voxel_grid(mesh, 3.1 * MM).grid, mesh)

    length, width, height = 243.7, 30.0, 9.0
    exact_mm2 = 2 * (length * width + length * height + width * height)
    rtol = 1e-6 if single_precision else AREA_RTOL
    assert result.cooling_area_m2 == pytest.approx(exact_mm2 * MM**2, rel=rtol)


def _prism(corners_mm: list[tuple[float, float]], z_mm: tuple[float, float]) -> trimesh.Trimesh:
    """A prism on a convex polygon that is given counterclockwise."""
    count = len(corners_mm)
    vertices = [(x, y, z) for z in z_mm for x, y in corners_mm]
    faces = [(0, k + 1, k) for k in range(1, count - 1)]
    faces += [(count, count + k, count + k + 1) for k in range(1, count - 1)]
    for k in range(count):
        after = (k + 1) % count
        faces += [(k, after, count + after), (k, count + after, count + k)]
    return trimesh.Trimesh(np.array(vertices) * MM, faces, process=False)


@pytest.mark.parametrize("void", [False, True])
@pytest.mark.parametrize("spacing_mm", [3.0, 7.0])
def test_flush_tops_that_overlap_at_an_angle_count_once(spacing_mm: float, void: bool) -> None:
    # A square and the same square turned by 45 degrees about its center, as bodies or as voids.
    # Their tops and bottoms overlap in an octagon.
    reach = 30.0 * math.sqrt(2.0)
    square = [(-30.0, -30.0), (30.0, -30.0), (30.0, 30.0), (-30.0, 30.0)]
    diamond = [(reach, 0.0), (0.0, reach), (-reach, 0.0), (0.0, -reach)]
    parts = [_prism(square, (0.0, 20.0)), _prism(diamond, (0.0, 20.0))]
    if void:
        for part in parts:
            part.invert()
        block = np.array([[-50.0, -50.0, -20.0], [50.0, 50.0, 40.0]])
        parts.insert(0, trimesh.creation.box(bounds=block * MM))
    mesh = joined_surface(np.concatenate([np.asarray(part.triangles) for part in parts]))
    assert mesh is not None
    result = casting_modulus(generate_voxel_grid(mesh[0], spacing_mm * MM).grid, mesh[0])

    # The star: the square and four corners of the diamond, right triangles of height reach - 30.
    height = reach - 30.0
    star_mm2 = 60.0**2 + 4.0 * height**2
    outline_mm = 4.0 * (60.0 - 2.0 * height) + 8.0 * height * math.sqrt(2.0)
    exact_mm2 = 2.0 * star_mm2 + 20.0 * outline_mm
    if void:
        exact_mm2 += 2.0 * 100.0**2 + 4.0 * 100.0 * 60.0
    assert result.cooling_area_m2 == pytest.approx(exact_mm2 * MM**2, rel=AREA_RTOL)


def test_two_nearly_equal_spheres_count_once() -> None:
    # Shifted by six contact tolerances. The narrow strips where the facets of the two do not
    # cover each other lie on the facet beside.
    ball = trimesh.creation.icosphere(subdivisions=5, radius=50.0 * MM)
    shift = np.array([1e-6, 0.0, 0.0])
    vertices = np.concatenate([ball.vertices, ball.vertices + shift])
    faces = np.concatenate([ball.faces, ball.faces + len(ball.vertices)])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    result = casting_modulus(generate_voxel_grid(mesh, 7.0 * MM).grid, mesh)

    # The shift adds half a great circle times itself: 1e-5 of the area.
    assert result.cooling_area_m2 == pytest.approx(float(ball.area) * (1.0 + 1e-5), rel=1e-5)


def test_flush_faces_side_by_side_are_not_shared() -> None:
    # Two plates side by side have coplanar top, bottom and side faces that meet only at an
    # edge: nothing of them is a second copy, so the cooling area is that of the whole plate.
    split = _modulus(
        _mesh(((0.0, 0.0, 0.0), (100.0, 100.0, 20.0)), ((100.0, 0.0, 0.0), (200.0, 100.0, 20.0)))
    )

    assert split.cooling_area_m2 == pytest.approx(
        2 * (200 * 100 + 200 * 20 + 100 * 20) * MM**2, rel=AREA_RTOL
    )


@pytest.mark.parametrize("chunk", [7, 97])
def test_the_shared_strip_is_the_same_in_any_blocks(
    monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    mesh = _mesh(CASTING, FLUSH_RISER)
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    expected = attribute_surface(grid, grid.mask, mesh.triangles_m)
    monkeypatch.setattr(attribution_module, "_CHUNK", chunk)

    assert attribute_surface(grid, grid.mask, mesh.triangles_m) == expected


def _fanned_box(
    box_mm: tuple[tuple[float, float, float], tuple[float, float, float]], points_per_edge: int
) -> trimesh.Trimesh:
    """A box whose faces are fans from their centers to ``points_per_edge`` points on every
    edge: long, narrow triangles, as a CAD export of a fine tessellation can give."""
    bounds = np.array(box_mm) * MM
    index: dict[tuple[float, ...], int] = {}

    def vertex(point: np.ndarray) -> int:
        return index.setdefault(tuple(point), len(index))

    faces = []
    for axis in range(3):
        u, v = (k for k in range(3) if k != axis)
        for side in (0, 1):
            corners = []
            for cu, cv in ((0, 0), (1, 0), (1, 1), (0, 1)):
                corner = np.empty(3)
                corner[[axis, u, v]] = bounds[side, axis], bounds[cu, u], bounds[cv, v]
                corners.append(corner)
            ring = []
            for k in range(4):
                start, stop = corners[k], corners[(k + 1) % 4]
                # The same points on an edge for both faces that share it.
                low, high = sorted((tuple(start), tuple(stop)))
                steps = np.linspace(np.array(low), np.array(high), points_per_edge + 1)
                ring += list(steps if low == tuple(start) else steps[::-1])[:-1]
            center = vertex(np.mean(corners, axis=0))
            ids = [vertex(point) for point in ring]
            fan = [(center, a, b) for a, b in zip(ids, ids[1:] + ids[:1], strict=True)]
            # The ring runs about the face normal: outwards on the far side, or flip it.
            normal = np.cross(corners[1] - corners[0], corners[2] - corners[0])
            outward = (normal[axis] > 0) == (side == 1)
            faces += fan if outward else [face[::-1] for face in fan]
    part = trimesh.Trimesh(np.array(list(index)), np.array(faces), process=False)
    assert part.is_watertight
    assert part.volume > 0
    return part


def test_flush_faces_of_narrow_triangles_far_from_the_origin_count_once() -> None:
    # Found in review of the fix: the coplanar triangles were paired only when all three
    # corners of one lay within 1e-7 m of the plane of the other. Rounding the corners to
    # single precision tilts the normal of a narrow triangle, and over the length of a long
    # triangle the tilt exceeds that, so the coinciding sides of the all-flush riser were
    # partly counted twice: A = 820 cm2 instead of 800 cm2, without a warning. The bodies
    # are turned about z, so the lines z = 50 and 100 mm where the copies begin and end stay
    # on voxel borders, and moved 300 mm from the origin.
    angle = 0.4
    turn = np.array(
        [[np.cos(angle), -np.sin(angle), 0.0], [np.sin(angle), np.cos(angle), 0.0], [0, 0, 1]]
    )
    parts = []
    for box in (CASTING, ((0.0, 0.0, 50.0), (100.0, 100.0, 150.0))):
        # An odd number of points per edge: no corner of one body lies on the other.
        part = _fanned_box(box, 25)
        moved = part.vertices @ turn.T + np.array([300 * MM, 300 * MM, 0.0])
        parts.append(trimesh.Trimesh(moved.astype(np.float32), part.faces, process=False))
    mesh, _ = separate_touching_bodies(_joined(parts))
    grid = generate_voxel_grid(mesh, SPACING_M).grid
    result = casting_modulus(grid, mesh.triangles_m)

    assert abs(result.cooling_area_m2 - 800 * CM2) <= STRIP_BOUND_M2
    assert result.cooling_area_m2 + result.internal_area_m2 == pytest.approx(
        result.surface_area_m2, rel=AREA_RTOL
    )
