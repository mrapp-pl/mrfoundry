"""Tests of the SurfaceMesh type: import metadata and conversion to trimesh."""

import warnings
from collections.abc import Callable
from datetime import UTC, datetime

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.surface_mesh import ImportWarningCode, check_surface_mesh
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
