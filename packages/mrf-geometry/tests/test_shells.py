"""Tests of the closed shells of a surface mesh: roles, material volume and overlaps."""

import copy
import dataclasses
import functools
import gc
import itertools
import pickle
import weakref
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import ImportWarningCode, SurfaceMesh, check_surface_mesh, t0
from mrfoundry.geometry import shells as shells_module
from mrfoundry.geometry.shells import (
    MaterialBoundary,
    ParitySurface,
    Shell,
    ShellRole,
    ShellStructure,
    covered_by_own_shell,
    find_shells,
    on_material_boundary,
    overlapping_shells,
    with_known_shells,
)
from mrfoundry.geometry.triangle_orientation import orient_triangles
from mrfoundry.project import ProvenanceStep

Part = tuple[np.ndarray, np.ndarray]


def _box(lo_m: ArrayLike, hi_m: ArrayLike, *, inward: bool = False) -> Part:
    """An axis-aligned box; ``inward`` reverses its triangles (normals into the box)."""
    box = trimesh.creation.box(bounds=np.array([lo_m, hi_m], dtype=np.float64))
    faces = np.asarray(box.faces)
    return np.asarray(box.vertices), faces[:, ::-1] if inward else faces


def _mesh(*parts: Part) -> SurfaceMesh:
    vertices, faces, offset = [], [], 0
    for part_vertices, part_faces in parts:
        vertices.append(part_vertices)
        faces.append(part_faces + offset)
        offset += len(part_vertices)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces))


def _box_100mm(dx_m: float = 0.0, dy_m: float = 0.0, dz_m: float = 0.0) -> Part:
    lo = np.array([dx_m, dy_m, dz_m])
    return _box(lo, lo + 0.1)


def _codes(mesh: SurfaceMesh) -> set[ImportWarningCode]:
    return {warning.code for warning in check_surface_mesh(mesh, source_unit="m")}


def test_single_solid_is_one_body() -> None:
    mesh = t0.sphere(0.05).mesh
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY]
    assert structure.oriented
    assert structure.material_volume_m3 == pytest.approx(mesh.volume_m3, rel=1e-12)
    assert overlapping_shells(mesh, structure) == ()
    weights = structure.face_weights
    assert weights is not None
    assert np.all(weights == 1)


def test_boxes_overlapping_by_half_are_reported() -> None:
    # Issue #23: two 100 mm boxes overlapping by 50 mm.
    mesh = _mesh(_box_100mm(), _box_100mm(dx_m=0.05))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]
    # The surface counts the 0.0005 m3 overlap twice: 0.0020 m3, the union is 0.0015 m3.
    assert structure.material_volume_m3 == pytest.approx(0.002, rel=1e-12)
    assert overlapping_shells(mesh, structure) == (0, 1)
    assert _codes(mesh) == {ImportWarningCode.OVERLAPPING_SHELLS}
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert "2 of the 2 closed shells" in warning.message
    assert "union" in warning.message


def test_disjoint_boxes_are_not_reported() -> None:
    mesh = _mesh(_box_100mm(), _box_100mm(dx_m=0.2))
    structure = find_shells(mesh)
    assert len(structure.shells) == 2
    assert overlapping_shells(mesh, structure) == ()
    assert _codes(mesh) == set()


@pytest.mark.parametrize(
    "riser",
    [
        _box([0.1, 0.02, 0.02], [0.2, 0.08, 0.08]),  # on a side face
        _box([0.02, 0.02, 0.1], [0.08, 0.08, 0.2]),  # on the top face
        _box([0.1, 0.1, 0.1], [0.2, 0.2, 0.2]),  # at a corner only
    ],
    ids=["side", "top", "corner"],
)
def test_touching_bodies_are_not_reported(riser: Part) -> None:
    mesh = _mesh(_box_100mm(), riser)
    assert len(find_shells(mesh).shells) == 2
    assert _codes(mesh) == set()


@pytest.mark.parametrize(
    "second",
    [
        _box([0.05, 0.0, 0.0], [0.2, 0.1, 0.1]),  # issue #23 with a 150 mm second box
        _box_100mm(dy_m=0.075),  # 25 mm along y
        _box_100mm(dz_m=-0.075),  # 25 mm along -z
        _box([0.025, 0.0, 0.0], [0.09, 0.1, 0.075]),  # inside, flush on three faces
    ],
    ids=["x-long", "y", "minus-z", "inside-flush"],
)
@pytest.mark.parametrize("first_box_first", [True, False])
def test_overlap_with_flush_side_faces_is_reported(second: Part, first_box_first: bool) -> None:
    # The side faces are coplanar: no edge of one box passes through a triangle interior of
    # the other, so only the test points can see the overlap.
    parts = (_box_100mm(), second) if first_box_first else (second, _box_100mm())
    mesh = _mesh(*parts)
    assert overlapping_shells(mesh, find_shells(mesh)) == (0, 1)
    assert _codes(mesh) == {ImportWarningCode.OVERLAPPING_SHELLS}


def test_one_axis_overlaps_of_a_flush_box_are_all_reported() -> None:
    # Every one-axis shift of a box with the cross-section of the 100 mm box: 6 directions,
    # 3 depths and 3 lengths, both shell orders. A box that ends in the far face of the
    # first shares that face and is not watertight; it is left out.
    missed = []
    for axis in range(3):
        for direction in (1.0, -1.0):
            for depth_m in (0.025, 0.05, 0.075):
                for length_m in (0.075, 0.1, 0.15):
                    if depth_m == length_m:
                        continue
                    lo, hi = np.zeros(3), np.full(3, 0.1)
                    if direction > 0.0:
                        lo[axis] = 0.1 - depth_m
                        hi[axis] = lo[axis] + length_m
                    else:
                        hi[axis] = depth_m
                        lo[axis] = hi[axis] - length_m
                    for parts in [(_box_100mm(), _box(lo, hi)), (_box(lo, hi), _box_100mm())]:
                        mesh = _mesh(*parts)
                        if overlapping_shells(mesh, find_shells(mesh)) != (0, 1):
                            missed.append((axis, direction, depth_m, length_m))
    assert missed == []


def test_rotated_touching_bodies_are_not_reported() -> None:
    # A box standing exactly on the top face of another, both turned by the same rotation:
    # the rounding of the rotation must not be taken for an overlap.
    rotations = Rotation.random(50, random_state=np.random.default_rng(23)).as_matrix()
    reported = 0
    for rotation in rotations:
        touching = _mesh(_box_100mm(), _box([0.02, 0.03, 0.1], [0.07, 0.08, 0.2]))
        mesh = SurfaceMesh.from_arrays(touching.vertices_m @ rotation.T, touching.faces)
        reported += bool(overlapping_shells(mesh, find_shells(mesh)))
    assert reported == 0


def _turned_file(parts: list[Part], rotation: Rotation, shift_m: float) -> SurfaceMesh:
    """The parts turned, moved and rounded to the float32 millimeters of a binary STL file."""
    mesh = _mesh(*parts)
    points_mm = (rotation.apply(mesh.vertices_m) + shift_m) * 1000.0
    vertices = points_mm.astype(np.float32).astype(np.float64) / 1000.0
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _column(
    center_m: tuple[float, float],
    radius_m: float,
    bottom_m: float,
    top_m: float,
    sections: int = 32,
) -> Part:
    column = trimesh.creation.cylinder(radius=radius_m, height=top_m - bottom_m, sections=sections)
    column.apply_translation((*center_m, (bottom_m + top_m) / 2.0))
    return np.asarray(column.vertices), np.asarray(column.faces)


@pytest.mark.parametrize("shift_m", [0.0, 2.0])
@pytest.mark.parametrize("small", [False, True])
def test_the_rounding_of_a_file_is_no_overlap(small: bool, shift_m: float) -> None:
    """A riser that stands on a turned casting (issue #2681); a deeper one is still reported."""
    # The small riser stands on the diagonal of a large plate: a long edge along small triangles.
    size = [0.9, 0.6, 0.04] if small else [0.12, 0.08, 0.04]
    center, radius_m = ((0.45, 0.3), 0.008) if small else ((0.06, 0.04), 0.02)

    def reported(depth_m: float) -> list[tuple[int, ...]]:
        found = []
        for rotation in Rotation.random(15, random_state=np.random.default_rng(29)):
            parts = [_box([0.0, 0.0, 0.0], size), _column(center, radius_m, 0.04 - depth_m, 0.1)]
            mesh = _turned_file(parts, rotation, shift_m)
            found.append(overlapping_shells(mesh, find_shells(mesh)))
        return found

    assert set(reported(0.0)) == {()}
    assert set(reported(2e-6)) == {(0, 1)}


def test_the_rounding_of_narrow_triangles_is_no_overlap() -> None:
    """Two risers on a round flange, whose top consists of long, narrow triangles."""

    def reported(depth_m: float) -> list[tuple[int, ...]]:
        flange = _column((0.0, 0.0), 0.1, -0.04, 0.0, sections=96)
        risers = [_column((x_m, 0.0), 0.025, -depth_m, 0.067, sections=64) for x_m in (-0.06, 0.06)]
        found = []
        for rotation in Rotation.random(15, random_state=np.random.default_rng(37)):
            mesh = _turned_file([flange, *risers], rotation, 0.0)
            found.append(overlapping_shells(mesh, find_shells(mesh)))
        return found

    assert set(reported(0.0)) == {()}
    assert set(reported(1e-6)) == {(0, 1, 2)}


def test_a_turned_triangle_of_a_touching_body_is_repaired() -> None:
    parts = [_box([0.0, 0.0, 0.0], [0.12, 0.08, 0.04]), _column((0.06, 0.04), 0.02, 0.04, 0.1)]
    for rotation in Rotation.random(15, random_state=np.random.default_rng(31)):
        sound = _turned_file(parts, rotation, 0.0)
        faces = np.array(sound.faces)
        # A quarter of the triangles: fewer than the majority asked of bodies that cross.
        faces[1::4] = faces[1::4, ::-1]
        repaired = orient_triangles(replace(sound, faces=faces)).mesh
        assert repaired.volume_m3 == pytest.approx(sound.volume_m3)
        assert _codes(repaired) == set()


@pytest.mark.parametrize("box_first", [True, False])
def test_inverted_shell_crossing_a_body_is_reported(box_first: bool) -> None:
    # Half inside and half outside the body: neither a void nor a separate body, so its
    # role is a guess and the import must say so.
    inverted = _box([0.05, 0.0, 0.0], [0.15, 0.1, 0.1], inward=True)
    mesh = _mesh(_box_100mm(), inverted) if box_first else _mesh(inverted, _box_100mm())
    assert overlapping_shells(mesh, find_shells(mesh)) == (0, 1)
    assert _codes(mesh) == {ImportWarningCode.OVERLAPPING_SHELLS}


def _fine_sphere(radius_m: float, *, inward: bool = False) -> Part:
    """A sphere of 20,480 triangles, sorted by height: the top cap comes last."""
    sphere = trimesh.creation.icosphere(subdivisions=5, radius=radius_m)
    vertices, faces = np.asarray(sphere.vertices), np.asarray(sphere.faces)
    faces = faces[np.argsort(vertices[faces][:, :, 2].mean(axis=1), kind="stable")]
    return vertices, faces[:, ::-1] if inward else faces


def test_fine_shells_are_tested_beyond_the_first_test_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only the top cap of the sphere reaches into the box, and no test point of the box lies
    # in the sphere: the overlap shows in the last test points of the sphere. The crossing
    # test would find the overlap too, so it is switched off (issue #1611): the overlap must
    # be found by the test points past the first _FIRST_POINTS.
    monkeypatch.setattr(shells_module, "_surfaces_cross", lambda *_args: False)
    mesh = _mesh(_fine_sphere(0.05), _box([-0.06, -0.06, 0.045], [0.06, 0.06, 0.1]))
    assert overlapping_shells(mesh, find_shells(mesh)) == (0, 1)
    # The concentric shells below must not overlap, with the real crossing test too.
    monkeypatch.undo()
    hollow = _mesh(_fine_sphere(0.05), _fine_sphere(0.04, inward=True))
    structure = find_shells(hollow)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.VOID]
    assert overlapping_shells(hollow, structure) == ()


def _uv_sphere(count: tuple[int, int], radius_m: float, *, inward: bool = False) -> Part:
    """A UV sphere, built with a unit radius and scaled: trimesh 5.2 drops triangles near
    the poles of a fine UV sphere built at a radius of 0.1 m, which leaves it open."""
    sphere = trimesh.creation.uv_sphere(radius=1.0, count=list(count))
    faces = np.asarray(sphere.faces)
    return radius_m * np.asarray(sphere.vertices), faces[:, ::-1] if inward else faces


@pytest.mark.parametrize(
    "count",
    [
        pytest.param((64, 64), id="15872-faces"),
        pytest.param((510, 490), id="995680-faces", marks=pytest.mark.slow),
    ],
)
def test_thin_walled_hollow_sphere_is_not_reported(count: tuple[int, int]) -> None:
    # Issue #1652, part 3: a hollow sphere with a 2 mm wall (radii 0.1 m and 0.098 m) has
    # no overlap. The reported (0, 1) most likely came from an open sphere (built at a radius
    # of 0.1 m), whose holes let the rays of the point test leave the body without a crossing.
    mesh = _mesh(_uv_sphere(count, 0.1), _uv_sphere(count, 0.098, inward=True))
    assert _codes(mesh) == set()
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.VOID]
    assert overlapping_shells(mesh, structure) == ()


def _corner_cubes(radius_m: float, *, inward: bool) -> list[Part]:
    """Eight small cubes, one per octant: inside a sphere of the radius, or (``inward``
    false) in the corners of its bounding box, clear of the sphere."""
    near, far = (0.25, 0.35) if inward else (0.72, 0.82)
    cubes = []
    for signs in np.array(np.meshgrid([-1.0, 1.0], [-1.0, 1.0], [-1.0, 1.0])).reshape(3, -1).T:
        a, b = signs * near * radius_m, signs * far * radius_m
        cubes.append(_box(np.minimum(a, b), np.maximum(a, b), inward=inward))
    return cubes


def _surface_tiles(radius_m: float) -> list[Part]:
    """Eight thin cubes, one per octant, turned to face the center of a sphere of the
    radius and clear of it: their bounding boxes reach into the sphere."""
    side_m, gap_m = 0.2 * radius_m, 0.02 * radius_m
    half = side_m / 2.0
    tiles = []
    for signs in np.array(np.meshgrid([-1.0, 1.0], [-1.0, 1.0], [-1.0, 1.0])).reshape(3, -1).T:
        direction = signs / np.linalg.norm(signs)
        rotation, _ = Rotation.align_vectors([direction], [[0.0, 0.0, 1.0]])
        vertices, faces = _box([-half] * 3, [half] * 3)
        center = direction * (radius_m + gap_m + half)
        tiles.append((rotation.apply(vertices) + center, faces))
    return tiles


@pytest.mark.parametrize("small", ["bodies-in-the-corners", "voids", "tiles-on-the-surface"])
def test_small_shells_pass_only_the_nearby_part_of_a_large_shell_to_the_broad_phase(
    monkeypatch: pytest.MonkeyPatch, small: str
) -> None:
    # Issue #1609: every test of a small shell against a large one passed all edges and
    # triangles of the large shell to the broad phase, so the tests cost the number of
    # shells times the size of the largest shell. The bodies in the corners lie away from
    # every triangle of the sphere: no broad phase is needed at all. The voids pass the
    # sphere's triangles above and below them to the ray test, and the tiles also pass the
    # sphere's edges and triangles under them to the test of crossing surfaces.
    radius_m = 0.05
    sphere = _fine_sphere(radius_m)
    if small == "tiles-on-the-surface":
        mesh = _mesh(sphere, *_surface_tiles(radius_m))
    else:
        mesh = _mesh(sphere, *_corner_cubes(radius_m, inward=small == "voids"))
    passed: list[tuple[int, int, float]] = []
    box_pairs = shells_module._box_pairs

    def recorded_box_pairs(boxes_a, boxes_b, tolerance_m):  # type: ignore[no-untyped-def]
        passed.append((len(boxes_a), len(boxes_b), tolerance_m))
        return box_pairs(boxes_a, boxes_b, tolerance_m)

    monkeypatch.setattr(shells_module, "_box_pairs", recorded_box_pairs)
    structure = find_shells(mesh)
    inner_role = ShellRole.VOID if small == "voids" else ShellRole.BODY
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY] + [inner_role] * 8
    assert overlapping_shells(mesh, structure) == ()
    triangles = len(sphere[1])  # 20,480 triangles, 30,720 edges
    sizes = [a + b for a, b, _ in passed]
    # Each test sees a small part of the sphere, and all of them together less than half of
    # it; before, each test got the whole sphere.
    assert max(sizes, default=0) <= triangles // 20
    assert sum(sizes) <= triangles // 2
    if small == "bodies-in-the-corners":
        assert passed == []
    else:
        # The ray test (no tolerance) gets a part of the sphere for each small shell.
        assert sum(1 for *_, tolerance_m in passed if tolerance_m == 0.0) >= 8
    if small == "tiles-on-the-surface":
        # Both orders of the crossing test get a part of the sphere: its edges under a tile
        # against the tile's 12 triangles, and the tile's 18 edges against its triangles.
        crossing = [(a, b) for a, b, tolerance_m in passed if tolerance_m > 0.0]
        assert any(a > 18 and b == 12 for a, b in crossing)
        assert any(a == 18 and b > 12 for a, b in crossing)


def test_find_shells_copies_no_shell_when_none_can_be_a_void(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only a shell of negative volume is tested against the bodies; with none, find_shells
    # must not copy the triangles of every body (issue #1609 review: +14 % peak memory on a
    # 1.3 million triangle sphere).
    built: list[int] = []
    geometry = shells_module._ShellGeometry

    def recorded_geometry(*args, **kwargs):  # type: ignore[no-untyped-def]
        built.append(1)
        return geometry(*args, **kwargs)

    monkeypatch.setattr(shells_module, "_ShellGeometry", recorded_geometry)
    mesh = _mesh(_fine_sphere(0.05), *_corner_cubes(0.05, inward=False))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY] * 9
    assert built == []
    hollow = _mesh(_fine_sphere(0.05), _fine_sphere(0.04, inward=True))
    assert [shell.role for shell in find_shells(hollow).shells] == [
        ShellRole.BODY,
        ShellRole.VOID,
    ]
    assert built == [1]


def test_crossing_bars_are_reported() -> None:
    # No corner of either bar lies inside the other: only their surfaces cross.
    mesh = _mesh(
        _box([-0.05, -0.15, -0.04], [0.05, 0.15, 0.04]),
        _box([-0.15, -0.05, -0.05], [0.15, 0.05, 0.05]),
    )
    assert overlapping_shells(mesh, find_shells(mesh)) == (0, 1)


def _split_box(lo_m: ArrayLike, hi_m: ArrayLike, diagonals: tuple[int, ...]) -> Part:
    """An axis-aligned box; each entry of ``diagonals`` picks one of the two ways to split a
    face into triangles, in the order -x, +x, -y, +y, -z, +z."""
    lo, hi = np.asarray(lo_m), np.asarray(hi_m)
    corners = np.array(list(itertools.product([0.0, 1.0], repeat=3)))
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces: list[tuple[int, int, int]] = []
    for (a, b, c, d), other in zip(quads, diagonals, strict=True):
        faces += [(a, b, d), (b, c, d)] if other else [(a, b, c), (a, c, d)]
    return lo + corners * (hi - lo), np.array(faces)


@pytest.mark.parametrize("rotated", [False, True])
def test_symmetric_crossing_bars_are_reported_for_every_split_of_the_side_faces(
    rotated: bool,
) -> None:
    # Issue #2254: 120 x 20 x 20 mm and 20 x 120 x 20 mm, crossing at the center. In 2 of the
    # 16 splits of the crossing side faces every crossing lies on an edge of a triangle, and no
    # test point of one bar lies in the other.
    rotation = Rotation.random(random_state=np.random.default_rng(2254)).as_matrix()
    missed = []
    for split in itertools.product([0, 1], repeat=4):
        bars = _mesh(
            _split_box([-0.06, -0.01, -0.01], [0.06, 0.01, 0.01], (0, 0, *split[:2], 0, 0)),
            _split_box([-0.01, -0.06, -0.01], [0.01, 0.06, 0.01], (*split[2:], 0, 0, 0, 0)),
        )
        vertices = bars.vertices_m @ rotation.T if rotated else bars.vertices_m
        mesh = SurfaceMesh.from_arrays(vertices, bars.faces)
        assert mesh.is_watertight
        if overlapping_shells(mesh, find_shells(mesh)) != (0, 1):
            missed.append(split)
    assert missed == []


def _box_with_face_centers() -> Part:
    """A 100 mm box with a vertex in the center of every face, on which four triangles meet."""
    corners, faces = _box_100mm()
    normals = np.cross(
        corners[faces[:, 1]] - corners[faces[:, 0]], corners[faces[:, 2]] - corners[faces[:, 0]]
    )
    vertices, triangles = [corners], []
    for axis, sign in itertools.product(range(3), (1.0, -1.0)):
        side = faces[sign * normals[:, axis] > 0.0]
        directed = {(int(f[i]), int(f[(i + 1) % 3])) for f in side for i in range(3)}
        center = 8 + len(vertices) - 1
        vertices.append(corners[np.unique(side)].mean(axis=0)[None])
        triangles += [(i, j, center) for i, j in directed if (j, i) not in directed]
    return np.vstack(vertices), np.array(triangles)


@pytest.mark.parametrize(
    ("start_m", "end_m", "passes"),
    [
        ((0.05, 0.05, 0.05), (0.05, 0.05, 0.15), True),
        ((0.02, 0.02, 0.05), (0.02, 0.02, 0.15), True),
        ((0.05, 0.04, 0.05), (0.15, 0.04, 0.15), True),
        ((0.05, 0.05, 0.05), (0.15, 0.15, 0.15), True),
        ((0.05, 0.04, 0.15), (0.15, 0.04, 0.05), False),
        ((0.05, 0.05, 0.15), (0.15, 0.15, 0.05), False),
        ((0.05, 0.04, 0.1), (0.15, 0.04, 0.1), False),
        ((0.02, 0.02, 0.1), (0.02, 0.02, 0.15), False),
        # Past the face by more than the tolerance of 1e-10 m, but not by the offset of 1e-7 m.
        ((0.05, 0.05, 0.05), (0.05, 0.05, 0.1 + 1e-8), False),
        ((0.05, 0.05, 0.05), (0.05, 0.05, 0.1 + 1e-6), True),
    ],
    ids=[
        "corner-in-a-flat-face",
        "edge-in-a-flat-face",
        "out-through-a-box-edge",
        "out-through-a-box-corner",
        "grazes-a-box-edge",
        "grazes-a-box-corner",
        "runs-in-a-face",
        "ends-on-a-face",
        "ends-within-the-offset-of-a-face",
        "ends-just-past-the-offset-of-a-face",
    ],
)
def test_an_edge_passes_through_a_border_only_from_one_side_to_the_other(
    start_m: ArrayLike, end_m: ArrayLike, passes: bool
) -> None:
    # Issue #2254: every line here meets the surface on an edge or a corner of its triangles.
    vertices, faces = _box_with_face_centers()
    box = shells_module._ShellGeometry(vertices, faces, vertices[faces], 1.0)
    for ends in ((start_m, end_m), (end_m, start_m)):
        segments = np.repeat(np.array([ends], dtype=np.float64), len(faces), axis=0)
        every_face = np.arange(len(faces))
        assert shells_module._pierces(segments, box, every_face, 1e-10, 1e-7) is passes


def test_a_crossing_at_a_corner_of_many_triangles_is_tested_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An edge that grazes the tip of a cone is paired with every triangle at the tip. Testing
    # each pair against all those triangles would cost the square of their number.
    count = 100
    angle = np.linspace(0.0, 2.0 * np.pi, count, endpoint=False)
    rim = np.column_stack([0.05 * np.cos(angle), 0.05 * np.sin(angle), np.zeros(count)])
    vertices = np.vstack([[[0.0, 0.0, 0.1]], rim])
    index = np.arange(count)
    faces = np.column_stack([np.zeros_like(index), 1 + index, 1 + (index + 1) % count])
    cone = shells_module._ShellGeometry(vertices, faces, vertices[faces], 1.0)
    segments = np.repeat(np.array([[[-0.1, 0.0, 0.15], [0.1, 0.0, 0.05]]]), count, axis=0)
    tested = []
    original = shells_module._sides

    def counting(
        segments: NDArray[np.float64],
        triangles: NDArray[np.float64],
        distance_m: float,
        tolerance_m: float,
    ) -> NDArray[np.int64]:
        tested.append(len(segments))
        return original(segments, triangles, distance_m, tolerance_m)

    monkeypatch.setattr(shells_module, "_sides", counting)
    assert not shells_module._pierces(segments, cone, index, 1e-10, 1e-7)
    assert tested == [count, count]


def test_bodies_that_touch_along_crossing_edges_are_not_reported() -> None:
    # Two square bars, each standing on an edge, one across the other: edge on edge.
    turned = Rotation.from_euler("x", 45, degrees=True).as_matrix()
    vertices, faces = _box([-0.06, -0.01, -0.01], [0.06, 0.01, 0.01])
    lower = vertices @ turned.T
    upper = lower[:, [1, 0, 2]] + [0.0, 0.0, 2.0 * lower[:, 2].max()]
    mesh = _mesh((lower, faces), (upper, faces[:, ::-1]))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]
    assert overlapping_shells(mesh, structure) == ()


def test_body_inside_another_body_is_reported() -> None:
    # A riser modeled wholly inside the casting, normals outwards: a second body.
    mesh = _mesh(_box_100mm(), _box([0.03, 0.03, 0.03], [0.07, 0.07, 0.07]))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]
    assert overlapping_shells(mesh, structure) == (0, 1)
    assert _codes(mesh) == {ImportWarningCode.OVERLAPPING_SHELLS}


def test_inner_shell_facing_inwards_bounds_a_void() -> None:
    mesh = _mesh(_box_100mm(), _box([0.03, 0.03, 0.03], [0.07, 0.07, 0.07], inward=True))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.VOID]
    assert structure.material_volume_m3 == pytest.approx(0.001 - 0.04**3, rel=1e-12)
    assert overlapping_shells(mesh, structure) == ()
    assert _codes(mesh) == set()
    # Both shells are oriented as the convention requires: plain winding numbers.
    assert np.all(structure.face_weights == 1)


def test_body_inside_a_void_is_a_body() -> None:
    mesh = _mesh(
        _box_100mm(),
        _box([0.02, 0.02, 0.02], [0.08, 0.08, 0.08], inward=True),
        _box([0.04, 0.04, 0.04], [0.06, 0.06, 0.06]),
    )
    structure = find_shells(mesh)
    roles = [shell.role for shell in structure.shells]
    assert roles == [ShellRole.BODY, ShellRole.VOID, ShellRole.BODY]
    assert structure.material_volume_m3 == pytest.approx(0.001 - 0.06**3 + 0.02**3, rel=1e-12)
    assert overlapping_shells(mesh, structure) == ()


def test_inverted_shell_outside_every_body_is_a_body() -> None:
    mesh = _mesh(_box_100mm(), _box([0.2, 0.0, 0.0], [0.3, 0.1, 0.1], inward=True))
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]
    assert structure.shells[1].volume_m3 < 0.0
    assert structure.material_volume_m3 == pytest.approx(0.002, rel=1e-12)
    weights = structure.face_weights
    assert weights is not None
    np.testing.assert_array_equal(np.unique(weights[structure.face_shell == 1]), [-1])
    # Issue #242, finding 2: the import warns. Here the whole surface encloses no volume
    # (0.001 - 0.001 m3); the next test has an inverted body and a positive total.
    assert _codes(mesh) == {ImportWarningCode.INVERTED}


def test_smaller_inverted_body_next_to_a_body_is_reported() -> None:
    # Issue #242, finding 2: the signed volume of the surface is 0.001 - 0.000512 m3 > 0,
    # so the check of the whole surface alone saw nothing.
    mesh = _mesh(_box_100mm(), _box([0.2, 0.0, 0.0], [0.28, 0.08, 0.08], inward=True))
    assert mesh.volume_m3 == pytest.approx(0.000488, rel=1e-9)
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert "1 of the 2 bodies (closed shells) of the surface has normals" in warning.message
    assert "(488 cm3)" in warning.message
    assert "enclose 1512 cm3" in warning.message


def test_several_inverted_bodies_are_counted() -> None:
    mesh = _mesh(
        _box_100mm(),
        _box([0.2, 0.0, 0.0], [0.25, 0.05, 0.05], inward=True),
        _box([0.3, 0.0, 0.0], [0.35, 0.05, 0.05], inward=True),
    )
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert "2 of the 3 bodies (closed shells) of the surface have normals" in warning.message


@pytest.mark.parametrize("edge_m", [0.03, 0.05, 0.051])
def test_only_the_inverted_one_of_two_bodies_is_named_whatever_the_sizes(edge_m: float) -> None:
    # Issue #2252: next to a correct cube smaller than the inverted one of 0.05 m, the warning
    # said that the whole surface points inwards. Flipping it would invert the correct cube.
    mesh = _mesh(
        _box([0.0] * 3, [edge_m] * 3), _box([0.2, 0.0, 0.0], [0.25, 0.05, 0.05], inward=True)
    )
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert warning.message.startswith(
        "1 of the 2 bodies (closed shells) of the surface has normals"
    )
    assert f"the bodies enclose {(edge_m**3 + 0.05**3) * 1e6:.6g} cm3" in warning.message


def test_all_bodies_inverted_is_a_matter_of_the_whole_surface() -> None:
    mesh = _mesh(
        _box([0.0] * 3, [0.03] * 3, inward=True),
        _box([0.2, 0.0, 0.0], [0.25, 0.05, 0.05], inward=True),
    )
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert warning.message.startswith("the surface is closed but its normals point inwards")


def test_equal_bodies_of_opposite_orientation_are_not_a_matter_of_the_whole_surface() -> None:
    mesh = _mesh(_box([0.0] * 3, [1.0] * 3), _box([2.0] * 3, [3.0] * 3, inward=True))
    assert mesh.volume_m3 == 0.0
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.message.startswith(
        "1 of the 2 bodies (closed shells) of the surface has normals"
    )


def test_a_surface_without_thickness_is_reported_whatever_the_rounding_of_its_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A double-sided triangle. Its volume is zero, but the volume of the surface is summed from
    # another origin than that of the shell and can be rounded to a value above zero. The value is
    # set here, because the rounding differs between platforms.
    corners_m = np.array([[0.1, 0.2, 0.3], [0.15, 0.21, 0.3], [0.1, 0.27, 0.3]])
    mesh = SurfaceMesh.from_arrays(corners_m, np.array([[0, 1, 2], [0, 2, 1]]))
    monkeypatch.setattr("mrfoundry.geometry.surface_mesh._signed_volume_m3", lambda surface: 1e-22)
    assert find_shells(mesh).shells[0].volume_m3 == 0.0
    (warning,) = [
        found
        for found in check_surface_mesh(mesh, source_unit="m")
        if found.code is ImportWarningCode.INVERTED
    ]
    assert warning.message.startswith("the surface is closed but flat")
    assert "normals" not in warning.message


def _double_triangle(corners_m: list[list[float]]) -> Part:
    # Corners in multiples of 1/32 m: the volume is exactly 0 on every platform.
    return np.array(corners_m) / 32.0, np.array([[0, 1, 2], [0, 2, 1]])


def test_flat_shells_are_to_be_deleted_not_turned() -> None:
    # Issue #3081: an STL file of a sound part held triangles back to back. The import said that
    # their normals point inwards, which no change of the normals can correct.
    beside = _double_triangle([[8, 0, 0], [12, 0, 0], [8, 2, 1]])
    (warning,) = check_surface_mesh(_mesh(_box_100mm(), beside), source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert warning.message.startswith("1 of the 2 closed shells of the surface is flat")
    assert warning.message.endswith("delete it in CAD")

    second = _double_triangle([[8, 0, 8], [12, 0, 8], [8, 2, 9]])
    turned = _box([1.0, 0.0, 0.0], [1.05, 0.05, 0.05], inward=True)
    (both,) = check_surface_mesh(_mesh(_box_100mm(), beside, second, turned), source_unit="m")
    assert both.message.startswith("2 of the 4 closed shells of the surface are flat")
    assert "delete them in CAD; 1 other body has normals pointing inwards" in both.message


def test_a_flat_shell_that_crosses_a_body_is_not_called_a_void() -> None:
    crossing = _double_triangle([[1, 1, 1], [8, 1, 1], [1, 2, 2]])
    mesh = _mesh(_box_100mm(), crossing)
    overlap = check_surface_mesh(mesh, source_unit="m")[-1]
    assert overlap.code is ImportWarningCode.OVERLAPPING_SHELLS
    assert overlap.message == (
        "2 of the 2 closed shells of the surface (separate bodies) intersect or lie inside one "
        "another; 1 of them is flat without any volume: delete it in CAD and import the model again"
    )
    # With two crossing bodies the advice for these stays.
    second = _box([0.05, 0.05, 0.05], [0.2, 0.2, 0.2])
    mesh = _mesh(_box_100mm(), second, crossing)
    text = check_surface_mesh(mesh, source_unit="m")[-1].message
    assert "1 of them is flat without any volume: delete it in CAD; the analysis uses" in text


@pytest.mark.parametrize("role", [ShellRole.BODY, ShellRole.VOID])
def test_the_rounded_volume_of_a_flat_shell_says_nothing_about_its_normals(
    monkeypatch: pytest.MonkeyPatch, role: ShellRole
) -> None:
    second = _box([0.05, 0.05, 0.05], [0.2, 0.2, 0.2])
    mesh = _mesh(_box_100mm(), second, _double_triangle([[1, 1, 1], [8, 1, 1], [1, 2, 2]]))
    found = find_shells(mesh)
    sheet = dataclasses.replace(found.shells[2], volume_m3=-1e-22, role=role)
    rounded = dataclasses.replace(found, shells=(*found.shells[:2], sheet))
    monkeypatch.setattr(shells_module, "find_shells", lambda mesh: rounded)
    monkeypatch.setattr(shells_module, "overlapping_shells", lambda mesh, structure: (0, 1, 2))
    text = check_surface_mesh(mesh, source_unit="m")[-1].message
    assert "1 of them is flat" in text
    assert "void because" not in text
    assert "first correct the bodies" not in text


def test_a_sheet_alone_is_flat_when_only_the_whole_surface_rounds_to_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mesh = _mesh(_double_triangle([[8, 0, 0], [12, 0, 0], [8, 2, 1]]))
    assert mesh.volume_m3 <= 0.0
    found = find_shells(mesh)
    above = dataclasses.replace(found.shells[0], volume_m3=1e-22)
    rounded = dataclasses.replace(found, shells=(above,))
    monkeypatch.setattr(shells_module, "find_shells", lambda mesh: rounded)
    messages = [found.message for found in check_surface_mesh(mesh, source_unit="m")]
    assert any(text.startswith("the surface is closed but flat") for text in messages)


def test_a_flat_shell_beside_an_inverted_body_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    turned = _box([0.0, 0.0, 0.0], [0.1, 0.1, 0.1], inward=True)
    mesh = _mesh(turned, _double_triangle([[8, 0, 0], [12, 0, 0], [8, 2, 1]]))
    found = find_shells(mesh)
    above = dataclasses.replace(found.shells[1], volume_m3=1e-22)
    rounded = dataclasses.replace(found, shells=(found.shells[0], above))
    monkeypatch.setattr(shells_module, "find_shells", lambda mesh: rounded)
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.message.startswith("1 of the 2 closed shells of the surface is flat")
    assert "1 other body has normals pointing inwards" in warning.message


def test_every_flat_shell_is_counted_whatever_the_rounding_of_its_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheets = [_double_triangle([[8, 0, z], [12, 0, z], [8, 2, z + 1]]) for z in (0, 8)]
    mesh = _mesh(_box_100mm(), *sheets)
    found = find_shells(mesh)
    above = dataclasses.replace(found.shells[1], volume_m3=1e-22)
    rounded = dataclasses.replace(found, shells=(found.shells[0], above, found.shells[2]))
    monkeypatch.setattr(shells_module, "find_shells", lambda mesh: rounded)
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.message.startswith("2 of the 3 closed shells of the surface are flat")


def test_flat_shells_change_no_warning_code(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the text depends on the flatness: a volume that was shown is not withheld.
    beside = _double_triangle([[8, 0, 0], [12, 0, 0], [8, 2, 1]])
    crossing = _double_triangle([[1, 1, 1], [8, 1, 1], [1, 2, 2]])
    for part in (beside, crossing):
        mesh = _mesh(_box_100mm(), part)
        found = _codes(mesh)
        with monkeypatch.context() as patch:
            patch.setattr("mrfoundry.geometry.surface_mesh._is_flat", lambda *_: False)
            assert _codes(mesh) == found
    # A sheet whose rounded volume is above zero gives no warning, as before.
    mesh = _mesh(_box_100mm(), beside)
    one, sheet = find_shells(mesh).shells
    rounded = ShellStructure(
        (one, dataclasses.replace(sheet, volume_m3=1e-22)), find_shells(mesh).face_shell, True
    )
    monkeypatch.setattr("mrfoundry.geometry.shells.find_shells", lambda mesh: rounded)
    assert _codes(mesh) == set()


def test_a_body_whose_volumes_cancel_is_not_flat() -> None:
    # Two wedges of a bow tie, one of them inside out: the volume is 0, but there is metal.
    ring = np.array([[0, 0], [4, 4], [4, 0], [0, 4]]) / 32.0
    corners_m = np.vstack([np.column_stack([ring + 8.0, np.full(4, z)]) for z in (0.0, 0.125)])
    sides = [(i, (i + 1) % 4, 4 + (i + 1) % 4, 4 + i) for i in range(4)]
    faces = [t for a, b, c, d in sides for t in ((a, b, c), (a, c, d))]
    faces += [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7)]
    messages = [
        w.message
        for w in check_surface_mesh(
            _mesh(_box_100mm(), (corners_m, np.array(faces))), source_unit="m"
        )
    ]
    assert messages
    assert not any("flat" in message for message in messages)


def test_void_is_not_an_inverted_body() -> None:
    # A hollow box: the inner shell faces inwards but is a void, not an inverted body.
    mesh = _mesh(_box_100mm(), _box([0.02, 0.02, 0.02], [0.08, 0.08, 0.08], inward=True))
    assert [shell.role for shell in find_shells(mesh).shells] == [ShellRole.BODY, ShellRole.VOID]
    assert _codes(mesh) == set()


def _flipped(mesh: SurfaceMesh) -> SurfaceMesh:
    """The same surface with every normal reversed (a common export error)."""
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1], merge_vertices=False)


def test_inverted_hollow_body_keeps_its_void() -> None:
    # Issue #1612: with every normal reversed the void shell has the positive volume. It was
    # taken for a body and the void was filled.
    correct = _mesh(_box_100mm(), _box([0.02] * 3, [0.08] * 3, inward=True))
    mesh = _flipped(correct)
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.VOID]
    # The volumes keep the sign of the orientation in the file.
    assert [shell.volume_m3 for shell in structure.shells] == pytest.approx([-0.001, 0.06**3])
    assert structure.material_volume_m3 == pytest.approx(0.001 - 0.06**3, rel=1e-12)
    assert np.all(structure.face_weights == -1)
    assert overlapping_shells(mesh, structure) == ()
    # Only the orientation is wrong: there are no bodies to merge in CAD.
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INVERTED
    assert warning.message.startswith("the surface is closed but its normals point inwards")
    points = mesh.triangles_m.mean(axis=1)
    assert on_material_boundary(mesh, structure, points, np.arange(len(points))).all()


@pytest.mark.parametrize(
    "parts",
    [
        # A body in a void, which has a void of its own.
        (
            _box_100mm(),
            _box([0.01] * 3, [0.09] * 3, inward=True),
            _box([0.02] * 3, [0.08] * 3),
            _box([0.03] * 3, [0.07] * 3, inward=True),
        ),
        # The void shell first in the file.
        (_box([0.02] * 3, [0.08] * 3, inward=True), _box_100mm()),
        # A hollow body next to a solid one.
        (_box_100mm(), _box([0.02] * 3, [0.08] * 3, inward=True), _box_100mm(dx_m=0.2)),
        # Two overlapping bodies, one of them hollow.
        (_box_100mm(), _box([0.02] * 3, [0.04] * 3, inward=True), _box_100mm(dx_m=0.05)),
        # Bodies without a void.
        (_box_100mm(), _box_100mm(dx_m=0.2)),
        (_box_100mm(), _box([0.03] * 3, [0.07] * 3)),
    ],
    ids=[
        "nested",
        "void-first",
        "hollow-and-solid",
        "overlapping",
        "two-solids",
        "body-in-body",
    ],
)
def test_a_wholly_inverted_model_has_the_roles_of_the_correct_one(parts: tuple[Part, ...]) -> None:
    correct = _mesh(*parts)
    inverted = _flipped(correct)
    expected, structure = find_shells(correct), find_shells(inverted)
    assert [s.role for s in structure.shells] == [s.role for s in expected.shells]
    assert structure.material_volume_m3 == pytest.approx(expected.material_volume_m3, rel=1e-12)
    assert overlapping_shells(inverted, structure) == overlapping_shells(correct, expected)
    assert _codes(inverted) == _codes(correct) | {ImportWarningCode.INVERTED}


def test_correct_hollow_body_next_to_a_larger_inverted_one_keeps_its_void() -> None:
    # The signed volume of the surface is negative, but the model is not inverted as a
    # whole: the hollow body is correct, and flipping it would fill its void.
    mesh = _mesh(
        _box_100mm(),
        _box([0.02] * 3, [0.08] * 3, inward=True),
        _box([0.2, 0.0, 0.0], [0.4, 0.2, 0.2], inward=True),
    )
    assert mesh.volume_m3 < 0.0
    structure = find_shells(mesh)
    roles = [shell.role for shell in structure.shells]
    assert roles == [ShellRole.BODY, ShellRole.VOID, ShellRole.BODY]
    assert structure.material_volume_m3 == pytest.approx(0.001 - 0.06**3 + 0.008, rel=1e-12)
    assert _codes(mesh) == {ImportWarningCode.INVERTED}


def test_correct_riser_sunk_into_an_inverted_casting_stays_a_body() -> None:
    # The signed volume is negative and most of the riser lies inside the casting, but it
    # reaches out of it, so it is no void: flipping would cut it out of the casting.
    mesh = _mesh(
        _box([0.0] * 3, [0.1] * 3, inward=True),
        _box([0.02, 0.02, 0.04], [0.08, 0.08, 0.12]),
    )
    assert mesh.volume_m3 < 0.0
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]
    assert _codes(mesh) == {ImportWarningCode.INVERTED, ImportWarningCode.OVERLAPPING_SHELLS}


@pytest.mark.parametrize("inward", [False, True])
def test_a_body_that_counts_as_a_void_is_named_as_cut_out(inward: bool) -> None:
    # Issue #3030: with normals inwards the second box is taken for a void and cut out, while the
    # text said that the analysis uses the union.
    mesh = _mesh(
        _box([0.0] * 3, [0.06] * 3), _box([0.04, 0.02, 0.02], [0.08, 0.04, 0.04], inward=inward)
    )
    roles = [shell.role for shell in find_shells(mesh).shells]
    assert roles == [ShellRole.BODY, ShellRole.VOID if inward else ShellRole.BODY]
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert warning.code is ImportWarningCode.OVERLAPPING_SHELLS
    text = "1 of them counts as a void because of the direction of its normals"
    assert (text in warning.message) is inward
    assert ("if one is meant as a body, reverse its normals" in warning.message) is inward


def test_two_voids_that_overlap_are_named_as_such() -> None:
    mesh = _mesh(
        _box_100mm(),
        _box([0.02] * 3, [0.06] * 3, inward=True),
        _box([0.05] * 3, [0.08] * 3, inward=True),
    )
    (warning,) = check_surface_mesh(mesh, source_unit="mm")
    assert "2 of them count as voids" in warning.message


def test_an_inverted_body_larger_than_the_correct_one_does_not_blame_the_whole_surface() -> None:
    # Like the boxes of issue #2964, without common edges. Turning the whole surface would cut the
    # first box out instead.
    mesh = _mesh(
        _box([0.0, 0.02, 0.03], [0.01, 0.05, 0.05]),
        _box([0.001, 0.029, 0.031], [0.021, 0.049, 0.049], inward=True),
    )
    (warning,) = (
        w
        for w in check_surface_mesh(mesh, source_unit="mm")
        if w.code is ImportWarningCode.INVERTED
    )
    assert "reverse the normals of that body in CAD, not those of the whole surface" in (
        warning.message
    )


def test_inverted_hollow_body_next_to_a_correct_one_is_not_flipped() -> None:
    # The void lies inside the inverted body, but the small correct body does not, so the model
    # is not inverted as a whole and keeps the roles of the file: the void counts as a body.
    mesh = _mesh(
        _box([0.0] * 3, [0.1] * 3, inward=True),
        _box([0.02] * 3, [0.08] * 3),
        _box([0.2, 0.0, 0.0], [0.22, 0.02, 0.02]),
    )
    assert mesh.volume_m3 < 0.0
    structure = find_shells(mesh)
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY] * 3
    assert _codes(mesh) == {ImportWarningCode.INVERTED, ImportWarningCode.OVERLAPPING_SHELLS}


def test_open_inverted_surface_is_not_flipped() -> None:
    # A shell with a hole encloses no volume, so its sign says nothing about the model.
    outer_vertices, outer_faces = _box_100mm()
    inner_vertices, inner_faces = _box([0.02] * 3, [0.08] * 3, inward=True)
    correct = _mesh((outer_vertices, outer_faces[1:]), (inner_vertices, inner_faces))
    structure = find_shells(_flipped(correct))
    assert structure.oriented
    assert [shell.role for shell in structure.shells] == [ShellRole.BODY, ShellRole.BODY]


def _overlap_text(*parts: Part) -> str:
    warnings = check_surface_mesh(_mesh(*parts), source_unit="mm")
    (text,) = (w.message for w in warnings if w.code is ImportWarningCode.OVERLAPPING_SHELLS)
    return text


BLOCK = _box([0.0, 0.0, 0.0], [0.12, 0.08, 0.04])


@pytest.mark.parametrize(
    "bodies",
    [
        pytest.param([BLOCK], id="in one body"),
        pytest.param(
            [
                _box([0.0, 0.0, 0.0], [0.07, 0.08, 0.04]),
                _box([0.05, 0.0, 0.0], [0.12, 0.08, 0.04]),
            ],
            id="in the union of two bodies",
        ),
    ],
)
def test_a_void_with_wrong_normals_is_named_before_the_advice_to_merge(bodies: list[Part]) -> None:
    # Issue #2522: the void is filled as a second body, and merging the bodies deletes it.
    text = _overlap_text(*bodies, _box([0.03, 0.02, 0.01], [0.09, 0.06, 0.03]))
    advice = (
        "merge the bodies that form one casting in CAD",
        "but do not merge a void or the space of a core, which would delete it",
        "the normals of a void must point into it, else it is filled with metal",
        "reverse them if they do not",
    )
    places = [text.index(part) for part in advice]
    assert places == sorted(places)
    assert text.startswith(f"{len(bodies) + 1} of the {len(bodies) + 1} closed shells")
    assert "is not that of the union" in text
    assert "first correct" not in text


def test_an_inverted_body_around_a_sound_void_is_to_be_corrected_first() -> None:
    # The normals of the void are right, and turning them would leave it filled.
    vertices, faces = BLOCK
    void = _box([0.03, 0.02, 0.01], [0.09, 0.06, 0.03], inward=True)
    text = _overlap_text((vertices, faces[:, ::-1]), void, _box([0.2, 0.0, 0.0], [0.4, 0.2, 0.2]))
    first = text.index("first correct the bodies whose normals point inwards")
    assert first < text.index("the normals of a void must point")


def test_one_inverted_body_of_two_that_overlap_is_to_be_corrected_first() -> None:
    # Sunk by less than half: deeper, it would be taken for a void.
    vertices, faces = _box([0.1, 0.02, 0.01], [0.2, 0.06, 0.03])
    text = _overlap_text(BLOCK, (vertices, faces[:, ::-1]))
    assert text.startswith("2 of the 2 closed shells")
    assert "first correct the bodies whose normals point inwards" in text
    assert "and import the model again" in text


def test_an_inverted_body_that_overlaps_nothing_does_not_change_the_text() -> None:
    vertices, faces = _box([0.3, 0.0, 0.0], [0.35, 0.05, 0.05])
    text = _overlap_text(
        BLOCK, _box([0.03, 0.02, 0.01], [0.09, 0.06, 0.03]), (vertices, faces[:, ::-1])
    )
    assert text.startswith("2 of the 3 closed shells")
    assert "first correct" not in text


@pytest.mark.parametrize(
    "bodies",
    [
        pytest.param(
            [
                _box([0.0, 0.0, 0.0], [0.07, 0.08, 0.04]),
                _box([0.05, 0.0, 0.0], [0.12, 0.08, 0.04]),
            ],
            id="void in the union of two bodies",
        ),
        pytest.param([BLOCK, _box([0.05, 0.01, 0.005], [0.06, 0.07, 0.035])], id="rib"),
    ],
)
def test_a_sound_void_that_overlaps_is_not_to_be_turned(bodies: list[Part]) -> None:
    # Its volume is negative as it has to be: turning it would fill it again.
    text = _overlap_text(*bodies, _box([0.03, 0.02, 0.01], [0.09, 0.06, 0.03], inward=True))
    assert "first correct" not in text
    assert "reverse them if they do not" in text


@pytest.mark.parametrize("low_m", [0.04, 0.02], ids=["loose", "on the wall of the void"])
def test_a_body_in_a_sound_void_gives_no_warning(low_m: float) -> None:
    void = _box([0.02, 0.02, 0.02], [0.08, 0.08, 0.08], inward=True)
    core = _box([low_m, 0.04, 0.04], [0.06, 0.06, 0.06])
    hole = _box([0.045, 0.045, 0.045], [0.055, 0.055, 0.055], inward=True)
    for inner in ((), (core,), (core, hole)):
        assert _codes(_mesh(_box_100mm(), void, *inner)) == set()


def test_double_sided_triangle_next_to_a_body_is_reported() -> None:
    # A closed shell of two opposite triangles encloses no volume; next to a real body the
    # whole surface still has a positive volume.
    corners = np.array([[0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.2, 0.1, 0.0]])
    mesh = _mesh(_box_100mm(), (corners, np.array([[0, 1, 2], [0, 2, 1]])))
    assert _codes(mesh) == {ImportWarningCode.INVERTED}


def test_inconsistent_orientation_gives_no_weights() -> None:
    vertices, faces = _box_100mm()
    faces = faces.copy()
    faces[0] = faces[0, ::-1]
    mesh = _mesh(_box_100mm(dx_m=0.05), (vertices, faces))
    structure = find_shells(mesh)
    assert not structure.oriented
    assert structure.face_weights is None
    assert all(shell.role is ShellRole.BODY for shell in structure.shells)
    # The import already reports the orientation; the overlap test needs the roles.
    assert _codes(mesh) == {ImportWarningCode.INCONSISTENT_WINDING}


def test_shells_follow_the_order_of_the_triangles() -> None:
    mesh = _mesh(_box_100mm(dx_m=0.2), _box_100mm())
    structure = find_shells(mesh)
    np.testing.assert_array_equal(structure.face_shell, np.repeat([0, 1], 12))
    np.testing.assert_array_equal(structure.shells[1].face_indices, np.arange(12, 24))


def test_points_inside_another_body_are_not_on_the_material_boundary() -> None:
    # Two 100 mm boxes overlapping by 50 mm in x: the -x face of the second box lies inside
    # the first box between y, z = 0 and 0.1 (all of it), and the +x face of the first box
    # inside the second; the other faces bound the union.
    mesh = _mesh(_box_100mm(), _box_100mm(dx_m=0.05))
    structure = find_shells(mesh)
    triangles = mesh.triangles_m
    centroids = triangles.mean(axis=1)
    index = np.arange(len(triangles))
    boundary = on_material_boundary(mesh, structure, centroids, index)
    first = structure.face_shell == 0
    internal = (first & np.isclose(centroids[:, 0], 0.1)) | (
        ~first & np.isclose(centroids[:, 0], 0.05)
    )
    assert internal.sum() == 4
    np.testing.assert_array_equal(boundary, ~internal)


@pytest.mark.parametrize("reverse", [False, True], ids=["outwards", "inwards"])
def test_a_shell_that_crosses_itself_encloses_the_overlap_twice(reverse: bool) -> None:
    # Issue #2461: two overlapping boxes taken as one shell. Odd and even crossings would
    # take the overlap for the outside.
    vertices, faces = _box_100mm()
    both = np.vstack([vertices, vertices + np.array([0.05, 0.0, 0.0])])
    joined = np.vstack([faces, faces + len(vertices)])
    if reverse:
        joined = joined[:, ::-1]
    volume_m3 = (-2.0 if reverse else 2.0) * 1e-3
    shell = shells_module._ShellGeometry(both, joined, both[joined], volume_m3)
    points = np.array([[x, 0.05, 0.05] for x in (-0.01, 0.02, 0.07, 0.13, 0.16)])
    np.testing.assert_array_equal(shells_module._enclosures(points, shell, 1.0), [0, 1, 2, 1, 0])

    mesh = SurfaceMesh.from_arrays(both, joined, merge_vertices=False)
    one = Shell(face_indices=np.arange(24), volume_m3=volume_m3, role=ShellRole.BODY)
    structure = ShellStructure((one,), np.zeros(24, dtype=np.int64), oriented=True)
    centroids = mesh.triangles_m.mean(axis=1)
    covered = covered_by_own_shell(mesh, structure, centroids, np.arange(24))
    inner = np.isclose(centroids[:, 0], 0.1) | np.isclose(centroids[:, 0], 0.05)
    inner &= np.ptp(mesh.triangles_m[:, :, 0], axis=1) == 0.0
    np.testing.assert_array_equal(covered, inner)
    assert inner.sum() == 4


def test_a_void_in_one_of_two_bodies_in_one_shell_is_filled_by_the_other() -> None:
    # Issue #2461: both boxes hold the void, but it is a void of only one of them. The material
    # count in it is 2 - 1, as for boxes with shells of their own and as in the voxel grid.
    boxes = [_box_100mm(), _box_100mm(dx_m=0.05)]
    mesh = _mesh(*boxes, _box([0.06, 0.03, 0.03], [0.09, 0.07, 0.07], inward=True))
    apart = find_shells(mesh)
    assert [shell.role for shell in apart.shells] == [ShellRole.BODY] * 2 + [ShellRole.VOID]
    one = Shell(np.arange(24), 2e-3, ShellRole.BODY)
    void = apart.shells[2]
    joined = ShellStructure((one, void), np.repeat([0, 1], [24, 12]), oriented=True)
    index = np.arange(36)
    centroids = mesh.triangles_m.mean(axis=1)
    on_void = on_material_boundary(mesh, joined, centroids, index)[24:]
    np.testing.assert_array_equal(on_void, on_material_boundary(mesh, apart, centroids, index)[24:])
    assert not on_void.any()


def test_a_kept_material_boundary_prepares_the_shells_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #2329: the generator asks about a few points many times.
    ball = t0.sphere(0.05).mesh
    vertices, faces = np.asarray(ball.vertices_m), np.asarray(ball.faces)
    shift = np.array([0.04, 0.003, 0.002])
    mesh = _mesh((vertices, faces), (vertices + shift, faces), _box([0.2] * 3, [0.3] * 3))
    structure = find_shells(mesh)
    points = mesh.triangles_m.mean(axis=1)
    index = np.arange(len(points))
    expected = on_material_boundary(mesh, structure, points, index)
    assert 0 < np.count_nonzero(expected) < len(expected)

    built = 0
    geometry = shells_module._ShellGeometry

    def counted(*args: object) -> object:
        nonlocal built
        built += 1
        return geometry(*args)  # type: ignore[arg-type]

    sorted_grids = 0
    sort = shells_module._sorted_entries

    def counted_sort(*args: object) -> object:
        nonlocal sorted_grids
        sorted_grids += 1
        return sort(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(shells_module, "_ShellGeometry", counted)
    monkeypatch.setattr(shells_module, "_sorted_entries", counted_sort)
    boundary = MaterialBoundary(mesh, structure)
    parts = [boundary(points[i::7], index[i::7]) for i in range(7)]
    assert built == len(structure.shells) == 3
    assert sorted_grids == 2  # no point lies in the box of the separate body
    for i, part in enumerate(parts):
        np.testing.assert_array_equal(part, expected[i::7])

    # One call does not prepare the shells for more.
    monkeypatch.setattr(geometry, "columns", property(lambda shell: pytest.fail("kept")))
    np.testing.assert_array_equal(on_material_boundary(mesh, structure, points, index), expected)


def test_a_kept_broad_phase_takes_larger_cells_when_the_first_ones_are_too_many(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ball = t0.sphere(0.05).mesh

    def columns() -> shells_module._Columns | None:
        return shells_module._ShellGeometry(
            ball.vertices_m, ball.faces, ball.triangles_m, 1.0
        ).columns

    first = columns()
    assert first is not None
    monkeypatch.setattr(shells_module, "_MAX_CELL_ENTRIES", len(first.sorted_entries[0]) - 1)
    second = columns()
    assert second is not None
    np.testing.assert_array_equal(second.cell, 2.0 * first.cell)


def test_a_fine_patch_of_a_coarse_shell_gets_a_broad_phase_of_its_own() -> None:
    # Most triangles are long strips, so the cells are far larger than those of the ball.
    ball = t0.sphere(0.005).mesh
    strips = np.array([[[0.0, y, 1.0], [1.0, y, 1.0], [1.0, y + 0.1, 1.0]] for y in range(-50, 50)])
    strips = np.tile(strips * [1.0, 0.01, 1.0], (2 * len(ball.faces) // 100 + 1, 1, 1))
    corners = np.concatenate([ball.triangles_m, strips])
    faces = np.arange(3 * len(corners)).reshape(-1, 3)
    shell = shells_module._ShellGeometry(corners.reshape(-1, 3), faces, corners, 1.0)
    points = np.random.default_rng(2329).uniform(-0.005, 0.005, (500, 3))
    points += 0.5 * (ball.vertices_m.min(axis=0) + ball.vertices_m.max(axis=0))
    boxes = np.repeat((points * [1.0, 1.0, 0.0])[:, None, :], 2, axis=1)
    assert shell.columns is not None
    assert shell.columns.pairs(boxes) is None
    kept = shells_module._enclosures(points, shell, 1.0, keep_columns=True)
    np.testing.assert_array_equal(kept, shells_module._enclosures(points, shell, 1.0))
    assert 0 < np.count_nonzero(kept) < len(points)


@pytest.mark.parametrize("max_entries", [None, 50], ids=["grid", "no-grid"])
def test_the_kept_broad_phase_does_not_change_the_point_in_shell_test(
    monkeypatch: pytest.MonkeyPatch, max_entries: int | None
) -> None:
    ball = t0.sphere(0.05).mesh
    if max_entries is not None:
        monkeypatch.setattr(shells_module, "_MAX_CELL_ENTRIES", max_entries)
    shell = shells_module._ShellGeometry(ball.vertices_m, ball.faces, ball.triangles_m, 1.0)
    points = np.random.default_rng(2329).uniform(-0.06, 0.06, (2000, 3))
    points += 0.5 * (ball.vertices_m.min(axis=0) + ball.vertices_m.max(axis=0))
    plain = shells_module._enclosures(points, shell, ball.diagonal_m)
    kept = shells_module._enclosures(points, shell, ball.diagonal_m, keep_columns=True)
    assert 0 < np.count_nonzero(plain) < len(points)
    np.testing.assert_array_equal(kept, plain)
    assert (shell.columns is None) == (max_entries is not None)


@pytest.mark.parametrize("chunk", [None, 100], ids=["one-chunk", "chunks"])
def test_a_shell_of_few_triangles_gives_the_same_result_without_a_grid(
    monkeypatch: pytest.MonkeyPatch, chunk: int | None
) -> None:
    # Points in, on and around two boxes that overlap, in one shell.
    vertices, faces = _box_100mm()
    both = np.vstack([vertices, vertices + np.array([0.02, 0.05, 0.03])])
    joined = np.vstack([faces, faces + len(vertices)])
    assert len(joined) <= shells_module._FEW_TRIANGLES
    shell = shells_module._ShellGeometry(both, joined, both[joined], 2e-3)
    random = np.random.default_rng(2711).uniform(-0.02, 0.17, (3000, 3))
    points = np.concatenate([random, both])
    if chunk is not None:
        monkeypatch.setattr(shells_module, "_PAIR_CHUNK", chunk)
        monkeypatch.setattr(shells_module, "_BOX_PAIR_CHUNK", chunk)
    direct = shells_module._enclosures(points, shell, 1.0)
    monkeypatch.setattr(shells_module, "_FEW_TRIANGLES", 0)
    np.testing.assert_array_equal(direct, shells_module._enclosures(points, shell, 1.0))
    assert set(direct.tolist()) == {0, 1, 2}


def test_the_material_count_is_the_sum_over_all_shells() -> None:
    # Points in no order, some on the boxes of the shells, some outside all of them.
    mesh = _mesh(
        _box_100mm(),
        _box([0.02] * 3, [0.06] * 3, inward=True),
        _box([0.04] * 3, [0.08] * 3, inward=True),
        _box([0.05, 0.05, 0.05], [0.2, 0.07, 0.07]),
    )
    boundary = MaterialBoundary(mesh, find_shells(mesh))
    random = np.random.default_rng(2711).uniform(-0.02, 0.22, (3000, 3))
    points = np.concatenate([random, mesh.vertices_m, [[-1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]])
    expected = np.zeros(len(points), dtype=np.int64)
    for role_sign, geometry in boundary._shells:
        expected += role_sign * shells_module._enclosures(points, geometry, mesh.diagonal_m)
    np.testing.assert_array_equal(boundary._material_count(points), expected)
    assert set(expected.tolist()) == {-1, 0, 1, 2}


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_a_point_that_is_not_finite_is_an_error_between_voids(value: float) -> None:
    mesh = _mesh(
        _box_100mm(),
        _box([0.02] * 3, [0.06] * 3, inward=True),
        _box([0.04] * 3, [0.08] * 3, inward=True),
    )
    boundary = MaterialBoundary(mesh, find_shells(mesh))
    with pytest.raises(ValueError, match="points must be finite"):
        boundary.between_voids(np.array([[value, 0.05, 0.05]]), np.array([12]))


def test_every_point_is_on_the_boundary_of_a_single_body_or_a_void() -> None:
    sphere = t0.sphere(0.05).mesh
    points = sphere.triangles_m.mean(axis=1)
    index = np.arange(len(points))
    assert on_material_boundary(sphere, find_shells(sphere), points, index).all()
    hollow = _mesh(_box_100mm(), _box([0.03] * 3, [0.07] * 3, inward=True))
    points = hollow.triangles_m.mean(axis=1)
    index = np.arange(len(points))
    assert on_material_boundary(hollow, find_shells(hollow), points, index).all()


def _random_boxes(rng: np.random.Generator, count: int, *, points: bool = False) -> np.ndarray:
    """Random axis-aligned boxes in a 1 m cube, shape ``(count, 2, 3)``."""
    lo = rng.uniform(0.0, 1.0, (count, 3))
    size = np.zeros((count, 3)) if points else rng.uniform(0.0, 0.2, (count, 3))
    return np.stack([lo, lo + size], axis=1)


def _brute_force_pairs(a: np.ndarray, b: np.ndarray, tolerance_m: float) -> set[tuple[int, int]]:
    meet = np.all(
        (a[:, None, 0] <= b[None, :, 1] + tolerance_m)
        & (b[None, :, 0] <= a[:, None, 1] + tolerance_m),
        axis=2,
    )
    return {(int(i), int(j)) for i, j in zip(*np.nonzero(meet), strict=True)}


_SMALL_CAP = 64


def _record_grid_pairs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[np.ndarray, np.ndarray]]:
    """Record the cell keys that every call of ``_grid_pairs`` holds.

    Returns:
        The cell keys of the boxes of ``a`` and of ``b`` that every call of ``_grid_pairs``
        holds at once, filled as they come.
    """
    grid_pairs = shells_module._grid_pairs
    held: list[tuple[np.ndarray, np.ndarray]] = []

    def recorded_grid_pairs(a, b, cells_a, sorted_b, dims, *args):  # type: ignore[no-untyped-def]
        first, extent, counts = cells_a
        keys_a, _ = shells_module._cell_entries(first, extent, counts, dims)
        held.append((keys_a, sorted_b[0]))
        return grid_pairs(a, b, cells_a, sorted_b, dims, *args)

    monkeypatch.setattr(shells_module, "_grid_pairs", recorded_grid_pairs)
    return held


def _small_cap_with_guard(monkeypatch: pytest.MonkeyPatch) -> list[tuple[np.ndarray, np.ndarray]]:
    """Lower the cell entry cap and stop a cell-size loop that never ends.

    Returns:
        The cell keys of the boxes of ``a`` and of ``b`` that every call of ``_grid_pairs``
        holds at once, filled as they come.
    """
    monkeypatch.setattr(shells_module, "_MAX_CELL_ENTRIES", _SMALL_CAP)
    cell_ranges = shells_module._cell_ranges
    calls = 0

    def counted_cell_ranges(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls > 1000:
            raise RuntimeError("the cell-size loop of _box_pairs does not end")
        return cell_ranges(*args, **kwargs)

    monkeypatch.setattr(shells_module, "_cell_ranges", counted_cell_ranges)
    return _record_grid_pairs(monkeypatch)


@pytest.mark.parametrize(
    ("count_a", "count_b", "points", "tolerance_m"),
    [
        (30, 20, False, 0.0),  # fewer boxes than the cap, more cell entries
        (40, 30, False, 0.0),  # a and b together just above the cap
        (60, 50, False, 0.01),
        (80, 70, True, 0.0),  # point boxes, as in a point-in-shell test
        (30, 100, False, 0.0),  # b alone above the cap
        (100, 100, True, 0.0),  # both above the cap
    ],
)
def test_box_pairs_beyond_the_cell_entry_cap_ends_and_finds_every_pair(
    monkeypatch: pytest.MonkeyPatch, count_a: int, count_b: int, points: bool, tolerance_m: float
) -> None:
    # Issue #1606: every box takes at least one cell entry, so when the boxes alone exceed
    # the cap, doubling the cell size never brought the entries under it; just below the
    # cap it put nearly all boxes in one cell.
    held = _small_cap_with_guard(monkeypatch)
    rng = np.random.default_rng(1606)
    a = _random_boxes(rng, count_a, points=points)
    b = _random_boxes(rng, count_b)
    yielded = [
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, tolerance_m)
        for i, j in zip(pa, pb, strict=True)
    ]
    expected = _brute_force_pairs(a, b, tolerance_m)
    assert expected
    assert set(yielded) == expected
    if points and tolerance_m == 0.0:
        assert len(yielded) == len(expected)
    assert all(len(keys_a) + len(keys_b) <= _SMALL_CAP for keys_a, keys_b in held)


def test_box_pairs_beyond_the_cap_with_a_box_over_many_cells(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = _small_cap_with_guard(monkeypatch)
    rng = np.random.default_rng(16061)
    a = _random_boxes(rng, 50)
    a[0] = [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]  # spans the whole grid
    b = _random_boxes(rng, 40, points=True)
    yielded = {
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, 0.0)
        for i, j in zip(pa, pb, strict=True)
    }
    assert yielded == _brute_force_pairs(a, b, 0.0)
    assert all(len(keys_a) + len(keys_b) <= _SMALL_CAP for keys_a, keys_b in held)


def _candidate_pairs(keys_a: np.ndarray, keys_b: np.ndarray) -> int:
    """Box pairs that share a cell, counted once per shared cell."""
    cells_b, per_cell_b = np.unique(keys_b, return_counts=True)
    index = np.minimum(np.searchsorted(cells_b, keys_a), len(cells_b) - 1)
    return int(np.where(cells_b[index] == keys_a, per_cell_b[index], 0).sum())


def test_box_pairs_below_the_cap_keep_a_fine_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    # Fewer boxes than the cap, but more cell entries: doubling the cell size until the
    # entries fit put nearly every box in one cell, so the broad phase tested all pairs
    # (issue #1606). Doubling must stop once it no longer halves the entries.
    held = _small_cap_with_guard(monkeypatch)
    rng = np.random.default_rng(16061)
    a = _random_boxes(rng, 45, points=True)
    b = _random_boxes(rng, 18)  # 63 boxes: one entry each is just under the cap of 64
    yielded = {
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, 0.0)
        for i, j in zip(pa, pb, strict=True)
    }
    assert yielded == _brute_force_pairs(a, b, 0.0)
    candidates = sum(_candidate_pairs(keys_a, keys_b) for keys_a, keys_b in held)
    assert candidates <= len(a) * len(b) // 4


def _sheet(rng: np.random.Generator, count: int, *, points: bool, axis: int) -> np.ndarray:
    """Point boxes, or boxes up to 2 mm wide, on the plane through 0 across ``axis``.

    The sheet fills a 0.2 m square; the boxes have no thickness across it.
    """
    lo = rng.uniform(0.0, 0.2, (count, 3))
    lo[:, 2] = 0.0
    size = np.zeros((count, 3)) if points else rng.uniform(0.0, 0.002, (count, 3))
    size[:, 2] = 0.0
    boxes = np.stack([lo, lo + size], axis=1)
    return np.roll(boxes, axis - 2, axis=2)


def _tall_boxes(
    rng: np.random.Generator, count: int, *, axis: int, width_m: float = 0.02
) -> np.ndarray:
    """Boxes 0.2 m long along ``axis`` and up to ``width_m`` wide across it, half through 0."""
    lo = rng.uniform(0.0, 0.2, (count, 3))
    lo[:, 2] = rng.uniform(-0.3, 0.1, count)
    size = rng.uniform(0.0, width_m, (count, 3))
    size[:, 2] = 0.2
    boxes = np.stack([lo, lo + size], axis=1)
    return np.roll(boxes, axis - 2, axis=2)


@pytest.mark.parametrize("axis", [0, 1, 2], ids=["x", "y", "z"])
@pytest.mark.parametrize(
    ("points", "tolerance_m", "small_cap"),
    [
        (True, 0.0, False),  # the rays of a point-in-shell test
        (False, 0.001, False),  # the edges of a crossing test
        (True, 0.0, True),
        (False, 0.001, True),
    ],
    ids=["points", "boxes", "points-small-cap", "boxes-small-cap"],
)
@pytest.mark.parametrize("tall_first", [True, False], ids=["tall-a", "tall-b"])
def test_box_pairs_of_tall_boxes_over_a_dense_sheet_are_all_found(
    monkeypatch: pytest.MonkeyPatch,
    axis: int,
    points: bool,
    tolerance_m: float,
    small_cap: bool,
    tall_first: bool,
) -> None:
    # Issue #1652, part 1: the pairs must match the brute-force oracle whatever the cell
    # size, also when the entries go past the cap.
    if small_cap:
        _small_cap_with_guard(monkeypatch)
    rng = np.random.default_rng(1652 + axis)
    sheet = _sheet(rng, 300, points=points, axis=axis)
    tall = _tall_boxes(rng, 60, axis=axis)
    a, b = (tall, sheet) if tall_first else (sheet, tall)
    pairs = [
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, tolerance_m)
        for i, j in zip(pa, pb, strict=True)
    ]
    expected = _brute_force_pairs(a, b, tolerance_m)
    assert expected
    assert set(pairs) == expected
    if points and not tall_first:
        # Each pair once: the parity count of the ray test relies on it.
        assert len(pairs) == len(expected)


@pytest.mark.parametrize("axis", [0, 1, 2], ids=["x", "y", "z"])
@pytest.mark.parametrize("points", [True, False], ids=["points", "boxes"])
def test_box_pairs_of_tall_boxes_over_a_dense_sheet_keep_a_fine_grid(
    monkeypatch: pytest.MonkeyPatch, axis: int, points: bool
) -> None:
    # Issue #1652, part 1: the cell size came from the median of the largest side of each
    # box, so boxes 0.2 m tall put the points of a dense sheet under them in 0.2 m cells,
    # and the broad phase tested about half of all pairs (over 400 for each pair found).
    # The cells must follow the lengths of the boxes along each axis.
    held = _record_grid_pairs(monkeypatch)
    rng = np.random.default_rng(16520 + axis)
    tolerance_m = 0.0 if points else 1e-6
    a = _sheet(rng, 4000, points=points, axis=axis)
    b = _tall_boxes(rng, 400, axis=axis)
    pairs = {
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, tolerance_m)
        for i, j in zip(pa, pb, strict=True)
    }
    assert pairs == _brute_force_pairs(a, b, tolerance_m)
    # A pair of boxes shares a few cells, and a few more pairs near it share one.
    candidates = sum(_candidate_pairs(keys_a, keys_b) for keys_a, keys_b in held)
    assert candidates <= 8 * len(pairs)
    # The entries grow with the boxes and the pairs, not with their product.
    entries = sum(len(keys_a) + len(keys_b) for keys_a, keys_b in held)
    assert entries <= 8 * (len(a) + len(b) + len(pairs))


@pytest.mark.parametrize("axis", [0, 1, 2], ids=["x", "y", "z"])
@pytest.mark.parametrize("rounding_m", [1e-17, 1e-8], ids=["double", "single"])
def test_box_pairs_of_sheets_that_are_flat_but_for_rounding_keep_few_cells(
    monkeypatch: pytest.MonkeyPatch, axis: int, rounding_m: float
) -> None:
    # Issue #2592: the end caps of a turned cylinder are as thick as the rounding of their
    # corners. Their median set the cell, and each tall box took a thousand cells. Two sheets
    # 0.1 m apart, as the caps are: the grid covers only the region where both sets lie.
    held = _record_grid_pairs(monkeypatch)
    rng = np.random.default_rng(2592 + axis)
    a = _sheet(rng, 4000, points=False, axis=axis)
    a[:, 0, axis] = np.where(np.arange(len(a)) % 2, 0.1, 0.0)
    a[:, 1, axis] = a[:, 0, axis] + rng.uniform(0.0, rounding_m, len(a))
    b = _tall_boxes(rng, 400, axis=axis)
    pairs = {
        (int(i), int(j))
        for pa, pb in shells_module._box_pairs(a, b, 0.0)
        for i, j in zip(pa, pb, strict=True)
    }
    assert pairs == _brute_force_pairs(a, b, 0.0)
    entries = sum(len(keys_a) + len(keys_b) for keys_a, keys_b in held)
    assert entries <= 8 * (len(a) + len(b) + len(pairs))


def test_short_boxes_far_from_the_origin_still_set_the_cell() -> None:
    # A fine patch of boxes 0.5 mm wide in a body 0.2 m large, 1 km from the origin. That is only a
    # few times the rounding there in single precision, but the lengths are real: cells as large as
    # the few long boxes would put the whole patch in one of them.
    sizes = np.concatenate([np.full((400, 3), 0.0005), np.full((10, 3), 0.2)])
    boxes = np.stack([np.zeros_like(sizes), sizes], axis=1) + 1000.0
    lo, hi = boxes[:, 0].min(axis=0), boxes[:, 1].max(axis=0)
    cell_m = shells_module._cell_size(boxes, boxes, lo, hi, 0.0)
    assert cell_m == pytest.approx(0.0005, rel=1e-3)


@pytest.mark.slow
def test_box_pairs_of_tall_boxes_over_a_large_dense_sheet_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #1652, part 1, at about the size of the probe that did not finish within
    # 10 minutes: a million points of a sheet under 200,000 boxes 0.2 m tall.
    held = _record_grid_pairs(monkeypatch)
    rng = np.random.default_rng(1652)
    a = _sheet(rng, 1_000_000, points=True, axis=2)
    b = _tall_boxes(rng, 200_000, axis=2, width_m=0.001)
    found = sum(len(pa) for pa, _ in shells_module._box_pairs(a, b, 0.0))
    assert found > 0
    candidates = sum(_candidate_pairs(keys_a, keys_b) for keys_a, keys_b in held)
    assert candidates <= 8 * found


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf], ids=["nan", "inf", "-inf"])
def test_a_surface_mesh_with_a_non_finite_vertex_is_rejected(bad: float) -> None:
    # Issue #1651: the shell tests rely on finite vertices; a surface mesh cannot hold others.
    vertices, faces = _box_100mm()
    vertices = vertices.copy()
    vertices[3, 1] = bad
    with pytest.raises(ValueError, match="finite"):
        SurfaceMesh.from_arrays(vertices, faces)
    with pytest.raises(ValueError, match="finite"):
        SurfaceMesh(vertices.astype(np.float64), faces.astype(np.int64))


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("bad", [np.nan, np.inf], ids=["nan", "inf"])
@pytest.mark.parametrize("where", ["a", "b", "tolerance"])
def test_box_pairs_rejects_non_finite_boxes(bad: float, where: str) -> None:
    # Issue #1651: one NaN box made the grid bounds NaN, and no pair came out for any box.
    rng = np.random.default_rng(1651)
    a = _random_boxes(rng, 20)
    b = _random_boxes(rng, 20)
    tolerance_m = 0.0
    if where == "a":
        a[7, 1, 2] = bad
    elif where == "b":
        b[3, 0, 0] = bad
    else:
        tolerance_m = bad
    with pytest.raises(ValueError, match="finite"):
        list(shells_module._box_pairs(a, b, tolerance_m))


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("bad", [np.nan, np.inf], ids=["nan", "inf"])
@pytest.mark.parametrize("two_bodies", [True, False], ids=["two-bodies", "one-body"])
def test_on_material_boundary_rejects_non_finite_points(bad: float, two_bodies: bool) -> None:
    # Issue #1651: a NaN point fell out of the ray test and was reported on the boundary.
    parts = (_box_100mm(), _box_100mm(dx_m=0.05)) if two_bodies else (_box_100mm(),)
    mesh = _mesh(*parts)
    structure = find_shells(mesh)
    points = mesh.triangles_m[:2].mean(axis=1)
    points[1, 0] = bad
    with pytest.raises(ValueError, match="finite"):
        on_material_boundary(mesh, structure, points, np.array([0, 1]))


def test_coordinates_too_large_for_the_overlap_test_raise() -> None:
    # Issue #1651: finite vertices this large overflow the diagonal and the test points,
    # which then dropped out of the ray test and the broad phase without notice.
    merged = _mesh(_box_100mm(), _box_100mm(dx_m=0.05))
    mesh = SurfaceMesh(merged.vertices_m * 1e300, merged.faces.copy())
    with np.errstate(all="ignore"):
        structure = find_shells(mesh)
        with pytest.raises(ValueError, match="finite"):
            overlapping_shells(mesh, structure)


def test_coordinates_too_large_for_the_void_test_raise() -> None:
    # Issue #1651: a hollow box stretched so far along x that its diagonal overflows while
    # its volumes stay finite. The points that test the inner shell for a void are then
    # not finite and must not drop out of the ray test without notice.
    hollow = _mesh(_box([0.0] * 3, [0.1] * 3), _box([0.02] * 3, [0.08] * 3, inward=True))
    vertices = hollow.vertices_m.copy()
    vertices[:, 0] *= 1e160
    mesh = SurfaceMesh(vertices, hollow.faces.copy())
    with np.errstate(all="ignore"):
        assert not np.isfinite(mesh.diagonal_m)
        with pytest.raises(ValueError, match="finite"):
            find_shells(mesh)


# --- overlap check skipped (issue #1694) ---

_NOT_CHECKED = "overlapping bodies were not checked"


def _without_faces(part: Part, removed: int) -> Part:
    """The part without its first ``removed`` triangles: an open shell."""
    vertices, faces = part
    return vertices, faces[removed:]


def test_open_shell_alone_says_nothing_about_overlaps() -> None:
    mesh = _mesh(_without_faces(_box_100mm(), 1))
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.NOT_WATERTIGHT
    assert _NOT_CHECKED not in warning.message


@pytest.mark.parametrize("dx_m", [0.05, 0.2], ids=["overlapping", "apart"])
@pytest.mark.parametrize("open_first", [True, False])
def test_open_shell_with_a_second_body_says_that_overlaps_were_not_checked(
    dx_m: float, open_first: bool
) -> None:
    # The import cannot tell the two cases apart, so both get the note.
    parts = [_without_faces(_box_100mm(), 1), _box_100mm(dx_m=dx_m)]
    mesh = _mesh(*(parts if open_first else parts[::-1]))
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.NOT_WATERTIGHT
    assert "3 edges are not shared by exactly two triangles" in warning.message
    assert f"{_NOT_CHECKED}: the surface has 2 separate shells" in warning.message


def test_body_next_to_an_open_sphere_is_not_reported_as_overlapping() -> None:
    # The small box lies outside the sphere, in a lower corner of its bounding box. The rays
    # of the point test enter the sphere through the hole above the box, so the test takes
    # the box for overlapping when it is run on this open shell. The import must not run it.
    vertices, faces = _fine_sphere(0.05)
    centroids = vertices[faces].mean(axis=1)
    hole = (centroids[:, 2] < 0.0) & np.all(np.abs(centroids[:, :2] - 0.03) < 0.005, axis=1)
    mesh = _mesh((vertices, faces[~hole]), _box([0.029, 0.029, -0.049], [0.031, 0.031, -0.045]))
    assert overlapping_shells(mesh, find_shells(mesh)) == (0, 1)
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.NOT_WATERTIGHT
    assert _NOT_CHECKED in warning.message


def test_inconsistent_winding_of_several_bodies_says_that_overlaps_were_not_checked() -> None:
    vertices, faces = _box_100mm()
    flipped = faces.copy()
    flipped[0] = flipped[0, ::-1]
    (alone,) = check_surface_mesh(_mesh((vertices, flipped)), source_unit="m")
    assert alone.code is ImportWarningCode.INCONSISTENT_WINDING
    assert _NOT_CHECKED not in alone.message
    mesh = _mesh((vertices, flipped), _box_100mm(dx_m=0.05))
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert warning.code is ImportWarningCode.INCONSISTENT_WINDING
    assert f"{_NOT_CHECKED}: the surface has 2 separate shells" in warning.message


def test_watertight_pair_is_checked_for_overlaps() -> None:
    assert check_surface_mesh(_mesh(_box_100mm(), _box_100mm(dx_m=0.2)), source_unit="m") == []
    (warning,) = check_surface_mesh(_mesh(_box_100mm(), _box_100mm(dx_m=0.05)), source_unit="m")
    assert warning.code is ImportWarningCode.OVERLAPPING_SHELLS
    assert _NOT_CHECKED not in warning.message


def test_broken_mesh_of_many_shells_is_counted_without_the_shell_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A file whose triangles share no vertex has one shell per triangle, and a triangle with
    # equal corners must not break the count. The roles and overlap tests compare pairs of
    # shells and must not run on such a mesh.
    def refuse(*_args: object) -> None:
        raise AssertionError("the shell tests must not run on an open mesh")

    monkeypatch.setattr(shells_module, "find_shells", refuse)
    monkeypatch.setattr(shells_module, "overlapping_shells", refuse)
    count = 5000
    corner = np.array([[0.0, 0.0, 0.0], [1e-3, 0.0, 0.0], [0.0, 1e-3, 0.0]])
    offsets = 2e-3 * np.arange(count)[:, None, None] * np.array([1.0, 0.0, 0.0])
    faces = np.arange(3 * count).reshape(-1, 3)
    faces[-1] = faces[-1, 0]
    mesh = SurfaceMesh.from_arrays((corner + offsets).reshape(-1, 3), faces)
    warning = check_surface_mesh(mesh, source_unit="m")[-1]
    assert warning.code is ImportWarningCode.NOT_WATERTIGHT
    assert f"the surface has {count} separate shells" in warning.message


@pytest.mark.parametrize("cap", [64, 4_000_000])
@pytest.mark.parametrize("chunk", [1, 50, 2_000_000])
@pytest.mark.parametrize("tolerance_m", [0.0, 0.05])
def test_box_pairs_come_once_each(
    tolerance_m: float, chunk: int, cap: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Boxes over many cells share more than one cell with each other (issue #2695).
    monkeypatch.setattr(shells_module, "_BOX_PAIR_CHUNK", chunk)
    monkeypatch.setattr(shells_module, "_MAX_CELL_ENTRIES", cap)
    rng = np.random.default_rng(7)

    def boxes() -> np.ndarray:
        corner = rng.random((150, 3))
        # Small and large ones, some flat or thin along an axis.
        sides = rng.random((150, 3)) ** rng.choice([1.0, 8.0], (150, 3))
        sides *= rng.choice([1.0, 0.1, 0.0], (150, 3))
        return np.stack([corner, corner + sides], axis=1)

    total = 0
    for _ in range(10):
        a, b = boxes(), boxes()
        found = [
            pair
            for pa, pb in shells_module._box_pairs(a, b, tolerance_m)
            for pair in zip(pa.tolist(), pb.tolist(), strict=True)
        ]
        meet = (a[:, None, 0] <= b[None, :, 1] + tolerance_m) & (
            b[None, :, 0] <= a[:, None, 1] + tolerance_m
        )
        expected = np.argwhere(meet.all(axis=2)).tolist()
        assert sorted(found) == [tuple(pair) for pair in expected]
        total += len(expected)
    assert total > 500


def test_box_pairs_with_boxes_that_share_no_grid_cell() -> None:
    # Random small boxes: many of the pairs of sets have no two boxes in one cell.
    rng = np.random.default_rng(2190)
    without_pair = 0
    for _ in range(300):
        count_a, count_b = rng.integers(1, 6, 2)
        low_a, low_b = rng.random((count_a, 3)), rng.random((count_b, 3))
        a = np.stack([low_a, low_a + 0.1 * rng.random((count_a, 3))], axis=1)
        b = np.stack([low_b, low_b + 0.1 * rng.random((count_b, 3))], axis=1)
        found = {
            (int(i), int(j))
            for pa, pb in shells_module._box_pairs(a, b, 0.0)
            for i, j in zip(pa, pb, strict=True)
        }
        assert found == {
            (i, j)
            for i in range(count_a)
            for j in range(count_b)
            if np.all(a[i, 0] <= b[j, 1]) and np.all(b[j, 0] <= a[i, 1])
        }
        without_pair += not found
    assert without_pair > 100


@pytest.mark.parametrize(
    ("second", "contact"),
    [
        ([[1.0, 0.0, 0.0], [2.0, 1.0, 1.0]], (1.0, 0.4, 0.3)),
        ([[0.25, 0.25, 0.0], [0.75, 0.75, 2.0]], (0.45, 0.6, 0.0)),
    ],
    ids=["touching", "common_bottom"],
)
def test_the_parity_does_not_change_where_two_faces_lie_on_each_other(
    second: list[list[float]], contact: tuple[float, float, float]
) -> None:
    # Issue #2571. Turned triangles do not change the answer.
    parts = [
        trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]),
        trimesh.creation.box(bounds=second),
    ]
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([parts[0].faces, parts[1].faces + len(parts[0].vertices)])
    faces[:5] = faces[:5, ::-1]
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    free = (0.0, 0.4, 0.3)
    for point, expected in ((contact, False), (free, True)):
        at = np.array([point])
        corners = mesh.triangles_m
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        heights = np.einsum("ij,ij->i", corners[:, 0] - at, normals)
        # The first triangle in the plane of the point: only its normal is used.
        k = int(np.flatnonzero(np.abs(heights) < 1e-12)[0])
        assert ParitySurface(mesh)(at, np.array([k])).tolist() == [expected]


def test_the_shells_are_kept_as_long_as_the_mesh_lives() -> None:
    mesh = _mesh(_box_100mm(), _box_100mm(dx_m=0.2))
    structure = find_shells(mesh)
    assert find_shells(mesh) is structure
    assert shells_module.count_shells(mesh) == 2
    # Nobody can change them for the next caller.
    assert not structure.face_shell.flags.writeable
    assert not any(shell.face_indices.flags.writeable for shell in structure.shells)
    # Another mesh with the same arrays is another surface.
    assert find_shells(SurfaceMesh(mesh.vertices_m, mesh.faces)) is not structure
    kept = weakref.ref(structure)
    del structure, mesh
    gc.collect()
    assert kept() is None


@pytest.mark.parametrize(
    "duplicate", [copy.copy, copy.deepcopy, lambda mesh: pickle.loads(pickle.dumps(mesh))]
)
def test_a_copied_or_unpickled_mesh_is_read_only_and_keeps_its_shells(
    duplicate: Callable[[SurfaceMesh], SurfaceMesh],
) -> None:
    # NumPy does not copy the read-only flag; the app sends meshes to child processes (#2894).
    original = _mesh(_box_100mm())
    mesh = duplicate(original)
    for array, expected in (
        (mesh.vertices_m, original.vertices_m),
        (mesh.faces, original.faces),
    ):
        np.testing.assert_array_equal(array, expected)
        with pytest.raises(ValueError, match="read-only"):
            array[0] = 0
    assert find_shells(mesh) is find_shells(mesh)


def test_the_shells_of_a_mesh_that_can_change_are_not_kept() -> None:
    mesh = copy.deepcopy(_mesh(_box_100mm()))
    mesh.vertices_m.setflags(write=True)
    before = find_shells(mesh).shells[0].volume_m3
    mesh.vertices_m[:] *= 2.0
    assert find_shells(mesh).shells[0].volume_m3 == pytest.approx(8.0 * before)


def test_kept_shells_are_not_used_once_the_mesh_can_change() -> None:
    mesh = _mesh(_box_100mm())
    before = find_shells(mesh).shells[0].volume_m3
    mesh.vertices_m.setflags(write=True)
    mesh.vertices_m[:] *= 2.0
    assert find_shells(mesh).shells[0].volume_m3 == pytest.approx(8.0 * before)


def test_shells_are_shared_only_between_meshes_with_the_same_arrays() -> None:
    box = trimesh.creation.box((1.0, 1.0, 1.0))
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    others = [
        SurfaceMesh(2.0 * mesh.vertices_m, mesh.faces),
        SurfaceMesh(mesh.vertices_m, mesh.faces[:, ::-1].copy()),
    ]
    find_shells(mesh)
    for other, volume_m3 in zip(others, (8.0, -1.0), strict=True):
        with pytest.raises(ValueError, match="share"):
            with_known_shells(mesh, functools.partial(copy.copy, other))
        assert find_shells(other).shells[0].volume_m3 == pytest.approx(volume_m3)


def test_the_record_of_an_import_keeps_no_shells_of_arrays_that_can_be_written_to() -> None:
    box = trimesh.creation.box((1.0, 1.0, 1.0))
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    assert find_shells(mesh).shells[0].volume_m3 == pytest.approx(1.0)
    mesh.vertices_m.setflags(write=True)
    mesh.vertices_m[:] *= 2.0
    step = ProvenanceStep(name="import", timestamp=datetime(2026, 12, 4, tzinfo=UTC), parameters={})
    imported = mesh.with_import("mm", step)
    assert find_shells(imported).shells[0].volume_m3 == pytest.approx(8.0)
