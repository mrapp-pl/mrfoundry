"""Tests of the voxel grid generator: automatic spacing, resolution checks and limits."""

import itertools
import math
import re
import warnings
from decimal import Decimal

import edt
import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray
from scipy import ndimage
from scipy.spatial import Delaunay

from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import (
    MIN_VOXELS_ACROSS_WALL,
    Alignment,
    CellLimitError,
    PlanePlacement,
    ReferencePlane,
    VoxelGrid,
    estimate_thinnest_wall,
    generate_voxel_grid,
    voxels_across_wall,
)
from mrfoundry.mesh.alignment import (
    COORDINATE_BAND_ULPS,
    FLOAT32_EPS,
    MAX_COORDINATE_BAND_VOXELS,
    layout_voxel_grid,
)
from mrfoundry.mesh.generate import (
    DEFAULT_ALIGNMENT,
    ESTIMATE_STABILITY_VOXELS,
    MAX_CELLS,
    WALL_ESTIMATE_QUANTITY,
    GeneratedVoxelGrid,
)
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY
from mrfoundry.mesh.resolution import (
    EXPLICIT_INPUT_ADVICE,
    EXPLICIT_WALL_ADVICE,
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    HIDDEN_SECTION_QUANTITY,
    RIDGE_TOLERANCE_VOXELS,
    RIDGE_WINDOW_MARGIN_VOXELS,
    SECTION_RESOLVED,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WALL_ESTIMATE_BOUNDED_MIN_VOXELS,
    WALL_ESTIMATE_UNCERTAINTY_VOXELS,
    WallEstimate,
    wall_count_band_voxels,
)

PLATE_THICKNESS_M = 0.02
WALL_SOLIDS = [
    t0.plate(PLATE_THICKNESS_M, 0.2, 0.15),
    t0.l_junction(0.02, 0.1, 0.08),
    t0.t_junction(0.02, 0.12, 0.08, 0.1),
    t0.x_junction(0.02, 0.12, 0.1),
]
"""Solids whose thinnest wall is a 0.02 m plate."""

FACE_ALIGNED_WALL_SOLIDS = {"plate", "l_junction"}
"""Wall solids whose wall faces lie on voxel faces of the default (bounding-box) alignment
whenever the voxel edge divides the wall thickness."""

# The measured accuracy stated in the module docstring of mrfoundry.mesh.generate. The
# largest count measured on these solids is 6.57 voxels (the plate rotated by 0.6 rad).
AUTO_WALL_VOXELS_ACROSS = (5.0, 6.6)
AUTO_WALL_ERROR_VOXELS = 0.75
AUTO_CURVED_ERROR_VOXELS = 0.6
# Relative precision of an estimate that should be exact: the edt package computes the
# distance field in single precision.
EXACT_RTOL = 1e-6


def _check_auto_wall(generated: GeneratedVoxelGrid, *, exact: bool) -> None:
    """The automatic spacing of a 0.02 m wall, as stated in the generate module docstring."""
    h = generated.grid.max_spacing_m
    across = PLATE_THICKNESS_M / h
    low, high = AUTO_WALL_VOXELS_ACROSS
    assert low * (1.0 - EXACT_RTOL) <= across <= high
    assert across >= MIN_VOXELS_ACROSS_WALL
    assert not generated.warnings
    assert generated.thinnest_wall_m is not None
    error_voxels = (generated.thinnest_wall_m - PLATE_THICKNESS_M) / h
    assert abs(error_voxels) <= AUTO_WALL_ERROR_VOXELS
    if exact:
        assert generated.thinnest_wall_m == pytest.approx(PLATE_THICKNESS_M, rel=EXACT_RTOL)


@pytest.mark.parametrize("solid", WALL_SOLIDS, ids=lambda s: s.name)
def test_auto_spacing_gives_at_least_four_voxels_across_the_wall(solid: t0.T0Solid) -> None:
    generated = generate_voxel_grid(solid.mesh)
    # At least N voxels, and not wastefully fine: within the range the module docstring of
    # mrfoundry.mesh.generate states, with the estimate as accurate as stated there.
    _check_auto_wall(generated, exact=solid.name in FACE_ALIGNED_WALL_SOLIDS)
    assert generated.spacing_mode == "auto"
    assert generated.thinnest_wall_source == "estimated"


def _rotation_matrix(angle_rad: float, axis: tuple[float, float, float]) -> NDArray[np.float64]:
    """Rotation by ``angle_rad`` about ``axis`` (Rodrigues)."""
    k = np.asarray(axis, dtype=np.float64) / np.linalg.norm(axis)
    cross = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    rotation: NDArray[np.float64] = (
        np.eye(3) + math.sin(angle_rad) * cross + (1.0 - math.cos(angle_rad)) * cross @ cross
    )
    return rotation


def _rotated(mesh: SurfaceMesh, angle_rad: float, axis: tuple[float, float, float]) -> SurfaceMesh:
    """``mesh`` rotated by ``angle_rad`` about ``axis`` through the origin (Rodrigues)."""
    rotation = _rotation_matrix(angle_rad, axis)
    return SurfaceMesh.from_arrays(mesh.vertices_m @ rotation.T, mesh.faces, merge_vertices=False)


ROTATIONS = [
    (math.radians(30.0), (0.0, 1.0, 0.0)),
    (0.6, (1.0, 1.0, 0.3)),
    (0.9, (0.2, 1.0, 0.7)),
    (2.1, (-0.4, 0.3, 1.0)),
]
"""Rotations that put every face of the T0 solids oblique to the grid axes (except the
first, which keeps one axis)."""


@pytest.mark.parametrize("rotation", ROTATIONS, ids=lambda r: f"{r[0]:.2f}rad")
@pytest.mark.parametrize("solid", WALL_SOLIDS, ids=lambda s: s.name)
def test_auto_spacing_on_rotated_walls(
    solid: t0.T0Solid, rotation: tuple[float, tuple[float, float, float]]
) -> None:
    # Castings are not aligned with the grid: the staircase of oblique faces must not be
    # taken for a thin wall (it used to drive the grid to the cell limit, with warnings).
    mesh = _rotated(solid.mesh, *rotation)
    generated = generate_voxel_grid(mesh, max_cells=2_000_000)
    _check_auto_wall(generated, exact=False)
    assert generated.grid.cell_count < 500_000


@pytest.mark.parametrize("rotation", ROTATIONS, ids=lambda r: f"{r[0]:.2f}rad")
def test_thinnest_wall_estimate_on_a_rotated_plate(
    rotation: tuple[float, tuple[float, float, float]],
) -> None:
    mesh = _rotated(t0.plate(PLATE_THICKNESS_M, 0.2, 0.15).mesh, *rotation)
    grid = generate_voxel_grid(mesh, PLATE_THICKNESS_M / 7.3).grid
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    assert abs(estimate.thickness_m - PLATE_THICKNESS_M) <= 1.5 * grid.max_spacing_m


@pytest.mark.parametrize(
    ("solid", "voxels_across"),
    [(t0.cube(0.1), 6), (t0.sphere(0.05), 7), (t0.cylinder(0.05, 0.1), 7)],
    ids=lambda v: v.name if isinstance(v, t0.T0Solid) else str(v),
)
def test_auto_spacing_on_the_compact_t0_solids(solid: t0.T0Solid, voxels_across: int) -> None:
    # The thinnest wall is the edge or the diameter, 0.1 m (see the generate docstring).
    generated = generate_voxel_grid(solid.mesh)
    h = generated.grid.max_spacing_m
    assert 0.1 / h == pytest.approx(voxels_across, rel=1e-9)
    assert not generated.warnings
    assert generated.thinnest_wall_m is not None
    error_voxels = (generated.thinnest_wall_m - 0.1) / h
    if solid.name == "cube":
        assert generated.thinnest_wall_m == pytest.approx(0.1, rel=EXACT_RTOL)
    else:
        # A curved ridge is missed by the voxel centers: the estimate is a bit too small.
        assert -AUTO_CURVED_ERROR_VOXELS <= error_voxels <= 0.0


CUBE_EDGES_M = [
    *(1e-3 * edge_mm for edge_mm in (1, 2, 5, 10, 20, 25, 33, 47, 50, 80, 100, 125, 200)),
    1.0,
    3.0,
]
"""Edges on both sides of the rounding of issue #2203: 5 voxels across some, 6 across others."""


@pytest.mark.parametrize("edge_m", CUBE_EDGES_M)
def test_auto_grid_of_a_cube_does_not_depend_on_its_size(edge_m: float) -> None:
    generated = generate_voxel_grid(t0.cube(edge_m).mesh)
    assert edge_m / generated.grid.max_spacing_m == pytest.approx(6.0, rel=1e-9)
    assert not generated.warnings


SCALES_M = (0.01, 0.013, 0.0037, 0.05, 0.002)
"""Meters per unit of length of the solids below."""


@pytest.mark.parametrize(
    ("solid", "min_voxels"),
    [
        pytest.param(t0.plate(3.0, 6.0, 9.0), 4.0, id="spacing-meets-s"),
        pytest.param(t0.x_junction(7.0, 21.0, 8.0), 5.0, id="change-of-one-voxel"),
        pytest.param(t0.x_junction(8.0, 17.0, 24.0), 4.0, id="hidden-ridge-8-voxels-deep"),
        pytest.param(t0.l_junction(7.0, 16.0, 16.0), 3.0, id="overresolution-limit"),
        pytest.param(t0.l_junction(6.0, 13.0, 12.0), 4.0, id="coarser-try-one-voxel-off"),
        pytest.param(t0.t_junction(4.0, 6.0, 16.0, 7.0), 3.0, id="next-spacing-limit"),
        pytest.param(t0.l_junction(7.0, 12.0, 14.0), 4.0, id="ridge-test-7-12-14"),
        pytest.param(t0.l_junction(5.0, 8.0, 24.0), 4.0, id="ridge-test-5-8-24"),
    ],
)
def test_auto_grid_does_not_depend_on_the_size_of_the_model(
    solid: t0.T0Solid, min_voxels: float
) -> None:
    # Each solid meets one limit of the automatic spacing (issue #2203) or of the ridge test
    # (issue #2233) exactly (its id): rounding of the single-precision distance field must not
    # decide there.
    outcomes = set()
    for scale_m in SCALES_M:
        mesh = SurfaceMesh.from_arrays(
            solid.mesh.vertices_m * scale_m, solid.mesh.faces, merge_vertices=False
        )
        generated = generate_voxel_grid(mesh, min_voxels_across_wall=min_voxels, max_cells=300_000)
        shapes = tuple(p.shape for p in generated.estimate_passes)
        quantities = tuple(w.quantity for w in generated.warnings)
        outcomes.add((generated.grid.shape, shapes, quantities))
    assert len(outcomes) == 1


@pytest.mark.parametrize("min_voxels", [4.0, 6.0, 8.0])
def test_auto_spacing_follows_the_required_voxel_count(min_voxels: float) -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    grid = generate_voxel_grid(plate.mesh, min_voxels_across_wall=min_voxels).grid
    assert PLATE_THICKNESS_M / grid.max_spacing_m >= min_voxels


def test_auto_spacing_warns_when_the_cell_limit_forces_a_coarser_grid() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    generated = generate_voxel_grid(plate.mesh, max_cells=4_000)
    grid = generated.grid
    assert grid.cell_count <= 4_000
    assert PLATE_THICKNESS_M / grid.max_spacing_m < MIN_VOXELS_ACROSS_WALL
    quantities = {w.quantity for w in generated.warnings}
    assert quantities == {"spacing_m", WALL_ESTIMATE_QUANTITY, "voxels_across_thinnest_wall"}
    assert generated.estimate_stable is False
    assert all(w.code is WarningCode.OUT_OF_RANGE for w in generated.warnings)
    limit = next(w for w in generated.warnings if w.quantity == "spacing_m")
    assert "cell limit" in limit.message
    assert limit.valid_range is not None
    assert limit.value is not None
    assert limit.value > limit.valid_range.max
    assert generated.to_provenance()["generation"]["warnings"]


def test_given_wall_thickness_sets_the_spacing() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    generated = generate_voxel_grid(
        plate.mesh, thinnest_wall_m=PLATE_THICKNESS_M, alignment=Alignment.none()
    )
    assert generated.grid.spacing_m == pytest.approx((0.005, 0.005, 0.005))
    assert generated.thinnest_wall_source == "given"
    assert generated.voxels_across_thinnest_wall == pytest.approx(4.0)
    assert not generated.warnings


def _moved_plate(
    thickness_mm: int,
    length_mm: int,
    width_mm: int,
    offset_m: tuple[float, float, float],
    float32: bool,
) -> SurfaceMesh:
    """A T0 plate moved by ``offset_m``, its vertices rounded to float32 like an STL file."""
    plate = t0.plate(thickness_mm * 1e-3, length_mm * 1e-3, width_mm * 1e-3).mesh
    vertices = plate.vertices_m + np.asarray(offset_m)
    if float32:
        vertices = vertices.astype(np.float32).astype(np.float64)
    return SurfaceMesh.from_arrays(vertices, plate.faces, merge_vertices=False)


@settings(max_examples=40, deadline=None, derandomize=True)
@given(
    thickness_mm=st.integers(5, 40),
    length_mm=st.integers(20, 120),
    width_mm=st.integers(20, 120),
    min_voxels=st.integers(4, 8),
    offset_m=st.tuples(*[st.floats(-0.5, 0.5)] * 3),
    float32=st.booleans(),
)
# Found by the sweeps of issue #239 finding 3 (counts 3.999999999999997 and 7.99999947).
@example(25, 81, 48, 4, (0.14568308, -0.06156749, 0.47530252), False)
@example(38, 26, 28, 8, (0.276, -0.275, -0.2), True)
def test_given_wall_with_automatic_spacing_never_warns_about_its_own_grid(
    thickness_mm: int,
    length_mm: int,
    width_mm: int,
    min_voxels: int,
    offset_m: tuple[float, float, float],
    float32: bool,
) -> None:
    # The generator picks spacing t / N for a given wall; the bounding-box alignment then
    # recomputes the spacing as extent / cells, which may round it up by an ulp (or by the
    # coordinate band on float32 coordinates). That rounding must not be reported as too
    # few voxels across the very wall the grid was built for.
    mesh = _moved_plate(thickness_mm, length_mm, width_mm, offset_m, float32)
    generated = generate_voxel_grid(
        mesh, thinnest_wall_m=thickness_mm * 1e-3, min_voxels_across_wall=min_voxels
    )
    assert not [w for w in generated.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    assert generated.voxels_across_thinnest_wall == pytest.approx(min_voxels, rel=1e-5)
    # Nor as a wall thicker than the model (issue #327) when the plate is its thinnest side.
    extent_quantities = {VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY, GIVEN_WALL_ABOVE_EXTENT_QUANTITY}
    extent_warnings = [w for w in generated.warnings if w.quantity in extent_quantities]
    if thickness_mm <= min(length_mm, width_mm):
        assert not extent_warnings
    else:
        assert extent_warnings


def test_voxels_across_wall_allows_rounding_only() -> None:
    # 0.024 / 0.006000000000000001 = 3.9999999999999996: a grid of exactly 4 voxels.
    assert not voxels_across_wall(0.024, 0.006000000000000001).has_warnings
    # A voxel longer by 2e-6 (float32 coordinates) passes only with the coordinate band.
    longer = 0.006 * (1.0 + 2e-6)
    assert voxels_across_wall(0.024, longer).has_warnings
    assert not voxels_across_wall(0.024, longer, band_voxels=1e-4).has_warnings
    # A real shortfall is reported even with the widest band the layout uses.
    short = voxels_across_wall(0.024, 0.024 / 3.98, band_voxels=MAX_COORDINATE_BAND_VOXELS)
    assert short.has_warnings
    with pytest.raises(ValueError, match="band_voxels"):
        voxels_across_wall(0.024, 0.006, band_voxels=-1e-6)


def test_wall_count_band_is_the_layout_band_of_the_grid_box() -> None:
    mask = np.zeros((3, 3, 3), dtype=bool)
    near = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(0.001, 0.002, 0.001))
    # Largest absolute coordinate 0.006 m (the far corner on y), smallest edge 1 mm.
    expected = COORDINATE_BAND_ULPS * FLOAT32_EPS * 0.006 / 0.001
    assert wall_count_band_voxels(near) == pytest.approx(expected, rel=1e-12)
    far = VoxelGrid(mask=mask, origin_m=(1.0e4, 0.0, 0.0), spacing_m=(0.001, 0.001, 0.001))
    assert wall_count_band_voxels(far) == MAX_COORDINATE_BAND_VOXELS


def test_small_t0_cylinder_can_be_voxelized() -> None:
    # Issue #239 finding 5: the default 256-sided cylinder of radius 0.5 mm had no caps.
    generated = generate_voxel_grid(t0.cylinder(5e-4, 2e-3).mesh, 1e-4)
    assert generated.grid.mask.any()


def test_explicit_spacing_is_checked_against_the_wall() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    fine = generate_voxel_grid(plate.mesh, PLATE_THICKNESS_M / 6)
    assert not fine.warnings
    coarse = generate_voxel_grid(plate.mesh, PLATE_THICKNESS_M / 2.5)
    assert [w.quantity for w in coarse.warnings] == ["voxels_across_thinnest_wall"]
    given = generate_voxel_grid(plate.mesh, 0.008, thinnest_wall_m=PLATE_THICKNESS_M)
    assert given.voxels_across_thinnest_wall == pytest.approx(2.5)
    assert len(given.warnings) == 1


def test_explicit_spacing_over_the_cell_limit_is_an_error() -> None:
    with pytest.raises(CellLimitError, match="max_cells"):
        generate_voxel_grid(t0.cube(0.1).mesh, 0.001, max_cells=10_000)
    assert issubclass(CellLimitError, ValueError)


def _cell_limit_message(
    spacing_m: float | tuple[float, float, float], max_cells: int = MAX_CELLS
) -> str:
    """The message of the cell-limit error for a 0.1 m cube at ``spacing_m``."""
    with pytest.raises(CellLimitError) as excinfo:
        generate_voxel_grid(t0.cube(0.1).mesh, spacing_m, max_cells=max_cells)
    return str(excinfo.value)


def _cube_cell_count(spacing_m: float) -> int:
    """The exact number of cells of the grid of a 0.1 m cube at ``spacing_m``."""
    corners = t0.cube(0.1).mesh.triangles_m.reshape(-1, 3)
    bounds = np.stack([corners.min(axis=0), corners.max(axis=0)])
    return layout_voxel_grid(bounds, (spacing_m,) * 3, DEFAULT_ALIGNMENT).cell_count


@pytest.mark.parametrize(
    ("spacing_m", "count_text"),
    [
        (1e-303, "1e+906"),  # --spacing-mm 1e-300 of the command line (issue #2204)
        (1e-300, "1e+897"),
        (1e-308, "1e+921"),
        ((1e-308, 0.05, 0.05), "1.6e+308"),
        ((0.05, 1e-308, 0.05), "1.6e+308"),
        ((0.05, 0.05, 1e-308), "1.6e+308"),
    ],
)
def test_huge_cell_count_is_written_in_short_form(
    spacing_m: float | tuple[float, float, float], count_text: str
) -> None:
    assert _cell_limit_message(spacing_m) == (
        f"the grid would have {count_text} cells, more than max_cells=100000000; "
        "use a coarser spacing or raise max_cells"
    )


def test_ordinary_cell_count_is_written_in_full() -> None:
    for spacing_m in (0.001, 1.1e-6):
        count = _cube_cell_count(spacing_m)
        assert count < 10**15
        assert _cell_limit_message(spacing_m, max_cells=10_000) == (
            f"the grid would have {count} cells, more than max_cells=10000; "
            "use a coarser spacing or raise max_cells"
        )


@pytest.mark.parametrize("spacing_m", [1e-6, 3e-7, 1e-20, 1e-303])
def test_shortened_cell_count_reads_above_a_limit_just_below_it(spacing_m: float) -> None:
    # Six digits could round the count down to the limit or below it.
    count = _cube_cell_count(spacing_m)
    assert count >= 10**15
    for max_cells in (count - 1, count - count // 10**9):
        message = _cell_limit_message(spacing_m, max_cells=max_cells)
        match = re.match(r"the grid would have (\S+) cells, more than max_cells=(\d+);", message)
        assert match is not None, message
        assert int(match[2]) == max_cells
        assert Decimal(match[1]) > max_cells


def test_absurdly_fine_spacing_is_a_cell_limit_error() -> None:
    # Issue #239 finding 6: 1e-310 m gave "cannot convert float NaN to integer".
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(CellLimitError, match="max_cells"):
            generate_voxel_grid(t0.cube(0.05).mesh, 1e-310)


def test_absurdly_thin_given_wall_is_coarsened_to_the_cell_limit() -> None:
    # Issue #239 finding 6: these raised OverflowError in the cell-limit fit. They now get
    # the same grid and warnings as any given wall too thin for the cell limit.
    plate = t0.plate(0.01, 0.1, 0.1).mesh
    thin = generate_voxel_grid(plate, thinnest_wall_m=1e-6, max_cells=200_000)
    quantities = [w.quantity for w in thin.warnings]
    assert quantities == ["spacing_m", VOXELS_ACROSS_WALL_QUANTITY]
    for wall_m, min_voxels in ((1e-300, MIN_VOXELS_ACROSS_WALL), (0.01, 1e300)):
        generated = generate_voxel_grid(
            plate, thinnest_wall_m=wall_m, min_voxels_across_wall=min_voxels, max_cells=200_000
        )
        assert generated.grid.shape == thin.grid.shape
        assert [w.quantity for w in generated.warnings] == quantities


def test_given_wall_without_a_usable_spacing_is_rejected() -> None:
    plate = t0.plate(0.01, 0.1, 0.1).mesh
    with pytest.raises(ValueError, match="not a usable voxel spacing"):
        generate_voxel_grid(plate, thinnest_wall_m=1e-300, min_voxels_across_wall=1e300)
    with pytest.raises(ValueError, match="not a usable voxel spacing"):
        generate_voxel_grid(plate, thinnest_wall_m=1e300, min_voxels_across_wall=1e-300)


def test_too_coarse_spacing_without_inside_voxels_warns() -> None:
    # One 5 mm cell across a 2 mm plate, starting at its face: its center lies outside.
    generated = generate_voxel_grid(
        t0.plate(0.002, 0.2, 0.15).mesh, (0.01, 0.01, 0.005), alignment=Alignment.none()
    )
    assert not generated.grid.mask.any()
    assert any(w.quantity == "inside_cells" for w in generated.warnings)


def test_invalid_generator_parameters() -> None:
    mesh = t0.cube(0.1).mesh
    with pytest.raises(ValueError, match="min_voxels_across_wall"):
        generate_voxel_grid(mesh, min_voxels_across_wall=0.0)
    with pytest.raises(ValueError, match="thinnest_wall_m"):
        generate_voxel_grid(mesh, thinnest_wall_m=-1.0)
    with pytest.raises(ValueError, match="padding"):
        generate_voxel_grid(mesh, 0.01, padding_voxels=0)
    with pytest.raises(ValueError, match="max_cells"):
        generate_voxel_grid(mesh, max_cells=26)


FlatWallSlab = tuple[int, float, float]
"""A flat wall as ``(axis, low_m, high_m)``: the solid between two planes normal to ``axis``."""


def _flat_wall_slabs(solid: t0.T0Solid) -> tuple[FlatWallSlab, ...]:
    """The flat walls of a T0 plate or junction, from the geometry in ``t0``."""
    t = solid.parameters["thickness_m"]
    x, y, z = 0, 1, 2
    slabs = {
        "plate": ((z, -t / 2.0, t / 2.0),),
        "l_junction": ((y, 0.0, t), (x, 0.0, t)),
        "t_junction": ((y, 0.0, t), (x, -t / 2.0, t / 2.0)),
        "x_junction": ((y, -t / 2.0, t / 2.0), (x, -t / 2.0, t / 2.0)),
    }
    return slabs[solid.name]


# A voxel center closer to a wall face than this share of a voxel edge could fall on either
# side of it, so the voxel count across the wall would not be determined.
FACE_CLEARANCE_VOXELS = 1e-6


def _sampled_flat_wall_m(grid: VoxelGrid, slabs: tuple[FlatWallSlab, ...]) -> float:
    """The thinnest-wall estimate the method gives for flat walls parallel to grid planes.

    Derivation (the module docstring of ``mrfoundry.mesh.resolution``): with ``n`` voxel
    centers inside a wall and voxel edge ``h_a`` across it, the nearest outside centers lie
    one voxel beyond the outermost inside centers, so the distance field at the ``k``-th
    inside center (``k = 1 .. n``) is ``h_a min(k, n + 1 - k)``. Its top is ``n / 2 h_a`` on
    two centers (``n`` even) or ``(n + 1) / 2 h_a`` on one center with neighbors at
    ``(n - 1) / 2 h_a`` (``n`` odd); either way ``D + D_1 = n h_a``. The thinnest wall is the
    smallest ``n h_a`` over the walls, provided the ridge test accepts the ridge of each wall
    away from its junctions and ends: an assumption, not a consequence of the method, which
    holds for these T0 solids, whose walls are long compared with the ridge-test window (a
    failure here can mean a rejected ridge as well as a biased value). ``n`` is the wall
    thickness over ``h_a`` rounded up or down, so ``|t_hat - t| < h_a``; but the value itself
    is exact, so a bias of half a voxel (``n h_a +- h_a / 2``) is caught.
    """
    walls_m = []
    for axis, low_m, high_m in slabs:
        h_a = grid.spacing_m[axis]
        centers = grid.centers_m(axis)
        clearance = np.min(np.abs(np.concatenate([centers - low_m, centers - high_m])))
        assert clearance > FACE_CLEARANCE_VOXELS * h_a
        n = int(np.count_nonzero((centers > low_m) & (centers < high_m)))
        walls_m.append(n * h_a)
    return min(walls_m)


@pytest.mark.parametrize(
    ("solid", "thickness_m", "wall"),
    [
        (t0.cube(0.1), 0.1, "face_aligned"),
        (t0.cylinder(0.05, 0.2), 0.1, "curved"),
        (t0.sphere(0.05), 0.1, "curved"),
        *(
            (s, PLATE_THICKNESS_M, "face_aligned" if s.name == "plate" else "flat")
            for s in WALL_SOLIDS
        ),
    ],
    ids=lambda v: v.name if isinstance(v, t0.T0Solid) else "",
)
def test_thinnest_wall_estimate_is_within_its_stated_uncertainty(
    solid: t0.T0Solid, thickness_m: float, wall: str
) -> None:
    # 7.3 voxels requested; the bounding-box alignment makes it 8 across the cube and the
    # plate, whose faces then lie on voxel faces, but not across the junction walls.
    grid = generate_voxel_grid(solid.mesh, thickness_m / 7.3).grid
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    h = grid.max_spacing_m
    if wall == "face_aligned":
        # Exact: a bias of half a voxel (the earlier 2 D_max - h / 2) fails here.
        assert estimate.thickness_m == pytest.approx(thickness_m, rel=EXACT_RTOL)
    elif wall == "flat":
        # Flat walls parallel to grid planes whose faces fall between voxel centers: the
        # estimate is exactly n h_a (see _sampled_flat_wall_m), so a bias of half a voxel
        # fails here too, not only on face-aligned walls.
        sampled_m = _sampled_flat_wall_m(grid, _flat_wall_slabs(solid))
        assert estimate.thickness_m == pytest.approx(sampled_m, rel=EXACT_RTOL)
        # n is t / h_a rounded up or down, which gives the stated band t_hat - h < t < t_hat + h.
        assert estimate.lower_bound_m < thickness_m < estimate.upper_bound_m
    else:
        # A curved ridge is missed by voxel centers by up to sqrt(3) / 2 h.
        assert abs(estimate.thickness_m - thickness_m) <= 2.0 * h


@pytest.mark.parametrize("cells", [4, 5, 6, 7, 8, 9])
@pytest.mark.parametrize(
    ("solid", "thickness_m"),
    [
        (t0.plate(PLATE_THICKNESS_M, 0.2, 0.15), PLATE_THICKNESS_M),
        (t0.l_junction(PLATE_THICKNESS_M, 0.1, 0.08), PLATE_THICKNESS_M),
        (t0.cube(0.1), 0.1),
    ],
    ids=lambda v: v.name if isinstance(v, t0.T0Solid) else "",
)
def test_thinnest_wall_estimate_is_exact_for_even_and_odd_counts_on_face_aligned_walls(
    solid: t0.T0Solid, thickness_m: float, cells: int
) -> None:
    # Issue #25: 2 D_max - h / 2 gave t - h / 2 for even and t + h / 2 for odd counts.
    generated = generate_voxel_grid(solid.mesh, thickness_m / cells)
    assert generated.grid.max_spacing_m == pytest.approx(thickness_m / cells, rel=1e-9)
    assert generated.thinnest_wall_m == pytest.approx(thickness_m, rel=EXACT_RTOL)
    # Exactly four voxels across is the required minimum, so it passes without a warning.
    assert generated.voxels_across_thinnest_wall == pytest.approx(cells, rel=EXACT_RTOL)
    assert not generated.warnings


PLACEMENTS = 8
"""Evenly spread grid placements across one voxel."""


@pytest.mark.parametrize("voxels_across", [5.0, 5.25, 5.5, 6.0])
def test_thinnest_wall_estimate_averages_out_over_the_grid_placement(
    voxels_across: float,
) -> None:
    # A plate whose faces lie anywhere between voxel faces: the voxel count n across it is
    # t / h rounded up or down, and each estimate is exactly n h (see _sampled_flat_wall_m),
    # so it is within one voxel and the mean over evenly spread placements is the thickness.
    h = PLATE_THICKNESS_M / voxels_across
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    errors = []
    for k in range(PLACEMENTS):
        # Voxel faces at -t / 2 - (k + 1/2) h / PLACEMENTS + j h: off the plate faces.
        below = -PLATE_THICKNESS_M / 2.0 - (k + 0.5) * h / PLACEMENTS
        plane = ReferencePlane("placement", "z", below, PlanePlacement.VOXEL_FACES)
        alignment = Alignment.reference_planes(plane)
        grid = generate_voxel_grid(plate.mesh, h, alignment=alignment).grid
        estimate = estimate_thinnest_wall(grid)
        assert estimate is not None
        sampled_m = _sampled_flat_wall_m(grid, _flat_wall_slabs(plate))
        assert estimate.thickness_m == pytest.approx(sampled_m, rel=EXACT_RTOL)
        assert estimate.lower_bound_m < PLATE_THICKNESS_M < estimate.upper_bound_m
        errors.append((estimate.thickness_m - PLATE_THICKNESS_M) / h)
    assert abs(float(np.mean(errors))) <= 1.0 / PLACEMENTS


def test_voxels_across_wall_warns_below_four() -> None:
    result = voxels_across_wall(0.006, 0.002)
    assert result.value == pytest.approx(3.0)
    assert result.unit == "1"
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert "3.00 voxels" in warning.message


def test_voxels_across_wall_is_silent_from_four() -> None:
    assert not voxels_across_wall(0.008, 0.002).has_warnings
    assert voxels_across_wall(0.016, 0.002).value == pytest.approx(8.0)


def test_voxels_across_wall_uses_the_largest_voxel_edge() -> None:
    result = voxels_across_wall(0.008, (0.001, 0.001, 0.004))
    assert result.value == pytest.approx(2.0)
    assert result.has_warnings


def test_voxels_across_wall_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="thickness_m"):
        voxels_across_wall(0.0, 0.001)
    with pytest.raises(ValueError, match="spacing"):
        voxels_across_wall(0.01, -0.001)
    with pytest.raises(ValueError, match="min_voxels"):
        voxels_across_wall(0.01, 0.001, min_voxels=math.nan)


def test_thinnest_wall_estimate_reuses_a_precomputed_distance_field() -> None:
    grid = generate_voxel_grid(t0.plate(PLATE_THICKNESS_M, 0.1, 0.08).mesh, 0.004).grid
    field = edt.edt(
        np.array(grid.mask, order="C"), anisotropy=grid.spacing_m, black_border=True
    ).astype(np.float64)
    assert estimate_thinnest_wall(grid, distance_m=field) == estimate_thinnest_wall(grid)
    with pytest.raises(ValueError, match="shape"):
        estimate_thinnest_wall(grid, distance_m=field[:-1])


def _rotated_plate_grid(
    voxels_across: float, angle_rad: float, axis: tuple[float, float, float]
) -> VoxelGrid:
    """A 100 x 80 mm plate of the T0 wall, rotated, sampled at the voxel centers.

    The mask is built from the rotated box itself (a voxel is inside when its center is),
    so the grid does not depend on the voxelizer. Two empty voxel layers surround it.
    """
    h = PLATE_THICKNESS_M / voxels_across
    rotation = _rotation_matrix(angle_rad, axis)
    half_m = np.array([0.1, 0.08, PLATE_THICKNESS_M]) / 2.0
    corners_m = np.array(list(itertools.product(*[(-v, v) for v in half_m]))) @ rotation.T
    low_m = corners_m.min(axis=0) - 2.0 * h
    shape = [math.ceil(e / h) + 4 for e in corners_m.max(axis=0) - corners_m.min(axis=0)]
    centers_m = [low_m[a] + (np.arange(shape[a]) + 0.5) * h for a in range(3)]
    points_m = np.stack(np.meshgrid(*centers_m, indexing="ij"), axis=-1)
    mask = np.all(np.abs(points_m @ rotation) <= half_m, axis=-1)
    return VoxelGrid(mask=mask, origin_m=tuple(low_m), spacing_m=(h, h, h))


def _band_oracle(
    field_m: NDArray[np.float64], mask: NDArray[np.bool_], h: float
) -> tuple[float, float, float]:
    """``D_max``, and the smallest ``D + D_1`` over the ridge points up to ``D_max + h / 2``
    and over those at ``D_max`` alone, as the resolution module docstring defines them.

    Written out point by point on a grid of cubic voxels, independently of the batched
    implementation.
    """
    shape = field_m.shape
    padded = np.pad(field_m, 1)
    neighbors = [
        padded[1 + i : 1 + i + shape[0], 1 + j : 1 + j + shape[1], 1 + k : 1 + k + shape[2]]
        for i, j, k in itertools.product((-1, 0, 1), repeat=3)
        if (i, j, k) != (0, 0, 0)
    ]
    local_maxima = mask & (field_m >= np.max(neighbors, axis=0))
    ridge: list[tuple[float, tuple[int, ...]]] = []
    for point in map(tuple, np.argwhere(local_maxima)):
        d = float(field_m[point])
        # A window reaching D + m h, in whole voxels (a whole number up to rounding).
        reach = math.ceil(round((d + RIDGE_WINDOW_MARGIN_VOXELS * h) / h, 9))
        window = tuple(slice(max(c - reach, 0), c + reach + 1) for c in point)
        if field_m[window].max() <= d + RIDGE_TOLERANCE_VOXELS * h:
            ridge.append((d, point))

    def across(point: tuple[int, ...]) -> float:
        # D_1: the higher face neighbor on the axis of the steepest drop (first on a tie).
        steepest, d_1 = -math.inf, 0.0
        for axis in range(3):
            pair = []
            for step in (-1, 1):
                q = list(point)
                q[axis] += step
                pair.append(float(field_m[tuple(q)]) if 0 <= q[axis] < shape[axis] else 0.0)
            drop = (field_m[point] - min(pair)) / h
            if drop > steepest:
                steepest, d_1 = drop, max(pair)
        return d_1

    d_max = min(d for d, _ in ridge)
    in_band = min(d + across(p) for d, p in ridge if d <= d_max + h / 2.0)
    shallowest = min(d + across(p) for d, p in ridge if d == d_max)
    return d_max, in_band, shallowest


@pytest.mark.parametrize(
    ("voxels_across", "angle_rad", "axis"),
    [
        (6.0, 0.53, (-0.58, 0.78, -0.21)),
        (6.0, math.radians(30.0), (0.0, 1.0, 0.0)),
        (4.0, 0.5, (-0.6, 0.8, -0.2)),
    ],
    ids=["6_voxels_oblique", "6_voxels_y30", "4_voxels_oblique"],
)
def test_the_thinnest_wall_is_searched_up_to_half_a_voxel_above_the_ridge_value(
    voxels_across: float, angle_rad: float, axis: tuple[float, float, float]
) -> None:
    # Issue #1669: on these rotated plates a ridge point deeper than D_max, but not by more
    # than h / 2, gives a smaller D + D_1 than every point at D_max. The estimate must take
    # it, as the resolution module docstring says. The test pins that documented algorithm,
    # not the accuracy: on these plates the band lowers the estimate, here further below the
    # true wall (still within the stated uncertainty). Changing the band is a decision about
    # the algorithm and means updating this test.
    grid = _rotated_plate_grid(voxels_across, angle_rad, axis)
    h = grid.max_spacing_m
    # Exact distances (whole squared voxel counts) so that equal values are equal.
    field_m = ndimage.distance_transform_edt(np.pad(grid.mask, 1))[1:-1, 1:-1, 1:-1] * h
    d_max, in_band, shallowest = _band_oracle(field_m, grid.mask, h)
    assert in_band < shallowest - 0.25 * h
    estimate = estimate_thinnest_wall(grid, distance_m=field_m)
    assert estimate is not None
    assert estimate.max_distance_m == d_max
    assert estimate.thickness_m == pytest.approx(in_band, rel=1e-12)
    # The single-precision field of the package gives the same estimate.
    own = estimate_thinnest_wall(grid)
    assert own is not None
    assert own.thickness_m == pytest.approx(in_band, rel=EXACT_RTOL)


def _block_with_square_boss(boss_height_m: float) -> SurfaceMesh:
    """A 100 x 80 x 50 mm block with a 40 x 40 mm square boss of the given height on top."""
    mesh = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.1, 0.08, 0.05)),
            ((0.03, 0.02, 0.05), (0.07, 0.06, 0.05 + boss_height_m)),
        ]
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


BOSS_THICKNESS_M = 0.04


@pytest.mark.parametrize("solid", WALL_SOLIDS, ids=lambda s: s.name)
def test_auto_estimate_is_the_one_taken_on_the_returned_grid(solid: t0.T0Solid) -> None:
    generated = generate_voxel_grid(solid.mesh)
    estimate = generated.wall_estimate
    assert estimate is not None
    # One authoritative value: the estimate on the very grid that is returned.
    assert estimate == estimate_thinnest_wall(generated.grid)
    assert generated.thinnest_wall_m == estimate.thickness_m
    assert generated.estimate_stable is True
    selected = [p for p in generated.estimate_passes if p.selected]
    assert len(selected) == 1
    assert selected[0].shape == generated.grid.shape
    assert selected[0].thinnest_wall_m == generated.thinnest_wall_m
    # Confirmed by an estimate on a different grid, within the stability tolerance.
    assert selected[0].change_voxels is not None
    assert selected[0].change_voxels <= ESTIMATE_STABILITY_VOXELS
    assert len(generated.estimate_passes) >= 2
    provenance = generated.to_provenance()["generation"]
    assert provenance["estimate_stable"] is True
    assert [p["selected"] for p in provenance["estimate_passes"]].count(True) == 1


def test_a_hidden_ridge_is_reported_on_a_coarse_grid() -> None:
    # The boss ends in the thicker block within the ridge-test window, so on a coarse grid
    # its ridge is rejected; the estimate reports it as a hidden ridge.
    grid = generate_voxel_grid(_block_with_square_boss(BOSS_THICKNESS_M), 0.004).grid
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    assert estimate.hidden_thickness_m is not None
    assert abs(estimate.hidden_thickness_m - BOSS_THICKNESS_M) <= 2.0 * grid.max_spacing_m
    assert estimate.thickness_m > BOSS_THICKNESS_M + 2.0 * grid.max_spacing_m


# A boss as tall as it is wide and a taller one: the module docstring of
# mrfoundry.mesh.generate states that both are found, without a warning.
@pytest.mark.parametrize("boss_height_m", [BOSS_THICKNESS_M, 0.06])
def test_a_boss_at_least_as_tall_as_wide_is_found_by_the_refinement(
    boss_height_m: float,
) -> None:
    generated = generate_voxel_grid(_block_with_square_boss(boss_height_m))
    assert generated.estimate_stable is True
    assert not generated.warnings
    assert generated.thinnest_wall_m is not None
    h = generated.grid.max_spacing_m
    assert abs(generated.thinnest_wall_m - BOSS_THICKNESS_M) <= 1.5 * h


# Height of a boss lower than its width (BOSS_THICKNESS_M) that the refinement does not
# separate from the block. A boss exactly as tall as it is wide is found since the layout
# ignores rounding noise in the spacing (issue #48): its second pass then gets 15 cells
# over the 90 mm height instead of 16, and the refinement goes another way.
HIDDEN_BOSS_HEIGHT_M = 0.035


def test_a_low_boss_is_named_with_its_width() -> None:
    generated = generate_voxel_grid(_block_with_square_boss(HIDDEN_BOSS_HEIGHT_M))
    (warning,) = generated.warnings
    assert warning.quantity == NARROW_PLACE_QUANTITY
    assert warning.value == pytest.approx(BOSS_THICKNESS_M, rel=1e-6)


def test_a_boss_that_stays_hidden_is_warned_about(monkeypatch: pytest.MonkeyPatch) -> None:
    # A boss lower than its width: the refined grid resolves its ridge but the ridge
    # test still counts it as part of the block. The estimate is the block, with a warning
    # that names the thinner section, unless the search on the surface names the boss itself.
    monkeypatch.setattr("mrfoundry.mesh.generate.narrowest_low_place", lambda *_, **__: None)
    generated = generate_voxel_grid(_block_with_square_boss(HIDDEN_BOSS_HEIGHT_M))
    (warning,) = generated.warnings
    assert warning.quantity == HIDDEN_SECTION_QUANTITY
    assert warning.value is not None
    assert abs(warning.value - BOSS_THICKNESS_M) <= 2.0 * generated.grid.max_spacing_m
    # The grid has enough voxels across the boss, so no other input is asked for (issue #3044).
    assert warning.value >= MIN_VOXELS_ACROSS_WALL * generated.grid.max_spacing_m
    assert warning.message.endswith(SECTION_RESOLVED)
    assert EXPLICIT_INPUT_ADVICE not in warning.message


def test_an_estimate_that_cannot_settle_under_a_tight_cell_limit_warns() -> None:
    generated = generate_voxel_grid(_block_with_square_boss(BOSS_THICKNESS_M), max_cells=20_000)
    assert generated.estimate_stable is False
    assert generated.grid.cell_count <= 20_000
    quantities = [w.quantity for w in generated.warnings]
    assert "spacing_m" in quantities
    (unsettled,) = (w for w in generated.warnings if w.quantity == WALL_ESTIMATE_QUANTITY)
    assert unsettled.code is WarningCode.OUT_OF_RANGE
    assert "unreliable" in unsettled.message
    assert "cell limit" in unsettled.message
    assert unsettled.message.endswith(EXPLICIT_WALL_ADVICE)


def test_a_given_thickness_is_used_as_given() -> None:
    generated = generate_voxel_grid(
        _block_with_square_boss(BOSS_THICKNESS_M), thinnest_wall_m=BOSS_THICKNESS_M
    )
    assert generated.thinnest_wall_m == BOSS_THICKNESS_M
    assert generated.thinnest_wall_source == "given"
    assert generated.wall_estimate is None
    assert generated.estimate_passes == ()
    assert generated.estimate_stable is None
    assert generated.grid.max_spacing_m <= BOSS_THICKNESS_M / MIN_VOXELS_ACROSS_WALL
    assert not generated.warnings


def _box_with_cylinder(sections: int = 128, height_m: float = 0.04) -> SurfaceMesh:
    """A 100 x 80 x 50 mm box with a cylinder of 40 mm diameter on its top face.

    The cylinder is ``height_m`` tall (by default 40 mm, as its diameter).

    The demo solid of the STEP import, tessellated here: the cylinder is a prism over a
    regular polygon inscribed in its circle, and the top face of the box around it is a
    Delaunay triangulation.
    """
    lx, ly, lz, radius, height = 0.1, 0.08, 0.05, 0.02, height_m
    angles = 2.0 * math.pi * np.arange(sections) / sections
    ring = np.column_stack([lx / 2 + radius * np.cos(angles), ly / 2 + radius * np.sin(angles)])
    corners = np.array([[0.0, 0.0], [lx, 0.0], [lx, ly], [0.0, ly]])
    top = np.vstack([corners, ring])
    triangles = Delaunay(top).simplices
    centroids = top[triangles].mean(axis=1)
    triangles = triangles[np.hypot(centroids[:, 0] - lx / 2, centroids[:, 1] - ly / 2) > radius]
    # Counterclockwise seen from above, so that the top face points up (+z).
    edges = top[triangles[:, 1:]] - top[triangles[:, :1]]
    clockwise = edges[:, 0, 0] * edges[:, 1, 1] - edges[:, 0, 1] * edges[:, 1, 0] < 0.0
    triangles[clockwise] = triangles[clockwise][:, ::-1]
    vertices = np.vstack(
        [
            np.column_stack([corners, np.zeros(4)]),
            np.column_stack([top, np.full(len(top), lz)]),
            np.column_stack([ring, np.full(sections, lz + height)]),
            [[lx / 2, ly / 2, lz + height]],
        ]
    )
    top_start, ring_low = 4, 8
    ring_high = top_start + len(top)
    cap = ring_high + sections
    faces = [[0, 2, 1], [0, 3, 2]]
    for i in range(4):
        j = (i + 1) % 4
        faces += [[i, j, top_start + j], [i, top_start + j, top_start + i]]
    faces += (triangles + top_start).tolist()
    for i in range(sections):
        j = (i + 1) % sections
        faces += [[ring_low + i, ring_low + j, ring_high + j]]
        faces += [[ring_low + i, ring_high + j, ring_high + i]]
        faces += [[ring_high + i, ring_high + j, cap]]
    return SurfaceMesh.from_arrays(vertices, np.asarray(faces), merge_vertices=False)


def test_the_cylinder_on_a_box_is_found_by_the_refinement() -> None:
    mesh = _box_with_cylinder()
    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(0.1 * 0.08 * 0.05 + math.pi * 0.02**2 * 0.04, rel=1e-3)
    generated = generate_voxel_grid(mesh)
    # The numbers stated in the module docstring of mrfoundry.mesh.generate.
    assert generated.estimate_stable is True
    assert not generated.warnings
    h = generated.grid.max_spacing_m
    assert h == pytest.approx(0.0016, rel=1e-9)
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m == pytest.approx(0.0385, abs=0.00005)
    assert (generated.thinnest_wall_m - BOSS_THICKNESS_M) / h == pytest.approx(-1.0, abs=0.05)


def test_a_tall_cylinder_on_a_box_is_not_taken_from_a_coarser_grid() -> None:
    # Wave-5 finding F1: with a 60 mm tall cylinder the passes settled on 2.9 mm voxels at
    # 38.3 mm, then the coarser try on 6.9 mm voxels gave 32.2 mm (1.14 voxels below the
    # 40 mm diameter) and was kept, since it differed by less than one of its own voxels.
    # It must now reproduce the finer estimate to one voxel of the finer grid.
    generated = generate_voxel_grid(_box_with_cylinder(height_m=0.06))
    assert generated.estimate_stable is True
    assert not generated.warnings
    h = generated.grid.max_spacing_m
    assert generated.thinnest_wall_m is not None
    error_m = generated.thinnest_wall_m - BOSS_THICKNESS_M
    assert abs(error_m) <= h
    assert generated.thinnest_wall_uncertainty_m is not None
    assert abs(error_m) <= generated.thinnest_wall_uncertainty_m
    # The numbers stated in the module docstring of mrfoundry.mesh.generate.
    assert h == pytest.approx(0.0029, abs=0.00005)
    assert generated.thinnest_wall_m == pytest.approx(0.0383, abs=0.00005)
    assert error_m / h == pytest.approx(-0.6, abs=0.05)
    passes = generated.estimate_passes
    coarser_try = passes[-1]
    assert not coarser_try.selected
    assert coarser_try.spacing_m > h
    assert coarser_try.thinnest_wall_m is not None
    # The rejected coarser estimate, more than one voxel of the finer grid away.
    assert abs(coarser_try.thinnest_wall_m - generated.thinnest_wall_m) > h
    # The coarser try the docstring describes: 32.2 mm on 6.9 mm voxels, 1.14 voxels below
    # the 40 mm diameter, but less than one of its own voxels from the finer estimate, so
    # the earlier tolerance in voxels of the coarser grid accepted it.
    coarse_h = coarser_try.spacing_m
    assert coarse_h == pytest.approx(0.0069, abs=0.00005)
    assert coarser_try.thinnest_wall_m == pytest.approx(0.0322, abs=0.00005)
    coarse_error_voxels = (coarser_try.thinnest_wall_m - BOSS_THICKNESS_M) / coarse_h
    assert coarse_error_voxels == pytest.approx(-1.14, abs=0.005)
    coarse_change_voxels = abs(coarser_try.thinnest_wall_m - generated.thinnest_wall_m) / coarse_h
    assert coarse_change_voxels <= ESTIMATE_STABILITY_VOXELS


@pytest.mark.parametrize("height_m", [0.04, 0.05, 0.06, 0.08])
def test_a_cylinder_on_a_box_is_estimated_within_one_voxel(height_m: float) -> None:
    generated = generate_voxel_grid(_box_with_cylinder(height_m=height_m))
    assert not generated.warnings
    assert generated.thinnest_wall_m is not None
    h = generated.grid.max_spacing_m
    assert abs(generated.thinnest_wall_m - BOSS_THICKNESS_M) <= h


def test_an_estimate_carries_its_stated_uncertainty() -> None:
    plate = t0.plate(PLATE_THICKNESS_M, 0.2, 0.15)
    auto = generate_voxel_grid(plate.mesh)
    assert auto.wall_estimate is not None
    h = auto.grid.max_spacing_m
    assert auto.wall_estimate.uncertainty_m == WALL_ESTIMATE_UNCERTAINTY_VOXELS * h
    assert auto.thinnest_wall_uncertainty_m == auto.wall_estimate.uncertainty_m
    assert auto.to_provenance()["generation"]["thinnest_wall_uncertainty_m"] == (
        auto.thinnest_wall_uncertainty_m
    )
    explicit = generate_voxel_grid(plate.mesh, PLATE_THICKNESS_M / 6)
    assert explicit.thinnest_wall_uncertainty_m == pytest.approx(
        WALL_ESTIMATE_UNCERTAINTY_VOXELS * explicit.grid.max_spacing_m
    )
    # A given thickness is used as given: no uncertainty.
    given = generate_voxel_grid(plate.mesh, thinnest_wall_m=PLATE_THICKNESS_M)
    assert given.thinnest_wall_uncertainty_m is None
    assert given.to_provenance()["generation"]["thinnest_wall_uncertainty_m"] is None


UNCERTAINTY_SWEEP_VOXELS_ACROSS = np.arange(3.0, 12.01, 0.25)
"""Explicit grids of 3 to 12 voxels across the wall, as in the resolution module docstring."""

T_JUNCTION_X15 = _rotated(t0.t_junction(0.02, 0.12, 0.08, 0.1).mesh, math.radians(15.0), (1, 0, 0))
"""The T junction rotated by 15 degrees about x (review on #55): on a grid of exactly 4
voxels across its wall a step of its oblique end face passes the ridge test."""

L_JUNCTION_XY30 = _rotated(t0.l_junction(0.02, 0.1, 0.08).mesh, math.radians(30.0), (1, 1, 0))
"""The L junction rotated by 30 degrees about the diagonal of x and y (review on #55):
2.6 voxels too small on a grid of 3.5 voxels across its wall."""

# The largest error of an estimate with a stated uncertainty on the solids and grids of
# this sweep is 1.61 voxels, on the sphere (1.23 on the cylinder, 1.07 on the walls). The
# resolution module docstring states 1.2 voxels on the walls, 1.3 on the cylinder and 1.7 on
# the sphere over its larger sweep; this subset stays below those.
SWEEP_WORST_ERROR_VOXELS = 1.65


@pytest.mark.parametrize(
    ("mesh", "thickness_m"),
    [
        (t0.sphere(0.05).mesh, 0.1),
        (t0.cylinder(0.05, 0.2).mesh, 0.1),
        (_rotated(t0.plate(PLATE_THICKNESS_M, 0.2, 0.15).mesh, *ROTATIONS[2]), PLATE_THICKNESS_M),
        (_rotated(t0.t_junction(0.02, 0.12, 0.08, 0.1).mesh, *ROTATIONS[3]), PLATE_THICKNESS_M),
        (T_JUNCTION_X15, PLATE_THICKNESS_M),
        (L_JUNCTION_XY30, PLATE_THICKNESS_M),
    ],
    ids=[
        "sphere",
        "cylinder",
        "rotated_plate",
        "rotated_t_junction",
        "t_junction_x15",
        "l_junction_xy30",
    ],
)
def test_the_estimate_is_within_its_stated_uncertainty_on_any_grid(
    mesh: SurfaceMesh, thickness_m: float
) -> None:
    worst = 0.0
    for across in UNCERTAINTY_SWEEP_VOXELS_ACROSS:
        generated = generate_voxel_grid(mesh, thickness_m / across)
        h = generated.grid.max_spacing_m
        uncertainty = generated.thinnest_wall_uncertainty_m
        if generated.thinnest_wall_m is None:
            # Not determined: the grid does not resolve the whole solid (fill check).
            assert generated.fill_check is not None
            assert not generated.fill_check.resolved
            assert uncertainty is None
            continue
        estimate_voxels = generated.thinnest_wall_m / h
        if uncertainty is None:
            # No bound is claimed below four voxels, and the estimate is flagged (rule 11).
            assert estimate_voxels < WALL_ESTIMATE_BOUNDED_MIN_VOXELS
            assert any(w.quantity == VOXELS_ACROSS_WALL_QUANTITY for w in generated.warnings)
            continue
        assert estimate_voxels >= WALL_ESTIMATE_BOUNDED_MIN_VOXELS * (1.0 - EXACT_RTOL)
        error = abs(generated.thinnest_wall_m - thickness_m)
        assert error <= uncertainty
        worst = max(worst, error / h)
    assert worst <= SWEEP_WORST_ERROR_VOXELS


def test_a_step_of_the_surface_taken_for_a_wall_has_no_stated_uncertainty() -> None:
    # Review on #55: on exactly 4 voxels across (5.0 / 4.899 / 4.899 mm) a one-voxel step of
    # the oblique end face passes the ridge test and gives 4.899 mm, 3.02 voxels too small.
    # So it does on the bare grid; the generator has the surface mesh, leaves the step out
    # and finds the wall, 0.65 voxels too small (issue #2034).
    generated = generate_voxel_grid(T_JUNCTION_X15, PLATE_THICKNESS_M / 4.0)
    h = generated.grid.max_spacing_m
    assert generated.grid.spacing_m == pytest.approx((0.005, 0.004899, 0.004899), abs=1e-6)
    step = estimate_thinnest_wall(generated.grid)
    assert step is not None
    assert step.thickness_m == pytest.approx(0.004899, abs=1e-6)
    assert (step.thickness_m - PLATE_THICKNESS_M) / h == pytest.approx(-3.02, abs=0.01)
    assert step.uncertainty_m is None
    assert generated.thinnest_wall_m is not None
    assert generated.thinnest_wall_m == pytest.approx(0.016726, abs=1e-6)
    # Both have fewer than 4 voxels: no bound is claimed, and the warning says that the
    # estimate is unreliable.
    assert generated.wall_estimate is not None
    assert generated.wall_estimate.uncertainty_m is None
    assert generated.thinnest_wall_uncertainty_m is None
    assert generated.to_provenance()["generation"]["thinnest_wall_uncertainty_m"] is None
    resolution = [w for w in generated.warnings if w.quantity == VOXELS_ACROSS_WALL_QUANTITY]
    assert len(resolution) == 1
    assert resolution[0].code is WarningCode.OUT_OF_RANGE
    assert "unreliable" in resolution[0].message
    # Just above 4 voxels across, the wall is found again, within its stated uncertainty.
    finer = generate_voxel_grid(T_JUNCTION_X15, PLATE_THICKNESS_M / 4.25)
    assert finer.thinnest_wall_m is not None
    assert finer.thinnest_wall_uncertainty_m is not None
    assert abs(finer.thinnest_wall_m - PLATE_THICKNESS_M) <= finer.thinnest_wall_uncertainty_m


def test_the_uncertainty_is_stated_from_four_voxels_across_the_estimate() -> None:
    def estimate(voxels: float) -> WallEstimate:
        return WallEstimate(max_distance_m=0.005, spacing_m=0.005, thickness_m=voxels * 0.005)

    assert estimate(WALL_ESTIMATE_BOUNDED_MIN_VOXELS).uncertainty_m == pytest.approx(
        WALL_ESTIMATE_UNCERTAINTY_VOXELS * 0.005
    )
    assert estimate(3.99).uncertainty_m is None
    assert estimate(1.0).uncertainty_m is None
