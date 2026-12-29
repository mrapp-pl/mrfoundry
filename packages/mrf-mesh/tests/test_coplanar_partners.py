"""The search for coinciding triangles of one shell leaves out no pair that counts (issue #2711)."""

import dataclasses
import itertools

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.material_surface import material_surface
from mrfoundry.mesh import surface_attribution
from mrfoundry.mesh.surface_attribution import _Bodies, joined_surface

SIDE_M = 0.02


def _bar_that_turns_back(seed: int) -> SurfaceMesh:
    """A square bar along one line that goes forward, back and forward again, as one shell.

    From 50 to 100 mm the first and the last part have the same surface with the same side of the
    metal. The way back bends aside, so that the walls run through each other. The bar is turned
    against the axes, and its rings are at uneven distances.
    """
    rng = np.random.default_rng(seed)
    stops = (0.0, 0.1, 0.05, 0.15)
    parts = [
        np.linspace(a, b, int(rng.integers(3, 25)), endpoint=False)
        for a, b in itertools.pairwise(stops)
    ]
    x = np.concatenate([*parts, [stops[-1]]])
    bend = np.concatenate(
        [
            np.zeros(len(parts[0])),
            0.3 * SIDE_M * np.sin(np.pi * (0.1 - parts[1]) / 0.05),
            np.zeros(len(parts[2]) + 1),
        ]
    )
    square = np.array([(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]) * SIDE_M / 2
    vertices = np.array(
        [(along, y + aside, z) for along, aside in zip(x, bend, strict=True) for y, z in square]
    )
    faces = [(0, 2, 1), (0, 3, 2)]
    for ring in range(len(x) - 1):
        for k in range(4):
            a, b = 4 * ring + k, 4 * ring + (k + 1) % 4
            faces += [(a, b, b + 4), (a, b + 4, a + 4)]
    last = 4 * (len(x) - 1)
    faces += [(last, last + 1, last + 2), (last, last + 2, last + 3)]
    turn, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    if np.linalg.det(turn) < 0.0:
        turn[:, 0] *= -1.0
    return SurfaceMesh.from_arrays(vertices @ turn.T, np.array(faces), merge_vertices=False)


def _all_partners(
    bodies: _Bodies, whole: NDArray[np.int64]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Every piece of an earlier triangle in the plane of each piece that faces the same way."""
    faces, partners = np.nonzero(whole[:, None] > whole[None, :])
    normals = bodies.normals
    relative = bodies.corners[faces] - bodies.corners[partners, :1]
    height = np.abs(np.einsum("ikj,ij->ik", relative, normals[partners])).max(axis=1)
    # A piece of no width on an edge also lies in the plane of the wall across that edge.
    keep = (np.einsum("ij,ij->i", normals[faces], normals[partners]) > 0.5) & (
        height <= bodies.coincident
    )
    # The sides of a piece of no width have no direction, so points far from it seem to lie on it.
    low, high = bodies.corners.min(axis=1), bodies.corners.max(axis=1)
    gap = np.maximum(low[faces] - high[partners], low[partners] - high[faces]).max(axis=1)
    keep &= gap <= 2.0 * bodies.coincident
    counts = np.bincount(faces[keep], minlength=len(bodies.corners))
    return np.concatenate([[0], np.cumsum(counts)]), partners[keep]


@pytest.mark.parametrize("seed", range(6))
def test_the_second_copies_are_those_of_a_test_against_every_triangle(seed: int) -> None:
    mesh = _bar_that_turns_back(seed)
    bodies, _ = _Bodies.of(mesh, 0.0)
    assert bodies is not None
    joined = joined_surface(mesh)
    assert joined is not None
    outer = material_surface(joined[0], bodies.structure)
    np.testing.assert_array_equal(outer.triangles_m, bodies.corners)
    assert bodies.crossed.all()
    start, partners = _all_partners(bodies, outer.face_index)
    assert len(bodies.partners) > 0
    rng = np.random.default_rng(seed)
    faces = rng.integers(0, len(bodies.corners), 20_000)
    shares = rng.dirichlet([0.3, 0.3, 0.3], len(faces))
    shares[::7] = np.eye(3)[rng.integers(0, 3, len(shares[::7]))]  # at the corners too
    points = np.einsum("ij,ijk->ik", shares, bodies.corners[faces])
    found = bodies.second_copy(points, faces)
    complete = dataclasses.replace(bodies, partner_start=start, partners=partners)
    np.testing.assert_array_equal(found, complete.second_copy(points, faces))
    assert 0.05 < found.mean() < 0.95


def test_the_partner_beyond_the_tip_of_a_needle_is_found() -> None:
    # Near a sharp tip, a point counts as on the needle at several times ``coincident`` from it.
    coincident = 1e-7
    needle = np.array([[0.0, 0.0, 0.0], [-0.1, 1e-3, 0.0], [-0.1, -1e-3, 0.0]])
    small = np.array([[3.0, 0.0, 0.0], [3.5, 0.25, 0.0], [3.5, -0.25, 0.0]])[[0, 2, 1]] * coincident
    wall = np.array([[-0.1, 0.0, 0.0], [-0.1, 0.0, -0.05], [0.0, 0.0, -0.05]])
    along = np.ones(3) / np.sqrt(3.0)  # where boxes along the axes meet from farthest away
    across = np.array([1.0, -1.0, 0.0]) / np.sqrt(2.0)
    frame = np.stack([along, across, np.cross(along, across)])
    corners = np.array([needle, wall, small]) @ frame
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    normals[2] = normals[0]
    start, partners = surface_attribution._coplanar_partners(
        corners,
        normals,
        np.ones(3, dtype=np.int8),
        np.zeros(3, dtype=np.int64),
        np.arange(3),
        np.zeros((1, 1), dtype=bool),
        np.ones(1, dtype=bool),
        coincident,
        0.18,
        np.zeros(3),
    )
    assert partners[start[2] : start[3]].tolist() == [0]


def test_a_partner_far_beyond_the_tip_of_a_needle_is_found() -> None:
    # The side of the needle is moved out by 0.05 mm, so its tip by 50 mm. The long triangle crosses
    # that part 30 mm from the tip; the boxes of both along the axes meet at the tip.
    coincident = 1e-3
    along, across = np.array([1.0, 1.0, 0.0]) / np.sqrt(2.0), np.array([-1.0, 1.0, 0.0]) / 2**0.5
    up = np.array([0.0, 0.0, 1.0])
    needle = np.array([0.0 * along, -0.1 * along - 1e-4 * across, -0.1 * along + 1e-4 * across])
    needle = needle[[0, 2, 1]]
    crossing = np.array([[0.045, 0.0, 0.0], [0.05, 0.0, 0.0], [0.0, 0.045, 0.0]])
    wall = np.array([0.0 * along, 0.2 * across, 0.2 * across - 0.2 * up]) - 0.1 * along
    corners = np.array([needle, wall, crossing])
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    assert normals[0] @ normals[2] > 0.999
    start, partners = surface_attribution._coplanar_partners(
        corners,
        normals,
        np.ones(3, dtype=np.int8),
        np.zeros(3, dtype=np.int64),
        np.arange(3),
        np.zeros((1, 1), dtype=bool),
        np.ones(1, dtype=bool),
        coincident,
        0.3,
        np.zeros(3),
    )
    assert partners[start[2] : start[3]].tolist() == [0]


@pytest.mark.parametrize("width", [1.0, 1e-2, 1e-4, 1e-6])
def test_the_region_of_hits_holds_every_point_that_counts_as_on_the_triangle(width: float) -> None:
    rng = np.random.default_rng(3)
    beside, farthest = 1e-3, 2.0
    corners = rng.uniform(-0.5, 0.5, (300, 3, 3))
    # Every kind of narrow triangle: the third corner beyond, between or at the other two.
    line = corners[:, 0] + rng.uniform(-0.5, 1.5, 300)[:, None] * (corners[:, 1] - corners[:, 0])
    corners[:, 2] = line + width * (corners[:, 2] - line)
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    region = surface_attribution._region_of_hits(corners, normals, beside, farthest)
    found = 0
    for triangle, normal, hull in zip(corners, normals, region, strict=True):
        # Points in the plane, most of them near the line of the longest side.
        sides = np.roll(triangle, -1, axis=0) - triangle
        longest = int(np.argmax(np.linalg.norm(sides, axis=1)))
        axis = sides[longest] / np.linalg.norm(sides[longest])
        points = (
            triangle[longest]
            + rng.uniform(-1.0, 2.0, 2000)[:, None] * axis
            + (rng.normal(size=2000) * 10.0 ** rng.uniform(-4.0, 0.0, 2000))[:, None]
            * np.cross(normal, axis)
        )
        inward = np.cross(normal, sides)
        inward /= np.linalg.norm(inward, axis=1)[:, None]
        heights = np.einsum("pej,ej->pe", points[:, None] - triangle, inward)
        hits = points[np.all(heights >= -beside, axis=1)]
        found += len(hits)
        # Within the margin of the hull, seen from any direction.
        directions = rng.normal(size=(40, 3))
        directions /= np.linalg.norm(directions, axis=1)[:, None]
        limit = (hull @ directions.T).max(axis=0) + beside * (1.0 + 1e-6)
        assert np.all(hits @ directions.T <= limit)
    assert found > 1000


@pytest.mark.parametrize("fold", [0.0, -1e-9])
def test_the_region_of_hits_of_a_piece_without_width_is_everything_near(fold: float) -> None:
    # Seen along the normal of the whole triangle: two corners at one place, or turned over.
    piece = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, fold, 1e-9]])
    up = np.array([[0.0, 0.0, 1.0]])
    with np.errstate(all="raise"):
        hull = surface_attribution._region_of_hits(piece[None], up, 1e-3, 2.0)[0]
    directions = np.random.default_rng(0).normal(size=(500, 3))
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    assert np.all((hull @ directions.T).max(axis=0) >= 2.0 - 1e-9)
