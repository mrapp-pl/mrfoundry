"""Crossings of line segments with the triangles of a surface mesh."""

import numpy as np
import pytest

from mrfoundry.geometry import segments
from mrfoundry.geometry.segments import segment_crossings
from mrfoundry.geometry.t0 import cube, sphere

TRIANGLE = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]])


def test_a_segment_crosses_a_triangle_at_its_position() -> None:
    starts = np.array([[0.2, 0.2, 1.0], [0.2, 0.2, 1.0], [0.9, 0.9, 1.0], [0.2, 0.2, 3.0]])
    ends = np.array([[0.2, 0.2, -3.0], [0.2, 0.2, 0.5], [0.9, 0.9, -1.0], [0.2, 0.2, 0.0]])
    segment, triangle, position = segment_crossings(TRIANGLE, starts, ends)
    # The second one ends above the triangle, the third passes beside it, the last ends on it.
    assert segment.tolist() == [0, 3]
    assert triangle.tolist() == [0, 0]
    np.testing.assert_allclose(position, [0.25, 1.0])


def test_a_segment_in_the_plane_and_a_triangle_without_area_do_not_cross() -> None:
    flat = np.concatenate([TRIANGLE, np.zeros((1, 3, 3))])
    segment, _, _ = segment_crossings(flat, np.array([[-1.0, 0.2, 0.0]]), np.array([[2.0, 0.2, 0]]))
    assert len(segment) == 0


def test_nothing_crosses_nothing() -> None:
    none = np.empty((0, 3))
    assert [len(part) for part in segment_crossings(TRIANGLE, none, none)] == [0, 0, 0]


def test_lines_from_the_center_leave_a_cube_once_whatever_their_direction() -> None:
    # Seeded random lines, and lines through the edges and corners shared by triangles.
    mesh = cube(0.1).mesh
    triangles = mesh.triangles_m
    center = mesh.bounds_m.mean(axis=0)
    rng = np.random.default_rng(2247)
    directions = np.concatenate([rng.normal(size=(500, 3)), mesh.vertices_m - center, np.eye(3)])
    directions /= np.abs(directions).max(axis=1)[:, None]
    starts = np.repeat(center[None], len(directions), axis=0)
    segment, triangle, position = segment_crossings(triangles, starts, starts + 0.1 * directions)
    assert np.unique(segment).tolist() == list(range(len(directions)))
    assert np.array_equal(segment, np.sort(segment))
    # Half an edge of the cube along the longest component of the direction.
    np.testing.assert_allclose(position, 0.5, rtol=1e-12)
    assert np.all(np.bincount(segment)[:500] == 1)
    assert set(triangle.tolist()) == set(range(len(triangles)))


def test_coordinates_that_are_not_finite_are_refused() -> None:
    with pytest.raises(ValueError, match="finite"):
        segment_crossings(TRIANGLE, np.array([[np.nan, 0.0, 0.0]]), np.zeros((1, 3)))


def test_the_broad_phase_does_not_change_the_crossings(monkeypatch: pytest.MonkeyPatch) -> None:
    triangles = sphere(0.05).mesh.triangles_m
    rng = np.random.default_rng(2247)
    starts, ends = rng.uniform(-0.08, 0.08, size=(2, 300, 3))
    direct = segment_crossings(triangles, starts, ends)
    monkeypatch.setattr(segments, "_MAX_DIRECT_PAIRS", 0)
    on_grid = segment_crossings(triangles, starts, ends)
    assert len(direct[0]) > 100
    for one, other in zip(direct, on_grid, strict=True):
        assert np.array_equal(one, other)
