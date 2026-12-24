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
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.model_readers import StlReader, SurfaceMeshReadResult
from mrfoundry.geometry.shells import find_shells
from mrfoundry.geometry.triangle_orientation import orient_triangles, turned_triangles_warnings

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
BESIDE_ONE_EDGE = _box([0.12, 0.08, 0.0], [0.2, 0.16, 0.04])
SAME_FOOTPRINT = _box([0.0, 0.0, 0.04], [0.12, 0.08, 0.1])
MIRRORED = trimesh.Trimesh(
    BLOCK.vertices * [1, 1, -1] + [0, 0, 0.08], BLOCK.faces[:, ::-1], process=False
)
TWINS = "bodies-that-share-a-footprint-and-its-diagonal"

CLEAN = {
    "single-body": _joined(BLOCK),
    "body-with-a-void": _joined(BLOCK, VOID),
    "inverted-model": _joined(_inward(BLOCK), _inward(VOID)),
    "body-beside-an-inverted-one": _joined(BLOCK, _inward(APART)),
    # A void that faces the wrong way as a whole is not judged here (issue #2522).
    "body-with-a-void-that-faces-outwards": _joined(BLOCK, _inward(VOID)),
    "overlapping-bodies": _joined(BLOCK, SUNK_RISER),
    "bodies-that-share-an-edge": _joined(BLOCK, BESIDE_ONE_EDGE),
    "bodies-that-share-a-footprint": _joined(BLOCK, SAME_FOOTPRINT),
    TWINS: _joined(BLOCK, MIRRORED),
    "duplicated-body": _joined(BLOCK, BLOCK, merge=False),
}


@pytest.mark.parametrize("name", CLEAN)
def test_a_clean_surface_is_returned_as_the_same_object(name: str) -> None:
    mesh, turned = orient_triangles(CLEAN[name])
    assert mesh is CLEAN[name]
    assert turned == 0


@pytest.mark.parametrize("name", CLEAN)
def test_every_single_flipped_triangle_is_turned_back(name: str) -> None:
    clean = CLEAN[name]
    clean_apart, clean_edges = separate_touching_bodies(clean)
    reference = find_shells(clean_apart)
    assert reference.oriented
    for triangle in range(len(clean.faces)):
        repaired, turned = orient_triangles(_flipped(clean, [triangle]))
        assert turned == 1, triangle
        np.testing.assert_array_equal(repaired.vertices_m, clean.vertices_m)
        found, expected = _cyclic(repaired.faces), _cyclic(clean.faces)
        if name == TWINS:  # turning the same triangle of the other body gives the same surface
            found, expected = (f[np.lexsort(f.T)] for f in (found, expected))
        np.testing.assert_array_equal(found, expected)
        apart, edges = separate_touching_bodies(repaired)
        structure = find_shells(apart)
        assert edges == clean_edges
        assert structure.oriented
        assert [s.role for s in structure.shells] == [s.role for s in reference.shells]
        assert structure.material_volume_m3 == pytest.approx(
            reference.material_volume_m3, rel=1e-12
        )


def test_random_triangles_are_turned_back() -> None:
    rng = np.random.default_rng(2520)
    ball = trimesh.creation.icosphere(subdivisions=3, radius=0.03)
    ball.apply_translation([0.3, 0.0, 0.0])
    hollow = trimesh.creation.icosphere(subdivisions=2, radius=0.02)
    hollow.apply_translation([0.3, 0.0, 0.0])
    block = BLOCK.subdivide().subdivide()
    clean = {
        "overlapping": _joined(ball, _inward(hollow), block, SUNK_RISER.subdivide().subdivide()),
        "touching": _joined(block, SAME_FOOTPRINT.subdivide().subdivide(), ball),
    }
    for name, mesh in clean.items():
        assert orient_triangles(mesh)[1] == 0
        reference = find_shells(separate_touching_bodies(mesh)[0])
        for _ in range(40):
            chosen = np.flatnonzero(rng.random(len(mesh.faces)) < rng.uniform(0.0, 0.2))
            repaired, turned = orient_triangles(_flipped(mesh, chosen))
            if name == "overlapping":
                assert turned == len(chosen)
                np.testing.assert_array_equal(_cyclic(repaired.faces), _cyclic(mesh.faces))
                continue
            # In the plane where two bodies touch, a patch of the one and the patch of the other
            # that fills the same outline can change places, which can turn fewer triangles. The
            # bodies stay the same.
            assert turned <= len(chosen)
            apart, _ = separate_touching_bodies(repaired)
            structure = find_shells(apart)
            assert structure.oriented
            volumes = [shell.volume_m3 for shell in structure.shells]
            expected = [shell.volume_m3 for shell in reference.shells]
            np.testing.assert_allclose(volumes, expected, rtol=1e-12)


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


def test_half_of_the_triangles_is_a_tie() -> None:
    mesh = _flipped(CLEAN["single-body"], np.arange(6))
    assert orient_triangles(mesh) == (mesh, 0)


def test_number_and_area_must_agree() -> None:
    # Two cones on one rim: the flat one is divided finely, the tall one has most of the area.
    ring = 2 * np.pi * np.arange(32) / 32
    rim = np.stack([0.1 * np.cos(ring), 0.1 * np.sin(ring), np.zeros(32)], axis=1)
    here, after = np.arange(32), np.roll(np.arange(32), -1)
    flat_top, tall_bottom, middle = 32, 33, np.arange(34, 66)
    inner = 0.5 * rim + [0.0, 0.0, 0.005]
    faces = [
        *zip(here, after, middle[after], strict=True),
        *zip(here, middle[after], middle, strict=True),
        *zip(middle, middle[after], np.full(32, flat_top), strict=True),
        *zip(after, here, np.full(32, tall_bottom), strict=True),
    ]
    vertices = np.vstack([rim, [[0.0, 0.0, 0.01], [0.0, 0.0, -0.5]], inner])
    mesh = SurfaceMesh.from_arrays(vertices, faces)
    assert mesh.is_watertight
    assert orient_triangles(mesh) == (mesh, 0)
    # 96 of 128 triangles, and less than a third of the area.
    wrong = _flipped(mesh, np.arange(96))
    assert orient_triangles(wrong) == (wrong, 0)


def test_a_surface_without_an_inside_is_left_alone() -> None:
    mesh = _klein_bottle()
    assert mesh.is_watertight
    assert orient_triangles(mesh) == (mesh, 0)


@pytest.mark.parametrize("fault", ["open", "crowded"])
def test_a_surface_that_is_not_closed_or_not_separable_is_left_alone(fault: str) -> None:
    clean = CLEAN["single-body"]
    faces = _flipped(clean, [0]).faces
    # Crowded: the same body twice on the same vertices, as after a merge.
    faces = faces[:-1] if fault == "open" else np.concatenate([faces, clean.faces])
    mesh = SurfaceMesh.from_arrays(clean.vertices_m, faces, merge_vertices=False)
    assert orient_triangles(mesh) == (mesh, 0)


def test_one_shell_that_cannot_be_repaired_leaves_all_as_they_are() -> None:
    mesh = _flipped(CLEAN["overlapping-bodies"], [0, *range(12, 18)])
    assert orient_triangles(mesh) == (mesh, 0)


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
    assert turned.message.startswith("3 of the 24 triangles of the surface were turned at import")
    assert [w.code for w in others] == [ImportWarningCode.OVERLAPPING_SHELLS]
    assert result.mesh.volume_m3 == pytest.approx(clean.mesh.volume_m3, rel=1e-12)


def test_the_warning_for_one_triangle_and_for_none() -> None:
    assert turned_triangles_warnings(0, 12) == []
    (warning,) = turned_triangles_warnings(1, 12)
    assert warning.message.startswith("1 of the 12 triangles of the surface was turned")


def test_the_import_says_what_an_orientation_it_cannot_repair_does(tmp_path: Path) -> None:
    result = _read(tmp_path, _flipped(CLEAN["overlapping-bodies"], np.arange(6)))
    assert result.parameters["triangles_turned"] == 0
    (warning,) = result.warnings
    assert warning.code is ImportWarningCode.INCONSISTENT_WINDING
    assert "where bodies overlap, the voxel grid is empty, whatever its spacing" in warning.message
    assert "repair the orientation in CAD" in warning.message
