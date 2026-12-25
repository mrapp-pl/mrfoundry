"""Rays that meet a mesh edge or a vertex exactly or within rounding (issue #2245)."""

import math
from fractions import Fraction

import numpy as np
import pytest
from scipy.spatial import Delaunay

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import Alignment, ReferencePlane, generate_voxel_grid
from mrfoundry.mesh.alignment import AXES
from mrfoundry.mesh.voxelization import _SAMPLE_SHIFT_FACTORS, _z_crossing_counts

SPACING_M = 0.002
CENTER_M = 0.021
"""A voxel center on x and y in a grid with voxel faces at multiples of the spacing."""

_TETRAHEDRON_FACES = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]])


def _triangles(corners: np.ndarray) -> np.ndarray:
    """The triangles of a tetrahedron, oriented outward."""
    if np.linalg.det(corners[1:] - corners[0]) < 0:
        corners = corners[[0, 2, 1, 3]]
    triangles: np.ndarray = corners[_TETRAHEDRON_FACES]
    return triangles


def _material_counts(triangles: np.ndarray, cells: int, z_shift: float = 0.0) -> np.ndarray:
    """Material counts in voxel units with the rays at whole numbers; the last is above all."""
    crossings = _z_crossing_counts(
        triangles,
        np.zeros(3),
        np.ones(3),
        (cells, cells, cells),
        np.array([0.0, 0.0, z_shift]),
        np.ones(len(triangles)),
    )
    return np.cumsum(crossings, axis=2)


@pytest.mark.parametrize("merge_vertices", [False, True])
def test_a_wall_along_the_sampling_shift_leaves_no_column_outside_the_solid(
    merge_vertices: bool,
) -> None:
    # Prisms whose slanted wall passes through a voxel center in the direction in which the
    # samples are shifted: the shifted ray still meets the diagonal of the wall.
    rng = np.random.default_rng(0)
    direction = np.array(_SAMPLE_SHIFT_FACTORS[:2])
    low_m, high_m = 0.010, 0.030
    faces = [[0, 2, 1], [3, 4, 5], [0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4], [2, 0, 3], [2, 3, 5]]
    alignment = Alignment.reference_planes(*[ReferencePlane(axis, axis, 0.0) for axis in AXES])
    wrong = []
    for case in range(60):
        a = CENTER_M - direction * rng.uniform(2, 8) * SPACING_M
        b = CENTER_M + direction * rng.uniform(2, 8) * SPACING_M
        outline = [a, np.array([b[0], a[1]]), b]
        vertices = [[*p, z] for z in (low_m, high_m) for p in outline]
        mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=merge_vertices)
        grid = generate_voxel_grid(
            mesh, SPACING_M, alignment=alignment, thinnest_wall_m=0.01, padding_voxels=3
        ).grid
        z_m = grid.centers_m(2)
        inside = (z_m > low_m) & (z_m < high_m)
        # A column of a vertical prism is solid over its whole height or not at all.
        columns = grid.mask[:, :, inside]
        if grid.mask[:, :, ~inside].any() or (columns.any(axis=2) != columns.all(axis=2)).any():
            wrong.append(case)
    assert wrong == []


def test_solids_that_share_faces_fill_every_cell_once() -> None:
    # Tetrahedra that divide a cube, with all vertices at ray positions, so many rays pass
    # exactly through edges and vertices. The half-open rule gives every cell to one of them.
    rng = np.random.default_rng(1)
    size = 8
    cube = np.array([[x, y, z] for x in (0, size) for y in (0, size) for z in (0, size)])
    for _ in range(10):
        points = np.vstack([cube, rng.integers(0, size + 1, size=(12, 3))]).astype(np.float64)
        points = np.unique(points, axis=0)
        total = np.zeros((size + 1, size + 1, size + 2), dtype=np.int64)
        for simplex in Delaunay(points).simplices:
            if abs(np.linalg.det(points[simplex[1:]] - points[simplex[0]])) > 0.5:
                # The shift in z keeps the crossings off the heights of the cells.
                total += _material_counts(_triangles(points[simplex]), size + 1, math.pi / 1e3)
        expected = np.zeros_like(total)
        expected[:size, :size, :size] = 1
        np.testing.assert_array_equal(total, expected)


def _exact_crossings(triangles: np.ndarray, weights: np.ndarray, cells: int) -> np.ndarray:
    """The crossings per column and height in exact arithmetic, one ray after the other.

    A ray stands a tiny step beside its column, in +x and a much smaller one in +y, so it
    never meets an edge that is not parallel to it.
    """
    step_x, step_y = Fraction(1, 10**60), Fraction(1, 10**200)
    result = np.zeros((cells, cells, cells + 1), dtype=np.int64)
    for triangle, weight in zip(triangles, weights, strict=True):
        corners = [[Fraction(float(value)) for value in corner] for corner in triangle]
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = corners
        area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        if area == 0:
            continue
        for i, j in np.ndindex(cells, cells):
            x, y = i + step_x, j + step_y
            b = ((x - ax) * (cy - ay) - (y - ay) * (cx - ax)) / area
            c = ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / area
            if b < 0 or c < 0 or b + c > 1:
                continue
            # The height on the column itself, where the step no longer matters.
            b = ((i - ax) * (cy - ay) - (j - ay) * (cx - ax)) / area
            c = ((bx - ax) * (j - ay) - (by - ay) * (i - ax)) / area
            height = az + b * (bz - az) + c * (cz - az)
            above = min(max(math.floor(height) + 1, 0), cells)
            result[i, j, above] += int(weight) * (-1 if area > 0 else 1)
    return result


def _single_triangles(kind: str, rng: np.random.Generator) -> np.ndarray:
    """Triangles in voxel units whose edges pass at or near many whole numbers."""
    corners = rng.integers(-1, 7, size=(60, 3, 3)).astype(np.float64)
    corners[:, :, 2] += rng.uniform(0.1, 0.9, size=(60, 1))
    if kind == "tenths":  # lines through whole numbers up to the rounding of the corners
        corners[:, :, :2] = rng.integers(-10, 60, size=(60, 3, 2)) * 0.1
    elif kind == "slivers":  # three corners on such a line, so the area is all rounding
        start, step = rng.integers(0, 5, size=(60, 1, 2)), rng.integers(-3, 4, size=(60, 1, 2))
        along = np.sort(rng.integers(-20, 20, size=(60, 3, 1)), axis=1) * 0.1
        corners[:, :, :2] = start + along * step
    elif kind == "wide":  # the rounding of the edge functions grows with the extent
        corners[:, 0, :2] = rng.integers(0, 5, size=(60, 2))
        far = rng.integers(-3, 4, size=(60, 2)) * rng.uniform(1e5, 1e6, size=(60, 1))
        corners[:, 1, :2] = corners[:, 0, :2] + far
        corners[:, 2, :2] = corners[:, 0, :2] - far * rng.uniform(0.1, 1.0, size=(60, 1))
        corners[::2, 2, 0] += 1e5
    elif kind == "steep":  # the weighted heights overflow float64
        corners[:, :, 2] = rng.choice([-1e308, -3e307, 3e307, 1e308], size=(60, 3))
        corners[:, :, :2] = rng.uniform(-20.0, 26.0, size=(60, 3, 2))
    return corners


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("weighted", [True, False])
@pytest.mark.parametrize("kind", ["whole", "tenths", "slivers", "wide", "steep"])
def test_every_crossing_is_that_of_exact_arithmetic(kind: str, weighted: bool) -> None:
    rng = np.random.default_rng(3)
    for triangle in _single_triangles(kind, rng):
        weights = np.array([rng.choice([-1.0, 1.0])])
        crossings = _z_crossing_counts(
            triangle[None], np.zeros(3), np.ones(3), (6, 6, 6), np.zeros(3),
            weights if weighted else None,
        )  # fmt: skip
        expected = _exact_crossings(triangle[None], weights, 6)
        np.testing.assert_array_equal(crossings, expected if weighted else np.abs(expected))


@pytest.mark.parametrize("noise", [0.0, 1e-16, 1e-15, 1e-9])
def test_every_ray_leaves_a_closed_solid_it_enters(noise: float) -> None:
    # Flat and thin tetrahedra with corners at, or within rounding of, ray positions and of
    # lines through them: above the solid the material count is zero in every column.
    rng = np.random.default_rng(2)
    for _ in range(400):
        corners = rng.integers(0, 6, size=(4, 3)).astype(np.float64)
        corners[3, :2] = corners[0, :2] + rng.random() * (corners[1, :2] - corners[0, :2])
        corners *= 1.0 + noise * rng.integers(-3, 4, size=(4, 3))
        counts = _material_counts(_triangles(corners), 7)
        assert (counts[:, :, -1] == 0).all()
        assert ((counts >= 0).all() and (counts <= 1).all()) or (
            (counts <= 0).all() and (counts >= -1).all()
        )
