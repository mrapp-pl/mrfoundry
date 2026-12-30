"""Tests of the exact nearest-triangle query (mrfoundry.native.TriangleBvh).

Three references, none of which uses the tree:

* :func:`exact_distance`: one point and one triangle in rational arithmetic, without any
  rounding. It checks the distance formula, also on triangles where floating point is hard.
* :func:`brute_force`: the smallest distance over all triangles in NumPy (float64), for meshes.
* :func:`single_triangle_distances`: the distances that the compiled code itself gives for each
  triangle alone (a tree of one triangle prunes nothing). The nearest triangle and the ties of a
  whole mesh must match them bit by bit.
"""

from __future__ import annotations

import decimal
import itertools
import math
import subprocess
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import TriangleBvh

Floats = NDArray[np.float64]
Ints = NDArray[np.int32]

EPS = float(np.finfo(np.float64).eps)

DISTANCE_TOL_EPS = 8.0
"""Allowed error of one distance, in float64 epsilons times (distance + longest edge). The
formula adds up a handful of roundings of that size (raw_distance_sq in triangle_bvh.cpp). The
largest error seen in these tests is about 1."""

BRUTE_FORCE_TOL_EPS = 64.0
"""Allowed difference to the NumPy reference, in float64 epsilons times the size of the scene:
the reference has rounding errors of its own."""


# ---------------------------------------------------------------------------
# References
# ---------------------------------------------------------------------------


def _exact_dot(u: list[Fraction], v: list[Fraction]) -> Fraction:
    return sum((x * y for x, y in zip(u, v, strict=True)), Fraction(0))


def _exact_minus(u: list[Fraction], v: list[Fraction]) -> list[Fraction]:
    return [x - y for x, y in zip(u, v, strict=True)]


def exact_distance(point: Floats, triangle: Floats) -> float:
    """Distance from a point to a triangle, rounded once at the end."""
    p = [Fraction(float(x)) for x in point]
    corners = [[Fraction(float(x)) for x in corner] for corner in triangle]
    candidates = []
    for corner in corners:
        offset = _exact_minus(p, corner)
        candidates.append(_exact_dot(offset, offset))
    for start, end in itertools.combinations(corners, 2):
        edge, offset = _exact_minus(end, start), _exact_minus(p, start)
        length_sq = _exact_dot(edge, edge)
        if length_sq > 0 and 0 < (along := _exact_dot(offset, edge)) < length_sq:
            candidates.append(_exact_dot(offset, offset) - along * along / length_sq)
    # The foot of the perpendicular on the plane: a + v * ab + w * ac, by Cramer's rule.
    ab, ac = _exact_minus(corners[1], corners[0]), _exact_minus(corners[2], corners[0])
    ap = _exact_minus(p, corners[0])
    bb, bc, cc = _exact_dot(ab, ab), _exact_dot(ab, ac), _exact_dot(ac, ac)
    pb, pc = _exact_dot(ap, ab), _exact_dot(ap, ac)
    determinant = bb * cc - bc * bc
    if determinant > 0:
        v = (cc * pb - bc * pc) / determinant
        w = (bb * pc - bc * pb) / determinant
        if v >= 0 and w >= 0 and v + w <= 1:
            candidates.append(_exact_dot(ap, ap) - v * pb - w * pc)
    squared = min(candidates)
    with decimal.localcontext(prec=60):
        return float((decimal.Decimal(squared.numerator) / squared.denominator).sqrt())


def brute_force(points: Floats, triangles: Floats) -> Floats:
    """Distance from every point to the nearest of the triangles, over all pairs."""
    result = np.empty(len(points))
    for start in range(0, len(points), 256):
        p = points[start : start + 256, None, :]
        squared = np.full((p.shape[0], len(triangles)), np.inf)
        for i, j in ((0, 1), (1, 2), (2, 0)):
            origin, edge = triangles[:, i], triangles[:, j] - triangles[:, i]
            length_sq = (edge**2).sum(axis=1)
            along = ((p - origin) * edge).sum(axis=2) / np.where(length_sq > 0.0, length_sq, 1.0)
            rest = p - origin - np.clip(along, 0.0, 1.0)[..., None] * edge
            squared = np.minimum(squared, (rest**2).sum(axis=2))
        normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        normal_sq = (normal**2).sum(axis=1)
        inside = np.broadcast_to(normal_sq > 0.0, squared.shape).copy()
        for i, j in ((0, 1), (1, 2), (2, 0)):
            edge = triangles[:, j] - triangles[:, i]
            inside &= (np.cross(edge, p - triangles[:, i]) * normal).sum(axis=2) >= 0.0
        height = ((p - triangles[:, 0]) * normal).sum(axis=2)
        plane = height**2 / np.where(normal_sq > 0.0, normal_sq, 1.0)
        squared = np.where(inside, np.minimum(squared, plane), squared)
        result[start : start + 256] = np.sqrt(squared.min(axis=1))
    return result


def single_triangle_distances(points: Floats, vertices: Floats, faces: Ints) -> Floats:
    """The compiled distance of every point to every triangle, shape ``(points, triangles)``."""
    return np.column_stack(
        [TriangleBvh(vertices, faces[i : i + 1]).nearest(points)[0] for i in range(len(faces))]
    )


# ---------------------------------------------------------------------------
# Meshes and points
# ---------------------------------------------------------------------------


def soup(triangles: Floats) -> tuple[Floats, Ints]:
    """Vertices and faces of separate triangles, given with shape ``(t, 3, 3)``."""
    return triangles.reshape(-1, 3), np.arange(3 * len(triangles), dtype=np.int32).reshape(-1, 3)


def box_mesh(lo: tuple[float, ...], hi: tuple[float, ...]) -> tuple[Floats, Ints]:
    """An axis-aligned box as 12 triangles."""
    vertices = np.array(list(itertools.product(*zip(lo, hi, strict=True))))
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces = [f for a, b, c, d in quads for f in ((a, b, c), (a, c, d))]
    return vertices, np.array(faces, dtype=np.int32)


def sphere_mesh(radius: float, rings: int, sectors: int) -> tuple[Floats, Ints]:
    """A sphere around the origin; the triangles next to the poles have no area."""
    polar, azimuth = np.meshgrid(
        np.linspace(0.0, np.pi, rings + 1),
        np.linspace(0.0, 2.0 * np.pi, sectors, endpoint=False),
        indexing="ij",
    )
    vertices = radius * np.stack(
        [np.sin(polar) * np.cos(azimuth), np.sin(polar) * np.sin(azimuth), np.cos(polar)], axis=-1
    )
    faces = []
    for i, j in itertools.product(range(rings), range(sectors)):
        a, b = i * sectors + j, i * sectors + (j + 1) % sectors
        faces += [(a, a + sectors, b), (b, a + sectors, b + sectors)]
    return vertices.reshape(-1, 3), np.array(faces, dtype=np.int32)


def random_soup(rng: np.random.Generator, count: int, size: float) -> tuple[Floats, Ints]:
    centers = rng.uniform(-0.1, 0.1, (count, 1, 3))
    return soup(centers + rng.uniform(-size, size, (count, 3, 3)))


def sliver_soup(rng: np.random.Generator, count: int) -> tuple[Floats, Ints]:
    """Long triangles whose third vertex is 1e-18 to 1e-3 m away from the opposite edge."""
    a, b = rng.uniform(-0.1, 0.1, (2, count, 3))
    foot = a + rng.uniform(-0.2, 1.2, (count, 1)) * (b - a)
    offset = rng.normal(size=(count, 3)) * 10.0 ** rng.uniform(-18.0, -3.0, (count, 1))
    return soup(np.stack([a, b, foot + offset], axis=1))


def points_on(rng: np.random.Generator, vertices: Floats, faces: Ints) -> Floats:
    """The vertices, points on edges and points on the faces of a mesh (up to rounding)."""
    triangles = vertices[faces]
    along = rng.uniform(0.0, 1.0, (len(faces), 1))
    weights = rng.dirichlet([1.0, 1.0, 1.0], len(faces))
    return np.concatenate(
        [
            vertices,
            0.5 * (triangles[:, 0] + triangles[:, 1]),
            triangles[:, 1] + along * (triangles[:, 2] - triangles[:, 1]),
            np.einsum("tc,tcx->tx", weights, triangles),
        ]
    )


def oblique_plane(rows: int) -> tuple[Floats, Ints]:
    """A flat square of triangles that is oblique to all axes."""
    steps = np.linspace(-0.05, 0.05, rows + 1)
    x, y = np.meshgrid(steps, steps, indexing="ij")
    along_x, along_y = np.array([0.8, 0.36, 0.48]), np.array([-0.6, 0.48, 0.64])
    vertices = x.reshape(-1, 1) * along_x + y.reshape(-1, 1) * along_y
    corner = (np.arange(rows)[:, None] * (rows + 1) + np.arange(rows)).reshape(-1)
    right, below = corner + 1, corner + rows + 1
    faces = np.stack([corner, below, right, right, below, below + 1], axis=1).reshape(-1, 3)
    return vertices, faces.astype(np.int32)


def turned_at_random(rng: np.random.Generator, faces: Ints) -> Ints:
    """The same triangles, about half of them with the opposite normal."""
    return np.where(rng.random((len(faces), 1)) < 0.5, faces, faces[:, ::-1])


def meshes() -> dict[str, tuple[Floats, Ints]]:
    rng = np.random.default_rng(1067)
    plate = box_mesh((-0.1, -0.1, 0.0), (0.1, 0.1, 1e-6))
    sphere = sphere_mesh(0.05, 12, 16)
    return {
        "one_triangle": random_soup(rng, 1, 0.1),
        "small_triangles": random_soup(rng, 300, 0.01),
        "large_triangles": random_soup(rng, 200, 0.2),
        "slivers": sliver_soup(rng, 200),
        "box": box_mesh((-0.03, -0.02, 0.0), (0.05, 0.02, 0.04)),
        "thin_plate": plate,
        "sphere": sphere,
        "far_from_the_origin": (sphere[0] + np.array([1e3, -2e3, 5e2]), sphere[1]),
        # The mean normal of a group of triangles then says little or nothing.
        "turned_at_random": (sphere[0], turned_at_random(rng, sphere[1])),
        "oblique_plane": oblique_plane(12),
        # Every triangle several times, so that every nearest triangle has a tie.
        "repeated": (sphere[0], np.repeat(sphere[1], 3, axis=0)),
        # No two centers differ, so the split along the centers has nothing to go by.
        "same_center": (sphere[0], np.repeat(sphere[1][40:41], 100, axis=0)),
    }


MESHES = meshes()


def query_points(name: str) -> Floats:
    vertices, faces = MESHES[name]
    rng = np.random.default_rng(len(name))
    lo, hi = vertices.min(axis=0), vertices.max(axis=0)
    margin = 0.3 * float((hi - lo).max())
    around = rng.uniform(lo - margin, hi + margin, (400, 3))
    far = 0.5 * (lo + hi) + 100.0 * rng.normal(size=(20, 3))
    return np.concatenate([around, far, points_on(rng, vertices, faces), [0.5 * (lo + hi)]])


# ---------------------------------------------------------------------------
# The distance to one triangle
# ---------------------------------------------------------------------------


def _hard_triangles(rng: np.random.Generator) -> Floats:
    regular = rng.uniform(-0.1, 0.1, (60, 3, 3))
    slivers = sliver_soup(rng, 240)[0].reshape(-1, 3, 3)
    a, b = rng.uniform(-0.1, 0.1, (2, 20, 3))
    degenerate = [
        np.stack([a, b, 0.5 * (a + b)], axis=1),  # collinear up to rounding
        np.stack([a, b, b], axis=1),
        np.stack([a, a, b], axis=1),
        np.stack([a, a, a], axis=1),
    ]
    needles = np.stack([a, a + 1e-14, b], axis=1)
    shifted = regular[:20] + 1e6
    return np.concatenate([regular, slivers, *degenerate, needles, shifted])


def test_the_distance_to_one_triangle_matches_exact_arithmetic() -> None:
    rng = np.random.default_rng(5)
    worst = 0.0
    for triangle in _hard_triangles(rng):
        vertices, faces = soup(triangle[None])
        on = points_on(rng, vertices, faces)
        longest = max(math.dist(p, q) for p, q in itertools.combinations(triangle, 2))
        size = longest + 1e-3
        points = np.concatenate(
            [
                on,
                on + rng.normal(size=on.shape) * 1e-9 * size,
                on + rng.normal(size=on.shape) * size,
                triangle.mean(axis=0) + rng.normal(size=(2, 3)) * 1e3 * size,
            ]
        )
        distance, index = TriangleBvh(vertices, faces).nearest(points)
        assert np.all(index == 0)
        for point, computed in zip(points, distance, strict=True):
            exact = exact_distance(point, triangle)
            worst = max(worst, abs(float(computed) - exact) / (EPS * (exact + longest) or EPS))
    assert worst <= DISTANCE_TOL_EPS


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((0.25, 0.25, 0.5), 0.5),  # above the face
        ((0.25, 0.25, -0.5), 0.5),  # below it: the distance has no sign
        ((0.5, -0.75, 1.0), 1.25),  # beyond an edge
        ((-3.0, -4.0, 12.0), 13.0),  # beyond a corner
        ((1.0, 1.0, 0.0), math.sqrt(0.5)),  # in the plane, beyond the hypotenuse
        ((0.25, 0.25, 0.0), 0.0),
        ((0.5, 0.5, 0.0), 0.0),
        ((0.0, 1.0, 0.0), 0.0),
    ],
)
def test_closed_form_distances_to_a_right_triangle(
    point: tuple[float, float, float], expected: float
) -> None:
    vertices = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    for order in itertools.permutations(range(3)):
        (distance,), (index,) = TriangleBvh(vertices, np.array([order])).nearest(np.array([point]))
        assert distance == expected
        assert index == 0


def test_the_vertex_order_of_a_face_does_not_change_the_distance() -> None:
    vertices, faces = MESHES["large_triangles"]
    points = query_points("large_triangles")
    expected = TriangleBvh(vertices, faces).nearest(points)
    for order in itertools.permutations(range(3)):
        got = TriangleBvh(vertices, faces[:, order]).nearest(points)
        np.testing.assert_array_equal(got, expected)


# ---------------------------------------------------------------------------
# Whole meshes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", MESHES)
def test_the_distance_matches_brute_force(name: str) -> None:
    vertices, faces = MESHES[name]
    points = query_points(name)
    distance, _ = TriangleBvh(vertices, faces).nearest(points)
    scene = float(np.ptp(np.concatenate([vertices, points]), axis=0).max())
    # The reference measures from one vertex of a sliver and has no accuracy across it.
    triangles = vertices[faces]
    expected = brute_force(points, triangles)
    if name == "slivers":
        expected = np.array([min(exact_distance(p, t) for t in triangles) for p in points[::40]])
        distance = distance[::40]
    np.testing.assert_allclose(distance, expected, rtol=0.0, atol=BRUTE_FORCE_TOL_EPS * EPS * scene)


@pytest.mark.parametrize("name", MESHES)
def test_the_triangle_is_the_lowest_one_at_the_smallest_computed_distance(name: str) -> None:
    vertices, faces = MESHES[name]
    points = query_points(name)
    alone = single_triangle_distances(points, vertices, faces)
    distance, triangle = TriangleBvh(vertices, faces).nearest(points)
    # Exact comparisons: a pruned node may not cost a single bit. argmin takes the first one.
    np.testing.assert_array_equal(distance, alone.min(axis=1))
    np.testing.assert_array_equal(triangle, alone.argmin(axis=1))


@pytest.mark.parametrize("name", ["sphere", "repeated", "slivers", "large_triangles"])
def test_the_result_does_not_depend_on_the_layout_of_the_tree(name: str) -> None:
    """The same triangles in another order give another tree, but the same distances and ties."""
    vertices, faces = MESHES[name]
    points = query_points(name)
    distance, _ = TriangleBvh(vertices, faces).nearest(points)
    alone = single_triangle_distances(points, vertices, faces)
    rng = np.random.default_rng(3)
    for _ in range(5):
        order = rng.permutation(len(faces))
        shuffled, triangle = TriangleBvh(vertices, faces[order]).nearest(points)
        np.testing.assert_array_equal(shuffled, distance)
        np.testing.assert_array_equal(triangle, alone[:, order].argmin(axis=1))


def test_the_order_of_the_points_does_not_change_the_result() -> None:
    """The previous point gives the first bound of a query; it must not show in the result."""
    vertices, faces = MESHES["repeated"]
    points = query_points("repeated")
    bvh = TriangleBvh(vertices, faces)
    distance, triangle = bvh.nearest(points)
    order = np.random.default_rng(4).permutation(len(points))
    np.testing.assert_array_equal(bvh.nearest(points[order]), (distance[order], triangle[order]))


@pytest.mark.parametrize("offset_m", [0.0, 1e3, 1e6])
def test_ties_above_a_plane_are_not_lost(offset_m: float) -> None:
    """Above a vertex of a flat mesh up to six triangles tie, in several nodes of the tree, and
    all nodes are as far away as the nearest triangle, up to rounding."""
    vertices, faces = oblique_plane(12)
    vertices = vertices + offset_m * np.array([1.0, -0.7, 0.3])
    normal = np.array([0.0, -0.8, 0.6])
    points = np.concatenate([vertices + height * normal for height in (-0.3, 0.001, 0.02, 5.0)])
    alone = single_triangle_distances(points, vertices, faces)
    distance, triangle = TriangleBvh(vertices, faces).nearest(points)
    assert np.count_nonzero(np.sum(alone == alone.min(axis=1)[:, None], axis=1) > 1) > 100
    np.testing.assert_array_equal(distance, alone.min(axis=1))
    np.testing.assert_array_equal(triangle, alone.argmin(axis=1))


def test_ties_near_the_origin_are_not_lost_when_the_triangles_are_large() -> None:
    """The rounding of a slab grows with the mesh, not only with the coordinates of the point."""
    rng = np.random.default_rng(1072)
    steps = np.linspace(-1.0, 1.0, 7)
    corners = np.stack(np.meshgrid(steps, steps, [0.0], indexing="ij"), axis=-1).reshape(-1, 3)
    _, faces = oblique_plane(6)
    for _ in range(40):
        axes = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        vertices = corners @ axes.T
        points = np.logspace(-12.0, -4.0, 25)[:, None] * axes[:, 2]
        alone = single_triangle_distances(points, vertices, faces)
        distance, triangle = TriangleBvh(vertices, faces).nearest(points)
        np.testing.assert_array_equal(distance, alone.min(axis=1))
        np.testing.assert_array_equal(triangle, alone.argmin(axis=1))


def test_ties_go_to_the_lowest_triangle() -> None:
    vertices, faces = box_mesh((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))
    bvh = TriangleBvh(vertices, faces)
    # The center is equally far from all six sides, and lies over the diagonal of each.
    # A corner belongs to several triangles, at distance 0.
    distance, triangle = bvh.nearest(np.concatenate([[[0.0, 0.0, 0.0]], vertices]))
    np.testing.assert_array_equal(distance, [1.0] + [0.0] * 8)
    first = [0] + [int(np.argmax(np.any(faces == corner, axis=1))) for corner in range(8)]
    np.testing.assert_array_equal(triangle, first)
    # On a shared edge the two triangles tie as well, whichever comes first.
    pair = np.array([[0, 1, 2], [2, 1, 3]], dtype=np.int32)
    corners = np.array([[0.1, 0.2, 0.3], [0.7, 0.1, 0.4], [0.2, 0.9, 0.8], [0.9, 0.8, 0.1]])
    along = np.linspace(0.05, 0.95, 50)[:, None]
    ridge = corners[1] + along * (corners[2] - corners[1])
    outside = ridge + 5.0 * (corners[1:3].mean(axis=0) - corners[[0, 3]].mean(axis=0))
    for faces in (pair, pair[::-1].copy()):
        tied = single_triangle_distances(outside, corners, faces)
        assert np.count_nonzero(tied[:, 0] == tied[:, 1]) == len(outside)
        np.testing.assert_array_equal(TriangleBvh(corners, faces).nearest(outside)[1], 0)


@pytest.mark.parametrize("threads", [2, 3, 8, 1024])
def test_the_number_of_threads_does_not_change_the_result(threads: int) -> None:
    vertices, faces = MESHES["repeated"]
    lo, hi = vertices.min(axis=0), vertices.max(axis=0)
    # Several blocks of points, the last one not full.
    points = np.random.default_rng(6).uniform(lo, hi, (20_001, 3))
    bvh = TriangleBvh(vertices, faces)
    np.testing.assert_array_equal(bvh.nearest(points, threads=threads), bvh.nearest(points))


def test_many_equal_triangles_build_a_balanced_tree() -> None:
    """Equal centers must not make the tree deep: a deep one would be slow, or overflow."""
    count = 200_000
    vertices = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [5.0, 5.0, 5.0]])
    faces = np.tile(np.array([[0, 1, 2]], dtype=np.int32), (count, 1))
    faces[-1] = 3
    bvh = TriangleBvh(vertices, faces)
    assert bvh.triangle_count == count
    distance, triangle = bvh.nearest(np.array([[0.2, 0.2, 3.0], [5.0, 5.0, 6.0]]))
    np.testing.assert_array_equal(distance, [3.0, 1.0])
    np.testing.assert_array_equal(triangle, [0, count - 1])


# ---------------------------------------------------------------------------
# Degenerate triangles, large and small coordinates
# ---------------------------------------------------------------------------


def test_degenerate_triangles_count_as_segments_and_points() -> None:
    vertices = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 0.0, 0.0], [9.0, 0.0, 0.0]])
    points = np.array([[1.0, 3.0, 4.0], [-3.0, 0.0, 4.0], [5.0, 4.0, 0.0]])
    for face in ([0, 1, 2], [2, 0, 1], [0, 1, 1], [0, 0, 1]):  # all of them the segment 0-1
        distance, _ = TriangleBvh(vertices, np.array([face])).nearest(points)
        np.testing.assert_array_equal(distance, [5.0, 5.0, 5.0])
    distance, _ = TriangleBvh(vertices, np.array([[3, 3, 3]])).nearest(points)
    np.testing.assert_allclose(distance, np.linalg.norm(points - vertices[3], axis=1), rtol=1e-15)
    # Next to proper triangles they neither hide them nor get lost.
    distance, triangle = TriangleBvh(vertices, np.array([[3, 3, 3], [0, 1, 1]])).nearest(points)
    np.testing.assert_array_equal(distance, [5.0, 5.0, np.sqrt(25.0)])
    np.testing.assert_array_equal(triangle, [1, 1, 1])


@pytest.mark.parametrize("exponent", [-230, -100, 100, 230])
def test_scaling_by_a_power_of_two_scales_the_distances(exponent: int) -> None:
    """Such a scaling is exact, so nothing but an overflow or underflow can change a digit."""
    vertices, faces = MESHES["small_triangles"]
    points = query_points("small_triangles")
    factor = 2.0**exponent
    distance, triangle = TriangleBvh(vertices, faces).nearest(points)
    scaled, scaled_triangle = TriangleBvh(vertices * factor, faces).nearest(points * factor)
    np.testing.assert_array_equal(scaled, distance * factor)
    np.testing.assert_array_equal(scaled_triangle, triangle)


def test_a_mesh_at_the_origin_only_and_a_far_point() -> None:
    bvh = TriangleBvh(np.zeros((1, 3)), np.zeros((1, 3), dtype=np.int32))
    far = 2.0**240
    distance, triangle = bvh.nearest(np.array([[0.0, 0.0, 0.0], [0.0, -far, 0.0]]))
    np.testing.assert_array_equal(distance, [0.0, far])
    np.testing.assert_array_equal(triangle, [0, 0])


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

VERTICES = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
FACES = np.array([[0, 1, 2]], dtype=np.int32)
POINTS = np.array([[0.2, 0.3, 0.7], [0.0, 0.0, 2.0], [0.3, 0.1, -4.0]])


def _with(array: Floats, row: int, value: float) -> Floats:
    changed = array.copy()
    changed[row, 1] = value
    return changed


@pytest.mark.parametrize(
    ("vertices", "faces", "message"),
    [
        (VERTICES, FACES[:0], "faces must have at least one row"),
        (VERTICES[:0], FACES, "faces row 0 has the index 0, but there are 0 vertices"),
        (VERTICES, np.array([[0, 1, 2], [0, 1, 3]]), "faces row 1 has the index 3"),
        (VERTICES, np.array([[0, -1, 2]]), "faces row 0 has the index -1"),
        (VERTICES, np.array([[0, 1, 2**32]]), "faces row 0 has the index 4294967296"),
        (VERTICES[:, :2], FACES, r"vertices_m must have the shape \(n, 3\), got \(3, 2\)"),
        (VERTICES[0], FACES, r"vertices_m must have the shape \(n, 3\), got \(3,\)"),
        (VERTICES, FACES[0], r"faces must have the shape \(n, 3\), got \(3,\)"),
        (VERTICES, FACES[None], r"faces must have the shape \(n, 3\), got \(1, 1, 3\)"),
        (_with(VERTICES, 2, math.nan), FACES, "vertices_m row 2 is not finite"),
        (_with(VERTICES, 1, -math.inf), FACES, "vertices_m row 1 is not finite"),
        (_with(VERTICES, 1, 1e80), FACES, "vertices_m row 1 has a coordinate larger than"),
        (VERTICES * 1e-80, FACES, "squared lengths would underflow"),
    ],
)
def test_a_bad_mesh_is_a_value_error(
    vertices: Floats, faces: NDArray[np.int64], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        TriangleBvh(vertices, faces)


@pytest.mark.parametrize(
    ("points", "message"),
    [
        (_with(POINTS, 1, math.nan), "points_m row 1 is not finite"),
        (_with(POINTS, 2, math.inf), "points_m row 2 is not finite"),
        (_with(POINTS, 0, -1e80), "points_m row 0 has a coordinate larger than"),
        (POINTS[0], r"points_m must have the shape \(n, 3\), got \(3,\)"),
        (POINTS.T[:2].T, r"points_m must have the shape \(n, 3\), got \(3, 2\)"),
        (np.array(1.0), r"points_m must have the shape \(n, 3\), got \(\)"),
    ],
)
def test_bad_points_are_a_value_error(points: Floats, message: str) -> None:
    bvh = TriangleBvh(VERTICES, FACES)
    for threads in (1, 4):
        with pytest.raises(ValueError, match=message):
            bvh.nearest(points, threads=threads)


@pytest.mark.parametrize(
    "points",
    [
        POINTS.astype(np.float32),
        POINTS.astype(np.int64),
        POINTS.astype(np.complex128),
        POINTS.astype(object),
        POINTS.astype(np.dtype(np.float64).newbyteorder("S")),
        POINTS.tolist(),
        "points",
        b"points",
        None,
    ],
    ids=lambda value: str(getattr(value, "dtype", type(value).__name__)),
)
def test_another_type_than_float64_is_a_type_error(points: Floats) -> None:
    bvh = TriangleBvh(VERTICES, FACES)
    with pytest.raises(TypeError):
        bvh.nearest(points)
    with pytest.raises(TypeError):
        TriangleBvh(points, FACES)


@pytest.mark.parametrize("dtype", [np.uint32, np.int16, np.float64, np.bool_, object])
def test_faces_of_another_dtype_are_a_type_error(dtype: type) -> None:
    with pytest.raises(TypeError, match="faces must"):
        TriangleBvh(VERTICES, FACES.astype(dtype))


@pytest.mark.parametrize("threads", [0, -1, 1025, 2**40])
def test_a_thread_count_out_of_range_is_a_value_error(threads: int) -> None:
    with pytest.raises(ValueError, match="threads must be from 1 to 1024"):
        TriangleBvh(VERTICES, FACES).nearest(POINTS, threads=threads)


def test_a_thread_count_that_is_not_an_int_is_a_type_error() -> None:
    with pytest.raises(TypeError):
        TriangleBvh(VERTICES, FACES).nearest(POINTS, threads=2.0)  # type: ignore[arg-type]


def test_no_points_give_empty_arrays() -> None:
    distance, triangle = TriangleBvh(VERTICES, FACES).nearest(np.empty((0, 3)), threads=4)
    assert distance.shape == triangle.shape == (0,)
    assert distance.dtype == np.float64
    assert triangle.dtype == np.int32


def test_any_memory_layout_of_the_arguments_is_read_right() -> None:
    expected = TriangleBvh(VERTICES, FACES).nearest(POINTS)
    np.testing.assert_array_equal(expected[0], [0.7, 2.0, 4.0])

    frozen = POINTS.copy()
    frozen.flags.writeable = False
    wide = np.full((6, 7), np.nan)
    wide[::2, 1::2] = POINTS
    unaligned = np.zeros(POINTS.nbytes + 1, dtype=np.uint8)[1:].view(np.float64).reshape(3, 3)
    unaligned[:] = POINTS
    layouts = [np.asfortranarray(POINTS), POINTS[::-1, ::-1].copy()[::-1, ::-1], frozen]
    for points in [*layouts, wide[::2, 1::2], unaligned]:
        np.testing.assert_array_equal(TriangleBvh(VERTICES, FACES).nearest(points), expected)

    for faces in (FACES.astype(np.int64), np.asfortranarray(np.repeat(FACES, 2, axis=0))[::2]):
        bvh = TriangleBvh(np.asfortranarray(VERTICES), faces)
        np.testing.assert_array_equal(bvh.nearest(POINTS), expected)


def test_the_tree_keeps_its_own_copy_of_the_mesh() -> None:
    vertices, faces = VERTICES.copy(), FACES.copy()
    bvh = TriangleBvh(vertices, faces)
    expected = bvh.nearest(POINTS)
    vertices[:] = np.nan
    faces[:] = 2**30
    np.testing.assert_array_equal(bvh.nearest(POINTS), expected)


@pytest.mark.filterwarnings("ignore:nanobind:RuntimeWarning")
def test_a_second_init_is_refused_and_leaves_the_tree_as_it_is() -> None:
    bvh = TriangleBvh(VERTICES, FACES)
    expected = bvh.nearest(POINTS)
    with pytest.raises(TypeError):
        bvh.__init__(VERTICES + 1.0, FACES)  # type: ignore[misc]
    np.testing.assert_array_equal(bvh.nearest(POINTS), expected)


def test_an_object_without_a_tree_is_an_error_and_not_a_crash() -> None:
    """In a process of its own, because the failure this guards against aborts the process."""
    script = """
import copy
import warnings
import numpy as np
from mrfoundry.native import TriangleBvh

warnings.simplefilter("ignore")
vertices = np.eye(3)
faces = np.array([[0, 1, 2]])


class RawNew(TriangleBvh):
    def __new__(cls, *args):
        return object.__new__(cls)


class NoInit(TriangleBvh):
    def __init__(self, *args):
        pass


class Good(TriangleBvh):
    pass


def refused(action):
    try:
        action()
    except TypeError:
        return
    raise AssertionError("no TypeError")


points = np.zeros((1, 3))
refused(lambda: object.__new__(TriangleBvh))
refused(lambda: RawNew(vertices, faces))
refused(lambda: NoInit(vertices, faces).nearest(points))
refused(lambda: TriangleBvh.__new__(TriangleBvh).nearest(points))
refused(lambda: TriangleBvh.__new__(TriangleBvh).triangle_count)
refused(lambda: copy.copy(TriangleBvh(vertices, faces)).nearest(points))
# A failed __init__ leaves an object that can still be freed or initialized.
late = TriangleBvh.__new__(TriangleBvh)
refused(lambda: late.__init__(None, None))
late.__init__(vertices, faces)
np.testing.assert_array_equal(late.nearest(points), Good(vertices, faces).nearest(points))
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=False
    )
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


def test_the_result_owns_its_memory() -> None:
    bvh = TriangleBvh(VERTICES, FACES)
    distance, triangle = bvh.nearest(POINTS)
    del bvh
    distance += 1.0
    triangle += 1
    np.testing.assert_array_equal(distance, [1.7, 3.0, 5.0])
    np.testing.assert_array_equal(triangle, [1, 1, 1])


# ---------------------------------------------------------------------------
# Threads and the GIL
# ---------------------------------------------------------------------------


def test_python_runs_while_a_query_computes() -> None:
    """With the GIL held, this thread would get no turn between the start and the end.

    How many turns fit into one query depends on the computer, so they are added up over as many
    queries as it takes.
    """
    vertices, faces = sphere_mesh(0.05, 60, 120)
    bvh = TriangleBvh(vertices, faces)
    # Near the center of a sphere all triangles are almost equally far, so this takes a while.
    points = np.random.default_rng(8).uniform(-0.01, 0.01, (10_000, 3))
    in_query = False

    def query() -> None:
        nonlocal in_query
        in_query = True
        bvh.nearest(points)
        in_query = False

    turns = 0
    deadline_s = time.monotonic() + 60.0
    switch_interval_s = sys.getswitchinterval()
    # Python normally takes the GIL from a thread after 5 ms, also just before or after the query,
    # while in_query is set. With this interval it does not, so a turn with in_query set means that
    # the query itself released the GIL.
    sys.setswitchinterval(1000.0)
    try:
        while turns < 20 and time.monotonic() < deadline_s:
            thread = threading.Thread(target=query)
            thread.start()
            while thread.is_alive():
                turns += in_query
                time.sleep(0.001)
            thread.join()
            assert not in_query, "the query raised an error"
    finally:
        sys.setswitchinterval(switch_interval_s)
    assert turns >= 20


def test_several_python_threads_can_share_one_tree() -> None:
    vertices, faces = MESHES["small_triangles"]
    bvh = TriangleBvh(vertices, faces)
    points = query_points("small_triangles")
    expected = bvh.nearest(points)
    results: list[tuple[Floats, Ints]] = []
    threads = [
        threading.Thread(target=lambda: results.append(bvh.nearest(points, threads=2)))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 8
    for result in results:
        np.testing.assert_array_equal(result, expected)


@pytest.mark.filterwarnings("ignore:nanobind:RuntimeWarning")
def test_only_one_of_several_racing_inits_builds_the_tree() -> None:
    """The GIL is free while a tree is built, so all of these can get past nanobind's check."""
    vertices, faces = sphere_mesh(0.05, 100, 200)
    bvh = TriangleBvh.__new__(TriangleBvh)
    start = threading.Barrier(4)
    outcomes: list[str] = []

    def init(count: int) -> None:
        start.wait()
        try:
            bvh.__init__(vertices, faces[:count])  # type: ignore[misc]
            outcomes.append(f"built {count}")
        except TypeError:
            outcomes.append("refused")

    counts = [len(faces) - i for i in range(4)]
    threads = [threading.Thread(target=init, args=(count,)) for count in counts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes)[1:] == ["refused"] * 3
    assert sorted(outcomes)[0] == f"built {bvh.triangle_count}"


@pytest.mark.skipif(sys.platform != "linux", reason="counts the threads in /proc")
def test_no_thread_is_left_behind() -> None:
    def native_threads() -> int:
        return len(list(Path("/proc/self/task").iterdir()))

    bvh = TriangleBvh(VERTICES, FACES)
    points = np.zeros((50_000, 3))
    before = native_threads()
    for _ in range(20):
        bvh.nearest(points, threads=8)
        with pytest.raises(ValueError, match="row 49999"):
            bvh.nearest(_with(points, 49_999, math.nan), threads=8)
    # A joined thread can stay in /proc for some milliseconds while the kernel removes it, so the
    # test waits. A thread that was not joined and still runs stays past the deadline.
    deadline_s = time.monotonic() + 10.0
    while native_threads() > before and time.monotonic() < deadline_s:
        time.sleep(0.01)
    assert native_threads() <= before


@pytest.mark.skipif(sys.platform != "linux", reason="limits the address space with RLIMIT_AS")
def test_the_query_finishes_when_the_system_refuses_more_threads() -> None:
    script = """
import resource
import numpy as np
from mrfoundry.native import TriangleBvh

vertices = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
bvh = TriangleBvh(vertices, np.array([[0, 1, 2]]))
points = np.random.default_rng(1).uniform(-1.0, 1.0, (1024 * 1024, 3))
expected = bvh.nearest(points)
# Every thread reserves address space for its stack, so this limit stops the 1023 new ones.
with open("/proc/self/statm") as statm:
    used = int(statm.read().split()[0]) * resource.getpagesize()
limit = used + 256 * 2**20
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
np.testing.assert_array_equal(bvh.nearest(points, threads=1024), expected)
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.stdout == "ok\n", result.stderr
