"""The voxel grid generator takes ``SurfaceMesh`` (ADR 0008) and gives the same grids as before.

The reference values were recorded with the previous ``trimesh.Trimesh`` input of
:func:`generate_voxel_grid` (wave 2, before ADR 0008) on the same T0 solids. They pin the
switch of the input type: grid shape, spacing and the number of voxels inside the solid must
not change. The automatic-spacing entries of the plate, the sphere and the junctions were
recorded again when the automatic spacing became a refinement until the thinnest-wall
estimate settles (the returned grid is now the one the estimate was taken on), and the
L junction again when the estimate lost its parity bias of half a voxel (issue #25), and the
T and X junctions again when the layout stopped adding a cell for an extent that exceeds a
whole number of cells only by rounding (issue #48: their last automatic pass asks for a
spacing of 4 mm that carries single-precision noise, so the 120 mm extent is 30 cells plus
rounding; it now gets those 30 cells of 4 mm instead of 31 of 3.87 mm); the
explicit-spacing entries are unchanged.
"""

import numpy as np
import pytest

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import generate_voxel_grid

EXPLICIT_SPACING_M = 0.007
SOLIDS = {
    "cube": t0.cube(0.1),
    "plate": t0.plate(0.02, 0.2, 0.15),
    "cylinder": t0.cylinder(0.05, 0.1),
    "sphere": t0.sphere(0.05),
    "l_junction": t0.l_junction(0.02, 0.1, 0.08),
    "t_junction": t0.t_junction(0.02, 0.12, 0.08, 0.1),
    "x_junction": t0.x_junction(0.02, 0.12, 0.1),
}
# (solid, spacing mode) -> (grid shape, voxels inside, largest spacing in m, warning count),
# recorded with the trimesh input (automatic spacing: again, with the refinement).
PREVIOUS_RESULTS = {
    ("cube", "auto"): ((8, 8, 8), 216, 0.1 / 6, 0),
    ("cube", "explicit"): ((17, 17, 17), 3375, 0.1 / 15, 0),
    ("plate", "auto"): ((63, 48, 9), 19642, 0.0032786885245902, 0),
    ("plate", "explicit"): ((31, 24, 5), 1914, 0.0068965517241379, 1),
    ("cylinder", "auto"): ((9, 9, 9), 259, 0.1 / 7, 0),
    ("cylinder", "explicit"): ((17, 17, 17), 2655, 0.1 / 15, 0),
    ("sphere", "auto"): ((9, 9, 9), 179, 0.1 / 7, 0),
    ("sphere", "explicit"): ((17, 17, 17), 1791, 0.1 / 15, 0),
    ("l_junction", "auto"): ((27, 27, 22), 4500, 0.004, 0),
    ("l_junction", "explicit"): ((17, 17, 14), 972, 0.1 / 15, 1),
    ("t_junction", "auto"): ((32, 27, 27), 6250, 0.004, 0),
    ("t_junction", "explicit"): ((20, 17, 17), 1350, 0.1 / 15, 1),
    ("x_junction", "auto"): ((32, 32, 27), 6875, 0.004, 0),
    ("x_junction", "explicit"): ((20, 20, 17), 1485, 0.1 / 15, 1),
}


@pytest.mark.parametrize(("name", "mode"), sorted(PREVIOUS_RESULTS))
def test_grid_from_surface_mesh_equals_the_previous_result(name: str, mode: str) -> None:
    solid = SOLIDS[name]
    assert isinstance(solid.mesh, SurfaceMesh)
    spacing_m = EXPLICIT_SPACING_M if mode == "explicit" else None

    generated = generate_voxel_grid(solid.mesh, spacing_m)

    shape, inside, max_spacing_m, warning_count = PREVIOUS_RESULTS[(name, mode)]
    assert generated.grid.shape == shape
    assert generated.grid.inside_count == inside
    assert generated.grid.max_spacing_m == pytest.approx(max_spacing_m, rel=1e-9)
    assert len(generated.warnings) == warning_count


@pytest.mark.parametrize("name", ["sphere", "t_junction"])
def test_merging_vertices_does_not_change_the_grid(name: str) -> None:
    mesh = SOLIDS[name].mesh
    # The import path merges duplicate vertices; the triangles, and so the grid, stay equal.
    merged = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces, merge_vertices=True)
    first = generate_voxel_grid(mesh, EXPLICIT_SPACING_M).grid
    second = generate_voxel_grid(merged, EXPLICIT_SPACING_M).grid
    assert first.shape == second.shape
    np.testing.assert_array_equal(first.mask, second.mask)


def test_open_surface_mesh_is_rejected() -> None:
    mesh = SOLIDS["cube"].mesh
    open_mesh = SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:-1], merge_vertices=False)
    with pytest.raises(ValueError, match="watertight"):
        generate_voxel_grid(open_mesh, EXPLICIT_SPACING_M)
