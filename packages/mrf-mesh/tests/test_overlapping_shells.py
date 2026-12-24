"""Tests of the voxel fill of meshes with several closed shells (issue #23).

Overlapping bodies give their union, voids inside a body stay empty, bodies that only touch
(issue #242) give their union without counting the shared face twice, and the fill check of
the automatic spacing compares like with like when bodies overlap.
"""

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh import (
    Alignment,
    cut_cell_fractions,
    generate_voxel_grid,
    layout_voxel_grid,
    voxelize,
)
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_QUANTITY, VOLUME_DEVIATION_QUANTITY
from mrfoundry.mesh.voxel_grid import VoxelGrid
from mrfoundry.mesh.voxelization import fill_material, voxelize_triangles

Part = tuple[np.ndarray, np.ndarray]

# Voxel edge of the exact fills: every box face below lies on a voxel face, so the voxel
# volumes are exact.
SPACING_M = 0.01
# Relative tolerance of the voxel volume on the grids of the automatic spacing, which need
# not align with the box faces: a test tolerance, well above their discretization error.
VOLUME_RTOL = 0.05


def _box(lo_m: ArrayLike, hi_m: ArrayLike, *, inward: bool = False) -> Part:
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


def _overlapping_boxes() -> SurfaceMesh:
    """Issue #23: two 100 mm boxes overlapping by 50 mm; the union is 0.0015 m3."""
    return _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1]), _box([0.05, 0, 0], [0.15, 0.1, 0.1]))


def _hollow_box() -> SurfaceMesh:
    """A 100 mm box with a 40 mm void in the middle, its shell facing into the void."""
    return _mesh(
        _box([0, 0, 0], [0.1, 0.1, 0.1]), _box([0.03, 0.03, 0.03], [0.07, 0.07, 0.07], inward=True)
    )


def _grid(mesh: SurfaceMesh) -> VoxelGrid:
    layout = layout_voxel_grid(mesh.bounds_m, SPACING_M, Alignment.none())
    return voxelize(mesh, layout)


def _inside(grid: VoxelGrid, point_m: ArrayLike) -> bool:
    index = np.floor((np.asarray(point_m) - np.asarray(grid.origin_m)) / grid.spacing_m)
    i, j, k = index.astype(int)
    return bool(grid.mask[i, j, k])


def test_overlapping_boxes_give_their_union() -> None:
    mesh = _overlapping_boxes()
    assert mesh.volume_m3 == pytest.approx(0.002, rel=1e-12)  # the overlap counted twice
    grid = _grid(mesh)
    assert grid.volume_m3 == pytest.approx(0.0015, rel=1e-9)  # was 0.0010 with parity
    assert _inside(grid, [0.075, 0.05, 0.05])  # the overlap


@pytest.mark.parametrize(
    ("second", "union_m3"),
    [
        (_box([0.05, 0, 0], [0.2, 0.1, 0.1]), 0.002),
        (_box([0, 0.07, 0], [0.1, 0.17, 0.1]), 0.0017),
    ],
    ids=["x-long", "y"],
)
def test_overlap_with_flush_side_faces_gives_the_union(second: Part, union_m3: float) -> None:
    mesh = _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1]), second)
    assert _grid(mesh).volume_m3 == pytest.approx(union_m3, rel=1e-9)


def test_disjoint_boxes_keep_both_volumes() -> None:
    mesh = _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1]), _box([0.2, 0, 0], [0.3, 0.1, 0.1]))
    assert _grid(mesh).volume_m3 == pytest.approx(0.002, rel=1e-9)


def test_void_inside_a_box_stays_empty() -> None:
    grid = _grid(_hollow_box())
    assert grid.volume_m3 == pytest.approx(0.001 - 0.04**3, rel=1e-9)
    assert not _inside(grid, [0.05, 0.05, 0.05])
    assert _inside(grid, [0.015, 0.05, 0.05])


def test_void_overlapped_by_a_second_body_is_filled_where_the_body_is() -> None:
    # A second body reaching into the void of the first: the union of the two bodies.
    mesh = _mesh(
        _box([0, 0, 0], [0.1, 0.1, 0.1]),
        _box([0.03, 0.03, 0.03], [0.07, 0.07, 0.07], inward=True),
        _box([0.05, 0.03, 0.03], [0.15, 0.07, 0.07]),
    )
    grid = _grid(mesh)
    union_m3 = 0.001 - 0.04**3 + 0.02 * 0.04 * 0.04 + 0.05 * 0.04 * 0.04
    assert grid.volume_m3 == pytest.approx(union_m3, rel=1e-9)
    assert not _inside(grid, [0.04, 0.05, 0.05])  # the void outside the second body
    assert _inside(grid, [0.06, 0.05, 0.05])  # the void inside the second body


def test_inverted_box_is_filled() -> None:
    mesh = _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1], inward=True))
    assert _grid(mesh).volume_m3 == pytest.approx(0.001, rel=1e-9)


def test_void_of_a_wholly_inverted_model_stays_empty() -> None:
    # Issue #1612: a 100 mm cube with a 60 mm void and every normal reversed. The void was
    # filled: 1000 cm3 instead of 784 cm3.
    correct = _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1]), _box([0.02] * 3, [0.08] * 3, inward=True))
    inverted = SurfaceMesh.from_arrays(correct.vertices_m, correct.faces[:, ::-1])
    grid = _grid(inverted)
    assert grid.volume_m3 == pytest.approx(784e-6, rel=1e-9)
    np.testing.assert_array_equal(grid.mask, _grid(correct).mask)
    layout = layout_voxel_grid(inverted.bounds_m, SPACING_M, Alignment.none())
    assert cut_cell_fractions(inverted, layout).volume_m3 == pytest.approx(784e-6, rel=1e-9)
    # The fill check compares with the volume of the material, not with that of both shells.
    generated = generate_voxel_grid(inverted)
    assert generated.fill_check is not None
    assert generated.fill_check.resolved
    assert generated.fill_check.mesh_volume_m3 == pytest.approx(784e-6, rel=1e-9)


def test_inconsistent_orientation_falls_back_to_parity() -> None:
    # The roles are unknown, so the overlap is lost as before; the import warns.
    vertices, faces = _box([0, 0, 0], [0.1, 0.1, 0.1])
    faces = faces.copy()
    faces[0] = faces[0, ::-1]
    mesh = _mesh((vertices, faces), _box([0.05, 0, 0], [0.15, 0.1, 0.1]))
    assert _grid(mesh).volume_m3 == pytest.approx(0.001, rel=1e-9)


@pytest.mark.parametrize("solid", [t0.sphere(0.05), t0.cylinder(0.04, 0.12)], ids=lambda s: s.name)
def test_single_body_fill_matches_the_parity_fill(solid: t0.T0Solid) -> None:
    mesh = solid.mesh
    layout = layout_voxel_grid(mesh.bounds_m, 0.0043, Alignment.none())
    weights = find_shells(mesh).face_weights
    assert weights is not None
    parity = voxelize_triangles(mesh.triangles_m, layout)
    material = fill_material(mesh.triangles_m, layout, weights)
    np.testing.assert_array_equal(material.grid.mask, parity.mask)
    assert material.stacked_volume_m3 == pytest.approx(parity.volume_m3, rel=1e-12)


def test_stacked_volume_counts_the_overlap_once_per_body() -> None:
    mesh = _overlapping_boxes()
    layout = layout_voxel_grid(mesh.bounds_m, SPACING_M, Alignment.none())
    filled = fill_material(mesh.triangles_m, layout, find_shells(mesh).face_weights)
    assert filled.grid.volume_m3 == pytest.approx(0.0015, rel=1e-9)
    assert filled.stacked_volume_m3 == pytest.approx(0.002, rel=1e-9)


def test_fill_material_rejects_weights_of_the_wrong_length() -> None:
    mesh = _overlapping_boxes()
    layout = layout_voxel_grid(mesh.bounds_m, SPACING_M, Alignment.none())
    with pytest.raises(ValueError, match="one weight per triangle"):
        fill_material(mesh.triangles_m, layout, np.ones(3, dtype=np.int8))


@pytest.mark.parametrize(
    ("mesh", "union_m3"),
    [(_overlapping_boxes(), 0.0015), (_hollow_box(), 0.001 - 0.04**3)],
    ids=["overlap", "void"],
)
def test_automatic_spacing_passes_the_fill_check(mesh: SurfaceMesh, union_m3: float) -> None:
    # The volume check of the automatic spacing compares the stacked voxel volume with the
    # body volumes: a 25 % overlap is not taken for lost walls.
    generated = generate_voxel_grid(mesh)
    quantities = {warning.quantity for warning in generated.warnings}
    assert VOLUME_DEVIATION_QUANTITY not in quantities
    assert UNRESOLVED_SURFACE_QUANTITY not in quantities
    fill = generated.fill_check
    assert fill is not None
    assert fill.resolved
    assert fill.mesh_volume_m3 == pytest.approx(find_shells(mesh).material_volume_m3)
    assert generated.grid.volume_m3 == pytest.approx(union_m3, rel=VOLUME_RTOL)


def test_explicit_spacing_reports_the_overlap_consistently() -> None:
    generated = generate_voxel_grid(_overlapping_boxes(), spacing_m=SPACING_M)
    assert generated.warnings == ()
    fill = generated.fill_check
    assert fill is not None
    assert fill.voxel_volume_m3 == pytest.approx(0.002, rel=1e-9)
    assert fill.volume_deviation == pytest.approx(0.0, abs=1e-9)
    assert generated.grid.volume_m3 == pytest.approx(0.0015, rel=1e-9)


def _touching_boxes() -> SurfaceMesh:
    """Issue #242: a riser of the same footprint on a 100 mm box, sharing the rim edges."""
    merged = _mesh(_box([0, 0, 0], [0.1, 0.1, 0.1]), _box([0, 0, 0.1], [0.1, 0.1, 0.15]))
    mesh, separated = separate_touching_bodies(merged)
    assert separated > 0
    return mesh


def test_touching_bodies_give_their_union_without_double_counting() -> None:
    mesh = _touching_boxes()
    layout = layout_voxel_grid(mesh.bounds_m, SPACING_M, Alignment.none())
    fill = fill_material(mesh.triangles_m, layout, find_shells(mesh).face_weights)
    assert fill.grid.volume_m3 == pytest.approx(0.0015, rel=1e-9)
    assert _grid(mesh).volume_m3 == pytest.approx(0.0015, rel=1e-9)
    # The shared face counts once: no voxel lies in both bodies.
    assert fill.stacked_volume_m3 == pytest.approx(0.0015, rel=1e-9)


def test_touching_bodies_pass_the_fill_check_of_the_automatic_spacing() -> None:
    mesh = _touching_boxes()
    generated = generate_voxel_grid(mesh)
    quantities = {warning.quantity for warning in generated.warnings}
    assert VOLUME_DEVIATION_QUANTITY not in quantities
    assert UNRESOLVED_SURFACE_QUANTITY not in quantities
    assert generated.grid.volume_m3 == pytest.approx(0.0015, rel=VOLUME_RTOL)
