"""Tests of the clean-up after the vertex merge: collapsed triangles and touching bodies.

Issue #242, findings 1 and 3: separate bodies that share corners, edges or faces were
reported as not watertight, and collapsed STL facets made a closed surface look open.
"""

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
    merged = _mesh(*parts, rotation=rotation if rotated else None)
    # The merge across bodies makes the shared edges look non-manifold.
    assert not merged.is_watertight

    mesh, separated = separate_touching_bodies(merged)

    assert separated > 0
    assert mesh.is_watertight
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


def _bars_mm(*bounds: tuple[ArrayLike, ArrayLike]) -> list[Part]:
    return [_box(np.array(low) / 1000.0, np.array(high) / 1000.0) for low, high in bounds]


# Issue #2826: overlapping bars that share a corner edge, where their faces lie in the same planes.
L_SHAPE = _bars_mm(([0, 0, 0], [100, 30, 30]), ([70, 0, 0], [100, 100, 30]))
RING = _bars_mm(
    ([0, 0, 0], [150, 30, 30]),
    ([120, 0, 0], [150, 150, 30]),
    ([0, 120, 0], [150, 150, 30]),
    ([0, 0, 0], [30, 150, 30]),
)
COLUMN_IN_A_CORNER = _bars_mm(([0, 0, 0], [60, 60, 60]), ([0, 0, 0], [30, 30, 60]))


@pytest.mark.parametrize("rotation_deg", [0.0, 37.0])
@pytest.mark.parametrize(
    ("bodies", "shared_edges"),
    [(L_SHAPE, 1), (RING, 4), (COLUMN_IN_A_CORNER, 1)],
    ids=["L", "ring", "column"],
)
def test_overlapping_bodies_that_share_an_edge_are_separated(
    bodies: list[Part], shared_edges: int, rotation_deg: float
) -> None:
    rotation = Rotation.from_rotvec(np.radians(rotation_deg) * np.array([0.6, 0.0, 0.8]))
    merged = _mesh(*bodies, rotation=rotation.as_matrix())
    assert not merged.is_watertight

    mesh, separated = separate_touching_bodies(merged)

    assert separated == shared_edges
    assert mesh.is_watertight
    volumes = [shell.volume_m3 for shell in find_shells(mesh).shells]
    assert sorted(volumes) == pytest.approx(sorted(_volume_m3(body) for body in bodies))
    assert [w.code for w in check_surface_mesh(mesh, source_unit="m")] == [
        ImportWarningCode.OVERLAPPING_SHELLS
    ]


def test_an_open_body_that_shares_an_edge_with_another_one_stays_open() -> None:
    first, (vertices, faces) = L_SHAPE
    for removed in range(len(faces)):
        merged = _mesh(first, (vertices, np.delete(faces, removed, axis=0)))
        mesh, _ = separate_touching_bodies(merged)
        assert not mesh.is_watertight


def test_the_partners_at_a_shared_edge_run_in_opposite_directions() -> None:
    first, (vertices, faces) = L_SHAPE
    sides = [{tuple(corner) for corner in vertices[face]} for face in faces]
    edge = {(0.1, 0.0, 0.0), (0.1, 0.0, 0.03)}
    at_the_edge = [k for k, corners in enumerate(sides) if edge <= corners]
    assert len(at_the_edge) == 2
    for turned in at_the_edge:
        wrong = faces.copy()
        wrong[turned] = wrong[turned, ::-1]
        mesh, separated = separate_touching_bodies(_mesh(first, (vertices, wrong)))
        assert separated == 0
        assert not mesh.is_watertight


def test_an_edge_is_paired_as_a_whole_or_not_at_all() -> None:
    # Three bars at one edge; the third is cut open there, so it has no pair of its own.
    first, second = L_SHAPE
    vertices, faces = _bars_mm(([100, -40, 0], [130, 0, 30]))[0]
    edge = {(0.1, 0.0, 0.0), (0.1, 0.0, 0.03)}
    at_the_edge = [edge <= {tuple(corner) for corner in vertices[face]} for face in faces]
    assert sum(at_the_edge) == 2
    kept = np.delete(faces, np.flatnonzero(at_the_edge)[0], axis=0)
    mesh, separated = separate_touching_bodies(_mesh(first, second, (vertices, kept)))
    assert separated == 0
    assert not mesh.is_watertight


def test_random_overlapping_boxes_are_never_put_together_wrongly() -> None:
    # On a coarse lattice most pairs share corners, edges or parts of faces. This holds for both
    # rules of the pairing, so it does not show which one paired an edge.
    rng = np.random.default_rng(2826)
    step_m = 0.01
    whole = 0
    for _ in range(300):
        low = rng.integers(0, 3, (3, 3)) * step_m
        high = low + rng.integers(1, 4, (3, 3)) * step_m
        bodies = [_box(*bounds) for bounds in zip(low, high, strict=True)]
        merged = _mesh(*bodies)
        mesh, _ = separate_touching_bodies(merged)
        if merged.is_watertight or not mesh.is_watertight:
            continue
        whole += 1
        volumes = [abs(shell.volume_m3) for shell in find_shells(mesh).shells]
        assert sum(volumes) == pytest.approx(sum(_volume_m3(body) for body in bodies))
    assert whole > 50


def test_coincident_copies_of_a_body_are_not_separated() -> None:
    # Two copies of the same box at the same place are not two touching bodies: every edge
    # has two equally good partners, so the edges are left as they are.
    merged = _mesh(CASTING, CASTING)
    mesh, separated = separate_touching_bodies(merged)
    assert separated == 0
    assert mesh is merged
    assert [w.code for w in check_surface_mesh(mesh, source_unit="m")] == [
        ImportWarningCode.NOT_WATERTIGHT
    ]


def test_bodies_without_shared_edges_are_returned_unchanged() -> None:
    # A riser strictly inside the top face shares no vertex with the casting.
    merged = _mesh(CASTING, _box([0.02, 0.02, 0.1], [0.08, 0.08, 0.2]))
    assert merged.is_watertight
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


# Boxes on a lattice of 20 mm inside the 100 mm casting: cores that meet.
MEETING_CORES = {
    "two in a row": [([1, 1, 1], [2, 4, 4]), ([2, 1, 1], [4, 4, 4])],
    "three in a row": [([1, 1, 1], [2, 4, 4]), ([2, 1, 1], [3, 4, 4]), ([3, 1, 1], [4, 4, 4])],
    # At the edge in the middle both pairing rules pair all triangles.
    "four around an edge": [
        ([i, j, 1], [i + 1 + (i == 2), j + 1 + (j == 2), 4]) for i in (1, 2) for j in (1, 2)
    ],
    "touching along an edge": [([1, 1, 1], [2, 2, 4]), ([2, 2, 1], [4, 4, 4])],
}


@pytest.mark.parametrize("rotated", [False, True])
@pytest.mark.parametrize("name", MEETING_CORES)
def test_cores_that_meet_are_closed_voids(name: str, rotated: bool) -> None:
    """Issue #2966, case 3: such a model was refused as not watertight."""
    boxes = [_box(np.array(lo) * 0.02, np.array(hi) * 0.02) for lo, hi in MEETING_CORES[name]]
    cores = [(vertices, faces[:, ::-1]) for vertices, faces in boxes]
    rotation = Rotation.from_euler("xyz", [20.0, 35.0, 50.0], degrees=True).as_matrix()
    merged = _mesh(CASTING, *cores, rotation=rotation if rotated else None)
    assert not merged.is_watertight

    mesh, separated = separate_touching_bodies(merged)

    assert separated > 0
    assert mesh.is_watertight
    roles = [shell.role for shell in find_shells(mesh).shells]
    assert roles.count(ShellRole.BODY) == 1
    assert roles.count(ShellRole.VOID) == len(cores)
    expected_m3 = _volume_m3(CASTING) - sum(_volume_m3(box) for box in boxes)
    assert mesh.volume_m3 == pytest.approx(expected_m3, rel=1e-9)


@pytest.mark.parametrize("rotated", [False, True])
def test_bodies_and_cores_that_meet_in_one_model_are_closed(rotated: bool) -> None:
    """A riser on a casting, and a core in each that meet: every edge needs its own rule."""
    bodies = [CASTING, _box([0.0, 0.0, 0.1], [0.1, 0.1, 0.15])]
    cores = [
        _box([0.03, 0.03, 0.05], [0.07, 0.07, 0.1]),
        _box([0.03, 0.03, 0.1], [0.07, 0.07, 0.13]),
    ]
    rotation = Rotation.from_euler("xyz", [20.0, 35.0, 50.0], degrees=True).as_matrix()
    merged = _mesh(
        *bodies, *[(v, f[:, ::-1]) for v, f in cores], rotation=rotation if rotated else None
    )
    mesh, _ = separate_touching_bodies(merged)
    assert mesh.is_watertight
    roles = [shell.role for shell in find_shells(mesh).shells]
    assert (roles.count(ShellRole.BODY), roles.count(ShellRole.VOID)) == (2, 2)
    assert mesh.volume_m3 == pytest.approx(0.1**2 * 0.15 - 0.04**2 * 0.08, rel=1e-9)


def test_two_inverted_bodies_that_share_a_whole_face_are_closed() -> None:
    """Both inside out: closed with a negative volume, so the import names the real fault."""
    boxes = [_box([0.0] * 3, [0.04] * 3), _box([0.04, 0.0, 0.0], [0.09, 0.04, 0.04])]
    mesh, separated = separate_touching_bodies(_mesh(*[(v, f[:, ::-1]) for v, f in boxes]))
    assert separated > 0
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(-0.09 * 0.04**2, rel=1e-9)


def test_a_void_drawn_twice_is_not_separated() -> None:
    """Two copies in the same place are not two cores that meet: the model stays refused."""
    vertices, faces = _box([0.02, 0.02, 0.02], [0.06, 0.06, 0.06])
    mesh, separated = separate_touching_bodies(
        _mesh(CASTING, (vertices, faces[:, ::-1]), (vertices, faces[:, ::-1]))
    )
    assert separated == 0
    assert not mesh.is_watertight
