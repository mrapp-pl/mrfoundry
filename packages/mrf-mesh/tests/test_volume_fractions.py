"""Tests of the exact cut-cell volume fractions (issue #1070, ADR 0015 decision 3).

**Tolerances.** The fractions are exact integrals up to rounding. The corner coordinates are
in voxel units, up to ``n`` (the largest cell count along an axis), so each is rounded by
about ``eps * n`` (``eps`` the float64 machine epsilon), and the piece of the surface it
bounds carries that rounding into the integrals. Summed over the pieces and divided by the
volume of a solid that fills a fair share of its grid (asserted: at least ``MIN_FILL``),
the relative error of the volume scales as ``eps * n``. The constant in front depends on the
number of pieces per column and the operations per piece and is not bounded tightly here,
so the tolerance ``ROUNDING_ULPS * eps * n`` uses a stated safety factor:
``ROUNDING_ULPS`` = 64 is about 150 times the worst case measured on the solids below
(0.42 * eps * n; relative errors of 0 to 2.2e-15, fills of 0.13 to 0.68). The volume
enclosed by the surface mesh (trimesh, a sum of signed tetrahedra) carries rounding of the
same order. For the grids below (n <= 40) the tolerance is about 6e-13, nine orders of
magnitude below the volume error of 6.1e-4 that issue #1070 reports from mishandled
near-vertical facets. Single cell fractions are compared with the same value as an
absolute tolerance. ``pytest.approx`` is always given ``abs=0``: its default absolute
tolerance (1e-12) would allow about 1e-8 of these volumes (cubic meters).

**The coordinate band.** The exact volumes are checked on the fractions without the band
(``band_voxels=0``), the plain integrals. The default fractions (with the coordinate band
of the mask) are checked against them cell by cell (:func:`_check_band_rule`): they differ
only in cells that the band rounds to exactly 0 or 1, and there by at most the material
within the band of the cell faces.
"""

import math
import tracemalloc
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.shells import find_shells, overlapping_shells
from mrfoundry.mesh import Alignment, GridLayout, VoxelGrid, layout_voxel_grid, volume_fractions
from mrfoundry.mesh.alignment import coordinate_band_voxels, max_abs_coordinate_m
from mrfoundry.mesh.errors import OpenSurfaceError
from mrfoundry.mesh.volume_fractions import (
    CutCellFractions,
    cut_cell_fractions,
    cut_cell_fractions_of_triangles,
)

EPS = float(np.finfo(np.float64).eps)
# See the module docstring: a safety factor over the measured rounding, not a bound.
ROUNDING_ULPS = 64
# Smallest share of its grid that a solid of an exact-volume test fills (module docstring).
MIN_FILL = 0.1
# Fractions computed from a different list of (triangle, column) pairs, or in different
# chunks, match to this tolerance: the pieces are the same up to rounding and are summed in
# a different order (issue #1578).
SAME_PIECES_TOL = 1e-12
# Peak memory of the fractions of one shell per cell: two float64 arrays and an int32 array
# of the grid size (module docstring).
ONE_SHELL_BYTES_PER_CELL = 8 + 8 + 4

Part = tuple[NDArray[np.float64], NDArray[np.int64]]


def _rtol(layout: GridLayout) -> float:
    return ROUNDING_ULPS * EPS * max(layout.shape)


def _assert_volume(volume_m3: float, expected_m3: float, layout: GridLayout) -> None:
    """The volume is exact up to rounding (see the module docstring)."""
    cells_m3 = math.prod(layout.shape) * math.prod(layout.spacing_m)
    assert expected_m3 >= MIN_FILL * cells_m3
    assert max(layout.shape) <= 40  # the grids the module docstring speaks of
    assert volume_m3 == pytest.approx(expected_m3, rel=_rtol(layout), abs=0.0)


def _fractions(mesh: SurfaceMesh, layout: GridLayout) -> tuple[CutCellFractions, CutCellFractions]:
    """The default fractions and the plain integrals (no band), checked against each other."""
    default = cut_cell_fractions(mesh, layout)
    shells = find_shells(mesh)
    overlapping = overlapping_shells(mesh, shells)
    exact = cut_cell_fractions_of_triangles(
        mesh.triangles_m, layout, shells, overlapping, band_voxels=0.0
    )
    band = coordinate_band_voxels(max_abs_coordinate_m(mesh.triangles_m), layout.spacing_m)
    _check_band_rule(default, exact, band, overlapping=bool(overlapping))
    return default, exact


def _check_band_rule(
    default: CutCellFractions,
    exact: CutCellFractions,
    band: NDArray[np.float64],
    *,
    overlapping: bool,
) -> None:
    """The band only rounds cells it keeps uncut, by at most the material in its slabs.

    Only cells determined in both results are compared; the undetermined ones hold a bound.
    Where no shells overlap, every changed cell is exactly 0 or 1.
    """
    flat_determined = np.ones(default.fractions.size, dtype=bool)
    flat_determined[default.undetermined_cells] = False
    flat_determined[exact.undetermined_cells] = False
    determined = flat_determined.reshape(default.fractions.shape)
    difference = np.abs(default.fractions - exact.fractions)[determined]
    assert np.all(difference <= 2.0 * float(np.sum(band)))
    if not overlapping:
        changed = default.fractions != exact.fractions
        assert np.all((default.fractions[changed] == 0.0) | (default.fractions[changed] == 1.0))


def _layout(bounds_m: ArrayLike, spacing_m: float, offset: ArrayLike) -> GridLayout:
    """A cubic grid around ``bounds_m`` with one empty layer and an arbitrary sub-voxel shift.

    ``offset`` (three values in [0, 1)) moves the grid by that part of a voxel, so the
    surface lies at an arbitrary place in its cells.
    """
    bounds = np.asarray(bounds_m, dtype=np.float64)
    low = bounds[0] - spacing_m * (1.0 + np.asarray(offset, dtype=np.float64))
    counts = np.ceil((bounds[1] - low) / spacing_m).astype(int) + 1
    shape = (int(counts[0]), int(counts[1]), int(counts[2]))
    origin = (float(low[0]), float(low[1]), float(low[2]))
    return GridLayout(origin, (spacing_m,) * 3, shape, Alignment(), 1)


def _surface(tm: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(np.asarray(tm.vertices), np.asarray(tm.faces))


def _mesh(*parts: Part) -> SurfaceMesh:
    vertices, faces, offset = [], [], 0
    for part_vertices, part_faces in parts:
        vertices.append(part_vertices)
        faces.append(part_faces + offset)
        offset += len(part_vertices)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces))


def _box(lo_m: ArrayLike, hi_m: ArrayLike, *, inward: bool = False) -> Part:
    box = trimesh.creation.box(bounds=np.array([lo_m, hi_m], dtype=np.float64))
    faces = np.asarray(box.faces)
    return np.asarray(box.vertices), faces[:, ::-1] if inward else faces


def _rotation(angle: float, axis: ArrayLike) -> NDArray[np.float64]:
    """Homogeneous 4 x 4 rotation by ``angle`` about ``axis`` (Rodrigues' formula)."""
    k = np.asarray(axis, dtype=np.float64)
    k = k / np.linalg.norm(k)
    cross = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    matrix = np.eye(4)
    matrix[:3, :3] = np.eye(3) + math.sin(angle) * cross + (1.0 - math.cos(angle)) * cross @ cross
    return matrix


def _cell_corners(layout: GridLayout) -> NDArray[np.float64]:
    """The eight corners of every cell, shape ``(nx, ny, nz, 8, 3)``."""
    origin = np.asarray(layout.origin_m)
    spacing = np.asarray(layout.spacing_m)
    index = np.stack(np.meshgrid(*(np.arange(n) for n in layout.shape), indexing="ij"), axis=-1)
    offsets = np.array([[a, b, c] for a in (0, 1) for b in (0, 1) for c in (0, 1)])
    corners: NDArray[np.float64] = origin + (index[..., None, :] + offsets) * spacing
    return corners


def _check_range(result: CutCellFractions) -> None:
    assert result.fractions.dtype == np.float64
    assert np.all(result.fractions >= 0.0)
    assert np.all(result.fractions <= 1.0)


# --- Exact volumes -----------------------------------------------------------------------


def _rotations() -> list[NDArray[np.float64]]:
    rng = np.random.default_rng(20261216)
    return [trimesh.transformations.random_rotation_matrix(rng.random(3)) for _ in range(4)]


@pytest.mark.parametrize("rotation", _rotations())
@pytest.mark.parametrize("offset", [(0.0, 0.0, 0.0), (0.37, 0.81, 0.13), (0.5, 0.5, 0.5)])
def test_rotated_box_volume_is_exact(rotation: NDArray[np.float64], offset: ArrayLike) -> None:
    extents = np.array([0.031, 0.022, 0.017])
    center = np.array([0.1234, -0.0567, 0.0089])
    box = trimesh.creation.box(extents=extents)
    box.apply_transform(rotation)
    box.apply_translation(center)
    layout = _layout(box.bounds, 0.002, offset)
    result, exact = _fractions(_surface(box), layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    _assert_volume(exact.volume_m3, box.volume, layout)

    # Whole cells: all eight corners strictly inside the box, or all beyond one face plane.
    local = (_cell_corners(layout) - center) @ rotation[:3, :3]  # box frame
    half = extents / 2.0
    inside = np.all(np.abs(local) < half, axis=(-2, -1))
    outside = np.any(np.all(local > half, axis=-2) | np.all(local < -half, axis=-2), axis=-1)
    assert inside.any()
    assert outside.any()
    assert np.all(result.fractions[inside] == 1.0)
    assert np.all(result.fractions[outside] == 0.0)


@pytest.mark.parametrize("offset", [(0.0, 0.0, 0.0), (0.37, 0.81, 0.13), (0.999, 0.001, 0.5)])
def test_axis_aligned_box_fractions_are_the_cell_overlaps(offset: ArrayLike) -> None:
    """Every cell fraction equals the product of the overlaps of the box and the cell per axis."""
    lo = np.array([0.0113, -0.0201, 0.0057])
    hi = lo + np.array([0.0217, 0.0093, 0.0141])
    layout = _layout([lo, hi], 0.002, offset)
    result, exact = _fractions(_mesh(_box(lo, hi)), layout)
    # In voxel units, as the fractions see the box: whether a face lies on a cell face is
    # then decided the same way.
    lo_v = (lo - np.asarray(layout.origin_m)) / np.asarray(layout.spacing_m)
    hi_v = (hi - np.asarray(layout.origin_m)) / np.asarray(layout.spacing_m)
    expected = np.ones(layout.shape)
    for axis in range(3):
        faces = np.arange(layout.shape[axis] + 1, dtype=np.float64)
        share = np.clip(
            np.minimum(faces[1:], hi_v[axis]) - np.maximum(faces[:-1], lo_v[axis]), 0, 1
        )
        expected *= share.reshape([-1 if a == axis else 1 for a in range(3)])
    atol = ROUNDING_ULPS * EPS * max(layout.shape)
    np.testing.assert_allclose(exact.fractions, expected, rtol=0.0, atol=atol)
    # Cells that the box covers or misses entirely are exact, with the band or without.
    for fractions in (result.fractions, exact.fractions):
        assert np.array_equal(fractions[expected == 1.0], expected[expected == 1.0])
        assert np.array_equal(fractions[expected == 0.0], expected[expected == 0.0])


def test_box_faces_on_grid_planes_give_whole_cells() -> None:
    """Faces on cell faces cut no cell: every fraction is exactly 0 or 1."""
    lo = np.array([0.002, 0.004, 0.006])
    hi = np.array([0.012, 0.010, 0.016])
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (8, 8, 10), Alignment(), 1)
    for result in _fractions(_mesh(_box(lo, hi)), layout):
        assert set(np.unique(result.fractions).tolist()) == {0.0, 1.0}
        assert np.count_nonzero(result.fractions) == 5 * 3 * 5


def _random_boxes(count: int) -> list[tuple[NDArray[np.float64], NDArray[np.float64]]]:
    """Boxes whose corners are not representable in binary (like coordinates read from CAD)."""
    rng = np.random.default_rng(1070)
    boxes = []
    for _ in range(count):
        lo = rng.uniform(-0.05, 0.05, 3)
        boxes.append((lo, lo + rng.uniform(0.005, 0.04, 3)))
    return boxes


@pytest.mark.parametrize(("lo", "hi"), _random_boxes(8))
@pytest.mark.parametrize("float32", [False, True])
def test_box_on_the_bounding_box_aligned_layout_gives_whole_cells(
    lo: NDArray[np.float64], hi: NDArray[np.float64], float32: bool
) -> None:
    """The default layout puts the box faces on grid planes up to rounding: no cell is cut.

    Like the mask, the fractions count a surface within the coordinate band of a grid plane
    as lying on it; without the band, rounding leaves cells at 1e-30 or 1 - 2e-16. With the
    corners rounded to float32 (an STL copy) and the layout taken from the float64 model,
    the faces lie up to about a float32 ulp off the grid planes, still within the band.
    """
    vertices, faces = _box(lo, hi)
    layout = layout_voxel_grid(np.array([lo, hi]), 0.002, Alignment.with_bounding_box())
    if float32:
        vertices = vertices.astype(np.float32).astype(np.float64)
    mesh = _mesh((vertices, faces))
    result = cut_cell_fractions(mesh, layout)
    assert set(np.unique(result.fractions).tolist()) == {0.0, 1.0}
    inner = tuple(n - 2 * layout.padding_voxels for n in layout.shape)
    assert np.count_nonzero(result.fractions[1:-1, 1:-1, 1:-1]) == math.prod(inner)
    # The band moves the volume by no more than the distance of the faces from the grid
    # planes, at most the band, times the box surface.
    exact = cut_cell_fractions_of_triangles(
        mesh.triangles_m, layout, find_shells(mesh), band_voxels=0.0
    )
    band_m = coordinate_band_voxels(max_abs_coordinate_m(mesh.triangles_m), layout.spacing_m)
    band_m = band_m * np.asarray(layout.spacing_m)
    extent = hi - lo
    faces_m2 = 2.0 * np.array([extent[1] * extent[2], extent[0] * extent[2], extent[0] * extent[1]])
    assert abs(result.volume_m3 - exact.volume_m3) <= float(band_m @ faces_m2)
    if not float32:
        _assert_volume(exact.volume_m3, float(np.prod(extent)), layout)


# Tilts of the cylinder axis away from z (radians). 0 gives exactly vertical side facets;
# 1e-12 and 1e-7 give side facets whose normals are horizontal up to 1e-12 and 1e-7 or less;
# pi/2 puts the axis in the xy plane, so the end caps are vertical up to the rounding of
# the rotation (normals with z components of the order of 1e-17). The others are general
# orientations. The rotation is applied to the vertices directly: trimesh skips transforms
# that are close to the identity.
TILTS = [0.0, 1e-12, 1e-7, 0.3, 1.1, math.pi / 2, math.pi / 3]
TILT_AXIS = (1.0, 0.3, 0.0)
CYLINDER_RADIUS_M = 0.02
CYLINDER_HEIGHT_M = 0.05
CYLINDER_SECTIONS = 64
CYLINDER_CENTER_M = (0.1234567, -0.0456, 0.0789)


def _tilted(tm: trimesh.Trimesh, tilt: float) -> trimesh.Trimesh:
    rotation = _rotation(tilt, TILT_AXIS)[:3, :3]
    vertices = np.asarray(tm.vertices) @ rotation.T + CYLINDER_CENTER_M
    return trimesh.Trimesh(vertices, np.asarray(tm.faces), process=False)


def _tilted_cylinder(tilt: float) -> trimesh.Trimesh:
    cylinder = trimesh.creation.cylinder(
        radius=CYLINDER_RADIUS_M, height=CYLINDER_HEIGHT_M, sections=CYLINDER_SECTIONS
    )
    return _tilted(cylinder, tilt)


@pytest.mark.parametrize("tilt", TILTS)
def test_tilted_cylinders_have_the_intended_near_vertical_facets(tilt: float) -> None:
    """The tilts above do give facets with nearly (not exactly) horizontal normals."""
    cylinder = _tilted_cylinder(tilt)
    triangles = np.asarray(cylinder.triangles)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    nz = np.abs(normals[:, 2]) / np.linalg.norm(normals, axis=1)
    near_vertical = int(np.count_nonzero((nz > 0.0) & (nz < 1e-6)))
    if tilt in (1e-12, 1e-7, math.pi / 2):
        assert near_vertical > 0
    if tilt == 0.0:
        assert near_vertical == 0
        assert np.count_nonzero(nz == 0.0) > 0


@pytest.mark.parametrize("tilt", TILTS)
@pytest.mark.parametrize("offset", [(0.21, 0.67, 0.43), (0.5, 0.0, 0.999)])
def test_tessellated_cylinder_volume_is_exact(tilt: float, offset: ArrayLike) -> None:
    cylinder = _tilted_cylinder(tilt)
    layout = _layout(cylinder.bounds, 0.003, offset)
    result, exact = _fractions(_surface(cylinder), layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    _assert_volume(exact.volume_m3, cylinder.volume, layout)

    # Whole cells, in the frame of the cylinder: all eight corners inside the inscribed
    # cylinder of the polygon, or the whole cell (its circumscribed sphere) outside the
    # circumscribed one.
    axis = _rotation(tilt, TILT_AXIS)[:3, 2]
    corners = _cell_corners(layout) - np.asarray(CYLINDER_CENTER_M)
    along = corners @ axis
    across = np.linalg.norm(corners - along[..., None] * axis, axis=-1)
    inradius = CYLINDER_RADIUS_M * math.cos(math.pi / CYLINDER_SECTIONS)
    half_height = CYLINDER_HEIGHT_M / 2.0
    inside = np.all((across < inradius) & (np.abs(along) < half_height), axis=-1)
    cell_radius = 0.5 * float(np.linalg.norm(layout.spacing_m))
    center = corners.mean(axis=-2)
    center_along = center @ axis
    center_across = np.linalg.norm(center - center_along[..., None] * axis, axis=-1)
    outside = (center_across > CYLINDER_RADIUS_M + cell_radius) | (
        np.abs(center_along) > half_height + cell_radius
    )
    assert inside.any()
    assert outside.any()
    assert np.all(result.fractions[inside] == 1.0)
    assert np.all(result.fractions[outside] == 0.0)


@pytest.mark.parametrize("tilt", [*TILTS, math.pi / 2 - 1e-13])
@pytest.mark.parametrize("offset", [(0.21, 0.67, 0.43), (0.5, 0.0, 0.999)])
def test_tessellated_annulus_volume_is_exact(tilt: float, offset: ArrayLike) -> None:
    """A cored cylinder: the bore's near-vertical facets face inward (into the core)."""
    annulus = trimesh.creation.annulus(
        r_min=0.4 * CYLINDER_RADIUS_M,
        r_max=CYLINDER_RADIUS_M,
        height=CYLINDER_HEIGHT_M,
        sections=CYLINDER_SECTIONS,
    )
    ring = _tilted(annulus, tilt)
    layout = _layout(ring.bounds, 0.003, offset)
    result, exact = _fractions(_surface(ring), layout)
    _check_range(result)
    _assert_volume(exact.volume_m3, ring.volume, layout)


@pytest.mark.parametrize("tilt", [0.0, 1e-12, 1e-7, 0.3, math.pi / 2])
def test_box_with_a_cylindrical_core_volume_is_exact(tilt: float) -> None:
    """A void cylinder (its own shell, facing inward) inside a block, at several tilts."""
    core = _tilted_cylinder(tilt)
    core_vertices, core_faces = np.asarray(core.vertices), np.asarray(core.faces)[:, ::-1]
    center = np.asarray(CYLINDER_CENTER_M)
    half = np.array([0.035, 0.034, 0.036])  # holds the core at every tilt
    block = _box(center - half, center + half)
    mesh = _mesh(block, (core_vertices, core_faces))
    layout = _layout(mesh.bounds_m, 0.003, (0.21, 0.67, 0.43))
    result, exact = _fractions(mesh, layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    _assert_volume(exact.volume_m3, float(np.prod(2.0 * half)) - core.volume, layout)


@pytest.mark.parametrize("offset", [(0.0, 0.0, 0.0), (0.21, 0.67, 0.43)])
def test_sphere_volume_is_exact_and_whole_cells_are_0_or_1(offset: ArrayLike) -> None:
    radius = 0.02
    center = np.array([0.0311, -0.0172, 0.0563])
    sphere = trimesh.creation.icosphere(subdivisions=3, radius=radius)
    sphere.apply_translation(center)
    layout = _layout(sphere.bounds, 0.002, offset)
    result, exact = _fractions(_surface(sphere), layout)
    _check_range(result)
    _assert_volume(exact.volume_m3, sphere.volume, layout)

    # The polytope lies between its inscribed sphere (the nearest facet plane) and the
    # sphere through its vertices.
    normals = np.asarray(sphere.face_normals)
    inradius = float(np.min(np.einsum("ij,ij->i", normals, sphere.triangles[:, 0] - center)))
    corners = _cell_corners(layout)
    distance = np.linalg.norm(corners - center, axis=-1)
    inside = np.all(distance < inradius, axis=-1)
    low = np.asarray(layout.origin_m) + np.stack(
        np.meshgrid(*(np.arange(n) for n in layout.shape), indexing="ij"), axis=-1
    ) * np.asarray(layout.spacing_m)
    nearest = np.clip(center, low, low + np.asarray(layout.spacing_m))
    # The relative margin of 1e-9 keeps cells that touch the vertex sphere only within the
    # rounding of these distances (about 1e-16 relative) out of the check; it is far below
    # a voxel (1e-11 m against 2 mm).
    outside = np.linalg.norm(nearest - center, axis=-1) > radius * (1.0 + 1e-9)
    assert inside.any()
    assert outside.any()
    assert np.all(result.fractions[inside] == 1.0)
    assert np.all(result.fractions[outside] == 0.0)


def test_the_band_rounds_cells_that_a_vertex_just_reaches_into() -> None:
    """On this placement some sphere vertices reach into cells by less than the band.

    The band then holds those cells at whole values (checked cell by cell in
    :func:`_fractions`) and changes the volume by a second-order amount only.
    """
    sphere = trimesh.creation.icosphere(subdivisions=3, radius=0.02)
    sphere.apply_translation([0.0311, -0.0172, 0.0563])
    layout = _layout(sphere.bounds, 0.002, (0.21, 0.67, 0.43))
    result, exact = _fractions(_surface(sphere), layout)
    assert np.any(result.fractions != exact.fractions)
    band = coordinate_band_voxels(max_abs_coordinate_m(sphere.vertices), layout.spacing_m)
    # Second order: below the square of the band (in voxels) per changed cell.
    changed = int(np.count_nonzero(result.fractions != exact.fractions))
    cell_m3 = math.prod(layout.spacing_m)
    assert abs(result.volume_m3 - exact.volume_m3) <= changed * float(band.max()) ** 2 * cell_m3


# --- The material-count rule ---------------------------------------------------------------


def test_void_inside_a_body_stays_empty() -> None:
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    inner = ([0.0103, 0.0097, 0.0089], [0.0199, 0.0211, 0.0187])
    mesh = _mesh(_box(*outer), _box(*inner, inward=True))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result, exact = _fractions(mesh, layout)
    _check_range(result)
    expected = np.prod(np.subtract(outer[1], outer[0])) - np.prod(np.subtract(inner[1], inner[0]))
    _assert_volume(exact.volume_m3, float(expected), layout)
    assert result.undetermined_cells.size == 0


def test_body_inside_another_counts_once() -> None:
    """A riser modeled inside the casting adds nothing to the union."""
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    inner = ([0.0103, 0.0097, 0.0089], [0.0199, 0.0211, 0.0187])
    mesh = _mesh(_box(*outer), _box(*inner))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result, exact = _fractions(mesh, layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    expected = np.prod(np.subtract(outer[1], outer[0]))
    _assert_volume(exact.volume_m3, float(expected), layout)


def test_overlapping_bodies_give_their_union_within_reported_bounds() -> None:
    """Crossing bars: the cells where both surfaces cut are bounded and reported."""
    first = ([0.0, 0.0, 0.0], [0.0301, 0.0093, 0.0087])
    second = ([0.0103, -0.0101, 0.0021], [0.0189, 0.0207, 0.0113])
    mesh = _mesh(_box(*first), _box(*second))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result, exact = _fractions(mesh, layout)
    _check_range(result)
    lo = np.maximum(first[0], second[0])
    hi = np.minimum(first[1], second[1])
    union = (
        np.prod(np.subtract(first[1], first[0]))
        + np.prod(np.subtract(second[1], second[0]))
        - np.prod(hi - lo)
    )
    tolerance = _rtol(layout) * union
    for fractions in (result, exact):
        assert fractions.undetermined_cells.size > 0
        lower = fractions.fractions.ravel()[fractions.undetermined_cells]
        assert np.all(fractions.undetermined_upper > lower)
    assert exact.volume_m3 <= union + tolerance
    assert exact.upper_volume_m3 >= union - tolerance
    # Far fewer cells than the cut cells of either surface are left open.
    cut = np.count_nonzero((result.fractions > 0.0) & (result.fractions < 1.0))
    assert result.undetermined_cells.size < cut / 4


def test_overlapping_bodies_with_whole_cells_are_exact() -> None:
    """With every face on a cell face, the union is exact even where the bodies overlap."""
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (12, 8, 8), Alignment(), 1)
    mesh = _mesh(
        _box([0.002, 0.002, 0.002], [0.012, 0.012, 0.012]), _box([0.008] * 3, [0.02, 0.014, 0.014])
    )
    union = 0.01**3 + 0.012 * 0.006 * 0.006 - 0.004**3
    for result in _fractions(mesh, layout):
        assert result.undetermined_cells.size == 0
        _assert_volume(result.volume_m3, union, layout)
        assert set(np.unique(result.fractions).tolist()) == {0.0, 1.0}


def test_hollow_body_overlapping_another_keeps_its_thin_wall_exact() -> None:
    """A void next to a cell-thin wall of a body that overlaps another body elsewhere."""
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    void = ([0.0011, 0.0013, 0.0017], [0.0199, 0.0211, 0.0187])  # walls under one cell
    third = ([0.025, 0.005, 0.005], [0.04, 0.02, 0.02])  # overlaps the far side only
    mesh = _mesh(_box(*outer), _box(*void, inward=True), _box(*third))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result, exact = _fractions(mesh, layout)
    _check_range(result)
    origin = np.asarray(layout.origin_m)
    spacing = np.asarray(layout.spacing_m)
    # The cells of the thin walls near the origin corner, away from the third body.
    near = np.floor((np.array([0.008, 0.008, 0.008]) - origin) / spacing).astype(int)
    undetermined = np.unravel_index(result.undetermined_cells, layout.shape)
    assert not np.any(
        (undetermined[0] < near[0]) & (undetermined[1] < near[1]) & (undetermined[2] < near[2])
    )
    # Inside the void and outside the outer box, the fractions are 0 there; the walls are
    # partial and sum, with the void, to the box minus the void in that corner.
    window = exact.fractions[: near[0], : near[1], : near[2]]
    corner_hi = origin + near * spacing
    solid = np.prod(np.minimum(corner_hi, outer[1]) - np.maximum(origin, outer[0]))
    hole = np.prod(np.minimum(corner_hi, void[1]) - np.maximum(origin, void[0]))
    cell = float(np.prod(spacing))
    assert window.sum() * cell == pytest.approx(solid - hole, rel=_rtol(layout), abs=0.0)


# --- Input checks --------------------------------------------------------------------------


def test_open_surface_is_rejected() -> None:
    box = trimesh.creation.box(extents=(0.01, 0.01, 0.01))
    mesh = SurfaceMesh.from_arrays(np.asarray(box.vertices), np.asarray(box.faces)[:-1])
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    with pytest.raises(OpenSurfaceError):
        cut_cell_fractions(mesh, layout)


def test_the_memory_order_of_the_triangles_does_not_matter() -> None:
    mesh = _mesh(_box([0.0, 0.0, 0.0], [0.01, 0.011, 0.013]))
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    results = [
        cut_cell_fractions_of_triangles(triangles, layout, find_shells(mesh)).fractions
        for triangles in (mesh.triangles_m, np.asfortranarray(mesh.triangles_m))
    ]
    np.testing.assert_array_equal(results[0], results[1])


def test_inconsistent_orientation_is_rejected() -> None:
    vertices, faces = _box([0.0, 0.0, 0.0], [0.01, 0.01, 0.01])
    faces = faces.copy()
    faces[0] = faces[0, ::-1]
    mesh = SurfaceMesh.from_arrays(vertices, faces)
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    with pytest.raises(ValueError, match="consistently oriented"):
        cut_cell_fractions_of_triangles(mesh.triangles_m, layout, find_shells(mesh))


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_corners_are_rejected(bad: float) -> None:
    mesh = _mesh(_box([0.0, 0.0, 0.0], [0.01, 0.01, 0.01]))
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    triangles = mesh.triangles_m.copy()
    triangles[3, 1, 2] = bad
    with pytest.raises(ValueError, match="finite"):
        cut_cell_fractions_of_triangles(triangles, layout, find_shells(mesh))


@pytest.mark.parametrize(
    ("origin_m", "spacing_m", "shape", "message"),
    [
        ((0.0, 0.0, 0.0), (-0.002, -0.002, -0.002), (8, 8, 8), "spacing_m must be positive"),
        ((0.0, 0.0, 0.0), (0.0, 0.002, 0.002), (8, 8, 8), "spacing_m must be positive"),
        ((0.0, 0.0, 0.0), (0.002, math.nan, 0.002), (8, 8, 8), "spacing_m must be finite"),
        ((0.0, 0.0, 0.0), (0.002, 0.002, math.inf), (8, 8, 8), "spacing_m must be finite"),
        ((0.0, 0.0, 0.0), (1e-120,) * 3, (8, 8, 8), "finite positive cell volume"),
        ((0.0, 0.0, 0.0), (2e-108,) * 3, (8, 8, 8), "finite positive cell volume"),
        ((0.0, 0.0, 0.0), (1e120,) * 3, (8, 8, 8), "finite positive cell volume"),
        ((math.nan, 0.0, 0.0), (0.002, 0.002, 0.002), (8, 8, 8), "origin_m must be finite"),
        ((0.0, -math.inf, 0.0), (0.002, 0.002, 0.002), (8, 8, 8), "origin_m must be finite"),
        ((0.0, 0.0, 0.0), (0.002, 0.002, 0.002), (8, -1, 8), "shape must be non-negative"),
    ],
)
def test_invalid_layout_is_rejected(
    origin_m: tuple[float, float, float],
    spacing_m: tuple[float, float, float],
    shape: tuple[int, int, int],
    message: str,
) -> None:
    """An invalid layout raises as in the mask (issue #1577), not a volume of 0."""
    mesh = _mesh(_box([0.001, 0.001, 0.001], [0.009, 0.009, 0.009]))
    layout = GridLayout(origin_m, spacing_m, shape, Alignment(), 1)
    with pytest.raises(ValueError, match=message):
        cut_cell_fractions(mesh, layout)
    with pytest.raises(ValueError, match=message):
        cut_cell_fractions_of_triangles(mesh.triangles_m, layout, find_shells(mesh))


def test_invalid_layout_messages_match_the_voxel_grid() -> None:
    """The layout errors read as those of :class:`VoxelGrid`, which the mask builds."""
    mesh = _mesh(_box([0.001, 0.001, 0.001], [0.009, 0.009, 0.009]))
    for origin_m, spacing_m in [
        ((0.0, 0.0, 0.0), (-0.002, 0.002, 0.002)),
        ((0.0, 0.0, 0.0), (0.002, math.nan, 0.002)),
        ((0.0, math.inf, 0.0), (0.002, 0.002, 0.002)),
        ((0.0, 0.0, 0.0), (1e-120, 1e-120, 1e-120)),
        ((0.0, 0.0, 0.0), (2e-108, 2e-108, 2e-108)),
        ((0.0, 0.0, 0.0), (1e120, 1e120, 1e120)),
    ]:
        layout = GridLayout(origin_m, spacing_m, (8, 8, 8), Alignment(), 1)
        with pytest.raises(ValueError, match="_m must ") as from_grid:
            VoxelGrid.from_layout(layout, np.zeros(layout.shape, dtype=bool))
        with pytest.raises(ValueError, match="_m must ") as from_fractions:
            cut_cell_fractions(mesh, layout)
        assert str(from_fractions.value) == str(from_grid.value)


@pytest.mark.parametrize(
    ("origin_m", "spacing_m"),
    [
        ((0.005, 0.005, 0.005), 1e-120),
        ((0.005, 0.005, 0.005), 2e-108),
        ((-1e121, -1e121, -1e121), 1e120),
    ],
)
def test_layout_whose_cell_volume_is_not_finite_and_positive_is_rejected(
    origin_m: tuple[float, float, float], spacing_m: float
) -> None:
    """A finite positive spacing whose product underflows or overflows raises (issue #1586).

    Without the check, a box covering all cells of a 1e-120 m layout had a volume of 0.0,
    and a 1e120 m layout gave a NaN volume: a silent wrong result. A 2e-108 m layout has a
    subnormal cell volume, already wrong by about 24 % from gradual underflow.
    """
    mesh = _mesh(_box([0.001, 0.001, 0.001], [0.009, 0.009, 0.009]))
    layout = GridLayout(origin_m, (spacing_m,) * 3, (8, 8, 8), Alignment(), 1)
    with pytest.raises(ValueError, match="finite positive cell volume"):
        cut_cell_fractions(mesh, layout)
    with pytest.raises(ValueError, match="finite positive cell volume"):
        cut_cell_fractions_of_triangles(mesh.triangles_m, layout, find_shells(mesh))


def _huge_box_layout(spacing_m: float) -> tuple[SurfaceMesh, GridLayout]:
    """A box that covers all 512 cells of an 8 x 8 x 8 layout of the given spacing.

    The unit box is scaled after it is built, so that trimesh never squares the huge
    coordinates (its face normals would overflow and warn). Its vertices are shared already;
    merging them is refused this far from the origin. The box fills every cell, so the layout
    has no empty padding layer.
    """
    vertices, faces = _box([0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
    mesh = SurfaceMesh.from_arrays(vertices * (8.0 * spacing_m), faces, merge_vertices=False)
    return mesh, GridLayout((0.0, 0.0, 0.0), (spacing_m,) * 3, (8, 8, 8), Alignment(), 0)


def test_volume_that_overflows_raises() -> None:
    """A total volume that overflows to inf raises, though the cell volume is finite (#1595).

    A spacing of 3e102 m gives a finite cell volume of 2.7e307 m^3; a box over all 512
    cells has fractions of exactly 1, and their sum times the cell volume overflows. Without
    the check, ``volume_m3`` was inf, a silent wrong result.
    """
    mesh, layout = _huge_box_layout(3e102)
    result = cut_cell_fractions(mesh, layout)
    assert math.isfinite(result.cell_volume_m3)
    assert float(result.fractions.sum()) == 512.0
    with pytest.raises(ValueError, match="volume_m3 must be finite"):
        _ = result.volume_m3
    with pytest.raises(ValueError, match="volume_m3 must be finite"):
        _ = result.upper_volume_m3


def test_volume_overflow_message_matches_the_voxel_grid() -> None:
    """The fractions and the voxel grid raise the same message for the same total volume."""
    mesh, layout = _huge_box_layout(3e102)
    with pytest.raises(ValueError, match="volume_m3 must be finite") as from_fractions:
        _ = cut_cell_fractions(mesh, layout).volume_m3
    grid = VoxelGrid.from_layout(layout, np.ones(layout.shape, dtype=bool))
    with pytest.raises(ValueError, match="volume_m3 must be finite") as from_grid:
        _ = grid.volume_m3
    assert str(from_fractions.value) == str(from_grid.value)


def test_upper_volume_that_overflows_raises() -> None:
    """An upper bound that overflows raises, though the lower bound is finite (#1595)."""
    result = CutCellFractions(
        fractions=np.array([[[1.0, 0.0]]]),
        undetermined_cells=np.array([1], dtype=np.int64),
        undetermined_upper=np.array([1.0]),
        cell_volume_m3=1.5e308,
    )
    assert result.volume_m3 == 1.5e308
    with pytest.raises(ValueError, match=r"^upper_volume_m3 must be finite"):
        _ = result.upper_volume_m3


@pytest.mark.parametrize(
    ("fraction", "cell_volume_m3"),
    [(math.nan, 1e-9), (1.0, math.nan), (1.0, -math.inf), (0.0, math.inf)],
)
def test_volume_of_non_finite_inputs_names_them_in_the_message(
    fraction: float, cell_volume_m3: float
) -> None:
    """A directly built instance with a non-finite input raises, and the message names it.

    The message does not blame the size of the grid layout alone (#1595).
    """
    result = CutCellFractions(
        fractions=np.array([[[fraction]]]),
        undetermined_cells=np.array([], dtype=np.int64),
        undetermined_upper=np.array([]),
        cell_volume_m3=cell_volume_m3,
    )
    with pytest.raises(ValueError, match=r"^volume_m3 must be finite.*or an input is not finite"):
        _ = result.volume_m3


@pytest.mark.parametrize("spacing_m", [0.002, 0.5])
def test_volume_of_a_valid_layout_is_unchanged(spacing_m: float) -> None:
    """A valid layout gives the same volume and upper bound, bit for bit, as before the check."""
    mesh, layout = _huge_box_layout(spacing_m)
    result = cut_cell_fractions(mesh, layout)
    assert result.cell_volume_m3 == float(np.prod(np.asarray(layout.spacing_m)))
    assert result.volume_m3 == float(result.fractions.sum()) * result.cell_volume_m3
    assert result.upper_volume_m3 == result.volume_m3


@pytest.mark.parametrize("cell_volume_m3", [8e-9, 1e-300, 1e300])
def test_volume_and_upper_bound_of_finite_totals_are_unchanged(cell_volume_m3: float) -> None:
    """Finite totals, even extreme ones, are the same bit for bit as before the check."""
    result = CutCellFractions(
        fractions=np.array([[[1.0, 0.25]]]),
        undetermined_cells=np.array([1], dtype=np.int64),
        undetermined_upper=np.array([0.75]),
        cell_volume_m3=cell_volume_m3,
    )
    assert result.volume_m3 == 1.25 * cell_volume_m3
    assert result.upper_volume_m3 == 1.25 * cell_volume_m3 + 0.5 * cell_volume_m3


@pytest.mark.parametrize("bad", [8.5, 8.0, math.nan])
def test_non_integer_shape_is_rejected(bad: float) -> None:
    """A shape entry that is not an integer raises, as in the mask; it is not truncated."""
    mesh = _mesh(_box([0.001, 0.001, 0.001], [0.009, 0.009, 0.009]))
    layout = GridLayout((0.0, 0.0, 0.0), (0.001,) * 3, (bad, 8, 8), Alignment(), 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="cannot be interpreted as an integer"):
        np.zeros(layout.shape, dtype=bool)
    with pytest.raises(TypeError, match="cannot be interpreted as an integer"):
        cut_cell_fractions(mesh, layout)
    with pytest.raises(TypeError, match="cannot be interpreted as an integer"):
        cut_cell_fractions_of_triangles(mesh.triangles_m, layout, find_shells(mesh))


def test_numpy_integer_shape_is_accepted() -> None:
    """A shape of NumPy integers is as valid as one of Python integers."""
    mesh = _mesh(_box([0.001, 0.001, 0.001], [0.009, 0.009, 0.009]))
    plain = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (8, 8, 8), Alignment(), 1)
    numpy_shape = (np.int64(8), np.int32(8), np.intp(8))
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, numpy_shape, Alignment(), 1)  # type: ignore[arg-type]
    result = cut_cell_fractions(mesh, layout)
    expected = cut_cell_fractions(mesh, plain)
    assert result.fractions.shape == (8, 8, 8)
    assert result.volume_m3 == expected.volume_m3


def test_empty_layout_gives_no_fractions() -> None:
    """A layout with no cells is valid: no fractions and no volume."""
    mesh = _mesh(_box([0.0, 0.0, 0.0], [0.01, 0.01, 0.01]))
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (0, 8, 8), Alignment(), 1)
    result = cut_cell_fractions(mesh, layout)
    assert result.fractions.shape == (0, 8, 8)
    assert result.volume_m3 == 0.0


@pytest.mark.parametrize("band", [-1e-6, 0.02, math.nan])
def test_band_out_of_range_is_rejected(band: float) -> None:
    mesh = _mesh(_box([0.0, 0.0, 0.0], [0.01, 0.01, 0.01]))
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    with pytest.raises(ValueError, match="band_voxels"):
        cut_cell_fractions_of_triangles(
            mesh.triangles_m, layout, find_shells(mesh), band_voxels=band
        )


def test_material_outside_the_layout_is_ignored() -> None:
    """A layout that covers half of the box counts only that half, as the mask does."""
    lo = np.array([0.0, 0.0, 0.0])
    hi = np.array([0.01, 0.01, 0.01])
    layout = GridLayout((0.005, -0.002, -0.002), (0.002,) * 3, (5, 7, 7), Alignment(), 1)
    result = cut_cell_fractions(_mesh(_box(lo, hi)), layout)
    assert result.volume_m3 == pytest.approx(0.005 * 0.01 * 0.01, rel=_rtol(layout), abs=0.0)


# --- Work and memory (issue #1578) -------------------------------------------------------

DIAGONAL_SPACING_M = 0.001


def _diagonal_bar() -> SurfaceMesh:
    """A long, thin square bar along the xy diagonal, slightly inclined.

    Its long faces are split into two long, thin triangles each, whose bounding boxes in
    ``(x, y)`` span about 60 x 60 columns while the triangles touch a few columns per x
    strip.
    """
    bar = trimesh.creation.box(extents=(0.085, 0.003, 0.0031))
    bar.apply_transform(_rotation(0.05, (0.0, 1.0, 0.0)))
    bar.apply_transform(_rotation(math.pi / 4, (0.0, 0.0, 1.0)))
    bar.apply_translation((0.0123, -0.0045, 0.0067))
    return _surface(bar)


def _diagonal_cylinder() -> SurfaceMesh:
    """A tessellated cylinder whose axis runs along the xy diagonal, slightly inclined."""
    cylinder = trimesh.creation.cylinder(radius=0.004, height=0.06, sections=32)
    cylinder.apply_transform(_rotation(math.pi / 2 - 0.07, (0.0, 1.0, 0.0)))
    cylinder.apply_transform(_rotation(math.pi / 4, (0.0, 0.0, 1.0)))
    cylinder.apply_translation(CYLINDER_CENTER_M)
    return _surface(cylinder)


def _bounding_box_pairs(
    corners: NDArray[np.float64], nx: int, ny: int
) -> list[tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]]:
    """Every (triangle, column) pair in the bounding boxes of the triangles' projections.

    The enumeration before issue #1578, as the reference: it holds every column a triangle
    can touch, and the columns it does not touch give empty pieces.
    """
    x, y = corners[:, :, 0], corners[:, :, 1]
    i0 = np.clip(np.floor(x.min(axis=1)), 0, nx).astype(np.int64)
    i1 = np.clip(np.ceil(x.max(axis=1)), 0, nx).astype(np.int64)
    j0 = np.clip(np.floor(y.min(axis=1)), 0, ny).astype(np.int64)
    j1 = np.clip(np.ceil(y.max(axis=1)), 0, ny).astype(np.int64)
    tri, ci, cj = [], [], []
    for t in range(len(corners)):
        columns_i, columns_j = np.meshgrid(
            np.arange(i0[t], i1[t]), np.arange(j0[t], j1[t]), indexing="ij"
        )
        tri.append(np.full(columns_i.size, t, dtype=np.int64))
        ci.append(columns_i.ravel())
        cj.append(columns_j.ravel())
    return [(np.concatenate(tri), np.concatenate(ci), np.concatenate(cj))]


def _bincount_scatter_add(
    target: NDArray[np.float64] | NDArray[np.int32],
    index: NDArray[np.int64],
    values: NDArray[np.float64] | NDArray[np.int32],
) -> None:
    """The scatter-add before issue #1578, as the reference: binned over the index range."""
    if index.size == 0:
        return
    low = int(index.min())
    high = int(index.max()) + 1
    binned = np.bincount(index - low, weights=values, minlength=high - low)
    if target.dtype == np.float64:
        target[low:high] += binned
    else:
        target[low:high] += np.rint(binned).astype(target.dtype)


def _bounding_box_pair_count(mesh: SurfaceMesh, layout: GridLayout) -> int:
    corners = (mesh.triangles_m - np.asarray(layout.origin_m)) / np.asarray(layout.spacing_m)
    nx, ny, _ = layout.shape
    return sum(len(tri) for tri, _, _ in _bounding_box_pairs(corners, nx, ny))


def _count_pairs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the (triangle, column) pairs that are clipped, from here on."""
    pairs = [0]
    add_pieces = volume_fractions._add_pieces

    def counting(*args: Any) -> None:
        pairs[0] += len(args[2])
        add_pieces(*args)

    monkeypatch.setattr(volume_fractions, "_add_pieces", counting)
    return pairs


@pytest.mark.parametrize("make_mesh", [_diagonal_bar, _diagonal_cylinder])
def test_a_diagonal_body_clips_only_the_columns_its_triangles_touch(
    monkeypatch: pytest.MonkeyPatch, make_mesh: Callable[[], SurfaceMesh]
) -> None:
    # Issue #1578: every triangle was clipped against every column of its bounding box. For
    # a long triangle along the xy diagonal, most of them are empty (98.6% for a 200 mm
    # cylinder), and the work grew with the square of the length.
    mesh = make_mesh()
    layout = _layout(mesh.bounds_m, DIAGONAL_SPACING_M, (0.31, 0.62, 0.17))
    bounding_box_pairs = _bounding_box_pair_count(mesh, layout)
    pairs = _count_pairs(monkeypatch)
    result = cut_cell_fractions(mesh, layout)
    assert result.volume_m3 > 0.0
    assert 0 < pairs[0] <= bounding_box_pairs / 8


def _equality_cases() -> list[tuple[str, SurfaceMesh]]:
    rotated = trimesh.creation.box(extents=(0.031, 0.022, 0.017))
    rotated.apply_transform(_rotations()[0])
    rotated.apply_translation((0.1234, -0.0567, 0.0089))
    bars = (
        _box([0.0, 0.0, 0.0], [0.0301, 0.0093, 0.0087]),
        _box([0.0103, -0.0101, 0.0021], [0.0189, 0.0207, 0.0113]),
    )
    crossing = _mesh(*bars)
    tilted_crossing = trimesh.Trimesh(crossing.vertices_m, crossing.faces, process=False)
    tilted_crossing.apply_transform(_rotation(0.6, (0.2, 0.3, 1.0)))
    hollow = _mesh(
        _box([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287]),
        _box([0.0103, 0.0097, 0.0089], [0.0199, 0.0211, 0.0187], inward=True),
    )
    return [
        ("rotated box", _surface(rotated)),
        ("diagonal bar", _diagonal_bar()),
        ("diagonal cylinder", _diagonal_cylinder()),
        ("tilted cylinder", _surface(_tilted_cylinder(1.1))),
        ("crossing bars", crossing),
        ("tilted crossing bars", _surface(tilted_crossing)),
        ("void in a box", hollow),
    ]


@pytest.mark.parametrize(("name", "mesh"), _equality_cases())
@pytest.mark.parametrize("band_voxels", [None, 0.0])
def test_fractions_are_those_of_the_bounding_box_columns(
    monkeypatch: pytest.MonkeyPatch, name: str, mesh: SurfaceMesh, band_voxels: float | None
) -> None:
    # Issue #1578: the columns a triangle does not touch give empty pieces, so leaving them
    # out changes the fractions by rounding at most (the order of the pieces in the sums).
    # The reference is the computation before the issue: every column of the bounding box,
    # and the scatter-add binned over the index range.
    spacing_m = DIAGONAL_SPACING_M if name.startswith("diagonal") else 0.002
    layout = _layout(mesh.bounds_m, spacing_m, (0.31, 0.62, 0.17))
    shells = find_shells(mesh)
    overlapping = overlapping_shells(mesh, shells)

    def fractions() -> CutCellFractions:
        return cut_cell_fractions_of_triangles(
            mesh.triangles_m, layout, shells, overlapping, band_voxels=band_voxels
        )

    result = fractions()
    monkeypatch.setattr(volume_fractions, "_column_pairs", _bounding_box_pairs)
    monkeypatch.setattr(volume_fractions, "_scatter_add", _bincount_scatter_add)
    reference = fractions()
    assert reference.volume_m3 > 0.0
    assert result.volume_m3 == pytest.approx(reference.volume_m3, rel=SAME_PIECES_TOL, abs=0)
    assert result.upper_volume_m3 == pytest.approx(
        reference.upper_volume_m3, rel=SAME_PIECES_TOL, abs=0
    )
    np.testing.assert_allclose(
        result.fractions, reference.fractions, rtol=0.0, atol=SAME_PIECES_TOL
    )
    np.testing.assert_array_equal(result.undetermined_cells, reference.undetermined_cells)
    np.testing.assert_allclose(
        result.undetermined_upper, reference.undetermined_upper, rtol=0.0, atol=SAME_PIECES_TOL
    )


def test_a_triangle_across_at_most_two_rows_of_columns_skips_the_strip_ranges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #1578 review: the y range per x strip cannot leave out a column of a triangle
    # whose bounding box spans one row of columns, and at most one per strip of one that
    # spans two; computing it made a thin cylinder along x about 15% slower than the
    # bounding-box columns.
    lo = np.array([0.0002, 0.00031, 0.00043])
    size = np.array([0.0851, 0.0013, 0.0017])
    mesh = _mesh(_box(lo, lo + size))
    layout = GridLayout((0.0, 0.0, 0.0), (0.001,) * 3, (88, 3, 4), Alignment(), 1)
    strips = [0]
    strip_y_range = volume_fractions._strip_y_range

    def counting(triangles: NDArray[np.float64], strip: NDArray[np.int64]) -> Any:
        strips[0] += len(strip)
        return strip_y_range(triangles, strip)

    monkeypatch.setattr(volume_fractions, "_strip_y_range", counting)
    result = cut_cell_fractions(mesh, layout)
    assert result.volume_m3 == pytest.approx(float(np.prod(size)), rel=_rtol(layout), abs=0.0)
    assert strips[0] == 0


def test_scatter_add_matches_adding_one_value_at_a_time() -> None:
    # Issue #1578 review: the per-index sums are those of np.add.at up to rounding (they
    # are grouped differently), and exact for the int32 cut counts.
    rng = np.random.default_rng(1578)
    index = rng.integers(0, 50, size=2000).astype(np.int64)
    values = rng.normal(size=index.size)
    target = rng.normal(size=60)
    expected = target.copy()
    np.add.at(expected, index, values)
    volume_fractions._scatter_add(target, index, values)
    np.testing.assert_allclose(target, expected, rtol=0.0, atol=SAME_PIECES_TOL)
    counts = rng.integers(-3, 4, size=60).astype(np.int32)
    signs = rng.choice(np.array([-1, 1], dtype=np.int32), size=index.size)
    expected_counts = counts.copy()
    np.add.at(expected_counts, index, signs)
    volume_fractions._scatter_add(counts, index, signs)
    assert counts.dtype == np.int32
    np.testing.assert_array_equal(counts, expected_counts)


@pytest.mark.parametrize("chunk", [1, 7, 97])
def test_fractions_do_not_depend_on_the_chunk_size(
    monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    # Chunks smaller than the strips of one triangle split its strips and its columns.
    mesh = _diagonal_bar()
    layout = _layout(mesh.bounds_m, DIAGONAL_SPACING_M, (0.31, 0.62, 0.17))
    reference = cut_cell_fractions(mesh, layout)
    pairs = _count_pairs(monkeypatch)
    monkeypatch.setattr(volume_fractions, "_PAIR_CHUNK", chunk)
    result = cut_cell_fractions(mesh, layout)
    assert pairs[0] > chunk
    np.testing.assert_allclose(
        result.fractions, reference.fractions, rtol=0.0, atol=SAME_PIECES_TOL
    )


MEMORY_CHUNK = 256
"""(Triangle, column) pairs per step in the memory test: small, so that the working memory
that does not grow with the grid stays below ``MEMORY_SLACK_BYTES``."""

MEMORY_SLACK_BYTES = 4_000_000
"""Allowance for the memory that does not grow with the grid in the memory test: a chunk
of ``MEMORY_CHUNK`` pairs (about 0.5 kB each, module docstring) and Python objects.
``tracemalloc`` does not see the part of the pairs that the native code holds."""


def test_peak_memory_of_one_shell_is_bounded_per_cell(monkeypatch: pytest.MonkeyPatch) -> None:
    # Issue #1578: the stated 20 bytes per cell were about 40, because the scatter-add
    # binned every box face over the whole grid and converted the bins to the int32 cut
    # counts through two more temporaries of that size.
    monkeypatch.setattr(volume_fractions, "_PAIR_CHUNK", MEMORY_CHUNK)
    lo = np.array([0.0011, 0.0023, 0.0007])
    mesh = _mesh(_box(lo, lo + 0.0973))
    layout = _layout(mesh.bounds_m, 0.001, (0.31, 0.62, 0.17))
    shells = find_shells(mesh)
    cells = math.prod(layout.shape)
    assert cells >= 1_000_000
    tracemalloc.start()
    try:
        result = cut_cell_fractions_of_triangles(mesh.triangles_m, layout, shells)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.volume_m3 == pytest.approx(0.0973**3, rel=_rtol(layout), abs=0.0)
    assert peak <= ONE_SHELL_BYTES_PER_CELL * cells + MEMORY_SLACK_BYTES
