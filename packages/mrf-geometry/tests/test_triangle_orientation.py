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
from mrfoundry.geometry.shells import ShellRole, SingleShellInside, find_shells
from mrfoundry.geometry.triangle_orientation import (
    RELATED_SHELL_MAJORITY,
    orient_triangles,
    outward_signs,
)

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


def _cube_with_an_uneven_split(excess: float, corner_m: float) -> SurfaceMesh:
    """A box of 0.1 x 0.1 x 0.1 (1 + excess) m whose faces z = low, z = top and x = low are turned.

    The area turned is ``2 (0.1 m)^2 excess`` smaller than the rest. ``corner_m`` is the lower
    corner of the box in x and y."""
    box = _box([corner_m, corner_m, 0.0], [corner_m + 0.1, corner_m + 0.1, 0.1 * (1.0 + excess)])
    normals = np.asarray(box.face_normals)
    mesh = _joined(box)
    return _flipped(mesh, np.flatnonzero((normals[:, 2] != 0.0) | (normals[:, 0] < 0.0)))


@pytest.mark.parametrize(("corner_m", "largest_m"), [(0.0, 0.1), (-0.5, 0.5), (0.4, 0.5)])
def test_only_a_split_within_the_rounding_of_the_file_is_a_tie(
    corner_m: float, largest_m: float
) -> None:
    # The bound of the module docstring: half a float32 ulp of the largest coordinate, and the
    # perimeters of twelve right triangles with legs of 0.1 m.
    rounding_m = 0.5 * float(np.finfo(np.float32).eps) * largest_m
    bound_m2 = 0.5 * 3**0.5 * rounding_m * 12 * 0.1 * (2 + 2**0.5)
    excess = bound_m2 / (2 * 0.1**2)
    for inside_bound in (0.0, 0.9 * excess, -0.9 * excess):
        tie = _cube_with_an_uneven_split(inside_bound, corner_m)
        assert orient_triangles(tie).mesh is tie
    for outside_bound, volume_sign in ((1.1 * excess, 1.0), (-1.1 * excess, -1.0)):
        result = orient_triangles(_cube_with_an_uneven_split(outside_bound, corner_m))
        assert result.triangles_turned == 6
        assert result.shells_to_check == ()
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
    (shell,) = result.shells_to_check
    assert shell.role is taken_for
    assert shell.triangles_turned == result.triangles_turned
    assert shell.agreeing_area_fraction == pytest.approx(max(sides, 6 - sides) / 6)
    assert shell.center_m == pytest.approx((0.06, 0.04, 0.02))
    assert shell.extent_m == pytest.approx((0.02, 0.02, 0.02))
    assert shell.inside_another
    assert shell.bodies_crossed + shell.cavities_crossed == 0
    (warning,) = result.warnings()
    taken, other = ("a cavity", "a body") if sides < 3 else ("a body", "a cavity")
    assert (
        "the shell of 20 x 20 x 20 mm around (60, 40, 20) mm lies inside another one "
        f"and was taken for {taken} (check that it is not {other})"
    ) in warning.message


def _subdivided(part: Part) -> Part:
    return part.subdivide().subdivide()


CUBE = _subdivided(_box([0.0, 0.0, 0.0], [0.12, 0.12, 0.12]))
CAVITY = _subdivided(_inward(_box([0.02, 0.02, 0.02], [0.1, 0.1, 0.1])))
CORE = _subdivided(_box([0.04, 0.04, 0.04], [0.08, 0.08, 0.08]))
BESIDE = _subdivided(_box([0.2, 0.0, 0.0], [0.26, 0.06, 0.06]))
HOLLOW = _joined(CUBE, CAVITY)
COUNT = len(CUBE.faces)  # of equal area


@pytest.mark.parametrize("first", [0, COUNT], ids=["outer", "inner"])
def test_a_shell_needs_two_thirds_of_its_area_when_it_contains_or_lies_in_another(
    first: int,
) -> None:
    assert COUNT == 192
    assert RELATED_SHELL_MAJORITY == 2 / 3
    # 65.6 % agree: too few. 66.7 %: enough.
    few = _flipped(HOLLOW, np.arange(first, first + 66))
    assert orient_triangles(few).mesh is few
    enough = orient_triangles(_flipped(HOLLOW, np.arange(first, first + 63)))
    np.testing.assert_array_equal(_cyclic(enough.mesh.faces), _cyclic(HOLLOW.faces))
    assert len(enough.shells_to_check) == 1
    # Without another shell inside or around it any majority will do.
    beside = orient_triangles(_flipped(_joined(CUBE, BESIDE), np.arange(first, first + 95)))
    assert beside.triangles_turned == 95
    assert beside.shells_to_check == ()


def test_an_outer_shell_is_named_with_what_the_shells_inside_it_were_taken_for() -> None:
    mesh = _joined(CUBE, CAVITY, CORE)
    (shell,) = orient_triangles(_flipped(mesh, np.arange(50))).shells_to_check
    assert shell.role is ShellRole.BODY
    assert (shell.cavities_inside, shell.bodies_inside) == (1, 1)
    # Most of the outer shell turned: its cavity becomes a body, and the warning says so.
    result = orient_triangles(_flipped(HOLLOW, np.arange(150)))
    assert result.triangles_turned == COUNT - 150
    (shell,) = result.shells_to_check
    assert (shell.cavities_inside, shell.bodies_inside) == (0, 1)
    (warning,) = result.warnings()
    assert (
        "the shell of 120 x 120 x 120 mm around (60, 60, 60) mm contains other shells, "
        "which were taken for 1 body (check that no cavity was taken for a body"
    ) in warning.message


def test_a_shell_apart_that_decides_whether_the_model_is_inverted_needs_two_thirds() -> None:
    # All normals inverted. The shell beside, turned outwards, would make a body of the cavity.
    mesh = _joined(_inward(CUBE), _inward(CAVITY), _inward(BESIDE))
    few = _flipped(mesh, 2 * COUNT + np.arange(COUNT // 2 + 5))
    assert orient_triangles(few).mesh is few
    result = orient_triangles(_flipped(mesh, 2 * COUNT + np.arange(150)))
    (shell,) = result.shells_to_check
    assert not shell.inside_another
    assert shell.bodies_crossed + shell.cavities_crossed == 0
    (warning,) = result.warnings()
    assert "its direction decides whether the normals of the whole model count" in warning.message


@pytest.mark.parametrize(
    "parts",
    [
        (CUBE, CAVITY),
        (CUBE, CAVITY, CORE),
        (CUBE, _inward(CAVITY)),
        (CUBE, CAVITY, BESIDE),
        (_inward(CUBE), _inward(CAVITY), _inward(BESIDE)),
        (_subdivided(BLOCK), _subdivided(SUNK_RISER)),
        (_subdivided(BLOCK), _subdivided(STANDING)),
    ],
    ids=["cavity", "core", "body-inside", "beside", "inverted", "sunk-riser", "standing-riser"],
)
def test_no_role_changes_without_a_warning_that_names_the_shell(parts: tuple[Part, ...]) -> None:
    clean = _joined(*parts)
    reference = find_shells(clean)
    roles = [shell.role for shell in reference.shells]
    rng = np.random.default_rng(2520)
    for _ in range(60):
        share = rng.uniform(0.0, 0.9, len(parts)) * (rng.random(len(parts)) < 0.6)
        chosen = np.flatnonzero(rng.random(len(clean.faces)) < share[reference.face_shell])
        result = orient_triangles(_flipped(clean, chosen))
        structure = find_shells(result.mesh)
        if not structure.oriented or [shell.role for shell in structure.shells] == roles:
            continue
        (warning,) = result.warnings()
        reversed_shells = []
        for shell, before in zip(structure.shells, reference.shells, strict=True):
            if shell.volume_m3 * before.volume_m3 < 0.0:
                corners = clean.triangles_m[before.face_indices].reshape(-1, 3)
                reversed_shells.append(0.5 * (corners.min(axis=0) + corners.max(axis=0)))
        assert reversed_shells
        for x, y, z in reversed_shells:
            if x > 0.2 and len(reversed_shells) > 1:
                continue  # the shell apart: the other one explains the change of a role
            center = ", ".join(f"{1000.0 * v:.4g}" for v in (x, y, z))
            assert f"around ({center}) mm" in warning.message


def test_a_shell_that_crosses_another_one_is_named() -> None:
    # Two crossing bars: no triangle center of the one lies in the other.
    bar = _box([-0.1, -0.01, -0.01], [0.1, 0.01, 0.01])
    across = _box([-0.009, -0.1, -0.009], [0.009, 0.1, 0.009])
    result = orient_triangles(_flipped(_joined(bar, across), [0]))
    (shell,) = result.shells_to_check
    assert shell.role is ShellRole.BODY
    assert (shell.inside_another, shell.bodies_crossed) == (False, 1)
    (warning,) = result.warnings()
    assert "overlaps another one, as a riser sunk into a casting does" in warning.message
    assert "cavity" not in warning.message
    touching = orient_triangles(_flipped(CLEAN["touching-bodies"], [0, 15]))
    assert touching.triangles_turned == 2
    assert touching.shells_to_check == ()


REACHING_OUT = _subdivided(_inward(_box([0.02, 0.02, 0.02], [0.1, 0.1, 0.14])))
RIB = _subdivided(_box([0.01, 0.05, 0.05], [0.05, 0.07, 0.07]))
CHECK = "(check that no cavity was taken for a body and no body for a cavity)"


@pytest.mark.parametrize(
    ("parts", "turned", "role", "text"),
    [
        (
            (CUBE, REACHING_OUT),
            np.arange(150),
            ShellRole.BODY,
            "m overlaps another one, as a riser sunk into a casting does, and was taken for metal "
            "like it (check that neither of them is a cavity)",
        ),
        (
            (CUBE, REACHING_OUT),
            np.arange(1),
            ShellRole.BODY,
            "m crosses other shells, which were taken for 1 cavity, and was itself taken for a "
            f"body {CHECK}",
        ),
        (
            (CUBE, REACHING_OUT),
            np.arange(COUNT, COUNT + 1),
            ShellRole.VOID,
            "m crosses other shells, which were taken for 1 body, and was itself taken for a "
            f"cavity {CHECK}",
        ),
        (
            (CUBE, CAVITY, RIB),
            np.arange(2 * COUNT, 2 * COUNT + 1),
            ShellRole.BODY,
            "m lies inside another one and was taken for a body (check that it is not a cavity), "
            f"and crosses other shells, which were taken for 1 cavity {CHECK}",
        ),
    ],
    ids=["cavity-taken-for-a-body", "cavity-kept", "cavity-repaired", "rib-in-a-cavity-wall"],
)
def test_the_warning_gives_the_roles_of_crossing_shells(
    parts: tuple[Part, ...], turned: NDArray[np.int64], role: ShellRole, text: str
) -> None:
    result = orient_triangles(_flipped(_joined(*parts), turned))
    (shell,) = result.shells_to_check
    assert shell.role is role
    (warning,) = result.warnings()
    assert warning.message.endswith(text)


@pytest.mark.filterwarnings("error")
def test_a_closed_shell_without_area_is_accepted() -> None:
    corners = [[0.2, 0.0, 0.0], [0.21, 0.0, 0.0], [0.22, 0.0, 0.0]]
    line = trimesh.Trimesh(corners, [[0, 1, 2], [0, 2, 1]], process=False)
    result = orient_triangles(_flipped(_joined(BLOCK, line), [0]))
    assert result.triangles_turned == 1


@pytest.mark.parametrize("flipped", [0, 12], ids=["plate", "needle"])
def test_a_crossing_is_found_from_both_shells(flipped: int) -> None:
    # Only the edges of the needle pass through the other surface, and no triangle center of
    # the one lies in the other.
    plate = _box([-0.05, -0.05, -0.002], [0.05, 0.05, 0.002])
    needle = _box([0.029, -0.011, -0.1], [0.031, -0.009, 0.1])
    (shell,) = orient_triangles(_flipped(_joined(plate, needle), [flipped])).shells_to_check
    assert shell.bodies_crossed == 1


def test_the_warning_names_a_few_shells_and_counts_the_others() -> None:
    cavities = [
        _inward(_box([x, 0.02, 0.01], [x + 0.005, 0.03, 0.02])) for x in np.arange(1, 11) / 100
    ]
    mesh = _joined(BLOCK, *cavities)
    result = orient_triangles(_flipped(mesh, 12 * np.arange(1, 11)))
    assert len(result.shells_to_check) == 10
    (warning,) = result.warnings()
    assert warning.message.count("lies inside another one") == 3
    assert "check is needed for 7 more repaired shells" in warning.message


def test_a_surface_without_an_inside_is_left_alone() -> None:
    mesh = _klein_bottle()
    assert mesh.is_watertight
    assert orient_triangles(mesh).mesh is mesh


@pytest.mark.parametrize("fault", ["open", "same-vertices", "shared-footprint"])
def test_an_edge_without_exactly_two_triangles_prevents_the_repair(fault: str) -> None:
    clean = CLEAN["single-body"]
    if fault == "shared-footprint":
        clean = _joined(BLOCK, SAME_FOOTPRINT)
    faces = _flipped(clean, [0]).faces
    if fault == "open":
        faces = faces[:-1]
    elif fault == "same-vertices":
        faces = np.concatenate([faces, clean.faces])
    mesh = SurfaceMesh.from_arrays(clean.vertices_m, faces, merge_vertices=False)
    assert orient_triangles(mesh).mesh is mesh


# Issue #2560: the rest of the surface tells these bodies apart, whichever way the triangles face.
SHARING_AN_EDGE = {
    "touching": _joined(BLOCK, SHARED_EDGE),
    "overlapping": _joined(BLOCK, _box([0.09, 0.0, 0.0], [0.12, 0.2, 0.04])),
    "a-ring": _joined(
        _box([0.0, 0.0, 0.0], [0.15, 0.03, 0.03]),
        _box([0.12, 0.0, 0.0], [0.15, 0.15, 0.03]),
        _box([0.0, 0.12, 0.0], [0.15, 0.15, 0.03]),
        _box([0.0, 0.0, 0.0], [0.03, 0.15, 0.03]),
    ),
}


@pytest.mark.parametrize("name", SHARING_AN_EDGE)
def test_a_flipped_triangle_of_bodies_that_share_an_edge_is_turned_back(name: str) -> None:
    clean = SHARING_AN_EDGE[name]
    assert not clean.is_watertight
    assert orient_triangles(clean).mesh is clean
    for triangle in range(len(clean.faces)):
        result = orient_triangles(_flipped(clean, [triangle]))
        assert result.triangles_turned == 1
        np.testing.assert_array_equal(_cyclic(result.mesh.faces), _cyclic(clean.faces))
        np.testing.assert_array_equal(result.mesh.vertices_m, clean.vertices_m)


def test_a_body_that_touches_itself_at_an_edge_is_left_alone() -> None:
    # Two blocks that share an edge, joined by a bridge into one body: its four triangles at the
    # edge belong together, and the surface does not tell which two are partners.
    step = 0.01
    solid = np.zeros((5, 5, 4), dtype=bool)
    solid[1, 1, 1:3] = solid[2, 2, 1:3] = True
    solid[1:3, 1:3, 1] = True
    corners: list[NDArray[np.float64]] = []
    faces: list[list[int]] = []
    quads = {
        (0, 1): [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)],
        (0, -1): [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)],
        (1, 1): [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)],
        (1, -1): [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)],
        (2, 1): [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)],
        (2, -1): [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)],
    }
    for cell in np.argwhere(solid):
        for (axis, way), quad in quads.items():
            beside = cell.copy()
            beside[axis] += way
            if solid[tuple(beside)]:
                continue
            first = len(corners)
            corners += [(cell + np.array(corner)) * step for corner in quad]
            faces += [[first, first + 1, first + 2], [first, first + 2, first + 3]]
    clean = SurfaceMesh.from_arrays(np.array(corners), np.array(faces))
    assert not clean.is_watertight
    mesh = _flipped(clean, [0])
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


@pytest.mark.parametrize("inverted", [False, True])
def test_the_stl_import_turns_triangles_of_bodies_that_share_an_edge(
    tmp_path: Path, inverted: bool
) -> None:
    second = SHARED_EDGE.copy()
    void = _inward(_box([0.0, 0.0, 0.01], [0.04, 0.04, 0.03]))
    parts = [BLOCK, _inward(second) if inverted else second, void]
    clean = _joined(*parts)
    expected = _read(tmp_path, clean)

    result = _read(tmp_path, _flipped(clean, [13]))

    assert result.mesh.is_watertight
    assert result.warnings[0].code == ImportWarningCode.TRIANGLES_TURNED
    assert "1 of the 36 triangles" in result.warnings[0].message
    assert [w.code for w in result.warnings[1:]] == [w.code for w in expected.warnings]
    roles = [shell.role for shell in find_shells(result.mesh).shells]
    assert roles == [shell.role for shell in find_shells(expected.mesh).shells]


@pytest.mark.parametrize("shift_m", [0.0, 1.0e3])
@pytest.mark.parametrize("parts", [(BLOCK, SUNK_RISER), (BLOCK, VOID), (BLOCK, SAME_FOOTPRINT)])
def test_the_inside_of_every_shell_is_known_whichever_way_its_triangles_face(
    parts: tuple[Part, ...], shift_m: float
) -> None:
    clean = _joined(*parts, merge=False)
    listed = np.concatenate([np.full(len(p.faces), np.sign(p.volume)) for p in parts])
    rows = np.random.default_rng(2660).choice(len(clean.faces), 9, replace=False)
    moved = SurfaceMesh.from_arrays(clean.vertices_m + shift_m, clean.faces, merge_vertices=False)
    found = outward_signs(_flipped(moved, rows))
    listed[rows] *= -1
    np.testing.assert_array_equal(found, listed)


def test_a_shell_without_volume_does_not_hide_the_side_of_the_others() -> None:
    corners = np.array([[0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.2, 0.1, 0.0]])
    mesh = _joined(BLOCK)
    with_sheet = SurfaceMesh.from_arrays(
        np.vstack([mesh.vertices_m, corners]),
        np.vstack([mesh.faces, np.array([[0, 1, 2], [0, 2, 1]]) + len(mesh.vertices_m)]),
        merge_vertices=False,
    )
    signs = outward_signs(with_sheet)
    assert signs is not None
    np.testing.assert_array_equal(signs[:12], 1)
    # It has the outside on both sides, whichever of them is taken.
    centers, index = with_sheet.triangles_m.mean(axis=1), np.arange(14)
    inside = SingleShellInside(with_sheet, signs)(centers, index)
    np.testing.assert_array_equal(inside, index < 12)


def test_edges_without_exactly_two_triangles_tell_no_side() -> None:
    mesh = _joined(BLOCK)
    assert outward_signs(SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:-1])) is None
    assert outward_signs(_joined(BLOCK, SHARED_EDGE)) is None


def test_only_the_inside_of_a_single_shell_counts() -> None:
    third = _box([0.05, 0.03, 0.03], [0.15, 0.05, 0.06])
    mesh = _flipped(_joined(BLOCK, SUNK_RISER, third, VOID, merge=False), [3, 14, 27, 40])
    outward = outward_signs(mesh)
    assert outward is not None
    inside = SingleShellInside(mesh, outward)
    points = np.array(
        [
            [0.0, 0.04, 0.02],  # the block alone
            [0.03, 0.04, 0.005],  # a side of the riser in the block: the empty overlap
            [0.03, 0.04, 0.08],  # the riser alone
            [0.07, 0.03, 0.035],  # the third body in both others, which parity fills
            [0.15, 0.04, 0.05],  # the third body alone
            [0.02, 0.04, 0.02],  # the void
        ]
    )
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    axes = np.argmax(np.abs(normals), axis=1)
    faces = []
    for part, axis, point in zip((0, 1, 1, 2, 2, 3), (0, 0, 0, 1, 0, 0), points, strict=True):
        rows = np.arange(12 * part, 12 * part + 12)
        level = np.isclose(corners[rows, 0, axis], point[axis])
        faces.append(rows[(axes[rows] == axis) & level][0])
    found = inside(points, np.array(faces))
    np.testing.assert_array_equal(found, [True, False, True, False, True, False])
    assert not SingleShellInside(mesh, -outward)(points, np.array(faces))[[0, 2, 4]].any()
    assert len(inside(np.zeros((0, 3)), np.zeros(0, dtype=np.int64))) == 0
