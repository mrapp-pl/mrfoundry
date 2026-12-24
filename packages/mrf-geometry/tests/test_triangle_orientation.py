"""Tests of the repair of triangles that face the wrong way (issue #2520).

The reference is always the clean surface: after the repair every triangle must have the
corners, in the same cyclic order, that it has there.
"""

from pathlib import Path

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry import ImportWarningCode, SurfaceMesh
from mrfoundry.geometry.model_readers import StlReader, SurfaceMeshReadResult
from mrfoundry.geometry.shells import ShellRole, find_shells
from mrfoundry.geometry.triangle_orientation import INNER_SHELL_MAJORITY, orient_triangles

Part = trimesh.Trimesh


def _box(lo: ArrayLike, hi: ArrayLike) -> Part:
    box: Part = trimesh.creation.box(bounds=np.array([lo, hi], dtype=np.float64))
    return box


def _inward(part: Part) -> Part:
    return trimesh.Trimesh(part.vertices, part.faces[:, ::-1], process=False)


def _joined(*parts: Part, merge: bool = True) -> SurfaceMesh:
    offsets = np.cumsum([0, *(len(part.vertices) for part in parts[:-1])])
    return SurfaceMesh.from_arrays(
        np.vstack([part.vertices for part in parts]),
        np.vstack([part.faces + k for part, k in zip(parts, offsets, strict=True)]),
        merge_vertices=merge,
    )


def _flipped(mesh: SurfaceMesh, triangles: ArrayLike) -> SurfaceMesh:
    faces = np.array(mesh.faces)
    rows = np.asarray(triangles, dtype=np.int64)
    faces[rows] = faces[rows][:, [0, 2, 1]]
    return SurfaceMesh.from_arrays(mesh.vertices_m, faces, merge_vertices=False)


def _cyclic(faces: NDArray[np.int64]) -> NDArray[np.int64]:
    """The triangles with their lowest vertex first, which keeps their orientation."""
    shift = np.argmin(faces, axis=1)[:, None]
    result: NDArray[np.int64] = np.take_along_axis(faces, (shift + np.arange(3)) % 3, axis=1)
    return result


BLOCK = _box([0.0, 0.0, 0.0], [0.12, 0.08, 0.04])
SUNK_RISER = _box([0.03, 0.01, 0.0], [0.09, 0.07, 0.12])
VOID = _inward(_box([0.02, 0.02, 0.01], [0.1, 0.06, 0.03]))
APART = _box([0.2, 0.0, 0.0], [0.25, 0.08, 0.04])
STANDING = _box([0.03, 0.01, 0.04], [0.09, 0.07, 0.12])
SHARED_EDGE = _box([0.12, 0.08, 0.0], [0.2, 0.16, 0.04])
SAME_FOOTPRINT = _box([0.0, 0.0, 0.04], [0.12, 0.08, 0.1])

CLEAN = {
    "single-body": _joined(BLOCK),
    "body-with-a-void": _joined(BLOCK, VOID),
    "inverted-model": _joined(_inward(BLOCK), _inward(VOID)),
    "body-beside-an-inverted-one": _joined(BLOCK, _inward(APART)),
    # A void that faces the wrong way as a whole is not judged here (issue #2522).
    "body-with-a-void-that-faces-outwards": _joined(BLOCK, _inward(VOID)),
    "overlapping-bodies": _joined(BLOCK, SUNK_RISER),
    "touching-bodies": _joined(BLOCK, STANDING),
    "duplicated-body": _joined(BLOCK, BLOCK, merge=False),
}


@pytest.mark.parametrize("name", CLEAN)
def test_a_clean_surface_is_returned_as_the_same_object(name: str) -> None:
    result = orient_triangles(CLEAN[name])
    assert result.mesh is CLEAN[name]
    assert result.triangles_turned == 0
    assert result.warnings() == []


@pytest.mark.parametrize("name", CLEAN)
def test_every_single_flipped_triangle_is_turned_back(name: str) -> None:
    clean = CLEAN[name]
    reference = find_shells(clean)
    assert reference.oriented
    for triangle in range(len(clean.faces)):
        result = orient_triangles(_flipped(clean, [triangle]))
        assert result.triangles_turned == 1, triangle
        np.testing.assert_array_equal(result.mesh.vertices_m, clean.vertices_m)
        np.testing.assert_array_equal(_cyclic(result.mesh.faces), _cyclic(clean.faces))
        structure = find_shells(result.mesh)
        assert structure.oriented
        assert [s.role for s in structure.shells] == [s.role for s in reference.shells]


def test_random_triangles_are_turned_back() -> None:
    rng = np.random.default_rng(2520)
    ball = trimesh.creation.icosphere(subdivisions=3, radius=0.03)
    ball.apply_translation([0.3, 0.0, 0.0])
    hollow = trimesh.creation.icosphere(subdivisions=2, radius=0.02)
    hollow.apply_translation([0.3, 0.0, 0.0])
    block, riser = BLOCK.subdivide().subdivide(), SUNK_RISER.subdivide().subdivide()
    mesh = _joined(ball, _inward(hollow), block, riser)
    for _ in range(60):
        chosen = np.flatnonzero(rng.random(len(mesh.faces)) < rng.uniform(0.0, 0.2))
        result = orient_triangles(_flipped(mesh, chosen))
        assert result.triangles_turned == len(chosen)
        np.testing.assert_array_equal(_cyclic(result.mesh.faces), _cyclic(mesh.faces))


def _klein_bottle() -> SurfaceMesh:
    """A closed surface without an inside: a tube whose end is joined to its start reversed."""
    n = 12
    u, v = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    around, tube = 2 * np.pi * u.ravel() / n, 2 * np.pi * v.ravel() / n
    half = around / 2
    reach = 0.1 + 0.03 * (np.cos(half) * np.sin(tube) - np.sin(half) * np.sin(2 * tube))
    height = 0.03 * (np.sin(half) * np.sin(tube) + np.cos(half) * np.sin(2 * tube))
    vertices = np.stack([reach * np.cos(around), reach * np.sin(around), height], axis=1)

    def index(i: int, j: int) -> int:
        return i * n + j % n if i < n else -j % n

    faces = []
    for i in range(n):
        for j in range(n):
            a, b = index(i, j), index(i + 1, j)
            c, d = index(i + 1, j + 1), index(i, j + 1)
            faces += [(a, b, c), (a, c, d)]
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def _cube_with_an_uneven_split(excess: float) -> SurfaceMesh:
    """A box of 0.1 x 0.1 x 0.1 (1 + excess) m whose faces z = 0, z = top and x = 0 are turned.

    The area turned is ``2 (0.1 m)^2 excess`` smaller than the rest."""
    box = _box([0.0, 0.0, 0.0], [0.1, 0.1, 0.1 * (1.0 + excess)])
    normals = np.asarray(box.face_normals)
    mesh = _joined(box)
    return _flipped(mesh, np.flatnonzero((normals[:, 2] != 0.0) | (normals[:, 0] < 0.0)))


def test_only_a_split_within_the_rounding_of_the_file_is_a_tie() -> None:
    # The bound of the module docstring: half a float32 ulp of 0.1 m, and the perimeters of
    # twelve right triangles with legs of 0.1 m.
    corner_m = 0.5 * float(np.finfo(np.float32).eps) * 0.1
    bound_m2 = 0.5 * 3**0.5 * corner_m * 12 * 0.1 * (2 + 2**0.5)
    excess = bound_m2 / (2 * 0.1**2)
    for inside_bound in (0.0, 0.5 * excess, -0.5 * excess):
        tie = _cube_with_an_uneven_split(inside_bound)
        assert orient_triangles(tie).mesh is tie
    for outside_bound, volume_sign in ((2.0 * excess, 1.0), (-2.0 * excess, -1.0)):
        result = orient_triangles(_cube_with_an_uneven_split(outside_bound))
        assert result.triangles_turned == 6
        assert result.inner_shells == ()
        assert result.mesh.volume_m3 == pytest.approx(volume_sign * 1e-3, rel=1e-3)


def test_a_finely_divided_part_is_judged_by_its_area() -> None:
    # A ball whose lower half is stretched to a long cone-like tail: the upper half and the
    # triangles next to it are more than half of the triangles and little of the area.
    ball = trimesh.creation.icosphere(subdivisions=4, radius=0.03)
    upper = np.flatnonzero(ball.triangles_center[:, 2] > -0.004)
    shape = np.array(ball.vertices)
    shape[:, 2] *= np.where(shape[:, 2] > 0.0, 0.01, 10.0)
    mesh = SurfaceMesh.from_arrays(shape, ball.faces, merge_vertices=False)
    assert 2 * len(upper) > len(mesh.faces)
    result = orient_triangles(_flipped(mesh, upper))
    assert result.triangles_turned == len(upper)
    np.testing.assert_array_equal(_cyclic(result.mesh.faces), _cyclic(mesh.faces))


def _with_turned_void_faces(sides: int) -> SurfaceMesh:
    """A block with a cubic void, ``sides`` of the six sides of the void turned."""
    void = _inward(_box([0.05, 0.03, 0.01], [0.07, 0.05, 0.03]))
    mesh = _joined(BLOCK, void)
    normals = np.asarray(void.face_normals)
    _, side = np.unique(np.round(normals), axis=0, return_inverse=True)
    return _flipped(mesh, 12 + np.flatnonzero(side.ravel() < sides))


@pytest.mark.parametrize(
    ("sides", "taken_for"),
    [(1, ShellRole.VOID), (2, ShellRole.VOID), (4, ShellRole.BODY), (5, ShellRole.BODY)],
)
def test_a_shell_inside_another_one_is_named_with_its_role(
    sides: int, taken_for: ShellRole
) -> None:
    result = orient_triangles(_with_turned_void_faces(sides))
    assert result.triangles_turned == 2 * min(sides, 6 - sides)
    (shell,) = result.inner_shells
    assert shell.role is taken_for
    assert shell.triangles_turned == result.triangles_turned
    assert shell.center_m == pytest.approx((0.06, 0.04, 0.02))
    assert shell.extent_m == pytest.approx((0.02, 0.02, 0.02))
    (warning,) = result.warnings()
    taken, other = ("a cavity", "a body") if sides < 3 else ("a body", "a cavity")
    assert (
        "the shell of 0.02 x 0.02 x 0.02 m around (0.06, 0.04, 0.02) m, inside another one or "
        f"partly inside, was taken for {taken}: check that it is not {other}"
    ) in warning.message


def test_an_inner_shell_needs_two_thirds_of_its_area_and_an_outer_one_does_not() -> None:
    # Seven of twelve triangles of equal area: 58 %.
    cube = _box([0.05, 0.03, 0.01], [0.07, 0.05, 0.03])
    assert INNER_SHELL_MAJORITY > 7 / 12
    alone = _flipped(_joined(cube), np.arange(5))
    assert orient_triangles(alone).triangles_turned == 5
    inside = _flipped(_joined(BLOCK, _inward(cube)), np.arange(12, 17))
    assert orient_triangles(inside).mesh is inside


def test_a_shell_that_is_only_partly_inside_counts_as_inside() -> None:
    # Two crossing bars: no triangle center of the one lies in the other.
    bar = _box([-0.1, -0.01, -0.01], [0.1, 0.01, 0.01])
    across = _box([-0.009, -0.1, -0.009], [0.009, 0.1, 0.009])
    result = orient_triangles(_flipped(_joined(bar, across), [0]))
    (shell,) = result.inner_shells
    assert shell.role is ShellRole.BODY
    touching = orient_triangles(_flipped(CLEAN["touching-bodies"], [0, 15]))
    assert touching.triangles_turned == 2
    assert touching.inner_shells == ()


def test_a_surface_without_an_inside_is_left_alone() -> None:
    mesh = _klein_bottle()
    assert mesh.is_watertight
    assert orient_triangles(mesh).mesh is mesh


@pytest.mark.parametrize("fault", ["open", "same-vertices", "shared-edge", "shared-footprint"])
def test_an_edge_without_exactly_two_triangles_prevents_the_repair(fault: str) -> None:
    clean = CLEAN["single-body"]
    if fault == "shared-edge":
        clean = _joined(BLOCK, SHARED_EDGE)
    elif fault == "shared-footprint":
        clean = _joined(BLOCK, SAME_FOOTPRINT)
    faces = _flipped(clean, [0]).faces
    if fault == "open":
        faces = faces[:-1]
    elif fault == "same-vertices":
        faces = np.concatenate([faces, clean.faces])
    mesh = SurfaceMesh.from_arrays(clean.vertices_m, faces, merge_vertices=False)
    assert orient_triangles(mesh).mesh is mesh


def test_one_shell_that_cannot_be_repaired_leaves_all_as_they_are() -> None:
    mesh = _flipped(CLEAN["overlapping-bodies"], [0, *range(12, 18)])
    assert orient_triangles(mesh).mesh is mesh


def _read(folder: Path, mesh: SurfaceMesh) -> SurfaceMeshReadResult:
    path = folder / "model.stl"
    trimesh.Trimesh(1e3 * mesh.vertices_m, mesh.faces, process=False).export(path)
    return StlReader().read(path, "mm")


def test_the_stl_import_turns_triangles_with_a_warning(tmp_path: Path) -> None:
    clean = _read(tmp_path, CLEAN["overlapping-bodies"])
    assert clean.parameters["triangles_turned"] == 0
    result = _read(tmp_path, _flipped(CLEAN["overlapping-bodies"], [3, 14, 20]))
    assert result.parameters["triangles_turned"] == 3
    turned, *others = result.warnings
    assert turned.code is ImportWarningCode.TRIANGLES_TURNED
    assert turned.message.startswith("3 of the 24 triangles of the surface were turned to match")
    assert [w.code for w in others] == [ImportWarningCode.OVERLAPPING_SHELLS]
    assert result.mesh.volume_m3 == pytest.approx(clean.mesh.volume_m3, rel=1e-12)


def test_the_import_says_what_an_orientation_it_cannot_repair_does(tmp_path: Path) -> None:
    result = _read(tmp_path, _flipped(CLEAN["overlapping-bodies"], np.arange(6)))
    assert result.parameters["triangles_turned"] == 0
    (warning,) = result.warnings
    assert warning.code is ImportWarningCode.INCONSISTENT_WINDING
    assert "where bodies overlap, the voxel grid is empty, whatever its spacing" in warning.message
    assert "repair the orientation in CAD" in warning.message
