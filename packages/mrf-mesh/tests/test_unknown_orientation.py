"""The fill check of a surface whose triangles are not consistently oriented (issue #2520)."""

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    SURFACE_ORIENTATION_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.voxel_grid import GENERATOR_VERSION


def _overlapping_blocks(turned: int) -> SurfaceMesh:
    """A block of 120 x 80 x 40 mm with a riser to its bottom, ``turned`` triangles reversed."""
    parts = [
        trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [0.12, 0.08, 0.04]]),
        trimesh.creation.box(bounds=[[0.03, 0.01, 0.0], [0.09, 0.07, 0.12]]),
    ]
    vertices = np.vstack([part.vertices for part in parts])
    faces = np.vstack([parts[0].faces, parts[1].faces + len(parts[0].vertices)])
    faces[:turned] = faces[:turned, ::-1]
    return SurfaceMesh.from_arrays(vertices, faces)


def test_the_volume_of_an_unknown_orientation_is_no_reference() -> None:
    generated = generate_voxel_grid(_overlapping_blocks(6), 2e-3)
    fill = generated.fill_check
    assert fill is not None
    assert fill.mesh_volume_m3 is None
    assert fill.volume_deviation is None
    record = fill.to_provenance()
    assert record["mesh_volume_m3"] is None
    assert record["volume_deviation"] is None
    assert VOLUME_DEVIATION_QUANTITY not in [w.quantity for w in generated.warnings]
    (warning,) = (w for w in generated.warnings if w.quantity == SURFACE_ORIENTATION_QUANTITY)
    assert "the voxel volume was not checked against the model" in warning.message
    assert "where bodies overlap, the voxel grid is empty" in warning.message


def test_the_empty_overlap_is_named_and_no_finer_spacing_is_asked_for() -> None:
    warnings = generate_voxel_grid(_overlapping_blocks(6), 2e-3).warnings
    (warning,) = (w for w in warnings if w.quantity == UNRESOLVED_SURFACE_QUANTITY)
    assert "a finer voxel spacing does not fill an overlap" in warning.message
    assert "repair the orientation of the triangles in CAD" in warning.message
    assert FINER_INPUT_ADVICE not in warning.message


def test_a_known_orientation_keeps_its_reference() -> None:
    fill = generate_voxel_grid(_overlapping_blocks(0), 2e-3).fill_check
    assert fill is not None
    assert fill.volume_deviation is not None
    assert abs(fill.volume_deviation) < 1e-9


def test_a_closed_surface_without_a_volume_is_still_refused() -> None:
    # Each of four triangles in space twice, once per side: closed and consistently oriented.
    corners = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0], [0.0, 0.0, 0.1]])
    vertices = np.vstack([corners[[0, 1, 2]], corners[[0, 1, 3]]])
    faces = np.array([[0, 1, 2], [0, 2, 1], [3, 4, 5], [3, 5, 4]])
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    assert mesh.is_watertight
    with pytest.raises(ValueError, match="the mesh volume must be positive"):
        generate_voxel_grid(mesh, 5e-3)


def test_an_open_surface_is_still_refused() -> None:
    mesh = _overlapping_blocks(6)
    opened = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:-1], merge_vertices=False)
    with pytest.raises(ValueError, match="needs a watertight surface mesh"):
        generate_voxel_grid(opened, 5e-3)


@pytest.mark.parametrize("turned", [5, 24, 30])
def test_the_automatic_spacing_does_not_depend_on_the_orientation_of_one_body(turned: int) -> None:
    # The signed volume was the reference: 5 turned triangles refined the grid to the cell
    # limit, and 24 or 30 stopped it.
    block = trimesh.creation.box(extents=(0.1, 0.06, 0.03)).subdivide()
    clean = generate_voxel_grid(SurfaceMesh.from_arrays(block.vertices, block.faces))
    faces = np.array(block.faces)
    rows = np.random.default_rng(2521).choice(len(faces), turned, replace=False)
    faces[rows] = faces[rows][:, ::-1]
    found = generate_voxel_grid(SurfaceMesh.from_arrays(block.vertices, faces))
    assert found.grid.spacing_m == clean.grid.spacing_m
    assert found.thinnest_wall_m == clean.thinnest_wall_m
    np.testing.assert_array_equal(found.grid.mask, clean.grid.mask)


def test_the_generator_version_tells_these_grids_from_older_ones() -> None:
    # Version 16 took the signed volume as the reference, so the automatic spacing differs.
    assert int(GENERATOR_VERSION) >= 17
