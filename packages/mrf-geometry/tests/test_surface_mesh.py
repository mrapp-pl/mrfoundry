"""Tests of the SurfaceMesh type: import metadata and conversion to trimesh."""

import warnings
from collections.abc import Callable
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarningCode,
    check_surface_mesh,
)
from mrfoundry.project import ProvenanceStep


def _cube_m(edge_m: float = 0.1) -> SurfaceMesh:
    box = trimesh.creation.box(extents=(edge_m, edge_m, edge_m))
    return SurfaceMesh.from_arrays(box.vertices, box.faces)


def test_surface_built_in_code_has_no_import_metadata() -> None:
    mesh = _cube_m()
    assert mesh.source_unit is None
    assert mesh.provenance is None
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(1e-3)
    assert mesh.area_m2 == pytest.approx(0.06)


def test_with_import_records_unit_and_provenance_and_shares_the_arrays() -> None:
    mesh = _cube_m()
    step = ProvenanceStep(
        name="import", timestamp=datetime(2026, 12, 4, tzinfo=UTC), parameters={"reader": "stl"}
    )
    imported = mesh.with_import("mm", step)
    assert imported.source_unit == "mm"
    assert imported.provenance == step
    assert imported.vertices_m is mesh.vertices_m
    assert imported.faces is mesh.faces
    assert not imported.vertices_m.flags.writeable


def test_to_trimesh_keeps_the_triangles() -> None:
    mesh = _cube_m()
    tri = mesh.to_trimesh()
    np.testing.assert_array_equal(tri.triangles, mesh.triangles_m)
    assert tri.is_watertight


def test_from_arrays_without_merging_keeps_the_given_order() -> None:
    box = trimesh.creation.box(extents=(1.0, 2.0, 3.0))
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces, merge_vertices=False)
    np.testing.assert_array_equal(mesh.vertices_m, box.vertices)
    np.testing.assert_array_equal(mesh.faces, box.faces)
    np.testing.assert_allclose(mesh.extent_m, [1.0, 2.0, 3.0])


def _two_cubes_m(size_m: float) -> tuple[np.ndarray, np.ndarray]:
    """Unmerged corners and triangles of two separate cubes with an edge of ``size_m``."""
    first = trimesh.creation.box((size_m, size_m, size_m))
    corners = first.vertices[first.faces].reshape(-1, 3) + 0.5 * size_m
    vertices = np.vstack([corners, corners + 2.0 * size_m])
    return vertices, np.arange(len(vertices)).reshape(-1, 3)


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_vertices_too_far_from_the_origin_to_merge_are_rejected(sign: float) -> None:
    # Issue #2253: trimesh casts coordinate / 1e-8 m to int64. Past that range all vertices
    # got the same key, and one of the two cubes disappeared.
    limit_m = np.iinfo(np.int64).max * trimesh.tol.merge
    vertices, faces = _two_cubes_m(limit_m / 3.1)  # the far corner is just inside
    mesh = SurfaceMesh.from_arrays(sign * vertices, faces)
    assert len(mesh.vertices_m) == 16
    assert np.abs(mesh.vertices_m).max() > 0.9 * limit_m

    vertices, faces = _two_cubes_m(limit_m / 2.9)
    with pytest.raises(ValueError, match=r"beyond the 9\.22e\+10 m"):
        SurfaceMesh.from_arrays(sign * vertices, faces)
    # Without merging nothing is lost, so nothing is refused.
    kept = SurfaceMesh.from_arrays(sign * vertices, faces, merge_vertices=False)
    np.testing.assert_array_equal(kept.vertices_m, sign * vertices)


def test_precompute_properties_keeps_the_values_the_properties_return() -> None:
    mesh = _cube_m()
    fresh = _cube_m()
    mesh.precompute_properties()
    assert {"is_watertight", "area_m2", "volume_m3"} <= set(mesh.__dict__)
    assert mesh.is_watertight == fresh.is_watertight
    assert mesh.area_m2 == fresh.area_m2
    assert mesh.volume_m3 == fresh.volume_m3


def test_precompute_properties_leaves_the_volume_lazy_for_an_open_surface() -> None:
    box = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces[2:])  # two triangles missing
    mesh.precompute_properties()
    assert mesh.is_watertight is False
    assert "volume_m3" not in mesh.__dict__


def test_a_wrong_size_and_a_hole_are_both_reported() -> None:
    # A cube of 100 m, probably read in the wrong unit, without one of its triangles.
    box = trimesh.creation.box(extents=(100.0, 100.0, 100.0))
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces[1:])
    assert [warning.code for warning in check_surface_mesh(mesh, source_unit="m")] == [
        ImportWarningCode.IMPLAUSIBLE_SIZE,
        ImportWarningCode.NOT_WATERTIGHT,
    ]


def test_the_volume_of_overlapping_bodies_is_named_and_not_trusted() -> None:
    # Two cubes of 0.001 m3 that share half of it: the surface encloses the sum, 0.002 m3, and
    # the union has 0.0015 m3.
    cube = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
    mesh = SurfaceMesh.from_arrays(
        np.vstack([cube.vertices, cube.vertices + np.array([0.05, 0.0, 0.0])]),
        np.vstack([cube.faces, cube.faces + len(cube.vertices)]),
    )
    (warning,) = check_surface_mesh(mesh, source_unit="m")
    assert "the volume enclosed by the surface (0.002 m3) is not that of the union" in (
        warning.message
    )
    assert warning.code in VOLUME_UNRELIABLE_CODES


def test_the_volume_is_not_trusted_after_a_wrong_orientation() -> None:
    assert ImportWarningCode.INCONSISTENT_WINDING in VOLUME_UNRELIABLE_CODES
    assert ImportWarningCode.INVERTED in VOLUME_UNRELIABLE_CODES


def _cube_and_inverted_cube_m() -> SurfaceMesh:
    """Two equal cubes side by side, the second one inverted: the signed volume is zero."""
    cube = trimesh.creation.box(extents=(1.0, 1.0, 1.0))
    vertices = np.vstack([cube.vertices, cube.vertices + np.array([2.0, 0.0, 0.0])])
    faces = np.vstack([cube.faces, cube.faces[:, ::-1] + len(cube.vertices)])
    return SurfaceMesh.from_arrays(vertices, faces)


def _precomputed_volume_m3(mesh: SurfaceMesh) -> float:
    mesh.precompute_properties()
    return mesh.volume_m3


@pytest.mark.parametrize(
    "read_volume_m3", [lambda mesh: mesh.volume_m3, _precomputed_volume_m3], ids=["lazy", "eager"]
)
def test_zero_signed_volume_is_read_without_a_numpy_warning(
    read_volume_m3: Callable[[SurfaceMesh], float],
) -> None:
    mesh = _cube_and_inverted_cube_m()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert read_volume_m3(mesh) == 0.0


def test_check_of_a_zero_signed_volume_gives_only_our_own_warning() -> None:
    mesh = _cube_and_inverted_cube_m()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        found = check_surface_mesh(mesh, source_unit="m")
    assert [warning.code for warning in found] == [ImportWarningCode.INVERTED]
