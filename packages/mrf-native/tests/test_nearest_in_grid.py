"""Tests of ``TriangleBvh.nearest_in_grid``: the bits of ``TriangleBvh.nearest`` on a grid."""

import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import TriangleBvh

THREADS = [1, 2, 5]


def check(
    vertices_m: NDArray[np.float64],
    faces: NDArray[np.int64],
    mask: NDArray[np.bool_],
    axes_m: list[NDArray[np.float64]],
) -> None:
    """Compare every cell with the query of single points."""
    bvh = TriangleBvh(vertices_m, faces)
    points = np.stack(np.meshgrid(*axes_m, indexing="ij"), axis=-1)[mask]
    away_m, nearest = bvh.nearest(points)
    expected_m = np.zeros(mask.shape, dtype=np.float32)
    expected = np.full(mask.shape, -1, dtype=np.int32)
    expected_m[mask], expected[mask] = away_m.astype(np.float32), nearest
    for threads in THREADS:
        distance_m, triangle = bvh.nearest_in_grid(mask, *axes_m, threads=threads)
        assert distance_m.dtype == np.float32
        assert triangle.dtype == np.int32
        np.testing.assert_array_equal(distance_m, expected_m.reshape(-1))
        np.testing.assert_array_equal(triangle, expected.reshape(-1))


def ball(rings: int) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """A closed surface close to a sphere of radius 1 around the origin."""
    turn, rise = np.meshgrid(np.arange(2 * rings), np.arange(rings + 1), indexing="ij")
    angle, height = turn * math.pi / rings, rise * math.pi / rings
    vertices = np.stack(
        [np.sin(height) * np.cos(angle), np.sin(height) * np.sin(angle), np.cos(height)], axis=-1
    ).reshape(-1, 3)
    index = turn * (rings + 1) + rise
    following = np.roll(index, -1, axis=0)
    a, b = index[:, :-1].ravel(), index[:, 1:].ravel()
    c, d = following[:, :-1].ravel(), following[:, 1:].ravel()
    faces = np.vstack([np.stack([a, b, c], axis=1), np.stack([b, d, c], axis=1)])
    return vertices, faces.astype(np.int64)


@pytest.mark.parametrize("triangles", [1, 5, 60, 900])
@pytest.mark.parametrize("shape", [(1, 1, 1), (3, 17, 9), (20, 8, 25)])
def test_any_triangles_give_the_same_bits(triangles: int, shape: tuple[int, int, int]) -> None:
    rng = np.random.default_rng(triangles)
    for size in (0.02, 0.3, 2.0):
        corners = rng.random((triangles, 1, 3)) + size * (rng.random((triangles, 3, 3)) - 0.5)
        # Some without an area, some twice: a tie goes to the lower row.
        corners[::7, 2] = corners[::7, 1]
        corners[::5] = corners[0]
        axes = [np.sort(rng.random(n) * 1.4 - 0.2) for n in shape]
        check(
            corners.reshape(-1, 3),
            np.arange(3 * triangles).reshape(-1, 3),
            rng.random(shape) < 0.8,
            axes,
        )


@pytest.mark.parametrize("rings", [4, 24])
def test_ties_and_the_center_of_a_ball_give_the_same_bits(rings: int) -> None:
    # From the middle all triangles are about as far away, more than a list of a tile holds.
    axis_m = (np.arange(25) - 12) / 12.5
    mask = np.ones((25, 25, 25), dtype=bool)
    check(*ball(rings), mask, [axis_m] * 3)


def test_centers_on_the_faces_and_edges_of_a_cube_give_the_same_bits() -> None:
    corners = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], dtype=float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces = np.array([[q[0], q[i], q[i + 1]] for q in quads for i in (1, 2)])
    for shift in (0.0, 1e3):  # far from the origin the coordinates have few digits left
        axis_m = np.arange(-2, 19) / 16 + shift
        check(corners + shift, faces, np.ones((21, 21, 21), dtype=bool), [axis_m] * 3)


def test_ties_that_only_rounding_tells_apart_give_the_same_bits() -> None:
    # Four triangles in one plane around a common corner, and voxels in line with it: the bound of
    # each triangle at the center of the tile is then as large as it can be.
    for seed in range(600):
        rng = np.random.default_rng(seed)
        away, step = rng.random() * rng.choice([1.0, 10.0, 100.0]), 0.1 * rng.random()
        offset = rng.random(3) * rng.choice([0.0, 1.0, 50.0])
        around = [[away, 0, 0], [away, 1, 0], [away, 0, 1], [away, -1, 0], [away, 0, -1]]
        vertices = np.array(around) + offset
        faces = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 1]])[rng.permutation(4)]
        axes = [offset[0] + np.arange(9) * step * rng.random()]
        axes += [offset[axis] + (np.arange(3) - 1) * 0.1 * rng.random() for axis in (1, 2)]
        turn = rng.permutation(3)
        axes = [axes[axis] for axis in turn]
        mask = np.ones([len(axis) for axis in axes], dtype=bool)
        check(vertices[:, turn], faces, mask, axes)


def test_centers_that_rounding_makes_equal_give_the_same_bits() -> None:
    corners = np.array([[0, 0, 0], [40, 0, 0], [0, 40, 0], [0, 0, 40]], dtype=float) + 1e17
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    axis_m = 1e17 + np.arange(40.0)
    assert np.any(np.diff(axis_m) == 0.0)
    check(corners, faces, np.ones((40, 40, 40), dtype=bool), [axis_m] * 3)


def test_the_least_distance_holds_inside_the_mask_only() -> None:
    bvh = TriangleBvh(np.eye(3), np.array([[0, 1, 2]]))
    mask = np.array([[[True, False]]])
    axis = np.array([0.0])
    distance_m, triangle = bvh.nearest_in_grid(mask, axis, axis, np.array([1.0, 2.0]), least_m=0.5)
    assert distance_m.tolist() == [0.5, 0.0]
    assert triangle.tolist() == [0, -1]


@pytest.mark.parametrize(
    ("change", "error", "message"),
    [
        ({"mask": np.ones((2, 2, 3), dtype=bool)}, ValueError, "mask"),
        ({"mask": np.ones((2, 2, 2))}, TypeError, "mask"),
        ({"mask": np.ones((2, 2, 4), dtype=bool)[:, :, ::2]}, ValueError, "mask"),
        ({"y_m": np.array([1.0, 0.0])}, ValueError, "decrease"),
        ({"z_m": np.array([0.0, math.nan])}, ValueError, "finite"),
        ({"z_m": np.array([0.0, 1e80])}, ValueError, "2\\^240"),
        ({"z_m": np.array([0.0, 1.0], dtype=np.float32)}, TypeError, "z_m"),
        ({"least_m": -1.0}, ValueError, "least_m"),
        ({"least_m": 1e39}, ValueError, "least_m"),
        ({"least_m": math.nan}, ValueError, "least_m"),
        ({"threads": 0}, ValueError, "threads"),
    ],
)
def test_bad_arguments_are_refused(
    change: dict[str, Any], error: type[Exception], message: str
) -> None:
    bvh = TriangleBvh(np.eye(3), np.array([[0, 1, 2]]))
    axis = np.array([0.0, 1.0])
    arguments: dict[str, Any] = {
        "mask": np.ones((2, 2, 2), dtype=bool),
        "x_m": axis,
        "y_m": axis,
        "z_m": axis,
    }
    call: Callable[..., Any] = bvh.nearest_in_grid
    with pytest.raises(error, match=message):
        call(**(arguments | change))
