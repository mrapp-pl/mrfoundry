"""The thinnest-wall estimate of one voxel mask does not depend on the voxel edge (issue #2233).

Distances are square roots of whole numbers of squared voxel edges, so they meet the limits of
the ridge test exactly. With a voxel edge of 1 m the single-precision squares are exact and so
are the ties; at other edges they are off by rounding, which must not decide.
"""

from __future__ import annotations

import numpy as np
import pytest

from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall

EDGES_M = (0.001, 0.0011, 0.0013, 0.0017, 0.0019, 0.002, 0.0021, 0.0023, 0.003)
"""Voxel edges whose squares are not exact in single precision."""

type Box = tuple[tuple[int, int, int], tuple[int, int, int]]


def _estimate_voxels(
    boxes: list[Box], proportions: tuple[float, float, float], edge_m: float
) -> tuple[float, ...]:
    """The estimate on a union of voxel boxes (low and high index), in units of ``edge_m``.

    The depth and thickness of the wall, then of the hidden ridge (0 when there is none).
    """
    mask = np.zeros(np.max([high for _, high in boxes], axis=0) + 1, dtype=bool)
    for low, high in boxes:
        mask[tuple(slice(a, b) for a, b in zip(low, high, strict=True))] = True
    sx, sy, sz = proportions
    grid = VoxelGrid(mask, (0.0, 0.0, 0.0), (sx * edge_m, sy * edge_m, sz * edge_m))
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    values_m = (
        estimate.max_distance_m,
        estimate.thickness_m,
        estimate.hidden_max_distance_m,
        estimate.hidden_thickness_m,
    )
    return tuple(0.0 if v is None else v / edge_m for v in values_m)


@pytest.mark.parametrize(
    ("boxes", "proportions", "expected"),
    [
        # A 4-voxel wall 5 voxels long: the window ends one voxel before the thicker section.
        pytest.param(
            [((0, 0, 0), (20, 20, 12)), ((20, 0, 0), (25, 20, 4))],
            (1.0, 1.0, 1.0),
            (2.0, 4.0, 0.0, 0.0),
            id="window-ends-on-a-voxel-center",
        ),
        pytest.param(
            [((0, 3, 4), (12, 6, 8)), ((4, 2, 7), (14, 5, 9))],
            (1.0, 1.0, 1.0),
            (1.0, 2.0, 0.0, 0.0),
            id="peak-one-voxel-higher",
        ),
        pytest.param(
            [((5, 1, 1), (10, 10, 7)), ((7, 2, 4), (14, 7, 10))],
            (1.0, 1.0, 1.0),
            (3.0, 5.0, 0.0, 0.0),
            id="equally-deep-neighbors",
        ),
        pytest.param(
            [((0, 0, 3), (6, 11, 14)), ((0, 2, 4), (10, 6, 7))],
            (1.0, 1.0, 1.0),
            (3.0, 6.0, 0.0, 0.0),
            id="rejected-maximum-one-voxel-below-the-ridge",
        ),
        pytest.param(
            [((0, 0, 0), (7, 11, 4))],
            (1.0, 1.0, 2.0),
            (4.0, 7.0, 0.0, 0.0),
            id="equally-steep-axes",
        ),
        # The hidden ridge is 3 deep: exactly 1.5 of the longest edges.
        pytest.param(
            [((0, 0, 4), (11, 7, 11)), ((5, 0, 0), (9, 12, 11))],
            (1.5, 1.5, 2.0),
            (6.0, 10.5, 3.0, 6.0),
            id="hidden-ridge-at-the-smallest-depth",
        ),
        # A boss 5 voxels square, 4 tall, on a block of 12: its middle is 3 deep, the next
        # voxels 2, so it is 3 + 2 thick, not twice its depth.
        pytest.param(
            [((0, 0, 0), (20, 20, 12)), ((8, 8, 12), (13, 13, 16))],
            (1.0, 1.0, 1.0),
            (6.0, 12.0, 3.0, 5.0),
            id="hidden-ridge-with-an-odd-number-of-voxels",
        ),
    ],
)
def test_estimate_on_one_mask_does_not_depend_on_the_voxel_edge(
    boxes: list[Box],
    proportions: tuple[float, float, float],
    expected: tuple[float, ...],
) -> None:
    assert _estimate_voxels(boxes, proportions, 1.0) == expected
    for edge_m in EDGES_M:
        found = _estimate_voxels(boxes, proportions, edge_m)
        assert found == pytest.approx(expected, rel=1e-6), f"voxel edge {edge_m} m"
