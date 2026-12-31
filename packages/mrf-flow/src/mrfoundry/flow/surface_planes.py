"""A plane in a unit cube: the liquid under it, and the plane for a given amount of liquid.

The surface of the metal in a partly filled cell is a plane ``m . x = a``. The coordinates ``x`` run
from 0 to 1 across the cell and grow toward the air along every axis, so no component of ``m`` is
negative. ``m`` is scaled to the sum 1; then the plane enters the cube at ``a = 0`` and leaves it at
``a = 1``. ``docs/theory/filling-solver.md`` derives the formulas.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["liquid_below_plane", "plane_offset"]

Floats = NDArray[np.float64]

MAX_SEARCH_STEPS = 60
"""Limit of the search in :func:`plane_offset`. Halving the interval alone reaches the last bit of
an offset in about 53 steps; Newton steps need about five."""


def _lower_half(a: Floats, m1: Floats, m2: Floats, m3: Floats) -> Floats:
    """The volume for ``0 <= a <= 1/2`` and ``m1 <= m2 <= m3``: a pyramid less its cut corners."""
    m12 = m1 + m2
    with np.errstate(divide="ignore", invalid="ignore"):
        corner = a**3 / (6.0 * m1 * m2 * m3)
        wedge = (3.0 * a * (a - m1) + m1**2) / (6.0 * m2 * m3)
        cut = ((a - m2) ** 3 + np.maximum(a - m3, 0.0) ** 3) / (6.0 * m1 * m2 * m3)
        slab = (a - 0.5 * m12) / m3
        cubic = wedge - cut
    return np.where(a < m1, corner, np.where(a < m2, wedge, np.where(a >= m12, slab, cubic)))


def liquid_below_plane(normal: Floats, offset: Floats) -> Floats:
    """Share of the unit cube below each plane. ``normal`` has the shape (count, 3)."""
    m1, m2, m3 = np.sort(normal, axis=1).T
    a = np.clip(offset, 0.0, 1.0)
    volume = _lower_half(np.minimum(a, 1.0 - a), m1, m2, m3)
    return np.where(a > 0.5, 1.0 - volume, volume)


def plane_offset(normal: Floats, fill: Floats) -> Floats:
    """The offset of each plane with the liquid share ``fill`` below it (0 < fill < 1)."""
    m1, m2, m3 = np.sort(normal, axis=1).T
    f = np.minimum(fill, 1.0 - fill)
    m12 = m1 + m2
    with np.errstate(divide="ignore", invalid="ignore"):
        at_m1 = m1**2 / (6.0 * m2 * m3)
        at_m2 = (3.0 * m2 * (m2 - m1) + m1**2) / (6.0 * m2 * m3)
    corner = np.cbrt(6.0 * m1 * m2 * m3 * f)
    wedge = 0.5 * m1 + np.sqrt(np.maximum(2.0 * m2 * m3 * f - m1**2 / 12.0, 0.0))
    slab = f * m3 + 0.5 * m12
    a = np.where(f < at_m1, corner, np.where(f < at_m2, wedge, slab))
    search = np.flatnonzero(~(f < at_m1) & ~(f < at_m2) & (slab < m12))
    if search.size:
        a[search] = _search(m1[search], m2[search], m3[search], f[search])
    offset: Floats = np.where(fill > 0.5, 1.0 - a, a)
    return offset


def _search(m1: Floats, m2: Floats, m3: Floats, f: Floats) -> Floats:
    """Newton steps on the piece that is a full cubic, kept inside an interval that halves."""
    low, high = m2.copy(), np.minimum(m1 + m2, 0.5)
    a = 0.5 * (low + high)
    for _ in range(MAX_SEARCH_STEPS):
        error = _lower_half(a, m1, m2, m3) - f
        high = np.where(error > 0.0, a, high)
        low = np.where(error > 0.0, low, a)
        slope = (2.0 * a - m1) / (2.0 * m2 * m3) - (
            (a - m2) ** 2 + np.maximum(a - m3, 0.0) ** 2
        ) / (2.0 * m1 * m2 * m3)
        with np.errstate(divide="ignore", invalid="ignore"):
            newton = a - error / slope
        new = np.where((newton > low) & (newton < high), newton, 0.5 * (low + high))
        if np.all(np.abs(new - a) <= np.finfo(float).eps):
            return new
        a = new
    return a
