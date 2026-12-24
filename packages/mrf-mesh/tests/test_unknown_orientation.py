"""The fill check of a surface whose triangles are not consistently oriented (issue #2520)."""

import numpy as np
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
)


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


def test_the_empty_overlap_is_named_and_no_finer_spacing_is_asked_for() -> None:
    warnings = generate_voxel_grid(_overlapping_blocks(6), 2e-3).warnings
    (warning,) = (w for w in warnings if w.quantity == UNRESOLVED_SURFACE_QUANTITY)
    assert "empty where bodies overlap, whatever its spacing" in warning.message
    assert "repair the orientation in CAD" in warning.message
    assert FINER_INPUT_ADVICE not in warning.message


def test_a_known_orientation_keeps_its_reference() -> None:
    fill = generate_voxel_grid(_overlapping_blocks(0), 2e-3).fill_check
    assert fill is not None
    assert fill.volume_deviation is not None
    assert abs(fill.volume_deviation) < 1e-9
