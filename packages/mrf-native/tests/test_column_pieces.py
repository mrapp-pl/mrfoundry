"""Tests of the clipping of triangles to grid columns (mrfoundry.native.ColumnPieces).

The reference is the NumPy version that ``mrfoundry.mesh.volume_fractions`` used before (issue
#2687): :func:`numpy_pieces`, :func:`_clip` and :func:`_area_and_moment`. The compiled code does the
same operations in the same order, so its values must have the same bits. The volumes themselves
are tested against exact ones in ``test_volume_fractions.py`` of mrf-mesh.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.native import ColumnPieces

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]


# ---------------------------------------------------------------------------
# The reference
# ---------------------------------------------------------------------------


def numpy_pieces(
    triangles: Floats, column_x: Ints, column_y: Ints, band_x: float, band_y: float
) -> tuple[Floats, Ints, dict[str, NDArray[Any]]]:
    """The corners of the pieces, how many each has, and the attributes of ``ColumnPieces``."""
    pieces = triangles.copy()
    pieces[:, :, 0] -= column_x[:, None]
    pieces[:, :, 1] -= column_y[:, None]
    n = np.full(len(triangles), 3, dtype=np.int64)
    for axis, bound, below in ((0, 0.0, False), (0, 1.0, True), (1, 0.0, False), (1, 1.0, True)):
        pieces, n = _clip(pieces, n, axis, np.full(len(n), bound), below=below)
    valid = np.arange(pieces.shape[1])[None, :] < n[:, None]
    inner = n > 0
    for axis, bound in ((0, 0.0), (0, 1.0), (1, 0.0), (1, 1.0)):
        inner &= ~np.all((pieces[:, :, axis] == bound) | ~valid, axis=1)
    pieces, n, valid = pieces[inner], n[inner], valid[inner]
    at_side = np.zeros(len(n), dtype=bool)
    for axis, bound in ((0, 0.0), (0, 1.0), (1, 0.0), (1, 1.0)):
        near = np.abs(pieces[:, :, axis] - bound) <= (band_x, band_y)[axis]
        at_side |= np.all(near | ~valid, axis=1)
    z = pieces[:, :, 2]
    return (
        pieces,
        n,
        {
            "triangle": np.flatnonzero(inner),
            "lowest": np.where(valid, z, np.inf).min(axis=1),
            "highest": np.where(valid, z, -np.inf).max(axis=1),
            "at_side": at_side,
        },
    )


def _clip(
    polygons: NDArray[np.float64],
    n: NDArray[np.int64],
    axis: int,
    bound: NDArray[np.float64],
    *,
    below: bool,
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Clip convex 3D polygons to ``coordinate <= bound`` (``below``) or ``>= bound``.

    ``polygons`` has shape ``(p, m, 3)`` with ``n[q]`` valid corners in polygon ``q``. A new
    corner is interpolated along the edge it cuts, its clipped coordinate set to the bound
    exactly and every other coordinate kept within the range of the edge's two ends, so a
    piece never reaches beyond the triangle it came from. Returns the clipped polygons,
    shape ``(p, m', 3)`` with ``m'`` the largest corner count (``m + 1`` for convex
    polygons), and their corner counts (0 when nothing is left).
    """
    count, size, _ = polygons.shape
    k = np.arange(size)[None, :]
    valid = k < n[:, None]
    following = np.where(k + 1 < n[:, None], k + 1, 0)
    nxt = np.take_along_axis(polygons, following[:, :, None], axis=1)
    sign = 1.0 if below else -1.0
    s_current = sign * (polygons[:, :, axis] - bound[:, None])
    s_next = sign * (nxt[:, :, axis] - bound[:, None])
    current_in = s_current <= 0.0
    keep = valid & current_in
    crossing = valid & (current_in != (s_next <= 0.0))
    # Every corner k emits itself if it is kept, then the crossing on its edge to k + 1.
    emitted = np.empty((count, 2 * size, 3), dtype=np.float64)
    emitted[:, 0::2] = polygons
    c, d = polygons[crossing], nxt[crossing]
    s_c = s_current[crossing]
    t = s_c / (s_c - s_next[crossing])  # in (0, 1]: the ends lie on opposite sides
    point = c + t[:, None] * (d - c)
    np.clip(point, np.minimum(c, d), np.maximum(c, d), out=point)
    point[:, axis] = np.broadcast_to(bound[:, None], crossing.shape)[crossing]
    crossings = np.zeros((count, size, 3), dtype=np.float64)
    crossings[crossing] = point
    emitted[:, 1::2] = crossings
    emit = np.empty((count, 2 * size), dtype=bool)
    emit[:, 0::2] = keep
    emit[:, 1::2] = crossing
    out_n = emit.sum(axis=1).astype(np.int64)
    width = int(out_n.max()) if count else 0
    out = np.zeros((count, width, 3), dtype=np.float64)
    row, _ = np.nonzero(emit)
    position = np.cumsum(emit, axis=1)[emit] - 1
    out[row, position] = emitted[emit]
    return out, out_n


def _area_and_moment(
    polygons: NDArray[np.float64], n: NDArray[np.int64], reference: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Signed projected area of planar polygons and the integral of ``z - reference``.

    Both come from the fan of triangles over the corners: the signed area of each fan
    triangle in ``(x, y)`` (counterclockwise positive) and, as z is linear over a planar
    polygon, the mean z of its three corners. No division, so a polygon seen edge-on from
    above (a vertical or near-vertical facet) gives its tiny area and moment without blowing
    up.
    """
    count, size, _ = polygons.shape
    rows = np.arange(count)
    x0 = polygons[:, 0, 0]
    y0 = polygons[:, 0, 1]
    z0 = polygons[:, 0, 2] - reference
    area = np.zeros(count, dtype=np.float64)
    moment = np.zeros(count, dtype=np.float64)
    for k in range(1, size - 1):
        valid = k + 1 < n
        if not valid.any():
            break
        b = polygons[rows, k]
        c = polygons[rows, k + 1]
        twice = (b[:, 0] - x0) * (c[:, 1] - y0) - (c[:, 0] - x0) * (b[:, 1] - y0)
        twice = np.where(valid, twice, 0.0)
        area += 0.5 * twice
        moment += twice * (z0 + (b[:, 2] - reference) + (c[:, 2] - reference)) / 6.0
    return area, moment


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


def _cases() -> dict[str, tuple[Floats, Ints, Ints]]:
    """Triangles in voxel units and the column of each, many of them beside their triangle."""
    rng = np.random.default_rng(2687)
    count = 4000
    column = rng.integers(0, 40, (count, 2))
    base = np.concatenate([column, rng.integers(0, 30, (count, 1))], axis=1)[:, None, :]
    # The columns around the origin of each triangle, so that most of the pieces are not empty.
    near = column + rng.integers(-1, 2, (count, 2))
    small = base + rng.uniform(0.0, 1.0, (count, 1, 3)) + rng.uniform(-0.1, 0.1, (count, 3, 3))
    large = base + rng.uniform(-6.0, 6.0, (count, 3, 3))
    upright = large.copy()  # the first two corners above each other
    upright[:, 1, :2] = upright[:, 0, :2]
    # Corners on grid planes and in the middle between them: edges and faces along the planes.
    on_grid = base + rng.integers(-4, 5, (count, 3, 3)) / 2.0
    # The rounding of a coordinate next to a plane.
    beside = on_grid + rng.integers(-2, 3, (count, 3, 3)) * 2.0**-47
    thin = large.copy()  # two corners as good as in one place
    thin[:, 2] = thin[:, 1] + rng.uniform(-1e-12, 1e-12, (count, 3))
    flat = large.copy()
    flat[:, :, 2] = np.round(flat[:, :1, 2])
    models = {
        "small": small,
        "large": large,
        "upright": upright,
        "on grid planes": on_grid,
        "beside grid planes": beside,
        "thin": thin,
        "flat": flat,
        "far from the origin": large + 2.0**20,
    }
    shift = {"far from the origin": 2**20}
    return {
        name: (triangles, near[:, 0] + shift.get(name, 0), near[:, 1] + shift.get(name, 0))
        for name, triangles in models.items()
    }


CASES = _cases()


def _assert_same_bits(actual: NDArray[Any], expected: NDArray[Any]) -> None:
    assert actual.dtype == expected.dtype
    np.testing.assert_array_equal(actual, expected)  # 0.0 and -0.0 count as equal: both add nothing


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("band", [(0.0, 0.0), (1e-9, 0.01)])
def test_the_bits_are_those_of_numpy(name: str, band: tuple[float, float]) -> None:
    triangles, column_x, column_y = CASES[name]
    corners, n, expected = numpy_pieces(triangles, column_x, column_y, *band)
    pieces = ColumnPieces(triangles, column_x, column_y, *band)
    assert len(n) > 200
    for attribute, values in expected.items():
        _assert_same_bits(getattr(pieces, attribute), values)

    reference = np.ceil(expected["highest"])
    area, moment = pieces.area_and_moment(reference)
    expected_area, expected_moment = _area_and_moment(corners, n, reference)
    _assert_same_bits(area, expected_area)
    _assert_same_bits(moment, expected_moment)

    # Planes through the pieces, on their corners, and above and below them; in any order.
    rng = np.random.default_rng(1)
    piece = rng.integers(0, len(n), 3 * len(n))
    low, high = expected["lowest"][piece], expected["highest"][piece]
    plane = np.where(
        rng.random(len(piece)) < 0.7,
        np.round(rng.uniform(low - 1.0, high + 1.0)),
        np.where(rng.random(len(piece)) < 0.5, low, high),
    )
    part, part_n = _clip(corners[piece], n[piece], 2, plane, below=True)
    _assert_same_bits(pieces.moment_below(piece, plane), _area_and_moment(part, part_n, plane)[1])


def test_a_square_column_through_a_sloped_triangle() -> None:
    # z = x + 2 y over the whole column [0, 1] x [0, 1]: area 1, mean height 1.5.
    triangle = np.array([[[-3.0, -3.0, -9.0], [9.0, -3.0, 3.0], [-3.0, 9.0, 15.0]]])
    zero = np.zeros(1, dtype=np.int64)
    pieces = ColumnPieces(triangle, zero, zero, 0.0, 0.0)
    assert (pieces.lowest[0], pieces.highest[0]) == pytest.approx((0.0, 3.0), abs=1e-12)
    area, moment = pieces.area_and_moment(np.array([3.0]))
    assert (area[0], moment[0]) == pytest.approx((1.0, -1.5), abs=1e-12)
    # Below z = 1 lies the triangle (0, 0), (1, 0), (0, 1/2) with a mean depth of 1/3.
    below = pieces.moment_below(zero, np.array([1.0]))
    assert below[0] == pytest.approx(-0.25 / 3.0, abs=1e-12)


def test_no_triangle_and_no_piece() -> None:
    none = np.zeros(0, dtype=np.int64)
    pieces = ColumnPieces(np.zeros((0, 3, 3)), none, none, 0.0, 0.0)
    assert len(pieces.triangle) == len(pieces.lowest) == len(pieces.at_side) == 0
    assert [len(values) for values in pieces.area_and_moment(np.zeros(0))] == [0, 0]
    assert len(pieces.moment_below(none, np.zeros(0))) == 0
    # In the side plane of its column, and beside it.
    side = np.array([[[1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [1.0, 0.0, 1.0]]] * 2)
    assert not len(ColumnPieces(side, np.array([0, 5]), np.array([0, 0]), 0.0, 0.0).triangle)


def test_wrong_arguments_are_refused() -> None:
    triangles, column = np.zeros((2, 3, 3)), np.zeros(2, dtype=np.int64)
    with pytest.raises(TypeError, match="triangles must have the dtype float64"):
        ColumnPieces(triangles.astype(np.float32), column, column, 0.0, 0.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="column_x must have the dtype int64"):
        ColumnPieces(triangles, column.astype(np.int32), column, 0.0, 0.0)  # type: ignore[arg-type]
    for wrong in (np.zeros(()), np.zeros((2, 9)), np.zeros((2, 3, 2))):
        with pytest.raises(ValueError, match="triangles has the wrong shape"):
            ColumnPieces(wrong, column, column, 0.0, 0.0)
    with pytest.raises(ValueError, match="column_y has the wrong shape"):
        ColumnPieces(triangles, column, column[:1], 0.0, 0.0)
    with pytest.raises(ValueError, match="C-contiguous"):
        ColumnPieces(np.zeros((3, 3, 2)).T, column, column, 0.0, 0.0)
    pieces = ColumnPieces(CASES["large"][0], *CASES["large"][1:], 0.0, 0.0)
    count = len(pieces.triangle)
    with pytest.raises(ValueError, match="reference has the wrong shape"):
        pieces.area_and_moment(np.zeros(count + 1))
    for row in (-1, count):
        with pytest.raises(ValueError, match="there is no piece"):
            pieces.moment_below(np.array([row]), np.zeros(1))
    with pytest.raises(ValueError, match="plane has the wrong shape"):
        pieces.moment_below(np.zeros(2, dtype=np.int64), np.zeros(1))
