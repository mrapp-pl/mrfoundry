"""Tests of the clean-up after the vertex merge: collapsed triangles and touching bodies.

Issue #242, findings 1 and 3: separate bodies that share corners, edges or faces were
reported as not watertight, and collapsed STL facets made a closed surface look open.
"""

from dataclasses import replace

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import ImportWarningCode, SurfaceMesh, check_surface_mesh
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.shells import ShellRole, find_shells, overlapping_shells

Part = tuple[np.ndarray, np.ndarray]


def _box(lo_m: ArrayLike, hi_m: ArrayLike) -> Part:
    box = trimesh.creation.box(bounds=np.array([lo_m, hi_m], dtype=np.float64))
    return np.asarray(box.vertices), np.asarray(box.faces)


def _mirrored_in_z(part: Part, z_m: float) -> Part:
    """The part mirrored in the plane ``z = z_m``, with its triangles turned outwards again."""
    vertices, faces = part
    mirrored = vertices.copy()
    mirrored[:, 2] = 2.0 * z_m - mirrored[:, 2]
    return mirrored, faces[:, ::-1]


def _mesh(*parts: Part, rotation: np.ndarray | None = None) -> SurfaceMesh:
    """All parts in one surface, with equal vertices merged across the parts."""
    vertices, faces, offset = [], [], 0
    for part_vertices, part_faces in parts:
        vertices.append(part_vertices)
        faces.append(part_faces + offset)
        offset += len(part_vertices)
    stacked = np.vstack(vertices)
    if rotation is not None:
        stacked = stacked @ rotation.T
    return SurfaceMesh.from_arrays(stacked, np.vstack(faces))


def _volume_m3(part: Part) -> float:
    return float(trimesh.Trimesh(*part, process=False).volume)


CASTING = _box([0.0, 0.0, 0.0], [0.1, 0.1, 0.1])
RISER_SAME_FOOTPRINT = _box([0.0, 0.0, 0.1], [0.1, 0.1, 0.15])
_CYLINDER = trimesh.creation.cylinder(radius=0.03, height=0.1, sections=32)
_SLEEVE = trimesh.creation.annulus(r_min=0.03, r_max=0.04, height=0.1, sections=32)

TOUCHING = {
    # Casting with a riser of the same footprint on its top face (the riser's bottom face
    # is triangulated differently from the casting's top face: only the rim is shared).
    "same-footprint-riser": (CASTING, RISER_SAME_FOOTPRINT),
    # The same, with the shared face triangulated alike, so its diagonal is shared too.
    "same-footprint-shared-diagonal": (CASTING, _mirrored_in_z(CASTING, 0.1)),
    # Two boxes forming an L that touch along one edge only.
    "shared-edge": (CASTING, _box([0.1, 0.1, 0.0], [0.2, 0.2, 0.1])),
    # A plate split into two halves.
    "split-plate": (
        _box([0.0, 0.0, 0.0], [0.05, 0.1, 0.02]),
        _box([0.05, 0.0, 0.0], [0.1, 0.1, 0.02]),
    ),
    # A riser cylinder and a sleeve tube around it, sharing the cylinder face.
    "riser-and-sleeve": (
        (np.asarray(_CYLINDER.vertices), np.asarray(_CYLINDER.faces)),
        (np.asarray(_SLEEVE.vertices), np.asarray(_SLEEVE.faces)),
    ),
    # Three bodies stacked, and four boxes around one shared vertical edge.
    "three-stacked": (
        CASTING,
        RISER_SAME_FOOTPRINT,
        _box([0.0, 0.0, 0.15], [0.1, 0.1, 0.2]),
    ),
    "four-around-an-edge": (
        CASTING,
        _box([0.1, 0.0, 0.0], [0.2, 0.1, 0.1]),
        _box([0.0, 0.1, 0.0], [0.1, 0.2, 0.1]),
        _box([0.1, 0.1, 0.0], [0.2, 0.2, 0.1]),
    ),
}


@pytest.mark.parametrize("rotated", [False, True], ids=["axis-aligned", "rotated"])
@pytest.mark.parametrize("parts", TOUCHING.values(), ids=TOUCHING.keys())
def test_touching_bodies_are_watertight_once_separated(
    parts: tuple[Part, ...], rotated: bool
) -> None:
    rotation = Rotation.random(random_state=np.random.default_rng(242)).as_matrix()
    merged = replace(_mesh(*parts, rotation=rotation if rotated else None), source_unit="mm")
    # The merge across bodies makes the shared edges look non-manifold.
    assert not merged.is_watertight

    mesh, separated = separate_touching_bodies(merged)

    assert separated > 0
    assert mesh.is_watertight
    assert mesh.source_unit == "mm"
    assert check_surface_mesh(mesh, source_unit="m") == []
    structure = find_shells(mesh)
    assert len(structure.shells) == len(parts)
    assert all(shell.role is ShellRole.BODY for shell in structure.shells)
    expected_m3 = sum(_volume_m3(part) for part in parts)
    assert mesh.volume_m3 == pytest.approx(expected_m3, rel=1e-9)
    assert structure.material_volume_m3 == pytest.approx(expected_m3, rel=1e-9)
    # Only vertices are duplicated: the triangles and their corners stay the same.
    assert len(mesh.faces) == len(merged.faces)
    np.testing.assert_allclose(
        np.sort(mesh.triangles_m.reshape(-1, 9), axis=0),
        np.sort(merged.triangles_m.reshape(-1, 9), axis=0),
    )


def test_grid_aligned_boxes_that_only_touch_are_all_watertight_and_apart() -> None:
    # The reviewer's probe for issue #242: random pairs of boxes on a 25 mm grid that touch
    # along a face, an edge or a vertex without overlapping.
    rng = np.random.default_rng(242)
    step_m = 0.025
    touching = not_watertight = overlapping = 0
    for _ in range(1500):
        lo_a = rng.integers(0, 3, 3) * step_m
        hi_a = lo_a + rng.integers(1, 4, 3) * step_m
        lo_b = rng.integers(0, 6, 3) * step_m
        hi_b = lo_b + rng.integers(1, 4, 3) * step_m
        common = np.minimum(hi_a, hi_b) - np.maximum(lo_a, lo_b)
        if np.any(common < 0.0) or np.all(common > 0.0):
            continue  # apart, or overlapping
        touching += 1
        mesh, _ = separate_touching_bodies(_mesh(_box(lo_a, hi_a), _box(lo_b, hi_b)))
        if not mesh.is_watertight:
            not_watertight += 1
        elif overlapping_shells(mesh, find_shells(mesh)):
            overlapping += 1
    assert touching > 100
    assert (not_watertight, overlapping) == (0, 0)


def test_coincident_copies_of_a_body_are_not_separated() -> None:
    # Two copies of the same box at the same place are not two touching bodies: every edge
    # has two equally good partners, so the edges are left as they are.
    merged = _mesh(CASTING, CASTING)
    mesh, separated = separate_touching_bodies(merged)
    assert separated == 0
    assert mesh is merged
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.NOT_WATERTIGHT
    # All 12 edges of the box and the diagonals of its 6 faces are used by four triangles.
    assert "(18 edges are not shared by exactly two triangles)" in warning.message


def test_bodies_without_shared_edges_are_returned_unchanged() -> None:
    # A riser strictly inside the top face shares no vertex with the casting.
    merged = _mesh(CASTING, _box([0.02, 0.02, 0.1], [0.08, 0.08, 0.2]))
    assert merged.is_watertight
    mesh, separated = separate_touching_bodies(merged)
    assert separated == 0
    assert mesh is merged


def _around_an_edge(
    *sides: tuple[float, bool], reach_m: float | tuple[float, ...] = 0.02, edge_m: float = 0.1
) -> SurfaceMesh:
    """Triangles that share the edge from the origin to ``(0, 0, edge_m)``, one per side: the
    angle of its third corner about z in degrees, and whether it runs along the edge upwards.

    The normal of a triangle that runs upwards points towards larger angles, so its material is
    at smaller ones. A wedge of metal from 10 to 80 degrees is ``(80, True), (10, False)``.
    """
    angle = np.radians([degrees for degrees, _ in sides])
    reach = np.broadcast_to(reach_m, len(sides))
    third = np.column_stack(
        [reach * np.cos(angle), reach * np.sin(angle), np.full(len(sides), 0.5 * edge_m)]
    )
    faces = [[0, 1, k + 2] if up else [1, 0, k + 2] for k, (_, up) in enumerate(sides)]
    vertices = np.vstack([[[0.0, 0.0, 0.0], [0.0, 0.0, edge_m]], third])
    return SurfaceMesh.from_arrays(vertices, np.array(faces), merge_vertices=False)


def _bodies_at_the_edge(mesh: SurfaceMesh) -> list[int]:
    """A number for every triangle of :func:`_around_an_edge`, equal when they share the edge."""
    edges = [tuple(sorted(face[:2])) for face in mesh.faces.tolist()]
    return [edges.index(edge) for edge in edges]


@pytest.mark.parametrize("turned", [0.0, 100.0, 215.0])
@pytest.mark.parametrize("first", range(6))
def test_wedges_around_an_edge_are_told_apart(first: int, turned: float) -> None:
    # Wedges of metal from 10 to 80, 80 to 170 and 190 to 350 degrees: the first two share a
    # face. Which triangle comes first and where the angles are counted from do not matter.
    wedges = [(80.0, True), (10.0, False), (80.0, False), (170.0, True), (350.0, True)]
    sides = [*wedges, (190.0, False)]
    order = np.roll(np.arange(6), -first)
    merged = _around_an_edge(*[(sides[k][0] + turned, sides[k][1]) for k in order])

    mesh, separated = separate_touching_bodies(merged)

    assert separated == 1
    body = np.array(_bodies_at_the_edge(mesh))[np.argsort(order)]
    assert body[0] == body[1]
    assert body[2] == body[3]
    assert body[4] == body[5]
    assert len(set(body.tolist())) == 3


@pytest.mark.parametrize("edge_m", [0.1, 10.0])
@pytest.mark.parametrize(("dip", "apart"), [(0.95, True), (1.05, False)])
def test_the_coplanar_tolerance_is_a_fraction_of_the_diagonal(
    edge_m: float, dip: float, apart: bool
) -> None:
    # Two wedges of 90 degrees whose shared faces dip into each other. The third corner may be
    # 1e-6 of the diagonal off the plane. Further off, the face of the other body is the first
    # one met, the pairing is not one-to-one and the edge stays. The corners are one edge length
    # away, so the box is 1 x 2 x 1 edges and its diagonal sqrt(6) edges.
    dip_degrees = float(np.degrees(dip * 1e-6 * np.sqrt(6.0)))
    merged = _around_an_edge(
        (0.0, True),
        (-90.0, False),
        (-dip_degrees, False),
        (90.0, True),
        reach_m=edge_m,
        edge_m=edge_m,
    )
    mesh, separated = separate_touching_bodies(merged)
    assert separated == (1 if apart else 0)
    assert _bodies_at_the_edge(mesh) == ([0, 0, 2, 2] if apart else [0, 0, 0, 0])


@pytest.mark.parametrize(
    ("sides", "reach_m"),
    [
        pytest.param([(90, True), (0, False), (200, True)], 0.02, id="three-triangles"),
        pytest.param([(0, True), (90, True), (200, True)], 0.02, id="all-in-one-direction"),
        # The third corner of the third triangle lies on the edge: it has no half-plane.
        pytest.param(
            [(0, True), (-90, False), (180, False), (90, True)],
            (0.02, 0.02, 0.0, 0.02),
            id="no-half-plane",
        ),
        # The first two are 0.6 of the coplanar tolerance apart (1e-6 of the diagonal of 0.108 m
        # is 3.1e-4 degrees at 0.02 m), so either could be the partner of the last one.
        pytest.param(
            [(4.6e-4, True), (2.8e-4, True), (0, False), (180, False)], 0.02, id="two-candidates"
        ),
    ],
)
def test_an_edge_that_cannot_be_paired_is_left_as_it_is(
    sides: list[tuple[float, bool]], reach_m: float | tuple[float, ...]
) -> None:
    merged = _around_an_edge(*sides, reach_m=reach_m)
    mesh, separated = separate_touching_bodies(merged)
    assert separated == 0
    assert mesh is merged


def test_only_the_edges_that_are_separate_now_are_counted() -> None:
    # Two boxes that touch along one edge, and far from them a box that is there twice: its 12
    # edges and 6 diagonals stay shared by four triangles.
    far = _box([1.0, 0.0, 0.0], [1.1, 0.1, 0.1])
    mesh, separated = separate_touching_bodies(_mesh(*TOUCHING["shared-edge"], far, far))
    assert separated == 1
    assert len(mesh.vertices_m) == 8 + 8 + 8


def test_a_body_that_touches_itself_along_an_edge_stays_one_body() -> None:
    # A slab of 2 x 2 cubes with a cube on two opposite corners of it: the upper cubes share an
    # edge, but they are one body.
    filled = np.zeros((4, 4, 4), dtype=bool)
    filled[1:3, 1:3, 1] = filled[1, 1, 2] = filled[2, 2, 2] = True
    triangles = []
    for cell in np.argwhere(filled):
        for axis, side in np.ndindex(3, 2):
            normal, u, v = np.roll(np.eye(3, dtype=np.int64), -axis, axis=0)
            if not filled[tuple(cell + (2 * side - 1) * normal)]:
                corner = cell + side * normal
                loop = [corner, corner + u, corner + u + v, corner + v][:: 1 if side else -1]
                triangles += [loop[:3], [loop[0], *loop[2:]]]
    corners_m = 0.05 * np.array(triangles).reshape(-1, 3)
    merged = SurfaceMesh.from_arrays(corners_m, np.arange(len(corners_m)).reshape(-1, 3))
    assert merged.volume_m3 == pytest.approx(6 * 0.05**3)
    assert not merged.is_watertight
    mesh, separated = separate_touching_bodies(merged)
    assert separated == 0
    assert mesh is merged


def test_an_open_surface_stays_open() -> None:
    vertices, faces = CASTING
    merged = _mesh(RISER_SAME_FOOTPRINT, (vertices, faces[2:]))  # casting without 2 triangles
    mesh, _ = separate_touching_bodies(merged)
    assert not mesh.is_watertight


def test_collapsed_triangles_are_dropped() -> None:
    vertices, faces = CASTING
    a, b = faces[0, 0], faces[0, 1]
    collapsed = np.array([[a, a, b], [b, b, b], [a, b, a]])
    merged = SurfaceMesh.from_arrays(vertices, np.vstack([faces, collapsed]))
    assert not merged.is_watertight

    mesh, removed = drop_collapsed_triangles(merged)

    assert removed == 3
    assert mesh.is_watertight
    np.testing.assert_array_equal(mesh.faces, merged.faces[: len(faces)])
    assert check_surface_mesh(mesh, source_unit="m") == []


def test_a_mesh_without_collapsed_triangles_is_returned_unchanged() -> None:
    merged = _mesh(CASTING)
    mesh, removed = drop_collapsed_triangles(merged)
    assert removed == 0
    assert mesh is merged
    np.testing.assert_array_equal(mesh.vertices_m, merged.vertices_m)
    np.testing.assert_array_equal(mesh.faces, merged.faces)


def test_a_mesh_of_only_collapsed_triangles_is_returned_unchanged() -> None:
    # The reader relies on this to report the file instead of failing on an empty mesh
    # (issue #1651).
    merged = SurfaceMesh.from_arrays(np.zeros((6, 3)), np.arange(6).reshape(2, 3))
    assert len(merged.vertices_m) == 1
    mesh, removed = drop_collapsed_triangles(merged)
    assert mesh is merged
    assert removed == len(merged.faces) == 2


def test_vertices_of_isolated_collapsed_triangles_are_dropped() -> None:
    # Issue #1607: the vertices used only by dropped triangles stayed in the mesh, so the
    # bounds and the diagonal included them.
    vertices, faces = CASTING
    count = len(vertices)
    stray_m = np.array([[20.0, 0.0, 0.0], [-5.0, 0.0, 0.0]])
    # The stray vertices come first and last, so that the kept ones are renumbered.
    all_vertices = np.vstack([stray_m[:1], vertices, stray_m[1:]])
    shifted = faces + 1
    collapsed = np.array([[0, 0, 0], [count + 1, count + 1, 1], [1, 2, 1]])
    merged = SurfaceMesh.from_arrays(
        all_vertices, np.vstack([shifted, collapsed]), merge_vertices=False, source_unit="mm"
    )

    mesh, removed = drop_collapsed_triangles(merged)

    assert removed == 3
    # The kept vertices in their original order, the faces renumbered to match.
    np.testing.assert_array_equal(mesh.vertices_m, vertices)
    np.testing.assert_array_equal(mesh.faces, faces)
    np.testing.assert_array_equal(mesh.bounds_m, [[0.0, 0.0, 0.0], [0.1, 0.1, 0.1]])
    assert mesh.source_unit == "mm"
    assert mesh.is_watertight
    assert check_surface_mesh(mesh, source_unit="m") == []


def test_equal_vertices_of_the_kept_triangles_are_not_merged() -> None:
    # Two boxes that touch in a face, each with its own vertices: dropping a collapsed triangle
    # must not join them again.
    vertices, faces = CASTING
    above, above_faces = RISER_SAME_FOOTPRINT
    apart = SurfaceMesh.from_arrays(
        np.vstack([vertices, above]),
        np.vstack([faces, above_faces + 8, [[0, 0, 1]]]),
        merge_vertices=False,
    )
    mesh, removed = drop_collapsed_triangles(apart)
    assert removed == 1
    assert len(mesh.vertices_m) == 16
    assert mesh.is_watertight


def test_unused_vertices_go_only_when_a_triangle_is_removed() -> None:
    # A vertex no triangle uses stays when nothing is removed (the mesh is returned as it
    # is) and goes with the rest once a collapsed triangle is removed.
    vertices, faces = CASTING
    count = len(vertices)
    unused_m = np.array([[9.0, 9.0, 9.0]])
    with_unused = np.vstack([vertices, unused_m])
    untouched = SurfaceMesh.from_arrays(with_unused, faces, merge_vertices=False)
    with_collapsed = SurfaceMesh.from_arrays(
        with_unused, np.vstack([faces, [[0, 0, 1]]]), merge_vertices=False
    )

    assert drop_collapsed_triangles(untouched)[0] is untouched
    mesh, removed = drop_collapsed_triangles(with_collapsed)

    assert removed == 1
    assert len(mesh.vertices_m) == count
    np.testing.assert_array_equal(mesh.vertices_m, vertices)
    np.testing.assert_array_equal(mesh.faces, faces)
