"""The plane in a cell against a formula that is written in another way."""

from __future__ import annotations

from itertools import product

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.flow.surface_planes import liquid_below_plane, plane_offset

Floats = NDArray[np.float64]


def _by_inclusion_exclusion(normal: Floats, offset: Floats) -> Floats:
    """A corner pyramid of the volume a**3 / (6 m1 m2 m3), less the parts outside the cube."""
    total = np.zeros(len(normal))
    for corner in product((0, 1), repeat=3):
        height = np.maximum(offset - normal @ np.array(corner), 0.0)
        total += (-1) ** sum(corner) * height**3
    result: Floats = total / (6.0 * normal.prod(axis=1))
    return result


def _normals(count: int) -> Floats:
    # Components of at least 0.05 keep the alternating sum above accurate.
    m = np.random.default_rng(7).uniform(0.05, 1.0, (count, 3))
    scaled: Floats = m / m.sum(axis=1)[:, None]
    return scaled


def test_volume_below_a_plane() -> None:
    normal = _normals(5000)
    offset = np.random.default_rng(8).uniform(0.0, 1.0, 5000)
    expected = _by_inclusion_exclusion(normal, offset)
    np.testing.assert_allclose(liquid_below_plane(normal, offset), expected, atol=1e-11)


def test_offset_gives_back_the_fill() -> None:
    rng = np.random.default_rng(9)
    normal = _normals(5000)
    # Planes along one or two axes, and nearly so.
    normal[:1000, 0] = 0.0
    normal[500:1500, 1] = 0.0
    normal[1500:2500, 2] *= 10.0 ** rng.uniform(-14, -1, 1000)
    normal /= normal.sum(axis=1)[:, None]
    fill = np.concatenate([rng.uniform(0, 1, 4000), 10.0 ** rng.uniform(-12, -1, 1000)])
    offset = plane_offset(normal, fill)
    assert np.all((offset >= 0.0) & (offset <= 1.0))
    np.testing.assert_allclose(liquid_below_plane(normal, offset), fill, atol=1e-14)


@pytest.mark.parametrize("fill", [1e-9, 0.2, 0.5, 0.9])
def test_level_surface_and_edge_plane(fill: float) -> None:
    level = plane_offset(np.array([[0.0, 0.0, 1.0]]), np.array([fill]))
    assert level[0] == pytest.approx(fill, abs=1e-15)
    # A plane at 45 degrees to two axes cuts a triangle: area 2 a**2 for a up to 1/2.
    diagonal = plane_offset(np.array([[0.5, 0.0, 0.5]]), np.array([fill]))
    small = min(fill, 1.0 - fill)
    a = np.sqrt(small / 2.0)
    assert diagonal[0] == pytest.approx(a if fill <= 0.5 else 1.0 - a, abs=1e-14)
