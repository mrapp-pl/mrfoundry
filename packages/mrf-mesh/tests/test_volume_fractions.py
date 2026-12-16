"""Tests of the exact cut-cell volume fractions (issue #1070, ADR 0015 decision 3).

**Tolerances.** The fractions are exact up to rounding. The sum of the fractions of a
column telescopes to ``F(nz) - F(0)``, a sum over the pieces of the surface in that column
of terms ``w * A * (nz - z)``, so the rounding of the total volume is bounded by a few float64
ulps per operation times ``sum |A| * nz`` over all pieces, where ``sum |A|`` is about twice
the area of the grid's xy section (every vertical line enters and leaves the solid). The
volume enclosed by the surface mesh (trimesh, a sum of signed tetrahedra) carries rounding of
the same order. Relative to a solid that fills at least a tenth of its grid, both are below
``ROUNDING_ULPS * eps * n`` with ``n`` the largest cell count along an axis, ``eps`` the
float64 machine epsilon and ``ROUNDING_ULPS`` = 64 (2 x 2 for the in/out area per vertical
line, x 10 for the filled share, rounded up to cover the about ten operations per piece).
For the grids below (n <= 40) that is about 6e-13; the measured errors are 1e-16 to 1e-15.
The ADR 0022 note on near-vertical facets measured volume errors of 1.3e-4 to 6.1e-4 from
them, which this bound separates by eight orders of magnitude. Single cell fractions carry
rounding of the order of ``eps * nz`` (the same telescoping, one cell); the per-cell bound
is ``ROUNDING_ULPS * eps * nz``.
"""

import math

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.shells import find_shells
from mrfoundry.mesh import Alignment, GridLayout
from mrfoundry.mesh.errors import OpenSurfaceError
from mrfoundry.mesh.volume_fractions import (
    CutCellFractions,
    cut_cell_fractions,
    cut_cell_fractions_of_triangles,
)

EPS = float(np.finfo(np.float64).eps)
# See the module docstring.
ROUNDING_ULPS = 64

Part = tuple[NDArray[np.float64], NDArray[np.int64]]


def _rtol(layout: GridLayout) -> float:
    return ROUNDING_ULPS * EPS * max(layout.shape)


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
    box = trimesh.creation.box(extents=(0.031, 0.022, 0.017))
    box.apply_transform(rotation)
    box.apply_translation([0.1234, -0.0567, 0.0089])
    layout = _layout(box.bounds, 0.002, offset)
    result = cut_cell_fractions(_surface(box), layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    assert result.volume_m3 == pytest.approx(box.volume, rel=_rtol(layout))


@pytest.mark.parametrize("offset", [(0.0, 0.0, 0.0), (0.37, 0.81, 0.13), (0.999, 0.001, 0.5)])
def test_axis_aligned_box_fractions_are_the_cell_overlaps(offset: ArrayLike) -> None:
    """Every cell fraction equals the product of the overlaps of the box and the cell per axis."""
    lo = np.array([0.0113, -0.0201, 0.0057])
    hi = lo + np.array([0.0217, 0.0093, 0.0141])
    layout = _layout([lo, hi], 0.002, offset)
    result = cut_cell_fractions(_mesh(_box(lo, hi)), layout)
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
    np.testing.assert_allclose(result.fractions, expected, rtol=0.0, atol=atol)
    # Cells that the box covers or misses entirely are exact.
    assert np.array_equal(result.fractions[expected == 1.0], expected[expected == 1.0])
    assert np.array_equal(result.fractions[expected == 0.0], expected[expected == 0.0])


def test_box_faces_on_grid_planes_give_whole_cells() -> None:
    """Faces on cell faces cut no cell: every fraction is exactly 0 or 1."""
    lo = np.array([0.002, 0.004, 0.006])
    hi = np.array([0.012, 0.010, 0.016])
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (8, 8, 10), Alignment(), 1)
    result = cut_cell_fractions(_mesh(_box(lo, hi)), layout)
    assert set(np.unique(result.fractions).tolist()) == {0.0, 1.0}
    assert np.count_nonzero(result.fractions) == 5 * 3 * 5


# Tilts of the cylinder axis away from z (radians). 0 gives exactly vertical side facets;
# 1e-12 and 1e-7 give side facets whose normals are horizontal up to 1e-12 and 1e-7 or less;
# pi/2 puts the axis in the xy plane, so the end caps are vertical up to the rounding of
# the rotation (normals with z components of the order of 1e-17: the case of the ADR 0022
# note). The others are general orientations. The rotation is applied to the vertices
# directly: trimesh skips transforms that are close to the identity.
TILTS = [0.0, 1e-12, 1e-7, 0.3, 1.1, math.pi / 2, math.pi / 3]


def _tilted_cylinder(tilt: float) -> trimesh.Trimesh:
    cylinder = trimesh.creation.cylinder(radius=0.02, height=0.05, sections=64)
    rotation = _rotation(tilt, [1.0, 0.3, 0.0])[:3, :3]
    vertices = np.asarray(cylinder.vertices) @ rotation.T + [0.1234567, -0.0456, 0.0789]
    return trimesh.Trimesh(vertices, np.asarray(cylinder.faces), process=False)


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
    result = cut_cell_fractions(_surface(cylinder), layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    assert result.volume_m3 == pytest.approx(cylinder.volume, rel=_rtol(layout))


@pytest.mark.parametrize("offset", [(0.0, 0.0, 0.0), (0.21, 0.67, 0.43)])
def test_sphere_volume_is_exact_and_whole_cells_are_0_or_1(offset: ArrayLike) -> None:
    radius = 0.02
    center = np.array([0.0311, -0.0172, 0.0563])
    sphere = trimesh.creation.icosphere(subdivisions=3, radius=radius)
    sphere.apply_translation(center)
    layout = _layout(sphere.bounds, 0.002, offset)
    result = cut_cell_fractions(_surface(sphere), layout)
    _check_range(result)
    assert result.volume_m3 == pytest.approx(sphere.volume, rel=_rtol(layout))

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
    outside = np.linalg.norm(nearest - center, axis=-1) > radius * (1.0 + 1e-9)
    assert inside.any()
    assert outside.any()
    assert np.all(result.fractions[inside] == 1.0)
    assert np.all(result.fractions[outside] == 0.0)


# --- The material-count rule ---------------------------------------------------------------


def test_void_inside_a_body_stays_empty() -> None:
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    inner = ([0.0103, 0.0097, 0.0089], [0.0199, 0.0211, 0.0187])
    mesh = _mesh(_box(*outer), _box(*inner, inward=True))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result = cut_cell_fractions(mesh, layout)
    _check_range(result)
    expected = np.prod(np.subtract(outer[1], outer[0])) - np.prod(np.subtract(inner[1], inner[0]))
    assert result.volume_m3 == pytest.approx(expected, rel=_rtol(layout))
    assert result.undetermined_cells.size == 0


def test_body_inside_another_counts_once() -> None:
    """A riser modeled inside the casting adds nothing to the union."""
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    inner = ([0.0103, 0.0097, 0.0089], [0.0199, 0.0211, 0.0187])
    mesh = _mesh(_box(*outer), _box(*inner))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result = cut_cell_fractions(mesh, layout)
    _check_range(result)
    assert result.undetermined_cells.size == 0
    expected = np.prod(np.subtract(outer[1], outer[0]))
    assert result.volume_m3 == pytest.approx(expected, rel=_rtol(layout))


def test_overlapping_bodies_give_their_union_within_reported_bounds() -> None:
    """Crossing bars: the cells where both surfaces cut are bounded and reported."""
    first = ([0.0, 0.0, 0.0], [0.0301, 0.0093, 0.0087])
    second = ([0.0103, -0.0101, 0.0021], [0.0189, 0.0207, 0.0113])
    mesh = _mesh(_box(*first), _box(*second))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result = cut_cell_fractions(mesh, layout)
    _check_range(result)
    lo = np.maximum(first[0], second[0])
    hi = np.minimum(first[1], second[1])
    union = (
        np.prod(np.subtract(first[1], first[0]))
        + np.prod(np.subtract(second[1], second[0]))
        - np.prod(hi - lo)
    )
    tolerance = _rtol(layout) * union
    assert result.undetermined_cells.size > 0
    assert np.all(result.undetermined_upper > result.fractions.ravel()[result.undetermined_cells])
    assert result.volume_m3 <= union + tolerance
    assert result.upper_volume_m3 >= union - tolerance
    # Far fewer cells than the cut cells of either surface are left open.
    cut = np.count_nonzero((result.fractions > 0.0) & (result.fractions < 1.0))
    assert result.undetermined_cells.size < cut / 4


def test_overlapping_bodies_with_whole_cells_are_exact() -> None:
    """With every face on a cell face, the union is exact even where the bodies overlap."""
    layout = GridLayout((0.0, 0.0, 0.0), (0.002,) * 3, (12, 8, 8), Alignment(), 1)
    mesh = _mesh(
        _box([0.002, 0.002, 0.002], [0.012, 0.012, 0.012]), _box([0.008] * 3, [0.02, 0.014, 0.014])
    )
    result = cut_cell_fractions(mesh, layout)
    assert result.undetermined_cells.size == 0
    union = 0.01**3 + 0.012 * 0.006 * 0.006 - 0.004**3
    assert result.volume_m3 == pytest.approx(union, rel=_rtol(layout))
    assert set(np.unique(result.fractions).tolist()) == {0.0, 1.0}


def test_hollow_body_overlapping_another_keeps_its_thin_wall_exact() -> None:
    """A void next to a cell-thin wall of a body that overlaps another body elsewhere."""
    outer = ([0.0, 0.0, 0.0], [0.0301, 0.0293, 0.0287])
    void = ([0.0011, 0.0013, 0.0017], [0.0199, 0.0211, 0.0187])  # walls under one cell
    third = ([0.025, 0.005, 0.005], [0.04, 0.02, 0.02])  # overlaps the far side only
    mesh = _mesh(_box(*outer), _box(*void, inward=True), _box(*third))
    layout = _layout(mesh.bounds_m, 0.002, (0.31, 0.62, 0.17))
    result = cut_cell_fractions(mesh, layout)
    _check_range(result)
    origin = np.asarray(layout.origin_m)
    spacing = np.asarray(layout.spacing_m)
    # The cells of the thin walls near the origin corner, away from the third body.
    near = np.floor((np.array([0.008, 0.008, 0.008]) - origin) / spacing).astype(int)
    window = result.fractions[: near[0], : near[1], : near[2]]
    undetermined = np.unravel_index(result.undetermined_cells, layout.shape)
    assert not np.any(
        (undetermined[0] < near[0]) & (undetermined[1] < near[1]) & (undetermined[2] < near[2])
    )
    # Inside the void and outside the outer box, the fractions are 0 there; the walls are
    # partial and sum, with the void, to the box minus the void in that corner.
    corner_hi = origin + near * spacing
    solid = np.prod(np.minimum(corner_hi, outer[1]) - np.maximum(origin, outer[0]))
    hole = np.prod(np.minimum(corner_hi, void[1]) - np.maximum(origin, void[0]))
    cell = float(np.prod(spacing))
    assert window.sum() * cell == pytest.approx(solid - hole, rel=_rtol(layout))


# --- Input checks --------------------------------------------------------------------------


def test_open_surface_is_rejected() -> None:
    box = trimesh.creation.box(extents=(0.01, 0.01, 0.01))
    mesh = SurfaceMesh.from_arrays(np.asarray(box.vertices), np.asarray(box.faces)[:-1])
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    with pytest.raises(OpenSurfaceError):
        cut_cell_fractions(mesh, layout)


def test_inconsistent_orientation_is_rejected() -> None:
    vertices, faces = _box([0.0, 0.0, 0.0], [0.01, 0.01, 0.01])
    faces = faces.copy()
    faces[0] = faces[0, ::-1]
    mesh = SurfaceMesh.from_arrays(vertices, faces)
    layout = _layout(mesh.bounds_m, 0.002, (0.0, 0.0, 0.0))
    with pytest.raises(ValueError, match="consistently oriented"):
        cut_cell_fractions_of_triangles(mesh.triangles_m, layout, find_shells(mesh))
