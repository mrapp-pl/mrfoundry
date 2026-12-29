"""Narrow gaps and short thin sections on the automatic grid (issue #239, findings 1 and 2).

A slot narrower than about one voxel can fall between two rows of voxel centers and close,
and a short thin web between two thick sections stays on the grid with one or two voxels
across it, below the depth at which the ridge test of the thinnest-wall estimate sees it.
Both used to give a settled grid without a warning. The solids are those of the review of
issue #239, built as one watertight body with ``t0.boxes_union_mesh``.
"""

import dataclasses
import itertools
import math
import re
from collections.abc import Iterator

import edt
import numpy as np
import pytest
import scipy.spatial
import trimesh
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.shells import find_shells, on_material_boundary
from mrfoundry.mesh import (
    MIN_VOXELS_ACROSS_WALL,
    Alignment,
    CellLimitError,
    GeneratedVoxelGrid,
    ReferencePlane,
    fill_check,
    generate,
    generate_voxel_grid,
    layout_voxel_grid,
)
from mrfoundry.mesh.fill_check import (
    FINER_INPUT_ADVICE,
    OPPOSITE_FACE_ANGLE_RAD,
    THIN_SECTION_QUANTITY,
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_TOLERANCE,
    FillCheck,
    check_fill,
    sections_thinner_than,
    thin_section_warnings,
)
from mrfoundry.mesh.generate import (
    DEFAULT_ALIGNMENT,
    WALL_ESTIMATE_QUANTITY,
    EstimatePass,
    _thinner_earlier,
)
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
)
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
    return not grid.mask[free_end][:, :, in_slot].any()


def _back_wall_warning_only(generated: GeneratedVoxelGrid) -> None:
    """The only warning names the back wall where the slot ends: a 20 mm section.

    Next to the slot the back wall joins the arms across a section only 5 mm tall, which
    has no ridge of its own, so the estimate gives the 30 mm arms (see
    ``test_a_section_without_a_ridge_is_warned_about``).
    """
    (warning,) = generated.warnings
    assert warning.quantity == HIDDEN_SECTION_QUANTITY
    assert warning.value == pytest.approx(BACK_WALL_M, rel=1e-6)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m == pytest.approx(2.0 * SLOT_INSCRIBED_RADIUS_M, abs=0.002)


def test_a_narrow_slot_is_refined_until_it_is_open() -> None:
    # Finding 1: the default path settled on 11.4 mm voxels with the slot closed, without a
    # warning, and the maximum of the distance field was 32.5 mm instead of 15 mm.
    generated = generate_voxel_grid(_c_section())
    assert generated.estimate_stable is True
    _back_wall_warning_only(generated)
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
    _back_wall_warning_only(generated)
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
    # The web is thinner than the flange the estimate gives, and has too few voxels.
    assert quantities == [HIDDEN_SECTION_QUANTITY, THIN_SECTION_QUANTITY]
    hidden, warning = generated.warnings
    assert hidden.value == pytest.approx(0.008, rel=1e-6)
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


# --- Review of pull request #306 -------------------------------------------------------


def test_a_section_without_a_ridge_is_found_on_a_finer_grid() -> None:
    # A web shorter than it is thick: the distance field rises from it into both flanges.
    # It used to settle on 2.4 mm voxels with a thinnest wall of 30.6 mm, the flange.
    thickness_m = 0.012
    generated = generate_voxel_grid(_web(thickness_m, 0.006))
    assert generated.estimate_stable is True
    assert generated.warnings == ()
    assert generated.thinnest_wall_m is not None
    assert abs(generated.thinnest_wall_m - thickness_m) <= generated.grid.max_spacing_m


def test_a_section_that_does_not_count_is_named_and_leaves_no_uncertainty() -> None:
    # On this given grid the web has too few voxels for a ridge of its own (issue #1060).
    generated = generate_voxel_grid(_web(0.012, 0.006), 0.003)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m > 0.025
    (warning,) = generated.warnings
    assert warning.quantity == HIDDEN_SECTION_QUANTITY
    assert warning.value == pytest.approx(0.012, rel=1e-6)
    assert warning.valid_range is not None
    assert warning.valid_range.min == generated.thinnest_wall_m
    assert generated.thinnest_wall_uncertainty_m is None


def _block_with_two_voids(gap_m: float, radius_m: float) -> SurfaceMesh:
    """A block of 100 x 70 x 60 mm with two spherical voids, ``gap_m`` apart along x."""
    block = trimesh.creation.box((0.1, 0.07, 0.06))
    parts = [(np.asarray(block.vertices), np.asarray(block.faces))]
    ball = trimesh.creation.icosphere(subdivisions=4, radius=radius_m)
    for side in (-1.0, 1.0):
        center = np.array([side * (0.5 * gap_m + radius_m), 0.0, 0.0])
        parts.append((np.asarray(ball.vertices) + center, np.asarray(ball.faces)[:, ::-1]))
    offsets = np.cumsum([0] + [len(vertices) for vertices, _ in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.vstack([vertices for vertices, _ in parts]),
        np.vstack([faces + offset for (_, faces), offset in zip(parts, offsets, strict=True)]),
    )


def test_the_narrow_place_between_two_round_voids_is_named() -> None:
    # It is no ridge of the distance field, and too little of the surface for the share.
    generated = generate_voxel_grid(_block_with_two_voids(0.009, 0.012), max_cells=1_000_000)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m > 0.012
    assert generated.thinnest_wall_uncertainty_m is None
    (warning,) = [w for w in generated.warnings if w.quantity == HIDDEN_SECTION_QUANTITY]
    # Between the poles 9 mm; the samples lie beside them.
    assert warning.value == pytest.approx(0.009, abs=0.0005)


def test_a_low_pad_on_a_thick_block_is_no_thin_section() -> None:
    # Its sides are 15 mm apart, but the metal under it is 41 mm thick.
    pad = _mesh(
        [
            ((0.0, 0.0, 0.0), (0.09, 0.07, 0.04)),
            ((0.03, 0.03, 0.04), (0.045, 0.045, 0.041)),
        ]
    )
    share = sections_thinner_than(pad.triangles_m, _inward_normals(pad), 0.03, (0.001,) * 3)
    assert share.narrowest_m is None
    generated = generate_voxel_grid(pad, max_cells=1_000_000)
    assert not generated.warnings
    assert generated.thinnest_wall_uncertainty_m is not None


def test_the_narrowest_section_needs_nearly_parallel_faces() -> None:
    # Half the opening of 20 degrees has a sine of 0.17, that of 30 degrees one of 0.26.
    for angle_deg, found in ((20.0, True), (30.0, False)):
        wedge = _prism(math.radians(angle_deg), 0.05, 0.05)
        share = sections_thinner_than(
            wedge.triangles_m, _inward_normals(wedge), 0.005, (0.001, 0.001, 0.001)
        )
        assert share.fraction > 0.0
        assert (share.narrowest_m is not None) is found


def test_a_wall_that_an_earlier_pass_found_is_not_forgotten() -> None:
    some_pass = generate_voxel_grid(_web(0.02, 0.02)).estimate_passes[0]

    def estimate_pass(spacing_m: float, wall_m: float | None) -> EstimatePass:
        return dataclasses.replace(some_pass, spacing_m=spacing_m, thinnest_wall_m=wall_m)

    estimate = WallEstimate(max_distance_m=0.01, spacing_m=0.002, thickness_m=0.02)
    assert estimate.uncertainty_m == pytest.approx(0.004)
    # Four voxels across 8 mm; 6 mm have only three, and 17 mm agree with the estimate.
    passes = (estimate_pass(0.002, 0.008), estimate_pass(0.002, 0.006), estimate_pass(0.001, None))
    assert _thinner_earlier(passes, estimate, 4.0) == 0.008
    assert _thinner_earlier(passes[1:], estimate, 4.0) is None
    # A coarser try after the selected pass was rejected.
    selected = dataclasses.replace(passes[2], selected=True)
    assert _thinner_earlier((selected, passes[0]), estimate, 4.0) is None
    assert _thinner_earlier((estimate_pass(0.001, 0.017),), estimate, 4.0) is None


def test_the_thinner_section_share_follows_its_threshold() -> None:
    web = _web(0.012, 0.006)
    inward = _inward_normals(web)
    spacing = (0.002, 0.002, 0.002)
    below = sections_thinner_than(web.triangles_m, inward, 0.0119, spacing)
    assert below.fraction == 0.0
    assert below.within_tolerance
    assert below.section_m is None
    above = sections_thinner_than(web.triangles_m, inward, 0.02, spacing)
    # The two 6 x 80 mm faces of the web, of the whole surface.
    faces = 2 * 0.006 * SIZE_M
    total = 4 * SIZE_M**2 + 4 * 2 * ARM_M * SIZE_M + faces + 2 * 0.006 * 0.012
    total -= 2 * 0.012 * SIZE_M  # the web covers part of the inner flange faces
    assert above.fraction == pytest.approx(faces / total, abs=0.005)
    assert not above.within_tolerance
    assert above.section_m == pytest.approx(0.012, rel=1e-6)
    with pytest.raises(ValueError, match="thickness_m"):
        sections_thinner_than(web.triangles_m, inward, 0.0, spacing)


_WEDGE_UNIT_M = 2.0**-8
_WEDGE_CORNERS_M = _WEDGE_UNIT_M * np.array(
    [(0, 0, 0), (22, 0, 0), (0, 14, 0), (22, 14, 0), (3, 2, 16), (9, 2, 16), (3, 9, 11)]
)
"""Corners of the fictitious convex casting of issue #2618, about 86 x 55 x 63 mm."""


def _listed_anew(mesh: SurfaceMesh, rng: np.random.Generator) -> SurfaceMesh:
    """The same triangles in another order, each from another corner."""
    faces = rng.permutation(mesh.faces)
    turns = rng.integers(3, size=(len(faces), 1))
    return SurfaceMesh.from_arrays(
        mesh.vertices_m, np.take_along_axis(faces, (turns + np.arange(3)) % 3, axis=1)
    )


def test_the_order_of_the_triangles_does_not_decide_about_a_thinner_section() -> None:
    # Issue #2618: 1.54 % of the surface lies on thinner sections (2 million random points
    # with exact distances). About 500 points gave 0 to 2.6 %, and 7 of 40 orders the warning.
    hull = trimesh.convex.convex_hull(_WEDGE_CORNERS_M)
    wedge = SurfaceMesh.from_arrays(np.asarray(hull.vertices), np.asarray(hull.faces))
    rng = np.random.default_rng(2618)
    messages = set()
    for mesh in (wedge, *(_listed_anew(wedge, rng) for _ in range(8))):
        (warning,) = (
            w
            for w in generate_voxel_grid(mesh, 0.77 * _WEDGE_UNIT_M).warnings
            if w.quantity == HIDDEN_SECTION_QUANTITY
        )
        messages.add(warning.message)
    (message,) = messages
    found = re.search(
        r"\(([\d.]+)% of the surface lies on sections thinner than ([\d.]+) m, at", message
    )
    assert found is not None, message
    # Measured: 1.4 %. The samples miss a little of the wedge at its sharp edges.
    assert float(found[1]) == pytest.approx(1.54, abs=0.2)
    assert float(found[2]) == pytest.approx(0.03287, abs=1e-5)
    assert message.count("at most 1% is tolerated") == 1


def test_the_share_for_a_warning_is_the_same_for_every_order() -> None:
    web = _web(0.012, 0.006)
    rng = np.random.default_rng(1)
    shares = [
        sections_thinner_than(
            mesh.triangles_m, _inward_normals(mesh), 0.02, (0.005,) * 3, for_warning=True
        )
        for mesh in (web, *(_listed_anew(web, rng) for _ in range(4)))
    ]
    assert len({share.fraction for share in shares}) == 1
    assert [s.section_m for s in shares] == [pytest.approx(0.012, rel=1e-6)] * len(shares)


def _bodies(*boxes: t0.Box, void: t0.Box | None = None) -> SurfaceMesh:
    """Separate box bodies in one mesh, with an optional void."""
    parts = [t0.boxes_union_mesh([box]) for box in boxes]
    vertices: list[np.ndarray] = [p.vertices for p in parts]
    faces: list[np.ndarray] = [p.faces for p in parts]
    if void is not None:
        hole = t0.boxes_union_mesh([void])
        vertices.append(hole.vertices)
        faces.append(hole.faces[:, ::-1])
    offsets = np.cumsum([0] + [len(v) for v in vertices[:-1]])
    return SurfaceMesh.from_arrays(
        np.vstack(vertices),
        np.vstack([f + o for f, o in zip(faces, offsets, strict=True)]),
        merge_vertices=False,
    )


class _CountingBoundary:
    """The material-boundary test of a mesh, counting the points it is asked about."""

    def __init__(self, mesh: SurfaceMesh) -> None:
        self.mesh = mesh
        self.structure = find_shells(mesh)
        self.points = 0

    def __call__(self, points: np.ndarray, index: np.ndarray) -> np.ndarray:
        self.points += len(points)
        return on_material_boundary(self.mesh, self.structure, points, index)


def test_the_boundary_test_is_taken_only_where_it_can_change_a_measure() -> None:
    # The boundary test casts rays against every shell. Taken on every surface sample, it
    # made a hollow sphere 2.5 to 4 times slower than on main (review of #306). A hollow
    # box with 15 mm walls on 3 mm voxels: no sample lacks an outside voxel nearby and no
    # section is thinner than 4 voxels, so it is never needed.
    hollow = _bodies(((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), void=((0.015,) * 3, (0.085,) * 3))
    grid = generate_voxel_grid(hollow, 0.003).grid
    boundary = _CountingBoundary(hollow)
    fill = check_fill(
        grid,
        hollow.triangles_m,
        boundary.structure.material_volume_m3,
        inward_normals=_inward_normals(hollow),
        on_boundary=boundary,
        thin_section_m=MIN_VOXELS_ACROSS_WALL * grid.max_spacing_m,
    )
    assert fill.unresolved_gap_fraction == 0.0
    assert fill.thin_section_fraction == 0.0
    assert boundary.points == 0


def test_faces_inside_another_body_are_neither_gaps_nor_sections() -> None:
    # Two 100 mm boxes overlapping by 50 mm: the face of each inside the other has
    # material on both sides. They are the samples the boundary test is taken on.
    bodies = _bodies(((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.05, 0.0, 0.0), (0.15, 0.1, 0.1)))
    generated = generate_voxel_grid(bodies, 0.005)
    assert not ({w.quantity for w in generated.warnings} & NEW_QUANTITIES)
    assert generated.fill_check is not None
    assert generated.fill_check.unresolved_gap_fraction == 0.0
    boundary = _CountingBoundary(bodies)
    check = check_fill(
        generated.grid,
        bodies.triangles_m,
        boundary.structure.material_volume_m3,
        inward_normals=_inward_normals(bodies),
        on_boundary=boundary,
        thin_section_m=MIN_VOXELS_ACROSS_WALL * generated.grid.max_spacing_m,
    )
    assert check.unresolved_gap_fraction == 0.0
    assert check.thin_section_fraction == 0.0
    assert boundary.points > 0
    # Without the test most of the two inner faces, 2 of 12 faces of 100 x 100 mm, close a
    # gap (all but the strips within a voxel of their edges, which have outside voxels near).
    unaware = check_fill(generated.grid, bodies.triangles_m, check.mesh_volume_m3)
    assert UNRESOLVED_SURFACE_TOLERANCE < unaware.unresolved_gap_fraction <= 2.0 / 12.0


def _prism(included_angle_rad: float, depth_m: float, length_m: float) -> SurfaceMesh:
    """A straight prism whose cross-section is an isosceles triangle: a knife edge."""
    half = depth_m * math.tan(included_angle_rad / 2.0)
    section = [(0.0, 0.0), (-half, depth_m), (half, depth_m)]
    vertices = np.array([(x, y, z) for x, z in section for y in (0.0, length_m)])
    faces = np.array(
        [[0, 4, 2], [1, 3, 5], [0, 3, 1], [0, 2, 3], [2, 5, 3], [2, 4, 5], [4, 1, 5], [4, 0, 1]]
    )
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


@pytest.mark.parametrize(("angle_deg", "thin"), [(40.0, True), (60.0, False)])
def test_a_knife_edge_counts_as_a_thin_section_below_the_facing_angle(
    angle_deg: float, thin: bool
) -> None:
    # A knife edge along a 100 mm prism, 80 mm deep. Below OPPOSITE_FACE_ANGLE_RAD (45
    # degrees) its two faces face each other across sections thinner than any voxel count
    # near the edge: on 6.25 mm voxels a 40 degree edge puts about 24 % of the surface
    # on sections thinner than 4 voxels, so the grid does not resolve it. A 60 degree edge
    # is not a section by that measure (review of #306).
    prism = _prism(math.radians(angle_deg), 0.08, 0.1)
    assert prism.volume_m3 > 0.0
    generated = generate_voxel_grid(prism, 0.00625)
    assert generated.fill_check is not None
    share = generated.fill_check.thin_section_fraction
    assert share is not None
    assert (share > UNRESOLVED_SURFACE_TOLERANCE) is thin
    quantities = {w.quantity for w in generated.warnings}
    assert THIN_SECTION_QUANTITY not in quantities
    if thin:
        # The estimate itself lands in the edge region with too few voxels, and that
        # warning covers the thin sections.
        assert VOXELS_ACROSS_WALL_QUANTITY in quantities


def test_the_refinement_toward_a_knife_edge_stops_at_the_cell_limit_with_warnings() -> None:
    # The automatic spacing refines toward the edge, as the ridge estimate already did on
    # main for knife edges; under a cell limit it stops and says so.
    generated = generate_voxel_grid(_prism(math.radians(40.0), 0.08, 0.1), max_cells=50_000)
    assert generated.estimate_stable is False
    quantities = {w.quantity for w in generated.warnings}
    assert {"spacing_m", WALL_ESTIMATE_QUANTITY, THIN_SECTION_QUANTITY} <= quantities


# --- Issue #1670: the documented measure -----------------------------------------------


def _wedge_share(included_angle_rad: float, depth_m: float, length_m: float, d_m: float) -> float:
    """The documented share of :func:`_prism`: the ball that touches one face at the distance
    ``s`` from the edge touches the other face too when its diameter is
    ``2 s tan(angle / 2)``, so both faces count up to ``s = d / (2 tan(angle / 2))``."""
    tangent = math.tan(included_angle_rad / 2.0)
    slant = depth_m / math.cos(included_angle_rad / 2.0)
    base = 2.0 * depth_m * tangent
    total = (2.0 * slant + base) * length_m + base * depth_m
    return 2.0 * (d_m / (2.0 * tangent)) * length_m / total


@pytest.mark.parametrize("threshold_m", [0.003, 0.006])
@pytest.mark.parametrize("angle_deg", [20.0, 35.0, 40.0, 44.0, 44.9])
def test_the_sections_next_to_a_sharp_edge_count_whatever_its_angle(
    angle_deg: float, threshold_m: float
) -> None:
    # The accepted part of the ball used to shrink with the angle, so a 44 degree edge gave a
    # tenth of the documented share and no warning.
    angle = math.radians(angle_deg)
    prism = _prism(angle, 0.08, 0.1)
    h = threshold_m / MIN_VOXELS_ACROSS_WALL
    share = sections_thinner_than(prism.triangles_m, _inward_normals(prism), threshold_m, (h,) * 3)
    expected = _wedge_share(angle, 0.08, 0.1, threshold_m)
    assert expected > UNRESOLVED_SURFACE_TOLERANCE
    # Next to the limit of the facing angle the share depends on where the samples lie: over 30
    # lengths of this wedge 0.89 to 1.13 of the documented one.
    tolerance = 0.1 if (angle_deg, threshold_m) == (44.9, 0.003) else 0.05
    assert share.fraction == pytest.approx(expected, rel=tolerance)
    assert not share.within_tolerance


@pytest.mark.parametrize(
    "rotation", ROTATIONS, ids=lambda r: "aligned" if r is None else f"{r[0]:.2f}rad"
)
@pytest.mark.parametrize(
    ("angle_deg", "thin"),
    [(44.99, True), (45.0, False), (45.01, False), (46.0, False), (60.0, False), (80.0, False)],
)
def test_the_facing_angle_is_a_sharp_limit_in_any_orientation(
    angle_deg: float, thin: bool, rotation: tuple[float, tuple[float, float, float]] | None
) -> None:
    # The other two edges of the prism have (180 - angle) / 2, at least 50 degrees.
    prism = _prism(math.radians(angle_deg), 0.08, 0.1)
    if rotation is not None:
        prism = _rotated(prism, *rotation)
    share = sections_thinner_than(prism.triangles_m, _inward_normals(prism), 0.006, (0.0015,) * 3)
    assert (share.fraction > UNRESOLVED_SURFACE_TOLERANCE) is thin
    if not thin:
        assert share.fraction == 0.0


# --- Issue #1991: an edge of exactly 45 degrees is not a thin section -------------------


def _right_prism(leg_m: float, length_m: float) -> SurfaceMesh:
    """A right isosceles wedge: two edges of exactly 45 degrees and one of 90."""
    section = [(0.0, 0.0), (leg_m, 0.0), (0.0, leg_m)]
    vertices = np.array([(x, y, z) for x, y in section for z in (0.0, length_m)])
    faces = np.array(
        [[0, 4, 2], [1, 3, 5], [0, 3, 1], [0, 2, 3], [2, 5, 3], [2, 4, 5], [4, 1, 5], [4, 0, 1]]
    )
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def _moved(mesh: SurfaceMesh, offset_m: tuple[float, float, float]) -> SurfaceMesh:
    vertices = mesh.vertices_m + np.asarray(offset_m)
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


def _as_float32_stl(mesh: SurfaceMesh) -> SurfaceMesh:
    """The mesh with its coordinates rounded to float32 in millimeters, as in an STL file."""
    vertices = (mesh.vertices_m * 1000.0).astype(np.float32).astype(np.float64) / 1000.0
    return SurfaceMesh.from_arrays(vertices, mesh.faces, merge_vertices=False)


OFFSETS_M = [(0.0, 0.0, 0.0), (0.123, -0.456, 0.789), (12.3, 4.5, -6.7)]


def _placements(mesh: SurfaceMesh) -> Iterator[SurfaceMesh]:
    """The mesh turned and moved, each with float64 and with float32 coordinates."""
    for rotation, offset_m in itertools.product(ROTATIONS, OFFSETS_M):
        placed = _moved(mesh if rotation is None else _rotated(mesh, *rotation), offset_m)
        yield placed
        yield _as_float32_stl(placed)


def _shares(mesh: SurfaceMesh, threshold_m: float) -> list[float]:
    """The thin-section share of every placement of the mesh."""
    h = threshold_m / MIN_VOXELS_ACROSS_WALL
    return [
        sections_thinner_than(
            placed.triangles_m, _inward_normals(placed), threshold_m, (h,) * 3
        ).fraction
        for placed in _placements(mesh)
    ]


def test_a_50_mm_wedge_keeps_its_coarse_grid() -> None:
    # The edges of exactly 45 degrees counted as thin, so the automatic spacing refined
    # toward them up to the cell limit (4.9e6 of the 5e6 cells allowed here) and warned.
    generated = generate_voxel_grid(_right_prism(0.05, 0.05), max_cells=5_000_000)
    assert generated.grid.mask.size < 3_000
    assert generated.fill_check is not None
    assert generated.fill_check.thin_section_fraction == 0.0
    assert THIN_SECTION_QUANTITY not in {w.quantity for w in generated.warnings}


@pytest.mark.parametrize(
    "mesh",
    [_right_prism(0.05, 0.05), _prism(math.pi / 4.0, 0.08, 0.1)],
    ids=["right isosceles", "45 deg knife"],
)
def test_a_45_degree_edge_is_not_thin_wherever_it_lies(mesh: SurfaceMesh) -> None:
    # Rounding puts the angle between the computed normals on either side of 45 degrees.
    assert _shares(mesh, 0.006) == [0.0] * (2 * len(ROTATIONS) * len(OFFSETS_M))


@pytest.mark.parametrize("angle_deg", [30.0, 44.9])
def test_a_sharper_edge_is_thin_wherever_it_lies(angle_deg: float) -> None:
    angle = math.radians(angle_deg)
    expected = _wedge_share(angle, 0.08, 0.1, 0.006)
    assert expected > UNRESOLVED_SURFACE_TOLERANCE
    for share in _shares(_prism(angle, 0.08, 0.1), 0.006):
        assert share == pytest.approx(expected, rel=0.05)


def test_a_thin_plate_is_thin_wherever_it_lies() -> None:
    plate = t0.plate(0.005, 0.1, 0.08).mesh
    # Its two large faces are 5 mm apart; the narrow ones face each other from far away.
    expected = 2.0 * 0.1 * 0.08 / (2.0 * (0.1 * 0.08 + 0.005 * (0.1 + 0.08)))
    for share in _shares(plate, 0.006):
        assert share == pytest.approx(expected, rel=0.01)


def test_the_normal_error_bounds_the_effect_of_float32_rounding() -> None:
    # Triangles from well shaped to slivers, near the origin and far from it.
    rng = np.random.default_rng(1991)
    n = 20_000
    size = 10.0 ** rng.uniform(-4.0, 0.0, (n, 1, 1))
    flat = 10.0 ** rng.uniform(-3.0, 0.0, (n, 1))
    exact = rng.uniform(-1.0, 1.0, (n, 3, 3)) * size
    middle = 0.5 * (exact[:, 0] + exact[:, 1])
    exact[:, 2] = middle + flat * (exact[:, 2] - middle)
    exact += rng.uniform(-1.0, 1.0, (n, 1, 3))
    rounded = exact.astype(np.float32).astype(np.float64)

    def normals(triangles: NDArray[np.float64]) -> NDArray[np.float64]:
        cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        unit: NDArray[np.float64] = cross / np.linalg.norm(cross, axis=1)[:, None]
        return unit

    sine = np.linalg.norm(np.cross(normals(exact), normals(rounded)), axis=1)
    error_rad = fill_check._normal_error_rad(rounded)
    assert np.all(np.arcsin(np.minimum(sine, 1.0)) <= error_rad)
    # A bound of the right size, not a wide margin: some triangle comes near it.
    assert np.max(sine / np.sin(error_rad)) > 0.3


def test_the_normal_error_of_a_triangle_without_area_is_a_right_angle() -> None:
    line = np.array([[[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0]]])
    point = np.full((1, 3, 3), 0.1)
    for triangles in (line, point, np.zeros((1, 3, 3))):
        assert fill_check._normal_error_rad(triangles).tolist() == [math.pi / 2.0]


def test_normals_that_may_be_a_right_angle_off_face_nothing() -> None:
    # Two points with exactly opposite normals, on triangles whose direction is lost in the
    # rounding. The dot product of two rounded unit normals can exceed 1, so comparing it
    # with the cosine of 0 still counted them in some orientations.
    pair = np.arange(2)
    lost = np.full(2, math.pi / 2.0)
    for direction in np.random.default_rng(1991).normal(size=(200, 3)):
        normal = direction / np.linalg.norm(direction)
        points = np.array([np.zeros(3), 0.001 * normal])
        normals = np.array([normal, -normal])
        for error_rad, faces in ((np.zeros(2), True), (lost, False)):
            thin, _, _ = fill_check._section_thicknesses(
                points, normals, error_rad, pair, pair, 0.006
            )
            assert thin.tolist() == [faces, faces]


@pytest.mark.parametrize("angle_deg", [30.0, 44.9, 45.0, 45.1])
@pytest.mark.parametrize("float32", [False, True], ids=["float64", "float32"])
def test_the_search_on_a_wedge_is_the_definition(angle_deg: float, float32: bool) -> None:
    prism = _rotated(_prism(math.radians(angle_deg), 0.08, 0.1), 0.6, (1.0, 1.0, 0.3))
    prism = _moved(prism, (1.0, 2.0, 3.0))
    if float32:
        prism = _as_float32_stl(prism)
    points, index = fill_check._surface_samples(prism.triangles_m, 3_000)
    normals = _inward_normals(prism)[index]
    error_rad = fill_check._normal_error_rad(prism.triangles_m)[index]
    everything = np.arange(len(points))
    d = 0.03
    thin, _, _ = fill_check._section_thicknesses(
        points, normals, error_rad, everything, everything, d
    )
    expected = []
    for i in everything:
        in_ball = np.linalg.norm(points - points[i] - 0.5 * d * normals[i], axis=1) < (
            0.5 * d * (1.0 - 1e-9)
        )
        angle = np.arccos(np.clip(-(normals @ normals[i]), -1.0, 1.0))
        faces = angle < OPPOSITE_FACE_ANGLE_RAD - error_rad - error_rad[i]
        expected.append(bool(np.any(in_ball & faces)))
    assert thin.tolist() == expected
    assert any(expected) is (angle_deg < 45.0)


def _chamfered_bar(size_m: float, chamfer_m: float, length_m: float) -> SurfaceMesh:
    """A square bar whose four long edges have 45 degree chamfers."""
    a, c = size_m, chamfer_m
    section = [(c, 0), (a - c, 0), (a, c), (a, a - c), (a - c, a), (c, a), (0, a - c), (0, c)]
    n = len(section)
    vertices = np.array([(x, y, z) for z in (0.0, length_m) for x, y in section])
    faces = [[0, i + 1, i] for i in range(1, n - 1)]
    faces += [[n, n + i, n + i + 1] for i in range(1, n - 1)]
    for i in range(n):
        j = (i + 1) % n
        faces += [[i, j, n + j], [i, n + j, n + i]]
    return SurfaceMesh.from_arrays(vertices, np.array(faces), merge_vertices=False)


@pytest.mark.parametrize(
    "mesh",
    [
        t0.cube(0.1).mesh,
        _mesh([((0.0, 0.0, 0.0), (0.1, 0.3, 0.2))]),
        t0.sphere(0.05).mesh,
        t0.cylinder(0.05, 0.1).mesh,
        t0.cylinder(0.05, 0.3, sections=16).mesh,
        _chamfered_bar(0.1, 0.01, 0.2),
        _prism(math.radians(60.0), 0.08, 0.1),
    ],
    ids=["cube", "box", "sphere", "cylinder", "16-gon", "chamfered bar", "60 deg prism"],
)
@pytest.mark.parametrize("part", [0.1, 0.5, 0.9])
def test_thick_solids_have_no_thin_section(mesh: SurfaceMesh, part: float) -> None:
    # Every solid but the prism is 100 mm across (the 16-gon 98 mm across its flats, the bar
    # 90 mm from a face to the far end of a chamfer); the faces of the prism are too far
    # from opposite.
    d = part * 0.1
    h = d / MIN_VOXELS_ACROSS_WALL
    assert mesh.volume_m3 > 0.0
    share = sections_thinner_than(mesh.triangles_m, _inward_normals(mesh), d, (h,) * 3)
    assert share.fraction == 0.0


@pytest.mark.parametrize("chunk", [1, 7, 250_000])
def test_the_thin_section_measure_is_its_definition(
    monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    # Random points and normals: the k-d tree and its chunks give what the definition of the
    # module docstring gives when every point is compared with every other one.
    rng = np.random.default_rng(1670)
    points = rng.random((400, 3)) * 0.02
    normals = rng.normal(size=(400, 3))
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    everything = np.arange(400)
    asked = everything[::3]
    d = 0.006
    monkeypatch.setattr(fill_check, "_SECTION_PAIR_CHUNK", chunk)
    # Normals as exact as float64: the limit is the angle itself.
    exact = np.zeros(len(points))
    thin, thickness, _ = fill_check._section_thicknesses(
        points, normals, exact, everything, asked, d
    )

    expected_thin, expected, largest = [], [], []
    for i in asked:
        offset = points - points[i]
        in_ball = np.linalg.norm(points - (points[i] + 0.5 * d * normals[i]), axis=1) < 0.5 * d
        faces = -(normals @ normals[i]) > math.cos(OPPOSITE_FACE_ANGLE_RAD)
        found = np.flatnonzero(in_ball & faces & (everything != i))
        expected_thin.append(len(found) > 0)
        if len(found):
            along = offset[found] @ normals[i]
            diameter = (offset[found] ** 2).sum(axis=1) / along
            first = np.argmin(diameter)
            m_q = normals[found[first]]
            tangent = -2.0 * (offset[found[first]] @ m_q) / (1.0 - m_q @ normals[i])
            expected.append(max(along[first], tangent))
            largest.append(diameter[first])
    assert 10 < sum(expected_thin) < len(asked) - 10
    assert thin.tolist() == expected_thin
    np.testing.assert_allclose(thickness, expected, rtol=1e-9)
    # Never larger than the smallest ball that counts the point, so a grid with the required
    # voxels across it does not count it.
    assert np.all(thickness <= np.array(largest) * (1.0 + 1e-9))


def _pairs_searched(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the number of (asked point, point in its ball) pairs of every chunk."""
    pairs: list[int] = []
    chunks = fill_check._pair_chunks

    def counted(
        queries: NDArray[np.int64], counts: NDArray[np.int64]
    ) -> Iterator[NDArray[np.int64]]:
        pairs.append(int(counts.sum()))
        return chunks(queries, counts)

    monkeypatch.setattr(fill_check, "_pair_chunks", counted)
    return pairs


@pytest.mark.parametrize(
    "solid",
    [
        t0.l_junction(0.02, 0.1, 0.2),
        t0.t_junction(0.02, 0.12, 0.08, 0.2),
        t0.x_junction(0.02, 0.12, 0.2),
    ],
    ids=lambda s: s.name,
)
def test_a_threshold_far_above_the_wall_searches_few_points(
    monkeypatch: pytest.MonkeyPatch, solid: t0.T0Solid
) -> None:
    # Voxels far longer along the extrusion than across the 20 mm wall: the threshold is
    # four times the wall, and the samples follow the small voxel face, so the ball of the
    # threshold holds tens of thousands of points. Searching all of them took minutes on
    # the finer grid of the mrf-analysis test of the junction radii.
    pairs = _pairs_searched(monkeypatch)
    share = sections_thinner_than(
        solid.mesh.triangles_m, _inward_normals(solid.mesh), 0.08, (0.001, 0.001, 0.02)
    )
    assert share.fraction > 0.5
    assert share.section_m == pytest.approx(0.02, rel=1e-6)
    assert 0 < sum(pairs) < 500 * fill_check._MAX_THIN_SECTION_QUERIES


def test_the_faces_next_to_a_box_edge_are_not_searched(monkeypatch: pytest.MonkeyPatch) -> None:
    # No face of the cube faces another one within half its edge, and the neighbors at 90
    # degrees never can.
    pairs = _pairs_searched(monkeypatch)
    cube = t0.cube(0.1).mesh
    share = sections_thinner_than(cube.triangles_m, _inward_normals(cube), 0.05, (0.001,) * 3)
    assert share.fraction == 0.0
    assert sum(pairs) == 0


@pytest.mark.parametrize("solid", [t0.l_junction(0.02, 0.1, 0.2), t0.sphere(0.01)], ids=["l", "s"])
def test_the_search_on_a_solid_is_the_definition(solid: t0.T0Solid) -> None:
    # Unlike random normals, those of a solid come in a few directions or close to each
    # other, and points lie in front of each other across the section.
    triangles = solid.mesh.triangles_m
    points, index = fill_check._surface_samples(triangles, 3_000)
    normals = _inward_normals(solid.mesh)[index]
    everything = np.arange(len(points))
    asked = everything[::10]
    d = 0.08
    error_rad = fill_check._normal_error_rad(triangles)[index]
    thin, thickness, _ = fill_check._section_thicknesses(
        points, normals, error_rad, everything, asked, d
    )

    expected_thin, expected = [], []
    for i in asked:
        offset = points - points[i]
        in_ball = np.linalg.norm(offset - 0.5 * d * normals[i], axis=1) < 0.5 * d * (1.0 - 1e-9)
        limit_rad = OPPOSITE_FACE_ANGLE_RAD - error_rad - error_rad[i]
        faces = -(normals @ normals[i]) > np.cos(limit_rad)
        found = np.flatnonzero(in_ball & faces)
        expected_thin.append(len(found) > 0)
        if len(found):
            along = offset[found] @ normals[i]
            first = np.argmin((offset[found] ** 2).sum(axis=1) / along)
            m_q = normals[found[first]]
            tangent = -2.0 * (offset[found[first]] @ m_q) / (1.0 - m_q @ normals[i])
            expected.append(max(along[first], tangent))
    assert sum(expected_thin) > len(asked) // 2
    assert thin.tolist() == expected_thin
    np.testing.assert_allclose(thickness, expected, rtol=1e-9)


@pytest.mark.parametrize("coarse", [2.0, 5.0, 20.0])
@pytest.mark.parametrize(("depth_m", "length_m"), [(0.08, 0.1), (0.05, 0.0125)])
@pytest.mark.parametrize("angle_deg", [20.0, 40.0, 44.0, 44.9])
def test_the_section_at_the_tolerated_share_follows_the_wedge(
    angle_deg: float, depth_m: float, length_m: float, coarse: float
) -> None:
    angle = math.radians(angle_deg)
    prism = _prism(angle, depth_m, length_m)
    # The share is proportional to the threshold: ``coarse`` times the tolerated share at d.
    expected = UNRESOLVED_SURFACE_TOLERANCE / _wedge_share(angle, depth_m, length_m, 1.0)
    d = coarse * expected
    share = sections_thinner_than(prism.triangles_m, _inward_normals(prism), d, (d / 4,) * 3)
    # It rests on some fifty samples, and next to the edge, below the distance between the
    # samples, it is the depth of the nearest facing one: too thick with a threshold far
    # above it, which is why the proposed grid is measured again. The error jumps with the
    # sampling (up to about 8 times, see ``_thin_sections``); the bounds are for these angles.
    largest = 1.25 if coarse == 2.0 else 7.0 if (coarse, angle_deg) == (20.0, 44.9) else 2.5
    # Over 30 lengths this one gives 0.36 to 6.5 times the section. Too thin only asks for a finer
    # grid than needed.
    scattered = (coarse, angle_deg, length_m) == (20.0, 44.9, 0.0125)
    smallest = 0.35 if scattered else 0.85
    assert share.section_m is not None
    assert smallest * expected < share.section_m < largest * expected


@pytest.mark.parametrize("solid", [t0.sphere(0.05), t0.cylinder(0.05, 0.3)], ids=lambda s: s.name)
def test_the_section_of_a_round_solid_is_its_diameter(solid: t0.T0Solid) -> None:
    # Every point of a sphere within the facing angle lies on the same ball: the thickness is
    # the diameter, not the depth of whichever of them is found (15 % less at 45 degrees).
    mesh = solid.mesh
    share = sections_thinner_than(
        mesh.triangles_m, _inward_normals(mesh), 0.12, (0.12 / MIN_VOXELS_ACROSS_WALL,) * 3
    )
    assert share.fraction > 0.5
    # The solids are tessellated, so a little less.
    assert share.section_m == pytest.approx(0.1, rel=0.02)


def _thin_section_warning(generated: GeneratedVoxelGrid) -> str:
    (message,) = [w.message for w in generated.warnings if w.quantity == THIN_SECTION_QUANTITY]
    return message


def _proposed_edge_m(message: str) -> float:
    match = re.search(r"voxel edges of at most (\S+) m", message)
    assert match is not None
    return float(match.group(1))


@pytest.mark.parametrize("min_voxels", [3.0, 4.0, 7.0])
def test_the_warning_proposes_a_grid_that_resolves_a_web(min_voxels: float) -> None:
    web = _web(0.008, 0.012)
    coarse = generate_voxel_grid(web, 0.004, min_voxels_across_wall=min_voxels)
    message = _thin_section_warning(coarse)
    assert FINER_INPUT_ADVICE in message
    edge = _proposed_edge_m(message)
    # The measured section over the required voxels, never rounded up.
    assert edge == pytest.approx(0.008 / min_voxels, rel=1e-5)
    assert edge <= 0.008 / min_voxels * (1.0 + 1e-9)
    denser = generate_voxel_grid(web, edge, min_voxels_across_wall=min_voxels)
    assert THIN_SECTION_QUANTITY not in {w.quantity for w in denser.warnings}


def _share_on(mesh: SurfaceMesh, edge_m: float) -> float:
    """The thin-section share of the grid of ``edge_m``, without the cost of filling it."""
    layout = layout_voxel_grid(mesh.bounds_m, edge_m, DEFAULT_ALIGNMENT)
    d = MIN_VOXELS_ACROSS_WALL * max(layout.spacing_m)
    return sections_thinner_than(
        mesh.triangles_m, _inward_normals(mesh), d, layout.spacing_m
    ).fraction


@pytest.mark.parametrize(("depth_m", "length_m"), [(0.1, 0.05), (0.05, 0.0125)])
@pytest.mark.parametrize("angle_deg", [30.0, 40.0, 44.0, 44.9])
def test_a_sharp_edge_warns_and_proposes_a_grid_that_resolves_it(
    angle_deg: float, depth_m: float, length_m: float
) -> None:
    # As in the issue, where the share of the 44 degree edge was a tenth of the documented one
    # and there was no thin-section warning. The section first measured is too thick next to
    # an edge, so a grid with 4 voxels across it warned again.
    angle = math.radians(angle_deg)
    prism = _prism(angle, depth_m, length_m)
    fill = generate_voxel_grid(prism, 0.0015).fill_check
    assert fill is not None
    assert fill.thin_section_m is not None
    expected_share = _wedge_share(angle, depth_m, length_m, fill.thin_section_m)
    assert fill.thin_section_fraction == pytest.approx(expected_share, rel=0.1)
    edge, confirmed = generate._denser_spacing(
        generate._FillSource.of(prism),
        prism.bounds_m,
        DEFAULT_ALIGNMENT,
        fill,
        MIN_VOXELS_ACROSS_WALL,
    )
    assert confirmed
    assert _share_on(prism, edge) <= UNRESOLVED_SURFACE_TOLERANCE
    # Not much finer than needed: the exact edge for the tolerated share.
    exact = UNRESOLVED_SURFACE_TOLERANCE / _wedge_share(angle, depth_m, length_m, 1.0)
    assert edge > 0.85 * exact / MIN_VOXELS_ACROSS_WALL


def test_the_grid_proposed_for_a_44_degree_edge_does_not_warn_again() -> None:
    # End to end: the proposal of the message, given back as the spacing (about 1e6 cells).
    prism = _prism(math.radians(44.0), 0.05, 0.0125)
    edge = _proposed_edge_m(_thin_section_warning(generate_voxel_grid(prism, 0.0015)))
    assert edge < 0.0015
    denser = generate_voxel_grid(prism, edge)
    assert denser.fill_check is not None
    assert denser.fill_check.sections_resolved
    assert THIN_SECTION_QUANTITY not in {w.quantity for w in denser.warnings}


def test_a_proposal_that_could_not_be_confirmed_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    # A bounded number of measurements; one is not enough for this edge.
    monkeypatch.setattr(generate, "MAX_ESTIMATE_PASSES", 1)
    prism = _prism(math.radians(44.0), 0.05, 0.0125)
    message = _thin_section_warning(generate_voxel_grid(prism, 0.0015))
    assert _proposed_edge_m(message) < 0.0015
    assert "may need a further refinement" in message


def test_a_proposal_the_alignment_cannot_take_is_not_an_error() -> None:
    # No spacing near the proposed one puts this plane and the bounding box on voxel faces;
    # the measured section still gives a proposal, unconfirmed.
    web = _web(0.008, 0.012)
    fill = generate_voxel_grid(web, 0.004).fill_check
    assert fill is not None
    z = float(web.bounds_m[0][2] + math.sqrt(0.5) * (web.bounds_m[1] - web.bounds_m[0])[2])
    alignment = Alignment.with_bounding_box(ReferencePlane("parting_plane", "z", z))
    with pytest.raises(ValueError, match="cannot lie on voxel"):
        layout_voxel_grid(web.bounds_m, 0.002, alignment)
    source = generate._FillSource.of(web)
    edge, confirmed = generate._denser_spacing(source, web.bounds_m, alignment, fill, 4.0)
    assert edge == pytest.approx(0.002, rel=1e-5)
    assert not confirmed


def test_the_warning_of_a_stopped_refinement_proposes_no_denser_grid() -> None:
    # The cell limit stops the automatic spacing before the web has its voxels. The spacing of
    # 2 mm that would give them is refused when it is given by hand (issue #2681).
    web = _web(0.008, 0.012)
    generated = generate_voxel_grid(web, max_cells=20_000)
    assert "the cell limit does not allow a finer voxel spacing" in _thin_section_warning(generated)
    assert generated.denser_spacing_m is None
    assert generated.grid.max_spacing_m > 0.002
    with pytest.raises(CellLimitError):
        generate_voxel_grid(web, 0.002, max_cells=20_000)


@pytest.mark.parametrize(
    ("value", "rounded"),
    [
        (0.02 / 3.0, 0.00666666),  # not 0.00666667
        (0.002, 0.002),
        (0.0019999999999999996, 0.002),  # a rounding error does not cost a digit
        (12.3456789, 12.3456),
    ],
)
def test_the_proposed_edge_is_rounded_down(value: float, rounded: float) -> None:
    assert fill_check._rounded_down(value) == rounded


def test_without_a_proposal_the_warning_keeps_its_plain_advice() -> None:
    check = FillCheck(1.0, 1.0, 0.0, 0.0, 0.01, 0.5, 0.008)
    (warning,) = thin_section_warnings(check)
    assert warning.message.endswith(FINER_INPUT_ADVICE)
    for bad in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="denser_spacing_m"):
            thin_section_warnings(check, denser_spacing_m=bad)


def test_the_result_carries_the_proposed_edge_of_the_warning() -> None:
    # The app shows the edge in the user's units, so it needs the number and not the message
    # (issue #1700).
    generated = generate_voxel_grid(_web(0.008, 0.012), 0.004)
    message = _thin_section_warning(generated)
    assert generated.denser_spacing_m == _proposed_edge_m(message)
    assert generated.denser_spacing_confirmed is True
    assert "is within this tolerance" in message
    generation = generated.to_provenance()["generation"]
    assert generation["denser_spacing_m"] == generated.denser_spacing_m
    assert generation["denser_spacing_confirmed"] is True


def test_the_result_says_that_the_proposed_edge_is_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(generate, "MAX_ESTIMATE_PASSES", 1)
    generated = generate_voxel_grid(_prism(math.radians(44.0), 0.05, 0.0125), 0.0015)
    message = _thin_section_warning(generated)
    assert generated.denser_spacing_m == _proposed_edge_m(message)
    assert generated.denser_spacing_confirmed is False
    assert "may need a further refinement" in message
    assert generated.to_provenance()["generation"]["denser_spacing_confirmed"] is False


@pytest.mark.parametrize(
    ("spacing_m", "thinnest_wall_m"),
    [
        (0.002, None),  # fine enough for the web
        (0.004, 0.03),  # a given wall leaves the thin-section measure out
    ],
)
def test_without_a_thin_section_warning_the_result_proposes_no_edge(
    spacing_m: float, thinnest_wall_m: float | None
) -> None:
    generated = generate_voxel_grid(_web(0.008, 0.012), spacing_m, thinnest_wall_m=thinnest_wall_m)
    assert THIN_SECTION_QUANTITY not in {w.quantity for w in generated.warnings}
    assert generated.denser_spacing_m is None
    assert generated.denser_spacing_confirmed is None
    generation = generated.to_provenance()["generation"]
    assert generation["denser_spacing_m"] is None
    assert generation["denser_spacing_confirmed"] is None


@pytest.mark.parametrize("pose", [7, 8, 9])
def test_the_grid_of_a_regular_tetrahedron_does_not_depend_on_the_order(pose: int) -> None:
    # The growth rate at its corners is exactly the limit of the edge test, 1/3.
    corners_m = 0.0212 * np.array([(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)])
    turn = Rotation.random(random_state=100 + pose)
    hull = trimesh.convex.convex_hull(turn.apply(corners_m))
    mesh = SurfaceMesh.from_arrays(np.asarray(hull.vertices), np.asarray(hull.faces))
    rng = np.random.default_rng(pose)
    results = {
        (generated.grid.shape, generated.thinnest_wall_m, generated.thinnest_wall_uncertainty_m)
        for generated in (
            generate_voxel_grid(each, max_cells=100_000)
            for each in (mesh, *(_listed_anew(mesh, rng) for _ in range(5)))
        )
    }
    assert len(results) == 1


@pytest.mark.parametrize("offset_m", [0.0, 1000.0])
def test_no_ball_and_no_target_in_it_is_ruled_out(offset_m: float) -> None:
    # Samples of a turned plate as the targets, balls anywhere around it.
    rng = np.random.default_rng(3)
    kept_balls = kept_targets = 0
    for _ in range(40):
        turn = Rotation.random(random_state=rng).as_matrix()
        targets = rng.uniform(-0.05, 0.05, (400, 3)) * [0.0, 1.0, 1.0] @ turn.T + offset_m
        at = rng.uniform(-0.1, 0.1, (300, 3)) + offset_m
        normals = rng.normal(size=(300, 3))
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        radius_m = 0.01
        centers = at + radius_m * normals
        distance_m = np.linalg.norm(centers[:, None] - targets[None], axis=2)
        # The farthest ball that still holds a target holds it on its border.
        ball, target = np.nonzero(distance_m <= radius_m)
        near = fill_check._within_reach(at, normals, radius_m, targets, turn[:, 0])
        assert near is not None
        balls, left = near
        assert set(ball.tolist()) <= set(balls.tolist())
        assert set(target.tolist()) <= set(left.tolist())
        kept_balls += len(balls)
        kept_targets += len(left)
        # A copy of the balls out of reach along the normal of the plate leaves nothing to search.
        away = at + 0.3 * turn[:, 0]
        assert fill_check._within_reach(away, normals, radius_m, targets, turn[:, 0]) is None
    assert kept_balls < 0.15 * 40 * 300


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("side", [-1.0, 1.0])
def test_a_ball_that_just_reaches_a_target_is_kept(axis: int, side: float) -> None:
    direction = side * np.eye(3)[axis]
    normals, radius_m = direction[None], 0.01
    # Far from the origin, where the products are rounded, too.
    for at_m in np.linspace(0.0, 1000.0, 30):
        at = np.full((1, 3), at_m)
        for reach, kept in ((2.0 * radius_m, True), (2.0 * radius_m * (1.0 + 1e-6), False)):
            near = fill_check._within_reach(
                at, normals, radius_m, at + reach * direction, direction
            )
            assert (near is not None) == kept


@pytest.mark.parametrize("thickness_m", [0.1, 0.012])
def test_only_a_thin_wall_is_searched(thickness_m: float, monkeypatch: pytest.MonkeyPatch) -> None:
    # The two faces of a thick plate are out of reach of each other: nothing to look for.
    side_m = 0.3
    rng = np.random.default_rng(4)
    points = rng.uniform(0.0, side_m, (4000, 3))
    points[:2000, 2], points[2000:, 2] = 0.0, thickness_m
    inward = np.zeros((4000, 3))
    inward[:2000, 2], inward[2000:, 2] = 1.0, -1.0
    searched = 0
    real = scipy.spatial.cKDTree

    def counting(data: NDArray[np.float64]) -> object:
        nonlocal searched
        searched += len(data)
        return real(data)

    monkeypatch.setattr(scipy.spatial, "cKDTree", counting)
    every = np.arange(4000)
    thin, _, _ = fill_check._section_thicknesses(points, inward, np.zeros(4000), every, every, 0.02)
    if thickness_m < 0.02:
        assert thin.mean() > 0.9  # a few samples have no other one opposite to them
        assert searched > 0
    else:
        assert not thin.any()
        assert searched == 0
