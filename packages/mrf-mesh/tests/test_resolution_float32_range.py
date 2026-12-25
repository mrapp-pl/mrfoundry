"""The thinnest-wall estimate rejects grids outside the float32 range of ``edt`` (#1643).

The ``edt`` package computes squared distances in float32. On main,
``estimate_thinnest_wall`` called it with no range check: 1e-23 m isotropic spacing gave a
wall of 0 m, 1e-20 m a relative error of about 2.7e-6 (above the float32 rounding bound),
and 1e19 m an inf field and an ``IndexError`` in the ridge search. The same check as the
distance field of ``mrfoundry.analysis`` (#1608) now raises ``ValueError`` before ``edt``
runs; grids within the range are computed exactly as before.
"""

import math
from collections.abc import Callable

import edt
import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.mesh import VoxelGrid, estimate_thinnest_wall, generate_voxel_grid
from mrfoundry.mesh.resolution import (
    DISTANCE_FIELD_RTOL,
    EDT_MAX_SQUARED_EXTENT_M2,
    EDT_MIN_SQUARED_SPACING_M2,
    _distance_field,
    check_edt_float32_range,
)


def _grid(mask: np.ndarray, spacing_m: tuple[float, float, float]) -> VoxelGrid:
    return VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing_m)


def _block(spacing_m: float) -> VoxelGrid:
    """A full 5 x 5 x 5 block of cubic voxels; the exact center distance is 3 voxels."""
    return _grid(np.ones((5, 5, 5), dtype=bool), (spacing_m,) * 3)


def _section(spacing_m: tuple[float, float, float]) -> VoxelGrid:
    """A 3 x 3 section in a 5 x 5 x 1 grid; the center is 2 voxels of x or y from outside."""
    mask = np.zeros((5, 5, 1), dtype=bool)
    mask[1:4, 1:4, :] = True
    return _grid(mask, spacing_m)


OUTSIDE = [
    # A wall of 0 m on main.
    pytest.param(_block(1e-23), "smallest squared spacing", id="1e-23"),
    # A relative error of about 2.7e-6 on main, with no warning.
    pytest.param(_block(1e-20), "smallest squared spacing", id="1e-20"),
    # An inf field and an IndexError in the ridge search on main.
    pytest.param(_block(1e19), "squared grid extent", id="1e19"),
    pytest.param(_section((1e-3, 1e-3, 1e40)), "squared grid extent", id="1e-3,1e-3,1e40"),
    # Each squared extent, (5 * 2.4e18 m)^2 = 1.44e38 m^2, is below the limit of 3.4e38 m^2,
    # but not their sum.
    pytest.param(_block(2.4e18), "squared grid extent", id="2.4e18"),
]


@pytest.mark.parametrize(("grid", "limit"), OUTSIDE)
def test_estimate_on_a_grid_outside_the_float32_range_raises(grid: VoxelGrid, limit: str) -> None:
    with pytest.raises(ValueError, match=limit):
        estimate_thinnest_wall(grid)


@pytest.mark.parametrize(("grid", "limit"), OUTSIDE)
def test_the_check_raises_before_edt_runs(
    grid: VoxelGrid, limit: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("edt ran on a grid outside the float32 range")

    monkeypatch.setattr(edt, "edt", must_not_run)
    with pytest.raises(ValueError, match=limit):
        check_edt_float32_range(grid)
    with pytest.raises(ValueError, match=limit):
        estimate_thinnest_wall(grid)


@pytest.mark.filterwarnings("error")
def test_spacing_whose_squares_leave_the_float64_range_raises_without_numpy_warnings() -> None:
    # (1e-200 m)^2 underflows float64 to 0 and (1e200 m)^2 overflows it to inf.
    with pytest.raises(ValueError, match="smallest squared spacing"):
        check_edt_float32_range(_section((1e-200, 1e-100, 1e300)))
    with pytest.raises(ValueError, match="squared grid extent"):
        check_edt_float32_range(_section((1e-18, 1e-18, 1e200)))


def test_limits_come_from_the_float32_type() -> None:
    finfo = np.finfo(np.float32)
    assert float(finfo.tiny) == EDT_MIN_SQUARED_SPACING_M2
    assert float(finfo.max) == EDT_MAX_SQUARED_EXTENT_M2


def _just_inside_the_smallest_spacing() -> float:
    spacing_m = math.sqrt(EDT_MIN_SQUARED_SPACING_M2)
    while spacing_m**2 < EDT_MIN_SQUARED_SPACING_M2:
        spacing_m = math.nextafter(spacing_m, math.inf)
    return spacing_m


def _just_inside_the_largest_spacing() -> float:
    # The block extends 5 voxels along each of the 3 axes.
    spacing_m = math.sqrt(EDT_MAX_SQUARED_EXTENT_M2 / 75.0)
    while sum((5 * spacing_m) ** 2 for _ in range(3)) > EDT_MAX_SQUARED_EXTENT_M2:
        spacing_m = math.nextafter(spacing_m, 0.0)
    return spacing_m


@pytest.mark.parametrize(
    "spacing_m",
    [
        pytest.param(_just_inside_the_smallest_spacing(), id="smallest"),
        pytest.param(_just_inside_the_largest_spacing(), id="largest"),
    ],
)
def test_estimate_at_the_float32_limits_is_computed(spacing_m: float) -> None:
    grid = _block(spacing_m)
    check_edt_float32_range(grid)
    estimate = estimate_thinnest_wall(grid)
    assert estimate is not None
    assert math.isfinite(estimate.thickness_m)
    assert estimate.max_distance_m == pytest.approx(3.0 * spacing_m, rel=DISTANCE_FIELD_RTOL)


def test_anisotropic_spacing_within_the_float32_range_is_accepted() -> None:
    # 1e19 m along z is within the range for this section: (1 * 1e19 m)^2 = 1e38 m^2.
    check_edt_float32_range(_section((1e-3, 1e-3, 1e19)))


def test_a_given_distance_field_is_not_checked() -> None:
    # The check guards the edt call; a field the caller computed is used as it is, even on a
    # grid whose spacing is outside the range.
    grid = _block(1e-23)
    with pytest.raises(ValueError, match="smallest squared spacing"):
        check_edt_float32_range(grid)
    field = _distance_field(_block(1e-3)) * 1e-20
    estimate = estimate_thinnest_wall(grid, distance_m=field)
    assert estimate is not None
    assert estimate.max_distance_m == float(field.max())


def test_a_grid_with_no_solid_voxel_is_not_checked() -> None:
    # edt does not run when there is no voxel inside the solid, so nothing can go wrong.
    grid = _grid(np.zeros((5, 5, 5), dtype=bool), (1e-23,) * 3)
    with pytest.raises(ValueError, match="smallest squared spacing"):
        check_edt_float32_range(grid)
    assert estimate_thinnest_wall(grid) is None


def _t0_plate() -> VoxelGrid:
    return generate_voxel_grid(t0.plate(0.01, 0.1, 0.1).mesh, spacing_m=0.002).grid


@pytest.mark.parametrize(
    "make_grid",
    [
        pytest.param(lambda: _block(1e-3), id="block"),
        pytest.param(lambda: _section((1e-3, 2e-3, 5e-3)), id="anisotropic"),
        pytest.param(_t0_plate, id="t0-plate"),
    ],
)
def test_fields_within_the_range_are_those_of_edt(make_grid: Callable[[], VoxelGrid]) -> None:
    """The check does not change how a grid within the range is computed (bit-identical)."""
    grid = make_grid()
    expected = np.asarray(
        edt.edt(
            np.array(grid.mask, order="C", copy=True),
            anisotropy=grid.spacing_m,
            black_border=True,
            parallel=1,
        ),
        dtype=np.float64,
    )
    np.testing.assert_array_equal(_distance_field(grid), expected)
