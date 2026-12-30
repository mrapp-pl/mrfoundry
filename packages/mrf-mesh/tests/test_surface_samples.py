"""The sample points of the surface attribution: their areas, their size and their number.

A long, thin triangle is cut into strips before it is sampled (issue #2191). Every expected
number follows from the geometry of the triangles.
"""

import math

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray

from mrfoundry.mesh import surface_attribution
from mrfoundry.mesh.surface_attribution import _SurfaceSamples

BLOCK = 1000
"""Samples per block in these tests; the results do not depend on it."""

RTOL = 1e-9
"""Floating-point error of the sums. A numerical tolerance, not a physical constant."""


def _all(samples: _SurfaceSamples) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    blocks = list(samples.blocks(BLOCK))
    return (
        np.concatenate([block.points for block in blocks]),
        np.concatenate([block.weights for block in blocks]),
    )


def _right_triangle(length_m: float, height_m: float) -> NDArray[np.float64]:
    return np.array([[[0.0, 0.0, 0.0], [length_m, 0.0, 0.0], [0.0, height_m, 0.0]]])


def test_samples_keep_the_area_and_the_centroid_of_every_triangle() -> None:
    # Random triangles from equilateral to needles, sampled finely and coarsely.
    rng = np.random.default_rng(2191)
    slender = 0
    for _ in range(200):
        triangle = rng.normal(size=(1, 3, 3)) * 10.0 ** rng.uniform(-3.0, 0.0, size=(1, 1, 3))
        edge_m = 10.0 ** rng.uniform(-2.0, 0.0)
        samples = _SurfaceSamples.of(triangle, edge_m)
        slender += int(samples.slender[0])
        points, weights = _all(samples)
        area = float(samples.areas[0])
        assert weights.sum() == pytest.approx(area, rel=RTOL)
        centroid = (points * weights[:, None]).sum(axis=0) / area
        size = float(samples.longest[0])
        np.testing.assert_allclose(centroid, triangle[0].mean(axis=0), rtol=0, atol=RTOL * size)
    assert 20 < slender < 180


@pytest.mark.parametrize("height", [0.1, 0.5, 0.9, 1.0, 1.5, 4.0])
def test_a_long_triangle_takes_samples_by_its_area_or_its_length(height: float) -> None:
    # A right triangle 1000 edges long. Split by its length alone it takes 1000 x 1000
    # samples. The strips are sqrt(1 - height^2) edges wide, or as wide as they are high,
    # with two triangles each; a strip longer than an edge is split once more or oftener.
    samples = _SurfaceSamples.of(_right_triangle(1000.0, height), 1.0)
    points, weights = _all(samples)
    width = max(height, math.sqrt(max(1.0 - height**2, 0.0)))
    per_triangle = max(math.ceil(math.hypot(width, height) - RTOL), 1) ** 2
    strips = math.ceil(1000.0 / width)
    assert len(weights) <= (2 * strips + 1) * per_triangle
    # No sample is farther than an edge from the next one along the triangle.
    x = np.unique(np.concatenate([[0.0], points[:, 0], [1000.0]]))
    assert np.diff(x).max() <= 1.0


def test_every_sub_triangle_of_a_slender_triangle_is_at_most_an_edge_long() -> None:
    for height in (0.1, 0.9, 1.5, 4.0):
        triangle = _right_triangle(100.0, height)
        samples = _SurfaceSamples.of(triangle, 1.0)
        assert samples.slender.all()
        pieces = surface_attribution._strips(triangle, samples.areas, np.array([0]), samples.edge_m)
        sides = np.roll(pieces.corners, -1, axis=1) - pieces.corners
        longest = np.linalg.norm(sides, axis=2).max(axis=1)
        assert (longest / pieces.subdivision <= 1.0 + RTOL).all()
        areas = 0.5 * np.linalg.norm(np.cross(sides[:, 0], sides[:, 1]), axis=1)
        np.testing.assert_allclose(pieces.areas, areas, rtol=1e-6)


def test_the_limit_makes_all_samples_larger_alike(monkeypatch: pytest.MonkeyPatch) -> None:
    # A bar with 360 facets and a small square plate. Under a tight limit both get the same
    # larger edge, and the samples stay within the limit (plus one per triangle).
    bar = trimesh.creation.cylinder(radius=20.0, height=1000.0, sections=360).triangles
    plate = np.array(
        [
            [[0.0, 0.0, 0.0], [20.0, 0.0, 0.0], [20.0, 20.0, 0.0]],
            [[0.0, 0.0, 0.0], [20.0, 20.0, 0.0], [0.0, 20.0, 0.0]],
        ]
    )
    triangles = np.concatenate([bar, plate])
    free = _SurfaceSamples.of(triangles, 1.0)
    assert free.edge_m == 1.0
    monkeypatch.setattr(surface_attribution, "MAX_SURFACE_SAMPLES", 100_000)
    limited = _SurfaceSamples.of(triangles, 1.0)
    assert limited.edge_m > 1.0
    points, weights = _all(limited)
    assert 50_000 < len(points) <= 100_000 + len(triangles)
    assert weights.sum() == pytest.approx(limited.areas.sum(), rel=RTOL)
    on_plate = sum(int((block.face >= len(bar)).sum()) for block in limited.blocks(BLOCK))
    assert on_plate == 2 * math.ceil(20.0 * math.sqrt(2.0) / limited.edge_m) ** 2


def test_a_triangle_without_area_keeps_one_sample() -> None:
    line = np.array([[[0.0, 0.0, 0.0], [5.0, 0.0, 0.0], [10.0, 0.0, 0.0]]])
    points, weights = _all(_SurfaceSamples.of(line, 0.01))
    assert len(points) == 1
    assert weights.tolist() == [0.0]


def test_small_slender_triangles_do_not_use_up_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Many slender triangles shorter than an edge take one sample each, so the few large
    # triangles beside them keep their fine samples.
    small = np.repeat(_right_triangle(0.9, 0.1), 5000, axis=0)
    triangles = np.concatenate([small, _right_triangle(40.0, 40.0)])
    monkeypatch.setattr(surface_attribution, "MAX_SURFACE_SAMPLES", 4000)
    samples = _SurfaceSamples.of(triangles, 1.0)
    assert samples.edge_m == 1.0
    points, _ = _all(samples)
    assert len(points) == 5000 + math.ceil(40.0 * math.sqrt(2.0)) ** 2


def test_many_slender_triangles_longer_than_an_edge_still_meet_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # More triangles than the limit, each a little longer than an edge: the samples grow
    # only until each of them takes one, not to the longest edge of the mesh.
    small = np.repeat(_right_triangle(1.5, 0.1), 5000, axis=0)
    triangles = np.concatenate([small, _right_triangle(40.0, 40.0)])
    monkeypatch.setattr(surface_attribution, "MAX_SURFACE_SAMPLES", 4000)
    samples = _SurfaceSamples.of(triangles, 1.0)
    assert 1.4 < samples.edge_m < 1.6
    points, _ = _all(samples)
    assert len(points) <= 4000 + len(triangles)
