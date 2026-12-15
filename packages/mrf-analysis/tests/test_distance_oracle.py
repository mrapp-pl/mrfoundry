"""Brute-force distance oracle and the restated M0 test 1 of ADR 0015 (issue #1066).

ADR 0015 (decision 1 and its amendment 1) makes the distance field the exact unsigned
distance from each inside voxel center to the surface mesh, 0 outside, and restates M0
test 1 (decision 6):

* test 1a, the field: every inside voxel value equals the exact distance from its center to
  the surface mesh, up to the float32 rounding of the stored value;
* test 1a, the sampled maximum: ``-1/2 voxel diagonal <= max - r_mesh <= 0`` on any grid
  placement, with the float32 rounding on top;
* test 1b: the refined inscribed radius is within 1e-3 voxel of r_mesh on any placement.

This module holds the oracle those tests check against: the minimum of the exact
point-to-triangle distance over all triangles of the mesh, by brute force in float64 numpy.
It shares nothing with the method under test (no tree, no library query; trimesh's closest
point query is not used, it was measured inexact). The oracle is tested first on cases with
a closed-form distance.

r_mesh is the inscribed radius of the tessellated solid, the mesh the analysis actually
sees. It is computed here independently of the method under test:

* cube, plate, cylinder and sphere: their meshes are convex and centrally symmetric (checked
  below). If a ball B(c, r) lies in such a solid, so does its mirror image B(-c, r), and by
  convexity B(0, r) between them, with the center of symmetry at 0. So the largest inscribed
  ball is centered at the center of symmetry, and its radius is the distance from the center
  to the nearest face plane (for a point inside a convex polyhedron the distance to the
  surface is the distance to the nearest face plane). Own reasoning, no literature source;
  confirmed against the oracle below.
* L, T and X junctions: flat faces only, so r_mesh is the closed-form radius of
  :mod:`mrfoundry.geometry.t0`; also confirmed against the oracle below.

Today's field (c0: the distance to the nearest outside voxel center, ``edt`` package) does
not meet the restated tests. They are strict xfails naming the issue that makes them pass:
#1067 (the exact distance by a BVH point-to-mesh query) for the field tests and #1068 (the
sub-voxel refined radius, which needs #1067) for test 1b. A case that passes on c0 is a
normal test. A strict xfail that starts to pass fails the run, so the PR that closes the gap
removes its entry from :data:`PENDING_ON_C0` (or the xfail mark of the randomized test).
"""

from __future__ import annotations

import dataclasses
import functools
import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
import trimesh
from numpy.typing import ArrayLike, NDArray

from mrfoundry.analysis.distance_analysis import DistanceAnalysis, analyze_distance_field
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import Alignment, ReferencePlane, generate_voxel_grid
from mrfoundry.mesh.alignment import AXES

# ---------------------------------------------------------------------------
# Tolerances (numerical, derived here; none of them is a physical constant)
# ---------------------------------------------------------------------------

FLOAT32_STORAGE_RTOL = 2.0**-24
"""Relative error of storing an exact distance in float32: rounding to nearest is off by at
most half a unit in the last place, ``eps32 / 2 = 2**-24`` of the value. ADR 0015 decision 6
states the tolerance of test 1a as the float32 rounding of the stored value."""

FLOAT64_NOISE_EPS = 16.0
"""Absolute float64 allowance of one computed distance, in float64 epsilons times the largest
coordinate magnitude of the mesh and the grid. The oracle (and, presumably, the field) forms
differences of coordinates of that size and a few products of them before the square root,
each adding at most a few roundings of that size; 16 leaves a margin. Against the float32
term it is negligible (about 1e-15 against 1e-8 relative at 0.1 m)."""

REFINED_RADIUS_TOL_VOXELS = 1e-3
"""Tolerance of test 1b (ADR 0015 decision 6): |r_refined - r_mesh| <= 1e-3 voxel."""

ORACLE_PAIRS_PER_CHUNK = 1 << 18
"""Point-triangle pairs the oracle evaluates at once; bounds its temporary memory (about
20 arrays of this many float64 triples, some 100 MB). Not a tolerance."""

MAX_CHECKED_VOXELS = 20_000
"""Inside voxels checked against the oracle per grid; on larger grids a random sample of
this size is checked (ADR 0015 decision 1, "Oracle"). A test parameter."""


# ---------------------------------------------------------------------------
# The oracle
# ---------------------------------------------------------------------------


def _dot(u: NDArray[np.float64], v: NDArray[np.float64]) -> NDArray[np.float64]:
    product: NDArray[np.float64] = np.einsum("...k,...k->...", u, v)
    return product


def _segment_squared_distances(
    from_start: NDArray[np.float64], segment: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Squared distance to segments, given ``point - start`` and ``end - start``.

    The closest point is the projection on the segment's line, clamped to its ends. A
    segment of zero length is its start point.
    """
    length_sq = _dot(segment, segment)
    along = _dot(from_start, segment)
    fraction = np.divide(
        along,
        length_sq,
        out=np.zeros(np.broadcast_shapes(along.shape, length_sq.shape)),
        where=length_sq > 0.0,
    )
    fraction = np.clip(fraction, 0.0, 1.0)
    offset = from_start - fraction[..., None] * segment
    return _dot(offset, offset)


def point_triangle_squared_distances_m2(
    points_m: NDArray[np.float64], triangles_m: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Squared exact distance from every point to every triangle, shape ``(points, triangles)``.

    The closest point of a triangle to ``p`` is either the projection of ``p`` on the
    triangle's plane, when it falls inside the triangle, or a point of its boundary. So the
    squared distance is the smaller of the squared distances to the three edges (segments),
    and of the squared distance to the plane when the projection is inside. The projection
    is inside when ``p`` lies on the inner side of each edge, measured along the normal: the
    sign of ``((v_next - v) x (p - v)) . n`` does not change when ``p`` moves along ``n``.
    A triangle of zero area has no plane; its edges alone give its distance.
    """
    p = points_m[:, None, :]
    a = triangles_m[None, :, 0, :]
    b = triangles_m[None, :, 1, :]
    c = triangles_m[None, :, 2, :]
    ab, bc, ca = b - a, c - b, a - c
    ap, bp, cp = p - a, p - b, p - c
    edges = np.minimum(
        np.minimum(_segment_squared_distances(ap, ab), _segment_squared_distances(bp, bc)),
        _segment_squared_distances(cp, ca),
    )
    normal = np.cross(ab, -ca)
    normal_sq = _dot(normal, normal)
    inside = (
        (normal_sq > 0.0)
        & (_dot(np.cross(ab, ap), normal) >= 0.0)
        & (_dot(np.cross(bc, bp), normal) >= 0.0)
        & (_dot(np.cross(ca, cp), normal) >= 0.0)
    )
    height = _dot(ap, normal)
    plane = np.divide(
        height * height, normal_sq, out=np.full(inside.shape, np.inf), where=normal_sq > 0.0
    )
    return np.where(inside, np.minimum(plane, edges), edges)


def _validated_points(points_m: ArrayLike) -> NDArray[np.float64]:
    points = np.asarray(points_m, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError(f"points must have shape (n, 3), got {points.shape}")
    if not np.all(np.isfinite(points)):
        raise ValueError("points must be finite")
    return points


def oracle_distance_m(points_m: ArrayLike, triangles_m: ArrayLike) -> NDArray[np.float64]:
    """Exact unsigned distance from each point to the nearest of the triangles (brute force).

    Args:
        points_m: Points, shape ``(n, 3)``.
        triangles_m: Triangles as vertex coordinates, shape ``(t, 3, 3)``, t >= 1.

    Returns:
        Distances in meters, shape ``(n,)``, float64.
    """
    points = _validated_points(points_m)
    triangles = np.asarray(triangles_m, dtype=np.float64)
    if triangles.ndim != 3 or triangles.shape[1:] != (3, 3):
        raise ValueError(f"triangles must have shape (t, 3, 3), got {triangles.shape}")
    if triangles.shape[0] == 0:
        raise ValueError("at least one triangle is required")
    if not np.all(np.isfinite(triangles)):
        raise ValueError("triangle vertices must be finite")
    chunk = max(1, ORACLE_PAIRS_PER_CHUNK // triangles.shape[0])
    squared = np.empty(points.shape[0])
    for start in range(0, points.shape[0], chunk):
        block = point_triangle_squared_distances_m2(points[start : start + chunk], triangles)
        squared[start : start + chunk] = block.min(axis=1)
    return np.sqrt(squared)


def mesh_distance_m(points_m: ArrayLike, mesh: SurfaceMesh) -> NDArray[np.float64]:
    """Exact unsigned distance from each point to the surface mesh."""
    return oracle_distance_m(points_m, mesh.triangles_m)


# ---------------------------------------------------------------------------
# Tests of the oracle
# ---------------------------------------------------------------------------

# A right triangle in the xy plane, legs of 1 m along x and y (counterclockwise seen from +z).
UNIT_TRIANGLE = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]])

# (point, exact distance): one point in each region of the triangle's closest-point map.
VORONOI_CASES = {
    "face_above": ((0.2, 0.3, 0.7), 0.7),
    "face_below": ((0.2, 0.3, -0.7), 0.7),
    "edge_ab": ((0.5, -0.3, 0.4), 0.5),
    "edge_ca": ((-0.3, 0.5, -0.4), 0.5),
    # Closest point (0.5, 0.5, 0) on the hypotenuse x + y = 1.
    "edge_bc": ((0.8, 0.8, 0.2), math.sqrt(0.3**2 + 0.3**2 + 0.2**2)),
    "vertex_a": ((-0.3, -0.4, 1.2), 1.3),
    "vertex_b": ((1.3, -0.4, 0.0), 0.5),
    "vertex_c": ((-0.4, 1.3, 0.0), 0.5),
    "on_face": ((0.25, 0.25, 0.0), 0.0),
    "on_edge_bc": ((0.5, 0.5, 0.0), 0.0),
    "on_vertex_b": ((1.0, 0.0, 0.0), 0.0),
    # In the plane, outside: the closest point is on an edge or a vertex, not the projection.
    "in_plane_beyond_bc": ((1.0, 1.0, 0.0), math.sqrt(0.5)),
    "in_plane_beyond_a": ((-0.6, -0.8, 0.0), 1.0),
}


@pytest.mark.parametrize(("point", "expected"), VORONOI_CASES.values(), ids=VORONOI_CASES.keys())
def test_oracle_on_each_region_of_a_triangle(
    point: tuple[float, float, float], expected: float
) -> None:
    (distance,) = oracle_distance_m([point], UNIT_TRIANGLE)
    assert distance == pytest.approx(expected, abs=1e-15)


def test_oracle_does_not_depend_on_side_vertex_order_or_rigid_motion() -> None:
    rng = np.random.default_rng(1066)
    triangles = rng.uniform(-0.1, 0.1, (8, 3, 3))
    points = rng.uniform(-0.2, 0.2, (50, 3))
    reference = point_triangle_squared_distances_m2(points, triangles)
    for order in ([0, 2, 1], [1, 2, 0], [2, 0, 1], [2, 1, 0]):
        np.testing.assert_allclose(
            point_triangle_squared_distances_m2(points, triangles[:, order]),
            reference,
            rtol=1e-12,
            atol=1e-18,
        )
    rotation = _random_rotation(rng)
    shift = rng.uniform(-1.0, 1.0, 3)
    np.testing.assert_allclose(
        point_triangle_squared_distances_m2(
            points @ rotation.T + shift, triangles @ rotation.T + shift
        ),
        reference,
        rtol=1e-9,
        atol=1e-15,
    )
    # Mirroring a point through the triangle's plane keeps its distance (the oracle is
    # unsigned).
    (triangle,) = UNIT_TRIANGLE
    mirrored = points * np.array([1.0, 1.0, -1.0])
    np.testing.assert_array_equal(
        oracle_distance_m(points, triangle[None]), oracle_distance_m(mirrored, triangle[None])
    )


def test_oracle_matches_dense_sampling_of_random_triangles() -> None:
    """Sampled triangle points bound the distance from above, and closely.

    The samples lie on a barycentric lattice with ``m`` steps per edge; every point of the
    triangle is within one lattice step of a sample, at most ``longest edge / m`` away, so
    the sampled minimum exceeds the exact distance by no more than that.
    """
    rng = np.random.default_rng(7)
    steps = 120
    i, j = np.meshgrid(np.arange(steps + 1), np.arange(steps + 1), indexing="ij")
    keep = i + j <= steps
    u, v = i[keep] / steps, j[keep] / steps
    for _ in range(6):
        triangle = rng.uniform(-0.05, 0.05, (3, 3))
        samples = triangle[0] + u[:, None] * (triangle[1] - triangle[0])
        samples += v[:, None] * (triangle[2] - triangle[0])
        points = rng.uniform(-0.1, 0.1, (40, 3))
        exact = oracle_distance_m(points, triangle[None])
        sampled = np.sqrt(((points[:, None, :] - samples[None, :, :]) ** 2).sum(axis=2).min(axis=1))
        longest_m = max(
            float(np.linalg.norm(triangle[k] - triangle[(k + 1) % 3])) for k in range(3)
        )
        assert np.all(sampled >= exact - 1e-15)
        assert np.all(sampled - exact <= longest_m / steps)


def test_oracle_on_degenerate_triangles() -> None:
    a, b = np.array([0.0, 0.0, 0.0]), np.array([0.02, 0.0, 0.0])
    points = np.array([[0.01, 0.003, 0.004], [-0.003, 0.0, 0.004], [0.026, 0.008, 0.0]])
    segment = [0.005, 0.005, 0.01]
    # Collinear vertices: zero area, the triangle is the segment a-b.
    collinear = np.array([[a, b, 0.5 * (a + b)]])
    np.testing.assert_allclose(oracle_distance_m(points, collinear), segment, rtol=1e-12)
    # Two equal vertices: again the segment.
    np.testing.assert_allclose(oracle_distance_m(points, np.array([[a, b, b]])), segment)
    # Three equal vertices: a point.
    np.testing.assert_allclose(
        oracle_distance_m(points, np.array([[a, a, a]])), np.linalg.norm(points, axis=1)
    )
    # A degenerate triangle next to a proper one does not shadow it.
    proper = 0.01 * UNIT_TRIANGLE
    both = np.concatenate([proper, np.array([[a + 1.0, a + 1.0, a + 1.0]])])
    np.testing.assert_array_equal(
        oracle_distance_m(points, both), oracle_distance_m(points, proper)
    )


def test_oracle_rejects_invalid_input_and_accepts_no_points() -> None:
    assert oracle_distance_m(np.empty((0, 3)), UNIT_TRIANGLE).shape == (0,)
    with pytest.raises(ValueError, match="at least one triangle"):
        oracle_distance_m([[0.0, 0.0, 0.0]], np.empty((0, 3, 3)))
    with pytest.raises(ValueError, match="points"):
        oracle_distance_m([0.0, 0.0, 0.0], UNIT_TRIANGLE)
    with pytest.raises(ValueError, match="triangles"):
        oracle_distance_m([[0.0, 0.0, 0.0]], UNIT_TRIANGLE[0])
    with pytest.raises(ValueError, match="finite"):
        oracle_distance_m([[0.0, math.nan, 0.0]], UNIT_TRIANGLE)
    with pytest.raises(ValueError, match="finite"):
        oracle_distance_m([[0.0, 0.0, 0.0]], np.full((1, 3, 3), math.inf))


def test_oracle_chunks_give_the_same_result_as_one_block() -> None:
    rng = np.random.default_rng(3)
    triangles = rng.uniform(-0.1, 0.1, (200, 3, 3))
    points = rng.uniform(-0.2, 0.2, (1400, 3))  # 2.8e5 pairs: two chunks
    one_block = np.sqrt(point_triangle_squared_distances_m2(points, triangles).min(axis=1))
    np.testing.assert_array_equal(oracle_distance_m(points, triangles), one_block)


def _box_distance_m(
    points: NDArray[np.float64], lo: NDArray[np.float64], hi: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Closed-form distance to the surface of an axis-aligned box, inside and outside."""
    outside = np.linalg.norm(np.maximum(0.0, np.maximum(lo - points, points - hi)), axis=1)
    inside = np.minimum(points - lo, hi - points).min(axis=1)
    is_inside = np.all((points > lo) & (points < hi), axis=1)
    return np.where(is_inside, inside, outside)


def test_oracle_on_a_box_inside_and_outside() -> None:
    rng = np.random.default_rng(11)
    lo, hi = np.array([-0.03, -0.01, 0.0]), np.array([0.05, 0.02, 0.04])
    mesh = _surface_mesh(t0.boxes_union_mesh([(tuple(lo), tuple(hi))]))
    points = rng.uniform(lo - 0.02, hi + 0.02, (3000, 3))
    expected = _box_distance_m(points, lo, hi)
    np.testing.assert_allclose(mesh_distance_m(points, mesh), expected, rtol=1e-12, atol=1e-17)
    # The same box rotated and moved: the distances move with it.
    rotation = _random_rotation(rng)
    shift = rng.uniform(-0.5, 0.5, 3)
    moved = SurfaceMesh.from_arrays(
        mesh.vertices_m @ rotation.T + shift, mesh.faces, merge_vertices=False
    )
    np.testing.assert_allclose(
        mesh_distance_m(points @ rotation.T + shift, moved), expected, rtol=1e-9, atol=1e-15
    )


# ---------------------------------------------------------------------------
# T0 solids and their r_mesh
# ---------------------------------------------------------------------------

T0_SOLIDS: dict[str, tuple[t0.T0Solid, float]] = {
    # name: (solid, thinnest wall in meters: the length the grid spacing is chosen from)
    "cube": (t0.cube(0.1), 0.1),
    "plate": (t0.plate(0.02, 0.2, 0.15), 0.02),
    "cylinder": (t0.cylinder(0.05, 0.2, sections=64), 0.1),
    "sphere": (t0.sphere(0.05, subdivisions=3), 0.1),
    "l_junction": (t0.l_junction(0.02, 0.1, 0.06), 0.02),
    "t_junction": (t0.t_junction(0.02, 0.12, 0.08, 0.06), 0.02),
    "x_junction": (t0.x_junction(0.02, 0.12, 0.06), 0.02),
}
CONVEX_SYMMETRIC = ("cube", "plate", "cylinder", "sphere")
JUNCTIONS = ("l_junction", "t_junction", "x_junction")


def _surface_mesh(mesh: trimesh.Trimesh) -> SurfaceMesh:
    """Wrap a closed mesh built in code; its vertices are already merged."""
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _face_planes(mesh: SurfaceMesh) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Unit outward normals and offsets (n . x = offset) of the mesh's triangles."""
    triangles = mesh.triangles_m
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    return normal, _dot(normal, triangles[:, 0])


def _center_m(mesh: SurfaceMesh) -> NDArray[np.float64]:
    bounds = mesh.bounds_m
    return np.asarray(0.5 * (bounds[0] + bounds[1]), dtype=np.float64)


def r_mesh_m(name: str) -> float:
    """Inscribed radius of the tessellated T0 solid, independent of the field (see top)."""
    solid, _ = T0_SOLIDS[name]
    if name in CONVEX_SYMMETRIC:
        normal, offset = _face_planes(solid.mesh)
        return float(np.min(offset - normal @ _center_m(solid.mesh)))
    assert solid.inscribed_radius_m is not None
    return solid.inscribed_radius_m


@pytest.mark.parametrize("name", CONVEX_SYMMETRIC)
def test_r_mesh_of_convex_symmetric_solids(name: str) -> None:
    """The reference r_mesh: checks of its premises, and the oracle agrees with it."""
    solid, _ = T0_SOLIDS[name]
    mesh = solid.mesh
    center = _center_m(mesh)
    normal, offset = _face_planes(mesh)
    scale = float(np.abs(mesh.vertices_m).max())
    noise_m = FLOAT64_NOISE_EPS * float(np.finfo(np.float64).eps) * scale
    # Convex: every vertex is on the inner side of every face plane.
    assert np.all(mesh.vertices_m @ normal.T - offset <= noise_m)
    # Centrally symmetric: every vertex mirrored through the center is a vertex.
    mirrored = 2.0 * center - mesh.vertices_m
    gaps = np.linalg.norm(mirrored[:, None, :] - mesh.vertices_m[None, :, :], axis=2)
    assert gaps.min(axis=1).max() <= noise_m

    r_mesh = r_mesh_m(name)
    (at_center,) = mesh_distance_m([center], mesh)
    assert at_center == pytest.approx(r_mesh, abs=noise_m)
    # Inside a convex polyhedron the distance to the surface is the distance to the
    # nearest face plane, and none exceeds r_mesh.
    rng = np.random.default_rng(5)
    bounds = mesh.bounds_m
    points = rng.uniform(bounds[0], bounds[1], (1500, 3))
    planes = offset[None, :] - points @ normal.T
    inside = np.all(planes > 0.0, axis=1)
    exact = mesh_distance_m(points[inside], mesh)
    np.testing.assert_allclose(exact, planes[inside].min(axis=1), rtol=0.0, atol=noise_m)
    assert exact.max() <= r_mesh + noise_m
    # Tessellation puts r_mesh at or below the analytic radius.
    assert solid.inscribed_radius_m is not None
    assert r_mesh <= solid.inscribed_radius_m + noise_m


# Center of the inscribed ball of each junction (module docstring of mrfoundry.geometry.t0).
def _junction_center_m(solid: t0.T0Solid) -> tuple[float, float, float]:
    t = solid.parameters["thickness_m"]
    depth = solid.parameters["depth_m"]
    r = solid.inscribed_radius_m
    assert r is not None
    xy = {
        "l_junction": (r, r),
        "t_junction": (0.0, 5.0 * t / 8.0),
        "x_junction": (0.0, 0.0),
    }[solid.name]
    return (xy[0], xy[1], depth / 2.0)


def _junction_boxes(solid: t0.T0Solid) -> list[tuple[NDArray[np.float64], NDArray[np.float64]]]:
    """The boxes the junction is the union of (as built in mrfoundry.geometry.t0)."""
    p = solid.parameters
    t, d = p["thickness_m"], p["depth_m"]
    if solid.name == "l_junction":
        leg = p["leg_m"]
        boxes = [((0.0, 0.0, 0.0), (leg, t, d)), ((0.0, 0.0, 0.0), (t, leg, d))]
    elif solid.name == "t_junction":
        w, h = p["flange_width_m"], p["web_height_m"]
        boxes = [((-w / 2, 0.0, 0.0), (w / 2, t, d)), ((-t / 2, t, 0.0), (t / 2, t + h, d))]
    else:
        s = p["span_m"]
        boxes = [
            ((-s / 2, -t / 2, 0.0), (s / 2, t / 2, d)),
            ((-t / 2, -s / 2, 0.0), (t / 2, s / 2, d)),
        ]
    return [(np.array(lo), np.array(hi)) for lo, hi in boxes]


@pytest.mark.parametrize("name", JUNCTIONS)
def test_r_mesh_of_junctions_is_the_closed_form_radius(name: str) -> None:
    solid, _ = T0_SOLIDS[name]
    radius = r_mesh_m(name)
    assert radius < solid.parameters["depth_m"] / 2.0  # the section circle decides
    (at_center,) = mesh_distance_m([_junction_center_m(solid)], solid.mesh)
    assert at_center == pytest.approx(radius, rel=1e-14)
    # No point inside the solid is farther from the surface: random points in the
    # solid's boxes.
    rng = np.random.default_rng(9)
    points = np.concatenate([rng.uniform(lo, hi, (2000, 3)) for lo, hi in _junction_boxes(solid)])
    assert mesh_distance_m(points, solid.mesh).max() <= radius * (1.0 + 1e-14)


# ---------------------------------------------------------------------------
# Grids, placements and the comparison with the oracle
# ---------------------------------------------------------------------------


def _random_rotation(rng: np.random.Generator) -> NDArray[np.float64]:
    """A uniformly random proper rotation matrix (QR of a Gaussian matrix)."""
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    q = q * np.sign(np.diag(r))
    if np.linalg.det(q) < 0.0:
        q[:, 0] = -q[:, 0]
    return np.asarray(q, dtype=np.float64)


def _random_planes(rng: np.random.Generator, spacing_m: float) -> Alignment:
    """A grid placement with the voxel faces at a random offset on every axis."""
    anchor = rng.uniform(0.0, spacing_m, 3)
    return Alignment.reference_planes(
        *(ReferencePlane(f"anchor_{axis}", axis, float(anchor[i])) for i, axis in enumerate(AXES))
    )


def _analysis(
    mesh: SurfaceMesh, wall_m: float, spacing_m: float, alignment: Alignment
) -> DistanceAnalysis:
    generated = generate_voxel_grid(mesh, spacing_m, alignment=alignment, thinnest_wall_m=wall_m)
    return analyze_distance_field(generated)


@functools.cache
def _t0_analysis(name: str, placement: int) -> DistanceAnalysis:
    """T0 solid ``name`` on placement ``placement``.

    Placement 0 is the default bounding-box alignment at 5 voxels across the thinnest wall;
    every other placement has the voxel faces at random offsets and 4 to 8 voxels across the wall,
    from a seed fixed by the solid and the placement number.
    """
    solid, wall_m = T0_SOLIDS[name]
    if placement == 0:
        return _analysis(solid.mesh, wall_m, wall_m / 5.0, Alignment.with_bounding_box())
    rng = np.random.default_rng([1066, sorted(T0_SOLIDS).index(name), placement])
    spacing_m = wall_m / rng.uniform(4.0, 8.0)
    return _analysis(solid.mesh, wall_m, spacing_m, _random_planes(rng, spacing_m))


def _voxel_centers_m(field: DistanceField, index: NDArray[np.intp]) -> NDArray[np.float64]:
    grid = field.grid
    return np.column_stack([grid.centers_m(axis)[index[:, axis]] for axis in range(3)])


def _noise_m(mesh: SurfaceMesh, field: DistanceField) -> float:
    grid = field.grid
    far_corner = np.asarray(grid.origin_m) + np.asarray(grid.shape) * np.asarray(grid.spacing_m)
    scale = max(
        float(np.abs(mesh.vertices_m).max()),
        float(np.abs(grid.origin_m).max()),
        float(np.abs(far_corner).max()),
    )
    return FLOAT64_NOISE_EPS * float(np.finfo(np.float64).eps) * scale


def field_mismatches(
    field: DistanceField, mesh: SurfaceMesh, rng: np.random.Generator | None = None
) -> str:
    """Compare a field with the oracle; describe the mismatches, or return "" for none.

    Every inside voxel is checked, or a random sample of :data:`MAX_CHECKED_VOXELS` of them
    on a larger grid (``rng`` then picks it). Outside voxels must be 0. A value matches when
    it is within the float32 storage rounding of the exact distance (test 1a).
    """
    mask = field.grid.mask
    problems = []
    if np.any(field.values_m[~mask] != 0.0):
        problems.append(f"{np.count_nonzero(field.values_m[~mask])} outside voxels are not 0")
    index = np.argwhere(mask)
    if index.shape[0] > MAX_CHECKED_VOXELS:
        generator = rng if rng is not None else np.random.default_rng(0)
        index = index[generator.choice(index.shape[0], MAX_CHECKED_VOXELS, replace=False)]
    exact = mesh_distance_m(_voxel_centers_m(field, index), mesh)
    values = field.values_m[tuple(index.T)]
    tolerance = FLOAT32_STORAGE_RTOL * exact + _noise_m(mesh, field)
    wrong = np.abs(values - exact) > tolerance
    if np.any(wrong):
        voxel_m = min(field.grid.spacing_m)
        worst = float(np.max(np.abs(values - exact)[wrong])) / voxel_m
        problems.append(
            f"{np.count_nonzero(wrong)} of {index.shape[0]} checked inside voxels differ from "
            f"the exact distance (worst by {worst:.3g} voxel)"
        )
    return "; ".join(problems)


# ---------------------------------------------------------------------------
# Restated M0 test 1 (ADR 0015 decision 6) on the T0 solids
# ---------------------------------------------------------------------------

FIELD_REASON = (
    "issue #1067: the field is still c0, the distance to the nearest outside voxel center "
    "(edt package), not the exact distance to the surface mesh (ADR 0015 decision 1, "
    "amendment 1)"
)
BOUND_REASON = (
    "issue #1067: c0 is the distance to the nearest outside voxel center, which exceeds the "
    "distance to the surface, so its sampled maximum can exceed r_mesh"
)
REFINED_REASON = (
    "issue #1068 (after #1067): max_distance_m is still the sampled maximum of the c0 field, "
    "not the sub-voxel refined inscribed radius (ADR 0015 decision 2)"
)

PENDING_ON_C0: dict[tuple[str, str], str] = {
    **{(test, name): FIELD_REASON for test in ("1a-field", "1a-field-many") for name in T0_SOLIDS},
    **{(test, name): BOUND_REASON for test in ("1a-bound", "1a-bound-many") for name in T0_SOLIDS},
    **{(test, name): REFINED_REASON for test in ("1b", "1b-many") for name in T0_SOLIDS},
}
"""Cases of the restated test 1 that today's c0 field fails, keyed by (test, T0 solid), with
the issue that turns them into passes ("-many": the slow run on more placements). Strict
xfails: a case that passes fails the run, so this list cannot go stale."""

PLACEMENTS = 3
"""Grid placements per T0 solid in the default run (the default one and two random ones)."""

SLOW_PLACEMENTS = 24
"""Grid placements per T0 solid in the slow run."""


def _cases(test: str) -> list[Any]:
    """The T0 solids as parameters, with a strict xfail on the pending cases of ``test``."""
    params = []
    for name in T0_SOLIDS:
        reason = PENDING_ON_C0.get((test, name))
        marks = (
            [pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)] if reason else []
        )
        params.append(pytest.param(name, id=name, marks=marks))
    return params


def _check_placements(
    name: str, placements: range, check: Callable[[DistanceAnalysis], str]
) -> None:
    failures = {}
    for placement in placements:
        problem = check(_t0_analysis(name, placement))
        if problem:
            failures[placement] = problem
    assert not failures, failures


def _field_check(name: str) -> Callable[[DistanceAnalysis], str]:
    solid, _ = T0_SOLIDS[name]
    return lambda analysis: field_mismatches(analysis.field, solid.mesh)


def _bound_check(name: str) -> Callable[[DistanceAnalysis], str]:
    solid, _ = T0_SOLIDS[name]
    r_mesh = r_mesh_m(name)

    def check(analysis: DistanceAnalysis) -> str:
        field = analysis.field
        half_diagonal_m = 0.5 * math.hypot(*field.grid.spacing_m)
        rounding_m = FLOAT32_STORAGE_RTOL * r_mesh + _noise_m(solid.mesh, field)
        error_m = field.max_m - r_mesh
        if -half_diagonal_m - rounding_m <= error_m <= rounding_m:
            return ""
        return f"max - r_mesh = {error_m / field.grid.max_spacing_m:+.4f} voxel"

    return check


def _refined_check(name: str) -> Callable[[DistanceAnalysis], str]:
    r_mesh = r_mesh_m(name)

    def check(analysis: DistanceAnalysis) -> str:
        error_voxels = (analysis.max_distance_m - r_mesh) / analysis.grid.max_spacing_m
        if abs(error_voxels) <= REFINED_RADIUS_TOL_VOXELS:
            return ""
        return f"r_refined - r_mesh = {error_voxels:+.4g} voxel"

    return check


def exact_field(field: DistanceField, mesh: SurfaceMesh) -> DistanceField:
    """The field test 1a expects on the grid of ``field``.

    The oracle distance at every inside voxel center, rounded to float32, and 0 outside.
    """
    index = np.argwhere(field.grid.mask)
    values = np.zeros(field.grid.shape)
    exact = mesh_distance_m(_voxel_centers_m(field, index), mesh)
    values[tuple(index.T)] = exact.astype(np.float32)
    values.flags.writeable = False
    return DistanceField(field.grid, values, np.dtype(np.float32))


@pytest.mark.parametrize("name", T0_SOLIDS)
def test_the_restated_test_1a_accepts_the_exact_field(name: str) -> None:
    """The tolerances of test 1a are reachable: the exact field, rounded to float32, passes."""
    solid, _ = T0_SOLIDS[name]
    for placement in range(PLACEMENTS):
        analysis = _t0_analysis(name, placement)
        exact = exact_field(analysis.field, solid.mesh)
        assert field_mismatches(exact, solid.mesh) == ""
        assert _bound_check(name)(dataclasses.replace(analysis, field=exact)) == ""


@pytest.mark.parametrize("name", _cases("1a-field"))
def test_1a_field_equals_the_exact_distance_at_every_inside_voxel(name: str) -> None:
    """Test 1a, the field: every inside voxel holds the exact distance to the mesh."""
    _check_placements(name, range(PLACEMENTS), _field_check(name))


@pytest.mark.parametrize("name", _cases("1a-bound"))
def test_1a_sampled_maximum_is_within_half_a_voxel_diagonal_below_r_mesh(name: str) -> None:
    """Test 1a, the sampled maximum: ``-1/2 voxel diagonal <= max - r_mesh <= 0``.

    The exact distance is 1-Lipschitz and never exceeds r_mesh, and the center of the
    inscribed ball is within half a voxel diagonal of a voxel center (ADR 0015 decision 6,
    own reasoning there). The half diagonal is taken from the grid's own spacing, which the
    bounding-box alignment may shrink on some axes.
    """
    _check_placements(name, range(PLACEMENTS), _bound_check(name))


@pytest.mark.parametrize("name", _cases("1b"))
def test_1b_refined_radius_is_within_1e_3_voxel_of_r_mesh(name: str) -> None:
    """Test 1b: the reported inscribed radius (``max_distance_m``) against r_mesh.

    Issue #1068 makes ``DistanceAnalysis.max_distance_m`` the refined radius (ADR 0015
    implementation step 4), so this test reads it there.
    """
    _check_placements(name, range(PLACEMENTS), _refined_check(name))


@pytest.mark.slow
@pytest.mark.parametrize("name", _cases("1a-field-many"))
def test_1a_field_on_many_placements(name: str) -> None:
    _check_placements(name, range(PLACEMENTS, SLOW_PLACEMENTS), _field_check(name))


@pytest.mark.slow
@pytest.mark.parametrize("name", _cases("1a-bound-many"))
def test_1a_sampled_maximum_on_many_placements(name: str) -> None:
    _check_placements(name, range(PLACEMENTS, SLOW_PLACEMENTS), _bound_check(name))


@pytest.mark.slow
@pytest.mark.parametrize("name", _cases("1b-many"))
def test_1b_refined_radius_on_many_placements(name: str) -> None:
    _check_placements(name, range(PLACEMENTS, SLOW_PLACEMENTS), _refined_check(name))


# ---------------------------------------------------------------------------
# Randomized oracle test: random solids, rotations and grid offsets
# ---------------------------------------------------------------------------


def _random_box(rng: np.random.Generator) -> tuple[SurfaceMesh, float]:
    size = rng.uniform(0.02, 0.08, 3)
    return _surface_mesh(t0.boxes_union_mesh([((0.0, 0.0, 0.0), tuple(size))])), float(size.min())


def _random_l_shape(rng: np.random.Generator) -> tuple[SurfaceMesh, float]:
    t1, t2 = rng.uniform(0.012, 0.025, 2)
    leg1, leg2 = rng.uniform(0.04, 0.08, 2)
    depth = rng.uniform(0.02, 0.06)
    boxes = [((0.0, 0.0, 0.0), (leg1, t1, depth)), ((0.0, 0.0, 0.0), (t2, leg2, depth))]
    return _surface_mesh(t0.boxes_union_mesh(boxes)), float(min(t1, t2, depth))


def _random_t_shape(rng: np.random.Generator) -> tuple[SurfaceMesh, float]:
    flange_t, web_t = rng.uniform(0.012, 0.025, 2)
    width = rng.uniform(0.05, 0.09)
    height = rng.uniform(0.03, 0.06)
    depth = rng.uniform(0.02, 0.06)
    shift = rng.uniform(-0.25, 0.25) * (width - web_t)  # the web off the middle too
    boxes = [
        ((-width / 2, 0.0, 0.0), (width / 2, flange_t, depth)),
        ((shift - web_t / 2, flange_t, 0.0), (shift + web_t / 2, flange_t + height, depth)),
    ]
    return _surface_mesh(t0.boxes_union_mesh(boxes)), float(min(flange_t, web_t, depth))


def _random_cylinder(rng: np.random.Generator) -> tuple[SurfaceMesh, float]:
    radius = rng.uniform(0.01, 0.03)
    height = rng.uniform(0.02, 0.08)
    sections = int(rng.integers(5, 49))
    solid = t0.cylinder(radius, height, sections=sections)
    # The diameter of the circle inscribed in the polygon: the narrowest width of the
    # section for an even number of sides, a little below it for an odd one.
    wall = min(2.0 * radius * math.cos(math.pi / sections), height)
    return solid.mesh, wall


RANDOM_SOLIDS: tuple[Callable[[np.random.Generator], tuple[SurfaceMesh, float]], ...] = (
    _random_box,
    _random_l_shape,
    _random_t_shape,
    _random_cylinder,
)


@functools.cache
def _random_case(seed: int) -> tuple[SurfaceMesh, DistanceAnalysis]:
    """A random fictitious solid, randomly rotated and moved, on a random grid placement."""
    rng = np.random.default_rng([1066, seed])
    base, wall_m = RANDOM_SOLIDS[seed % len(RANDOM_SOLIDS)](rng)
    rotation = _random_rotation(rng)
    shift = rng.uniform(-0.2, 0.2, 3)
    mesh = SurfaceMesh.from_arrays(
        base.vertices_m @ rotation.T + shift, base.faces, merge_vertices=False
    )
    spacing_m = wall_m / rng.uniform(4.0, 8.0)
    return mesh, _analysis(mesh, wall_m, spacing_m, _random_planes(rng, spacing_m))


def _check_random_case(seed: int) -> None:
    mesh, analysis = _random_case(seed)
    problem = field_mismatches(analysis.field, mesh, np.random.default_rng([1066, seed, 1]))
    assert not problem, problem


RANDOM_SEEDS = range(4)
"""Random solids of the default run: one of each kind."""

SLOW_RANDOM_SEEDS = range(4, 84)
"""Random solids of the slow run: twenty of each kind."""


@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_random_solids_are_closed_resolved_and_pass_with_the_exact_field(seed: int) -> None:
    """The premises of the randomized test.

    A closed solid with voxels inside, resolved by at least 4 voxels across its thinnest
    wall, on which the exact field, rounded to float32, passes.
    """
    mesh, analysis = _random_case(seed)
    assert mesh.is_watertight
    assert mesh.volume_m3 > 0.0
    assert analysis.grid.inside_count > 0
    assert analysis.voxels_across_thinnest_wall is not None
    assert analysis.voxels_across_thinnest_wall >= 4.0
    assert field_mismatches(exact_field(analysis.field, mesh), mesh) == ""


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=FIELD_REASON)
@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_field_equals_the_oracle_on_random_solids(seed: int) -> None:
    _check_random_case(seed)


@pytest.mark.slow
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=FIELD_REASON)
@pytest.mark.parametrize("seed", SLOW_RANDOM_SEEDS)
def test_field_equals_the_oracle_on_many_random_solids(seed: int) -> None:
    _check_random_case(seed)
