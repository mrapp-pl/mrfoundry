"""``estimate_thinnest_wall`` refuses a given field that is not a distance field (#1668).

Only the shape of ``distance_m`` was checked. The error path of an invalid field was a bare
``assert`` or an ``IndexError`` of the ridge search, or there was none and the estimate was
silently wrong. A distance field is finite, positive inside the solid (each inside voxel
center is at least one voxel from the nearest outside center) and never negative.
"""

import dataclasses
import math
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.geometry import t0
from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall, generate_voxel_grid
from mrfoundry.mesh.resolution import _distance_field

H = 0.001
INSIDE = (4, 4, 2)
"""A voxel in the middle of the box of :func:`_box`."""
OUTSIDE = (0, 0, 0)
"""A voxel of the empty layer around the box of :func:`_padded_box`."""


def _grid(mask: NDArray[np.bool_]) -> VoxelGrid:
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(H, H, H))


def _box() -> VoxelGrid:
    """A solid 8 x 8 x 4 mm box that fills its grid of 1 mm voxels."""
    return _grid(np.ones((8, 8, 4), dtype=bool))


def _padded_box() -> VoxelGrid:
    """The box of :func:`_box` with one empty layer of voxels around it."""
    return _grid(np.pad(np.ones((8, 8, 4), dtype=bool), 1))


def _with(field: NDArray[np.float64], voxel: tuple[int, int, int], value: float) -> Any:
    changed = field.copy()
    changed[voxel] = value
    return changed


def test_a_field_of_another_shape_is_refused() -> None:
    # The axes swapped, and one layer too many: both still cover every voxel of the grid.
    field = _distance_field(_box())
    for bad in (field.transpose(2, 0, 1), np.pad(field, ((0, 0), (0, 0), (0, 1)), mode="edge")):
        with pytest.raises(ValueError, match="does not match grid shape"):
            estimate_thinnest_wall(_box(), distance_m=bad)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf], ids=repr)
def test_a_field_that_is_not_finite_is_refused(value: float) -> None:
    # On main an all-NaN field was an AssertionError, one NaN voxel was ignored, +inf gave
    # RuntimeWarnings and an IndexError, and one -inf voxel made the estimate one voxel too
    # thin.
    grid = _box()
    field = _distance_field(grid)
    for bad in (np.full_like(field, value), _with(field, INSIDE, value)):
        with pytest.raises(ValueError, match="distance_m must be finite"):
            estimate_thinnest_wall(grid, distance_m=bad)


@pytest.mark.filterwarnings("error")
def test_a_negative_field_is_refused() -> None:
    # On main the negated field was an AssertionError and one negative voxel made the
    # estimate one voxel too thin.
    grid = _box()
    field = _distance_field(grid)
    for bad in (-field, _with(field, INSIDE, -H)):
        with pytest.raises(ValueError, match="distance_m must not be negative"):
            estimate_thinnest_wall(grid, distance_m=bad)


@pytest.mark.filterwarnings("error")
def test_a_zero_inside_the_solid_is_refused() -> None:
    # On main the zero field gave a wall of 0 m and one zero voxel made the estimate one
    # voxel too thin.
    grid = _box()
    field = _distance_field(grid)
    for bad in (np.zeros_like(field), _with(field, INSIDE, 0.0)):
        with pytest.raises(ValueError, match="distance_m must be positive on every voxel"):
            estimate_thinnest_wall(grid, distance_m=bad)


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, -H], ids=repr)
def test_an_invalid_value_outside_the_solid_is_refused(value: float) -> None:
    # The ridge search reads the voxels around the solid too.
    grid = _padded_box()
    with pytest.raises(ValueError, match="distance_m must"):
        estimate_thinnest_wall(grid, distance_m=_with(_distance_field(grid), OUTSIDE, value))


def test_an_invalid_field_of_an_empty_grid_is_refused() -> None:
    grid = _grid(np.zeros((3, 3, 3), dtype=bool))
    assert estimate_thinnest_wall(grid, distance_m=np.zeros(grid.shape)) is None
    with pytest.raises(ValueError, match="distance_m must be finite"):
        estimate_thinnest_wall(grid, distance_m=np.full(grid.shape, math.nan))


@pytest.mark.parametrize(
    "grid",
    [
        _box(),
        _padded_box(),
        generate_voxel_grid(t0.t_junction(0.02, 0.1, 0.08, 0.04).mesh, 0.004).grid,
    ],
    ids=["box", "padded box", "T junction"],
)
def test_a_valid_field_gives_the_estimate_of_the_grid(grid: VoxelGrid) -> None:
    field = _distance_field(grid)
    given = field.copy()
    estimate = estimate_thinnest_wall(grid, distance_m=given)
    assert estimate is not None
    assert estimate == estimate_thinnest_wall(grid)
    np.testing.assert_array_equal(given, field)
    # A read-only field, a float32 field and a zero of negative sign outside are valid too.
    given.flags.writeable = False
    assert estimate_thinnest_wall(grid, distance_m=given) == estimate
    single = field.astype(np.float32)
    assert estimate_thinnest_wall(grid, distance_m=single) == estimate  # type: ignore[arg-type]
    signed = np.where(grid.mask, field, -0.0)
    assert estimate_thinnest_wall(grid, distance_m=signed) == estimate


def test_the_box_estimate_is_unchanged() -> None:
    # The values of main; the last digits are the float32 rounding of ``edt``.
    grid = _box()
    estimate = estimate_thinnest_wall(grid, distance_m=_distance_field(grid))
    assert estimate is not None
    assert dataclasses.astuple(estimate) == (
        0.0020000000949949026,
        H,
        0.004000000189989805,
        None,
        None,
    )
