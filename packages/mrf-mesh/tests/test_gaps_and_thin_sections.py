"""Narrow gaps and short thin sections on the automatic grid (issue #239, findings 1 and 2).

A slot narrower than about one voxel can fall between two rows of voxel centers and close,
and a short thin web between two thick sections stays on the grid with one or two voxels
across it, below the depth at which the ridge test of the thinnest-wall estimate sees it.
Both used to give a settled grid without a warning. The solids are those of the review of
issue #239, built as one watertight body with ``t0.boxes_union_mesh``.
"""

import math

import edt
import numpy as np
import pytest

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import MIN_VOXELS_ACROSS_WALL, generate_voxel_grid
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    check_fill,
)
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.mesh.voxel_grid import VoxelGrid

ARM_M = 0.03
"""Thickness of each arm of the C section and of each flange of the web solid."""
SIZE_M = 0.08
"""Length and width of the arms and flanges."""
BACK_WALL_M = 0.02
"""Thickness of the back wall of the C section."""
SLOT_M = 0.005
"""Width of the slot between the arms of the C section."""
SLOT_INSCRIBED_RADIUS_M = ARM_M / 2.0
"""Radius of the largest sphere inscribed in the C section: half an arm."""

NEW_QUANTITIES = {UNRESOLVED_GAP_QUANTITY, THIN_SECTION_QUANTITY}


def _mesh(boxes: list[t0.Box]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _c_section(slot_m: float = SLOT_M) -> SurfaceMesh:
    """Two 80 x 80 x 30 mm arms joined by a 20 mm back wall, ``slot_m`` apart in z."""
    top = ARM_M + slot_m
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (SIZE_M, SIZE_M, ARM_M)),
            ((0.0, 0.0, top), (SIZE_M, SIZE_M, top + ARM_M)),
            ((0.0, 0.0, 0.0), (BACK_WALL_M, SIZE_M, top + ARM_M)),
        ]
    )


def _web(thickness_m: float, height_m: float) -> SurfaceMesh:
    """Two 80 x 80 x 30 mm flanges joined by a web ``thickness_m`` thick, ``height_m`` tall."""
    x0 = (SIZE_M - thickness_m) / 2.0
    return _mesh(
        [
            ((0.0, 0.0, 0.0), (SIZE_M, SIZE_M, ARM_M)),
            ((x0, 0.0, ARM_M), (x0 + thickness_m, SIZE_M, ARM_M + height_m)),
            ((0.0, 0.0, ARM_M + height_m), (SIZE_M, SIZE_M, 2.0 * ARM_M + height_m)),
        ]
    )


def _max_distance_m(grid: VoxelGrid) -> float:
    field = edt.edt(np.array(grid.mask, order="C"), anisotropy=grid.spacing_m, black_border=True)
    return float(field.max())


def _slot_is_open(grid: VoxelGrid, slot_m: float) -> bool:
    """Whether a row of voxel centers between the arms lies outside the solid."""
    z = grid.origin_m[2] + (np.arange(grid.shape[2]) + 0.5) * grid.spacing_m[2]
    x = grid.origin_m[0] + (np.arange(grid.shape[0]) + 0.5) * grid.spacing_m[0]
    in_slot = (z > ARM_M) & (z < ARM_M + slot_m)
    free_end = x > BACK_WALL_M
    if not in_slot.any():
        return False
    return not grid.mask[np.ix_(free_end, np.arange(grid.shape[1]), in_slot)].any()


def test_a_narrow_slot_is_refined_until_it_is_open() -> None:
    # Finding 1: the default path settled on 11.4 mm voxels with the slot closed, without a
    # warning, and the maximum of the distance field was 32.5 mm instead of 15 mm.
    generated = generate_voxel_grid(_c_section())
    assert generated.estimate_stable is True
    assert not generated.warnings
    assert generated.fill_check is not None
    assert generated.fill_check.unresolved_gap_fraction == 0.0
    assert all(p.fill_check.gaps_resolved for p in generated.estimate_passes if p.selected)
    grid = generated.grid
    assert _slot_is_open(grid, SLOT_M)
    h = grid.max_spacing_m
    assert abs(_max_distance_m(grid) - SLOT_INSCRIBED_RADIUS_M) <= h
    # The first pass closes the slot: the gap measure is what refines the grid.
    first = generated.estimate_passes[0].fill_check
    assert not first.gaps_resolved
    assert first.unresolved_gap_fraction > UNRESOLVED_SURFACE_TOLERANCE


@pytest.mark.parametrize(("slot_m", "spacing_m"), [(0.004, 0.008), (0.002, 0.004)])
def test_an_explicit_spacing_that_closes_a_slot_warns(slot_m: float, spacing_m: float) -> None:
    generated = generate_voxel_grid(_c_section(slot_m), spacing_m)
    assert not _slot_is_open(generated.grid, slot_m)
    gap = [w for w in generated.warnings if w.quantity == UNRESOLVED_GAP_QUANTITY]
    assert len(gap) == 1
    (warning,) = gap
    assert warning.value is not None
    assert warning.value > UNRESOLVED_SURFACE_TOLERANCE
    assert warning.message.startswith("part of the solid is not resolved")
    # The grid is a different solid: its thinnest wall is not determined.
    assert generated.thinnest_wall_m is None


def test_an_open_slot_on_an_explicit_grid_does_not_warn() -> None:
    # 2.5 mm voxels: two rows of centers in the 5 mm slot.
    generated = generate_voxel_grid(_c_section(), 0.0025)
    assert _slot_is_open(generated.grid, SLOT_M)
    assert not generated.warnings
    assert generated.fill_check is not None
    assert generated.fill_check.unresolved_gap_fraction == 0.0


WEBS = [(0.008, 0.012), (0.008, 0.032), (0.005, 0.0125), (0.012, 0.018)]
"""Thickness and height of the webs of the review that settled silently (finding 2)."""


@pytest.mark.parametrize(("thickness_m", "height_m"), WEBS, ids=lambda v: f"{v * 1e3:g}mm")
def test_a_short_thin_web_is_resolved_and_estimated(thickness_m: float, height_m: float) -> None:
    # Finding 2: the passes settled with 1.2 to 2 voxels across the web and reported the
    # 30 mm flange as the thinnest wall, without a warning.
    generated = generate_voxel_grid(_web(thickness_m, height_m))
    h = generated.grid.max_spacing_m
    assert thickness_m / h >= MIN_VOXELS_ACROSS_WALL
    assert generated.estimate_stable is True
    assert not generated.warnings
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_uncertainty_m is not None
    assert abs(generated.thinnest_wall_m - thickness_m) <= generated.thinnest_wall_uncertainty_m
    assert generated.fill_check is not None
    assert generated.fill_check.sections_resolved


def test_an_explicit_spacing_too_coarse_for_a_web_warns() -> None:
    # 4 mm voxels: the estimate sees the flanges with 7 voxels across, the 8 mm web gets 2.
    generated = generate_voxel_grid(_web(0.008, 0.012), 0.004)
    quantities = [w.quantity for w in generated.warnings]
    assert VOXELS_ACROSS_WALL_QUANTITY not in quantities
    assert quantities == [THIN_SECTION_QUANTITY]
    (warning,) = generated.warnings
    assert warning.value is not None
    assert warning.value > UNRESOLVED_SURFACE_TOLERANCE
    assert FINER_INPUT_ADVICE in warning.message
    fill = generated.fill_check
    assert fill is not None
    assert fill.thin_section_m == pytest.approx(MIN_VOXELS_ACROSS_WALL * 0.004)
    assert not fill.sections_resolved
    # Lost nothing: the web is on the grid, with too few voxels across it.
    assert fill.resolved


def test_a_given_thickness_leaves_thinner_sections_out() -> None:
    # The given wall is the thinnest relevant one: the web is taken as irrelevant.
    generated = generate_voxel_grid(_web(0.008, 0.012), thinnest_wall_m=0.03)
    assert not generated.warnings
    assert generated.fill_check is not None
    assert generated.fill_check.thin_section_fraction is None


def _inward_normals(mesh: SurfaceMesh) -> np.ndarray:
    triangles = mesh.triangles_m
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    return -normals / np.linalg.norm(normals, axis=1)[:, None]


def _rotated(mesh: SurfaceMesh, angle_rad: float, axis: tuple[float, float, float]) -> SurfaceMesh:
    k = np.asarray(axis, dtype=np.float64) / np.linalg.norm(axis)
    cross = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    rotation = np.eye(3) + math.sin(angle_rad) * cross + (1.0 - math.cos(angle_rad)) * cross @ cross
    return SurfaceMesh.from_arrays(mesh.vertices_m @ rotation.T, mesh.faces, merge_vertices=False)


T0_SOLIDS = [
    (t0.plate(0.02, 0.2, 0.15), 0.02),
    (t0.l_junction(0.02, 0.1, 0.08), 0.02),
    (t0.t_junction(0.02, 0.12, 0.08, 0.1), 0.02),
    (t0.x_junction(0.02, 0.12, 0.1), 0.02),
    (t0.cube(0.1), 0.1),
    (t0.sphere(0.05), 0.1),
    (t0.cylinder(0.05, 0.1), 0.1),
]
ROTATIONS = [
    None,
    (math.radians(30.0), (0.0, 1.0, 0.0)),
    (0.6, (1.0, 1.0, 0.3)),
    (0.9, (0.2, 1.0, 0.7)),
    (2.1, (-0.4, 0.3, 1.0)),
]
"""Axis-aligned and the oblique orientations of test_generate.py."""


@pytest.mark.parametrize(
    "rotation", ROTATIONS, ids=lambda r: "aligned" if r is None else f"{r[0]:.2f}rad"
)
@pytest.mark.parametrize(("solid", "thickness_m"), T0_SOLIDS, ids=lambda v: getattr(v, "name", ""))
def test_parts_without_gaps_or_thin_sections_get_neither_measure(
    solid: t0.T0Solid,
    thickness_m: float,
    rotation: tuple[float, tuple[float, float, float]] | None,
) -> None:
    # The measurement behind the zero shares stated in the fill_check module docstring: at
    # exactly the minimum resolution, where a face-aligned wall is as thick as the
    # thin-section threshold, and with the concave edges of the junctions.
    mesh = solid.mesh if rotation is None else _rotated(solid.mesh, *rotation)
    # The tessellated sphere and cylinder are up to 0.13 % thinner across their flats than
    # their diameter, so at exactly the minimum resolution they would rightly count.
    across = MIN_VOXELS_ACROSS_WALL + (0.25 if solid.name in {"sphere", "cylinder"} else 0.0)
    spacing = thickness_m / across
    generated = generate_voxel_grid(mesh, spacing)
    assert not ({w.quantity for w in generated.warnings} & NEW_QUANTITIES)
    fill = check_fill(
        generated.grid,
        mesh.triangles_m,
        mesh.volume_m3,
        inward_normals=_inward_normals(mesh),
        thin_section_m=MIN_VOXELS_ACROSS_WALL * generated.grid.max_spacing_m,
    )
    assert fill.unresolved_gap_fraction == 0.0
    assert fill.thin_section_fraction == 0.0


def test_the_thin_section_threshold_follows_the_section() -> None:
    plate = t0.plate(0.02, 0.2, 0.15).mesh
    grid = generate_voxel_grid(plate, 0.004).grid
    inward = _inward_normals(plate)

    def share(threshold_m: float) -> float | None:
        fill = check_fill(
            grid,
            plate.triangles_m,
            plate.volume_m3,
            inward_normals=inward,
            thin_section_m=threshold_m,
        )
        return fill.thin_section_fraction

    # The two large faces are 0.02 m apart, the others 0.15 m and 0.2 m.
    large_faces = 2 * 0.2 * 0.15 / (2 * (0.2 * 0.15 + 0.02 * 0.2 + 0.02 * 0.15))
    assert share(0.02) == 0.0
    measured = share(0.024)
    assert measured is not None
    assert measured == pytest.approx(large_faces, abs=0.01)
    # Not measured without the material side.
    assert (
        check_fill(
            grid, plate.triangles_m, plate.volume_m3, thin_section_m=0.03
        ).thin_section_fraction
        is None
    )
    with pytest.raises(ValueError, match="thin_section_m"):
        share(0.0)
