"""Tests of the surface of the union of the bodies of a mesh (fictitious solids only)."""

from __future__ import annotations

import math

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry import material_surface as module
from mrfoundry.geometry.material_surface import MaterialSurface, material_surface
from mrfoundry.geometry.shells import Shell, ShellRole, ShellStructure, find_shells

type Point = tuple[float, float, float]


def _box(lo: Point, hi: Point) -> trimesh.Trimesh:
    return t0.boxes_union_mesh([(lo, hi)])


def _bodies(*solids: trimesh.Trimesh) -> SurfaceMesh:
    """One mesh of separate closed bodies; their vertices are not merged with each other."""
    offsets = np.cumsum([0, *(len(s.vertices) for s in solids[:-1])])
    return SurfaceMesh.from_arrays(
        np.concatenate([s.vertices for s in solids]),
        np.concatenate([s.faces + o for s, o in zip(solids, offsets, strict=True)]),
        merge_vertices=False,
    )


def _rotated(mesh: SurfaceMesh, seed: int) -> SurfaceMesh:
    rng = np.random.default_rng(seed)
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    if np.linalg.det(q) < 0.0:
        q[:, 0] = -q[:, 0]
    return SurfaceMesh.from_arrays(
        mesh.vertices_m @ q.T + rng.uniform(-0.3, 0.3, 3), mesh.faces, merge_vertices=False
    )


def _areas(triangles: NDArray[np.float64]) -> NDArray[np.float64]:
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    areas: NDArray[np.float64] = 0.5 * np.linalg.norm(cross, axis=1)
    return areas


def _area(surface: MaterialSurface) -> float:
    return float(_areas(surface.triangles_m).sum())


CUBE = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))


def test_one_shell_is_returned_as_it_is() -> None:
    mesh = _bodies(CUBE)
    surface = material_surface(mesh)
    np.testing.assert_array_equal(surface.triangles_m, mesh.triangles_m)
    np.testing.assert_array_equal(surface.face_index, np.arange(len(mesh.faces)))
    assert (surface.cut_faces, surface.internal_faces) == (0, 0)
    assert not surface.triangles_m.flags.writeable
    assert not surface.face_index.flags.writeable


def test_separate_bodies_and_a_void_keep_every_triangle() -> None:
    far = _box((0.2, 0.0, 0.0), (0.3, 0.1, 0.1))
    void = _box((0.03, 0.03, 0.03), (0.06, 0.06, 0.06))
    void.invert()
    mesh = _bodies(CUBE, far, void)
    surface = material_surface(mesh)
    np.testing.assert_array_equal(surface.triangles_m, mesh.triangles_m)


@pytest.mark.parametrize("seed", [None, 1, 2, 3])
def test_a_riser_standing_on_a_cube(seed: int | None) -> None:
    """The contact patch goes from both bodies; the rest of the cube's top stays."""
    mesh = _bodies(CUBE, _box((0.03, 0.02, 0.1), (0.07, 0.08, 0.16)))
    mesh = mesh if seed is None else _rotated(mesh, seed)
    surface = material_surface(mesh)
    patch = 0.04 * 0.06
    assert _area(surface) == pytest.approx(6 * 0.01 + 2 * 0.1 * 0.06 + 2 * patch - 2 * patch)
    assert surface.cut_faces == 2  # both triangles of the cube's top
    assert surface.internal_faces == 2  # both triangles of the riser's foot


@pytest.mark.parametrize("scale", [0.01, 50.0])
@pytest.mark.parametrize("riser_first", [False, True])
@pytest.mark.parametrize(("gap", "touches"), [(0.9, True), (1.1, False)])
def test_a_gap_at_the_contact_tolerance(
    gap: float, touches: bool, riser_first: bool, scale: float
) -> None:
    """The tolerance is 1e-6 of the diagonal, for a casting of 2 mm as for one of 11 m."""
    gap_m = gap * 1e-6 * math.hypot(0.1, 0.1, 0.16)
    solids = [CUBE.copy(), _box((0.03, 0.02, 0.1), (0.07, 0.08, 0.16))]
    solids[1].apply_translation((0.0, 0.0, gap_m))
    mesh = _bodies(*(solids[::-1] if riser_first else solids))
    surface = material_surface(
        SurfaceMesh.from_arrays(scale * mesh.vertices_m, mesh.faces, merge_vertices=False)
    )
    # The cube and the four sides and the top of the riser; the patch and the riser's foot (24
    # cm2 each) count only when the bodies do not touch.
    whole = 6 * 0.01 + 2 * 0.1 * 0.06 + 2 * 0.0024
    assert _area(surface) / scale**2 == pytest.approx(whole - (2 * 0.0024 if touches else 0.0))
    assert (surface.cut_faces, surface.internal_faces) == ((2, 2) if touches else (0, 0))


def test_a_contact_far_from_the_origin() -> None:
    """At 4 km from the origin the coordinates are rounded to 5e-13 m."""
    mesh = _rotated(_bodies(CUBE, _box((0.03, 0.02, 0.1), (0.07, 0.08, 0.16))), 4)
    away = SurfaceMesh.from_arrays(mesh.vertices_m + 4000.0, mesh.faces, merge_vertices=False)
    surface = material_surface(away)
    assert _area(surface) == pytest.approx(6 * 0.01 + 2 * 0.1 * 0.06, rel=1e-8)
    assert (surface.cut_faces, surface.internal_faces) == (2, 2)


@pytest.mark.parametrize("seed", [None, 1, 2, 3])
def test_two_bodies_that_share_a_whole_face(seed: int | None) -> None:
    mesh = _bodies(CUBE, _box((0.0, 0.0, 0.1), (0.1, 0.1, 0.15)))
    mesh = mesh if seed is None else _rotated(mesh, seed)
    surface = material_surface(mesh)
    assert _area(surface) == pytest.approx(0.08)
    assert (surface.cut_faces, surface.internal_faces) == (0, 4)


@pytest.mark.parametrize("seed", [None, 1, 2, 3])
def test_two_crossing_bars(seed: int | None) -> None:
    """Neither bar has a corner inside the other: only the crossing of the faces shows it."""
    a = _box((-0.1, -0.01, -0.01), (0.1, 0.01, 0.01))
    b = _box((-0.013, -0.1, -0.005), (0.013, 0.1, 0.005))
    mesh = _bodies(a, b)
    mesh = mesh if seed is None else _rotated(mesh, seed)
    surface = material_surface(mesh)
    bar_a = 2 * (0.2 * 0.02 * 2 + 0.02 * 0.02)
    bar_b = 2 * (0.2 * 0.026 + 0.2 * 0.01 + 0.026 * 0.01)
    hidden = 2 * 0.026 * 0.01 + 2 * 0.02 * (0.026 + 0.01)
    assert _area(surface) == pytest.approx(bar_a + bar_b - hidden, rel=1e-9)


def test_a_body_inside_another_disappears() -> None:
    mesh = _bodies(CUBE, _box((0.02, 0.02, 0.02), (0.05, 0.05, 0.05)))
    surface = material_surface(mesh)
    assert _area(surface) == pytest.approx(0.06)
    assert surface.face_index.max() < len(CUBE.faces)


def test_a_shell_that_crosses_itself_is_cut_along_its_own_surface() -> None:
    """Two overlapping boxes taken as one shell (issue #2461). A small box in the metal stands
    in the corner of the second box: such a shared edge is where the crossing is looked for."""
    overlapping = [
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        ((0.06, 0.05, 0.03), (0.17, 0.12, 0.08)),
    ]
    inner = _box((0.06, 0.05, 0.03), (0.08, 0.07, 0.08))
    mesh = _bodies(*(_box(*box) for box in overlapping), inner)
    apart = find_shells(mesh)
    one = Shell(np.arange(24), sum(s.volume_m3 for s in apart.shells[:2]), ShellRole.BODY)
    structure = ShellStructure((one, apart.shells[2]), np.repeat([0, 1], [24, 12]), oriented=True)
    # The common box of 40 x 50 x 50 mm shows its faces x = 0.06, y = 0.05, z = 0.03 and
    # z = 0.08 inside the first box, and x = 0.1 and y = 0.1 inside the second one.
    first = 6 * 0.01 - 0.05 * 0.05 - 0.04 * 0.05
    second = 2 * (0.11 * 0.07 + 0.11 * 0.05 + 0.07 * 0.05)
    second -= 0.05 * 0.05 + 0.04 * 0.05 + 2 * 0.04 * 0.05
    for surface in (material_surface(mesh), material_surface(mesh, structure)):
        assert _area(surface) == pytest.approx(first + second, rel=1e-9)


def test_a_void_that_fills_its_body_leaves_the_surface_as_it_is() -> None:
    """There is no metal, so no triangle bounds it. An empty surface has no nearest point."""
    void = CUBE.copy()
    void.invert()
    mesh = _bodies(CUBE, void)
    np.testing.assert_array_equal(material_surface(mesh).triangles_m, mesh.triangles_m)


CONTACT_M = 1e-6


@pytest.mark.parametrize("turn", range(3))
@pytest.mark.parametrize(
    ("corners", "ends"),
    [
        # Two sides cross the plane z = 0, at 1/4 and 1/2 of their length.
        (((0, 0, -1), (4, 0, 3), (0, 6, 1)), [((1, 0, 0), (0, 3, 0))]),
        # One corner lies on the plane, and the side opposite to it crosses at 1/4.
        (((0, 5, 0), (0, 0, -1), (4, 0, 3)), [((0, 5, 0), (1, 0, 0))]),
        # A side within the contact tolerance of the plane is moved onto it.
        (((0, 0, 5e-7), (3, 0, 5e-7), (1, 2, 4)), [((0, 0, 0), (3, 0, 0))]),
        # Only one end within the tolerance, and wholly above, below or in the plane.
        (((0, 0, 5e-7), (3, 0, 2e-6), (1, 2, 4)), []),
        (((0, 0, 1), (3, 0, 2), (1, 2, 4)), []),
        (((0, 0, -1), (3, 0, -2), (1, 2, -4)), []),
        (((0, 0, 5e-7), (3, 0, -5e-7), (1, 2, 5e-7)), []),
    ],
    ids=["through", "corner-on-it", "side-on-it", "near-corner", "above", "below", "in-it"],
)
def test_the_segment_a_triangle_leaves_in_a_plane(
    corners: tuple[Point, ...], ends: list[tuple[Point, Point]], turn: int
) -> None:
    # The plane is tilted: z of the table is the distance from it.
    q, _ = np.linalg.qr(np.random.default_rng(8).normal(size=(3, 3)))
    shift = np.array([0.3, -0.2, 0.5])
    other = np.roll(np.array(corners, dtype=np.float64), turn, axis=0) @ q.T + shift
    # A second pair far above its plane comes first, so the row is 1.
    others = np.stack([other + 50.0 * q[:, 2], other])
    origin = np.stack([np.array([7.0, 8.0, 0.0]) @ q.T + shift] * 2)
    normal = np.stack([q[:, 2]] * 2)
    segments, row = module._segments_in_plane(origin, normal, others, CONTACT_M, 1e-12)
    assert row.tolist() == [1] * len(ends)
    flat = (segments - shift) @ q
    for (a, b), found in zip(ends, flat, strict=True):
        either_way = min(np.abs(found - (a, b)).max(), np.abs(found - (b, a)).max())
        assert either_way < 1e-12


def test_segments_are_clipped_to_a_convex_piece() -> None:
    # The rectangle 0..4 x 0..2, counterclockwise.
    rectangle = np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 2.0], [0.0, 2.0]])
    segments = np.array(
        [
            [[-1.0, 1.0], [5.0, 1.0]],  # through the short sides
            [[1.0, 1.0], [3.0, 5.0]],  # out through the top at x = 1.5
            [[5.0, -1.0], [2.0, 2.0]],  # in through the corner (4, 0), up to the top
            [[1.0, 0.5], [2.0, 1.5]],  # inside
            [[-1.0, 0.5], [0.5, -1.0]],  # past the corner at the origin
            [[0.0, 2.0], [4.0, 2.0]],  # along the top
            [[5.0, 0.0], [6.0, 2.0]],  # outside
        ]
    )
    np.testing.assert_allclose(
        module._clip_to_convex(segments, rectangle, 1e-9),
        [
            [[0.0, 1.0], [4.0, 1.0]],
            [[1.0, 1.0], [1.5, 2.0]],
            [[4.0, 0.0], [2.0, 2.0]],
            [[1.0, 0.5], [2.0, 1.5]],
        ],
        atol=1e-12,
    )


def test_flush_faces_of_overlapping_bodies_stay_twice() -> None:
    """The four sides of the riser coincide with those of the cube where they overlap."""
    mesh = _bodies(CUBE, _box((0.0, 0.0, 0.05), (0.1, 0.1, 0.15)))
    surface = material_surface(mesh)
    assert _area(surface) == pytest.approx(0.08 + 4 * 0.1 * 0.05)


@pytest.mark.parametrize("sections", [7, 64, 257])
def test_a_round_riser_on_a_block(sections: int) -> None:
    riser = trimesh.creation.cylinder(radius=0.02, height=0.05, sections=sections)
    riser.apply_translation((0.043, 0.051, 0.125))
    mesh = _bodies(CUBE, riser)
    surface = material_surface(mesh)
    foot = 0.5 * sections * 0.02**2 * math.sin(2.0 * math.pi / sections)
    assert _area(surface) == pytest.approx(0.06 + riser.area - 2 * foot, rel=1e-9)
    assert surface.cut_faces == 2


@pytest.mark.parametrize("seed", range(6))
def test_random_overlapping_boxes_give_the_surface_of_their_union(seed: int) -> None:
    """Against the exact union of axis-aligned boxes, before and after a rotation.

    Every kept triangle lies on the union's surface, and the areas are equal, so nothing of
    that surface is missing (random boxes have no coinciding faces).
    """
    rng = np.random.default_rng([1067, seed])
    boxes: list[tuple[Point, Point]] = []
    for _ in range(4):
        center = rng.uniform(-0.03, 0.03, 3)
        half = rng.uniform(0.01, 0.05, 3)
        lo, hi = center - half, center + half
        boxes.append(((lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])))
    mesh = _bodies(*(_box(lo, hi) for lo, hi in boxes))
    union = t0.boxes_union_mesh(boxes)
    surface = material_surface(mesh)
    assert _area(surface) == pytest.approx(union.area, rel=1e-9)
    assert _area(material_surface(_rotated(mesh, seed))) == pytest.approx(union.area, rel=1e-9)
    # No kept triangle reaches into a box: its centroid is in none of them.
    centers = surface.triangles_m.mean(axis=1)
    for lo_corner, hi_corner in boxes:
        depth = np.minimum(centers - lo_corner, hi_corner - centers).min(axis=1)
        assert depth.max() <= 1e-12


def test_pieces_lie_in_their_triangle_and_the_rows_are_sorted() -> None:
    mesh = _rotated(_bodies(CUBE, _box((0.05, 0.05, 0.05), (0.15, 0.13, 0.17))), 5)
    surface = material_surface(mesh)
    assert surface.cut_faces > 0
    assert np.all(np.diff(surface.face_index) >= 0)
    parent = mesh.triangles_m[surface.face_index]
    normal = np.cross(parent[:, 1] - parent[:, 0], parent[:, 2] - parent[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    height = np.einsum("nkj,nj->nk", surface.triangles_m - parent[:, :1], normal)
    assert np.abs(height).max() < 1e-15
    # The pieces keep the orientation of their triangle.
    piece = surface.triangles_m
    cross = np.cross(piece[:, 1] - piece[:, 0], piece[:, 2] - piece[:, 0])
    assert np.all(np.einsum("nj,nj->n", cross, normal) > 0.0)


def test_a_mesh_without_consistent_orientation_is_returned_as_it_is() -> None:
    mesh = _bodies(CUBE, _box((0.05, 0.05, 0.05), (0.15, 0.13, 0.17)))
    faces = np.array(mesh.faces)
    faces[0] = faces[0, ::-1]
    mixed = SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)
    surface = material_surface(mixed)
    np.testing.assert_array_equal(surface.triangles_m, mixed.triangles_m)


def test_float32_coordinates_keep_the_contact() -> None:
    """Two bodies in contact stay in contact after an STL round trip in an oblique position."""
    mesh = _rotated(_bodies(CUBE, _box((0.03, 0.02, 0.1), (0.07, 0.08, 0.16))), 7)
    rounded = SurfaceMesh.from_arrays(
        mesh.vertices_m.astype(np.float32), mesh.faces, merge_vertices=False
    )
    assert _area(material_surface(rounded)) == pytest.approx(0.072, rel=1e-5)


@pytest.mark.parametrize("seed", range(12))
def test_float32_coordinates_leave_no_sliver_where_three_bodies_meet(seed: int) -> None:
    """A body inside the block that ends flush under the riser: its sides end in the rounding gap
    between block and riser, and no strip of them may stay as a surface inside the metal."""
    block = _box((0.0, 0.0, 0.0), (0.1, 0.1, 0.05))
    riser = _box((0.02, 0.02, 0.05), (0.08, 0.08, 0.12))
    inner = _box((0.04, 0.04, 0.0), (0.06, 0.06, 0.05))
    mesh = _rotated(_bodies(block, riser, inner), seed)
    # The corners of the inner body's top, where the wrong strips were.
    inner_top = mesh.vertices_m[-len(inner.vertices) :][inner.vertices[:, 2] > 0.04]
    rounded = SurfaceMesh.from_arrays(
        mesh.vertices_m.astype(np.float32), mesh.faces, merge_vertices=False
    )
    surface = material_surface(rounded)
    kept = surface.triangles_m.reshape(-1, 3)
    distance = np.linalg.norm(kept[:, None, :] - inner_top[None, :, :], axis=2)
    assert distance.min() > 0.019  # the outline of the riser's foot is 20 mm away
    assert _area(surface) == pytest.approx(_area(material_surface(mesh)), rel=1e-5)


def test_the_given_shell_structure_is_used() -> None:
    mesh = _bodies(CUBE, _box((0.03, 0.02, 0.1), (0.07, 0.08, 0.16)))
    given = material_surface(mesh, find_shells(mesh))
    np.testing.assert_array_equal(given.triangles_m, material_surface(mesh).triangles_m)
