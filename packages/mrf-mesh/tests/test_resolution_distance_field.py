"""estimate_thinnest_wall rejects a given distance field that is not a valid one (#1668).

On main, ``estimate_thinnest_wall`` checked only the shape of ``distance_m``. An all-NaN
field hit a bare ``assert`` in the ridge search (a None dereference under ``python -O``), a
single NaN voxel was silently ignored, a negated field and an all-zero field gave a wrong
result or an assertion, and an inf value gave RuntimeWarnings and an ``IndexError``. A valid
field is now checked for finite, non-negative values, positive inside the solid, and it is
computed exactly as before.
"""

from collections.abc import Callable

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall
from mrfoundry.mesh.resolution import _distance_field


def _box_grid() -> VoxelGrid:
    """An 8 x 8 x 4 solid box of cubic 1 mm voxels."""
    return VoxelGrid(
        mask=np.ones((8, 8, 4), dtype=bool), origin_m=(0.0, 0.0, 0.0), spacing_m=(1e-3,) * 3
    )


def _valid_field(grid: VoxelGrid) -> NDArray[np.float64]:
    return _distance_field(grid)


def _all_nan(field: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.full_like(field, np.nan)


def _one_nan_inside(field: NDArray[np.float64]) -> NDArray[np.float64]:
    bad = field.copy()
    bad[4, 4, 2] = np.nan
    return bad


def _negated(field: NDArray[np.float64]) -> NDArray[np.float64]:
    return -field


def _all_zero(field: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.zeros_like(field)


def _inf_inside(field: NDArray[np.float64]) -> NDArray[np.float64]:
    bad = field.copy()
    bad[4, 4, 2] = np.inf
    return bad


PROBES = [
    pytest.param(_all_nan, id="all-nan"),
    pytest.param(_one_nan_inside, id="one-nan-inside"),
    pytest.param(_negated, id="negated"),
    pytest.param(_all_zero, id="all-zero"),
    pytest.param(_inf_inside, id="inf-inside"),
]


@pytest.mark.parametrize("make_field", PROBES)
def test_estimate_rejects_an_invalid_distance_field(
    make_field: Callable[[NDArray[np.float64]], NDArray[np.float64]],
) -> None:
    grid = _box_grid()
    field = make_field(_valid_field(grid))

    with pytest.raises(ValueError, match="distance_m"):
        estimate_thinnest_wall(grid, distance_m=field)


def test_estimate_of_a_valid_given_field_is_unchanged() -> None:
    grid = _box_grid()
    field = _valid_field(grid)

    given = estimate_thinnest_wall(grid, distance_m=field)
    computed = estimate_thinnest_wall(grid)

    assert given == computed
