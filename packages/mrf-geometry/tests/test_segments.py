"""Crossings of line segments with the triangles of a surface mesh."""

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import segments
from mrfoundry.geometry.segments import TriangleGrid
from mrfoundry.geometry.t0 import cube, sphere

TRIANGLE = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]])


def test_a_segment_crosses_a_triangle_at_its_position() -> None:
    starts = np.array([[0.2, 0.2, 1.0], [0.2, 0.2, 1.0], [0.9, 0.9, 1.0], [0.2, 0.2, 3.0]])
    ends = np.array([[0.2, 0.2, -3.0], [0.2, 0.2, 0.5], [0.9, 0.9, -1.0], [0.2, 0.2, 0.0]])
    segment, triangle, position = TriangleGrid(TRIANGLE).crossings(starts, ends)
    # The second one ends above the triangle, the third passes beside it, the last ends on it.
    assert segment.tolist() == [0, 3]
    assert triangle.tolist() == [0, 0]
    np.testing.assert_allclose(position, [0.25, 1.0])


def test_a_segment_in_the_plane_and_a_triangle_without_area_do_not_cross() -> None:
    flat = np.concatenate([TRIANGLE, np.zeros((1, 3, 3))])
    segment, _, _ = TriangleGrid(flat).crossings(
        np.array([[-1.0, 0.2, 0.0]]), np.array([[2.0, 0.2, 0]])
    )
    assert len(segment) == 0


def test_nothing_crosses_nothing() -> None:
    none = np.empty((0, 3))
    one = np.zeros((1, 3))
    empty = TriangleGrid(np.empty((0, 3, 3)))
    assert [len(part) for part in empty.crossings(one, one + 1.0)] == [0, 0, 0]
    assert [len(part) for part in TriangleGrid(TRIANGLE).crossings(none, none)] == [0, 0, 0]


def test_lines_from_the_center_leave_a_cube_once_whatever_their_direction() -> None:
    # Seeded random lines, and lines through the edges and corners shared by triangles.
    mesh = cube(0.1).mesh
    triangles = mesh.triangles_m
    center = mesh.bounds_m.mean(axis=0)
    rng = np.random.default_rng(2247)
    directions = np.concatenate([rng.normal(size=(500, 3)), mesh.vertices_m - center, np.eye(3)])
    directions /= np.abs(directions).max(axis=1)[:, None]
    starts = np.repeat(center[None], len(directions), axis=0)
    segment, triangle, position = TriangleGrid(triangles).crossings(
        starts, starts + 0.1 * directions
    )
    assert np.unique(segment).tolist() == list(range(len(directions)))
    assert np.array_equal(segment, np.sort(segment))
    # Half an edge of the cube along the longest component of the direction.
    np.testing.assert_allclose(position, 0.5, rtol=1e-12)
    assert np.all(np.bincount(segment)[:500] == 1)
    assert set(triangle.tolist()) == set(range(len(triangles)))


def test_coordinates_that_are_not_finite_are_refused() -> None:
    with pytest.raises(ValueError, match="finite"):
        TriangleGrid(TRIANGLE).crossings(np.array([[np.nan, 0.0, 0.0]]), np.zeros((1, 3)))
    with pytest.raises(ValueError, match="finite"):
        TriangleGrid(np.full((1, 3, 3), np.inf))


def _needles() -> NDArray[np.float64]:
    """Long thin triangles in all directions, next to small ones: a grid with cells of one
    size suits neither."""
    rng = np.random.default_rng(2247)
    corner = rng.uniform(-0.05, 0.05, size=(400, 3))
    along, across = rng.normal(size=(2, 400, 3))
    along *= np.where(np.arange(400) % 2, 0.05, 0.002)[:, None]
    return np.stack([corner, corner + along, corner + 0.002 * across], axis=1)


@pytest.mark.parametrize(
    "triangles",
    [
        cube(0.1).mesh.triangles_m,
        sphere(0.05).mesh.triangles_m,
        _needles(),
        # A flat sheet, in a grid with cells along two axes only.
        cube(0.1).mesh.triangles_m * [1.0, 1.0, 0.0],
    ],
    ids=["cube", "sphere", "needles", "flat"],
)
def test_the_crossings_are_those_of_every_pair(triangles: NDArray[np.float64]) -> None:
    rng = np.random.default_rng(2247)
    starts, ends = rng.uniform(-0.08, 0.13, size=(2, 300, 3))
    # Some along an axis, and some that run in the planes between the cells.
    ends[:60, :2] = starts[:60, :2]
    starts[60:90] = triangles[rng.integers(len(triangles), size=30), 0]
    ends[60:90, 1:] = starts[60:90, 1:]
    segment, triangle, position = TriangleGrid(triangles).crossings(starts, ends)
    expected = []
    for one in range(len(starts)):
        every = np.full(len(triangles), one)
        hit, at = segments._positions(triangles, starts[every], ends[every])
        order = np.lexsort((hit, at))
        expected += list(zip([one] * len(hit), hit[order], at[order], strict=True))
    assert len(expected) > 30
    assert list(zip(segment, triangle, position, strict=True)) == expected
