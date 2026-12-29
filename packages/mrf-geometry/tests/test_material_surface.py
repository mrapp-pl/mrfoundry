"""Tests of the surface of the union of the bodies of a mesh (fictitious solids only)."""

from __future__ import annotations

import gc
import math
import pickle
import weakref
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.material_surface import (
    MaterialSurface,
    _clip_to_convex,
    _half_segments,
    _halves,
    _split_few,
    material_surface,
)
from mrfoundry.geometry.shells import find_shells

type Point = tuple[float, float, float]

SPLIT_TOLERANCE = 1e-9
ROUNDING = 1e-12
"""Largest difference from the array version, whose last digits depend on the processor, for a
triangle of size 1. A numerical tolerance, not a physical constant."""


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


def test_flush_faces_of_overlapping_bodies_stay_twice() -> None:
    """The four sides of the riser coincide with those of the cube where they overlap."""
    mesh = _bodies(CUBE, _box((0.0, 0.0, 0.05), (0.1, 0.1, 0.15)))
    surface = material_surface(mesh)
    assert _area(surface) == pytest.approx(0.08 + 4 * 0.1 * 0.05)


@pytest.mark.parametrize("seed", [None, 1, 2])
def test_cut_at_copies_cuts_flush_faces_where_the_overlap_ends(seed: int | None) -> None:
    sunk = 0.023
    mesh = _bodies(CUBE, _box((0.0, 0.0, 0.1 - sunk), (0.1, 0.1, 0.15)))
    if seed is not None:
        mesh = _rotated(mesh, seed)
    surface = material_surface(mesh)
    triangles, face = surface.cut_at_copies()

    # Only the sides of the two bodies, two triangles each, hold a part of a copy.
    assert set(surface.piece_face_index.tolist()) <= set(surface.face_index.tolist())
    assert len(set(surface.piece_face_index.tolist())) == 16
    assert np.all(np.diff(face) >= 0)
    assert _areas(triangles).sum() == pytest.approx(_area(surface), rel=1e-12)
    np.testing.assert_allclose(
        np.bincount(face, _areas(triangles), minlength=len(mesh.faces)),
        np.bincount(surface.face_index, _areas(surface.triangles_m), minlength=len(mesh.faces)),
        atol=1e-15,
    )
    if seed is None:
        # No triangle reaches across an end of the overlap.
        for level in (0.1 - sunk, 0.1):
            height = triangles[:, :, 2] - level
            assert not np.any((height.min(axis=1) < -1e-12) & (height.max(axis=1) > 1e-12))
    # The surface for the distances is not cut there.
    assert len(surface.triangles_m) == len(np.unique(surface.face_index)) == 24 - 4
    np.testing.assert_array_equal(mesh.triangles_m[surface.face_index], surface.triangles_m)


def test_cut_at_copies_changes_nothing_without_flush_faces() -> None:
    for riser in (
        _box((0.03, 0.03, 0.08), (0.07, 0.07, 0.15)),  # reaches into the top
        _box((0.0, 0.0, 0.1), (0.1, 0.1, 0.15)),  # stands on it
    ):
        surface = material_surface(_bodies(CUBE, riser))
        assert surface.cut_at_copies() == (surface.triangles_m, surface.face_index)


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


def test_a_mesh_is_cut_once_and_the_result_lives_as_long_as_the_mesh() -> None:
    mesh = _bodies(CUBE, _box((0.05, 0.05, 0.05), (0.15, 0.15, 0.15)))
    first = material_surface(mesh)
    assert first.cut_faces > 0
    assert material_surface(mesh) is first
    assert material_surface(mesh, find_shells(mesh)) is first

    # Another mesh with the same numbers has its own result.
    other = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces, merge_vertices=False)
    again = material_surface(other)
    assert again is not first
    np.testing.assert_array_equal(again.triangles_m, first.triangles_m)
    np.testing.assert_array_equal(again.face_index, first.face_index)

    kept = weakref.ref(first)
    del first, mesh
    gc.collect()
    assert kept() is None


def test_bodies_apart_are_whole_every_time() -> None:
    mesh = _bodies(CUBE, _box((0.2, 0.0, 0.0), (0.3, 0.1, 0.1)))
    for _ in range(2):
        surface = material_surface(mesh)
        np.testing.assert_array_equal(surface.triangles_m, mesh.triangles_m)
        assert (surface.cut_faces, surface.internal_faces) == (0, 0)


def test_the_kept_result_cannot_go_stale_and_is_not_stored_with_the_mesh() -> None:
    vertices = np.array(_bodies(CUBE, _box((0.05, 0.05, 0.05), (0.15, 0.15, 0.15))).vertices_m)
    faces = np.concatenate([CUBE.faces, CUBE.faces + 8])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    size = len(pickle.dumps(mesh))
    first = material_surface(mesh)
    assert first.cut_faces > 0
    assert len(pickle.dumps(mesh)) == size

    # The arrays the mesh was made from can change; the mesh and the result cannot.
    before = np.array(mesh.vertices_m)
    vertices += 1.0
    faces[:] = 0
    np.testing.assert_array_equal(mesh.vertices_m, before)
    for array in (mesh.vertices_m, mesh.faces, first.triangles_m, first.face_index):
        with pytest.raises(ValueError, match="read-only"):
            array[0] = 0


def test_two_threads_that_ask_at_once_get_the_same_surface() -> None:
    mesh = _bodies(CUBE, _box((0.05, 0.05, 0.05), (0.15, 0.15, 0.15)))
    with ThreadPoolExecutor(8) as pool:
        surfaces = list(pool.map(lambda _: material_surface(mesh), range(32)))
    for surface in surfaces:
        np.testing.assert_array_equal(surface.triangles_m, surfaces[0].triangles_m)
        np.testing.assert_array_equal(surface.face_index, surfaces[0].face_index)


def _split_with_arrays(
    polygon: NDArray[np.float64], inside: NDArray[np.float64], tolerance_m: float
) -> list[NDArray[np.float64]]:
    """The array version of ``_split_few``, which it replaced for pieces with few segments."""
    done: list[NDArray[np.float64]] = []
    todo = [(polygon, inside)]
    while todo:
        polygon, inside = todo.pop()
        while len(inside):
            start, end = inside[0]
            along = (end - start) / np.linalg.norm(end - start)
            across = np.array([-along[1], along[0]])
            rest = inside[1:]
            halves = _halves(
                polygon,
                rest,
                (polygon[:, :2] - start) @ across,
                (rest - start) @ across,
                tolerance_m,
            )
            if halves:
                todo.extend(halves)
                break
            inside = rest
        else:
            done.append(polygon[:, 2:])
    return done


def _distinct_corners(piece: NDArray[np.float64]) -> NDArray[np.float64]:
    """The corners without those that repeat the one before.

    Where a cut goes through a corner, the last digits decide if the corner comes once or twice.
    """
    step = np.linalg.norm(piece - np.roll(piece, 1, axis=0), axis=1)
    return piece[step > SPLIT_TOLERANCE]


@pytest.mark.parametrize("seed", range(40))
def test_splitting_with_plain_numbers_gives_the_pieces_of_the_array_version(seed: int) -> None:
    rng = np.random.default_rng(seed)
    count = int(rng.integers(0, 17))
    triangle = np.array([[0.0, 0.0], [1.0, 0.0], [rng.uniform(-0.5, 1.5), rng.uniform(0.1, 1.0)]])
    segments = rng.uniform(-0.3, 1.3, (count, 2, 2))
    if count > 4:
        segments[1] = segments[0][::-1]  # the same line again
        segments[2, 0] = triangle[0]  # through a corner
        segments[3] = triangle[:2]  # along a side
    clipped = _clip_to_convex(segments, triangle, SPLIT_TOLERANCE)
    expected_clipped = segments
    for k in range(3):
        edge = triangle[k] - triangle[k - 1]
        inward = np.array([-edge[1], edge[0]]) / np.linalg.norm(edge)
        expected_clipped = _half_segments(
            expected_clipped, (expected_clipped - triangle[k - 1]) @ inward, SPLIT_TOLERANCE
        )
    assert clipped.shape == expected_clipped.shape
    np.testing.assert_allclose(clipped, expected_clipped, rtol=0.0, atol=ROUNDING)
    # Any values can be carried along as the position in space.
    corners = np.hstack([triangle, rng.normal(size=(3, 3))])
    pieces = _split_few(corners.tolist(), clipped.tolist(), SPLIT_TOLERANCE)
    expected = _split_with_arrays(corners, clipped, SPLIT_TOLERANCE)
    assert len(pieces) == len(expected)
    for piece, other in zip(pieces, expected, strict=True):
        points, other_points = _distinct_corners(piece), _distinct_corners(other)
        assert points.shape == other_points.shape
        np.testing.assert_allclose(points, other_points, rtol=0.0, atol=10 * ROUNDING)


def test_two_corners_on_one_point_leave_no_segment() -> None:
    # A needle with corners about one rounding step apart: they can fall on one point of its plane.
    needle = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 0.0]])
    clipped = _clip_to_convex(np.array([[[0.2, -0.1], [0.8, 0.1]]]), needle, SPLIT_TOLERANCE)
    assert clipped.shape == (0, 2, 2)


def test_segments_within_the_tolerance_of_a_border_do_not_split() -> None:
    triangle = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    corners = np.hstack([triangle, np.zeros((3, 3))]).tolist()
    near, apart = 0.5 * SPLIT_TOLERANCE, 5.0 * SPLIT_TOLERANCE

    def pieces(segment: list[list[float]]) -> int:
        return len(_split_few(corners, [segment], SPLIT_TOLERANCE))

    assert pieces([[0.2, near], [0.8, near]]) == 1
    assert pieces([[0.8, near], [0.2, near]]) == 1
    assert pieces([[0.2, apart], [0.8, apart]]) == 2

    def clipped(segment: list[list[float]]) -> int:
        return len(_clip_to_convex(np.array([segment]), triangle, SPLIT_TOLERANCE))

    assert clipped([[0.2, near], [0.8, near]]) == 0
    assert clipped([[0.2, apart], [0.8, apart]]) == 1
    assert clipped([[0.3, 0.3], [0.3 + near, 0.3]]) == 0  # nothing but a point
    assert clipped([[0.3, 0.3], [0.3 + apart, 0.3]]) == 1
