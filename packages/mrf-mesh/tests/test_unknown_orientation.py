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
    UNRESOLVED_SURFACE_TOLERANCE,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.voxel_grid import GENERATOR_VERSION

type _Box = tuple[tuple[float, float, float], tuple[float, float, float]]


def _overlapping_blocks(turned: int) -> SurfaceMesh:
    """A block of 120 x 80 x 40 mm with a riser to its bottom, ``turned`` triangles reversed."""
    return _boxes(
        [((0.0, 0.0, 0.0), (0.12, 0.08, 0.04)), ((0.03, 0.01, 0.0), (0.09, 0.07, 0.12))], turned
    )


def _boxes(bounds: list[_Box], turned: int) -> SurfaceMesh:
    """Two boxes given by their corners, the first ``turned`` triangles reversed."""
    parts = [trimesh.creation.box(bounds=corners) for corners in bounds]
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


def test_an_empty_overlap_does_not_refine_the_automatic_spacing() -> None:
    # The search for the missing overlap ended at the limit of 100 million cells (issue #2571).
    generated = generate_voxel_grid(_overlapping_blocks(6), max_cells=2_000_000)
    assert generated.grid.mask.size < 500_000
    fill = generated.fill_check
    assert fill is not None
    assert fill.unresolved_surface_fraction > UNRESOLVED_SURFACE_TOLERANCE
    # The parity rule leaves 10 mm walls beside the empty overlap, and they get their voxels.
    assert generated.grid.max_spacing_m <= 0.01 / generated.min_voxels_across_wall
    # They are no wall of the model, so none is reported.
    assert generated.thinnest_wall_m is None
    assert {w.quantity for w in generated.warnings} == {
        SURFACE_ORIENTATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
    }


def test_a_contact_of_bodies_does_not_refine_the_automatic_spacing() -> None:
    # With known roles the contact face is inside the metal. Without them it looks like a gap
    # that closed on the grid, at any spacing.
    contact = [((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.05, 0.01, 0.01), (0.1, 0.03, 0.03))]
    clean = generate_voxel_grid(_boxes(contact, 0))
    found = generate_voxel_grid(_boxes(contact, 6), max_cells=2_000_000)
    assert found.fill_check is not None
    assert not found.fill_check.gaps_resolved
    assert found.grid.spacing_m == clean.grid.spacing_m
    np.testing.assert_array_equal(found.grid.mask, clean.grid.mask)


def test_a_known_orientation_still_refines_for_a_lost_wall() -> None:
    # The first voxels of 25 mm lose the 10 mm fin on the 200 mm block.
    fin = [((0.0, 0.0, 0.0), (0.2, 0.2, 0.2)), ((0.05, 0.095, 0.1), (0.15, 0.105, 0.3))]
    generated = generate_voxel_grid(_boxes(fin, 0), max_cells=2_000_000)
    assert generated.fill_check is not None
    assert generated.fill_check.resolved
    assert generated.grid.max_spacing_m < 0.01


def test_the_generator_version_tells_these_grids_from_older_ones() -> None:
    # Version 16 took the signed volume as the reference, and version 17 refined the grid to
    # look for the empty overlap, so the automatic spacing differs from both.
    assert int(GENERATOR_VERSION) >= 18
