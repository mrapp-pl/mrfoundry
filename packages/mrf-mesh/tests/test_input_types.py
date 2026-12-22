"""Argument types of the grid generator, the grid layout and the voxel grid (issue #1667).

A range check alone lets ``True`` through as 1, NumPy parses ``"0.01"`` as a number, and a
NaN cell limit makes every comparison false. These tests pin that integers (``max_cells``,
``padding_voxels``, ``parallel``) must be integers other than a bool, that real arguments
must be real numbers other than a bool and are recorded as ``float``, and that the
provenance of a generated grid is always plain JSON.
"""

import json
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.mesh import (
    Alignment,
    GeneratedVoxelGrid,
    ReferencePlane,
    VoxelGrid,
    estimate_thinnest_wall,
    generate_voxel_grid,
    layout_voxel_grid,
    voxel_boundary_surface,
)

# A fictitious 20 x 100 x 100 mm plate, as in the issue; 10 mm voxels keep the grids small.
PLATE = t0.plate(0.02, 0.1, 0.1).mesh
SPACING_M = 0.01
WALL_M = 0.02
BOUNDS = np.array([[0.0, 0.0, 0.0], [0.02, 0.1, 0.1]])
MASK = np.ones((2, 2, 2), dtype=bool)

BOOLS = [True, False, np.True_, np.False_]
NOT_INTEGERS = [
    float("nan"),
    float("inf"),
    -float("inf"),
    1e8,
    2.0,
    2.5,
    np.float64(2.0),
    "2",
    None,
    Fraction(2),
]
NOT_REALS = ["0.01", b"0.01", 0.01 + 0j, np.complex128(0.01), Decimal("0.01")]
"""Values that are not real numbers, as a scalar or as each value of a spacing.

``decimal.Decimal`` is not a ``numbers.Real`` and is refused, as by the analysis checks;
on main a ``Decimal`` spacing gave a grid.
"""
NOT_REAL_SCALARS = [*NOT_REALS, [0.02], np.array(0.02)]
"""Also not a real number where one scalar is expected (a 0-d array included)."""


def _json(generated: GeneratedVoxelGrid) -> str:
    return json.dumps(generated.to_provenance(), allow_nan=False)


def _same_result(a: GeneratedVoxelGrid, b: GeneratedVoxelGrid) -> None:
    assert a.grid == b.grid
    assert a.grid.mask_sha256 == b.grid.mask_sha256
    assert _json(a) == _json(b)


# --- max_cells ---------------------------------------------------------------------------


@pytest.mark.parametrize("spacing_m", [SPACING_M, None], ids=["explicit", "auto"])
def test_a_nan_cell_limit_is_refused(spacing_m: float | None) -> None:
    # On main the explicit spacing gave a grid with no cell limit at all, and the automatic
    # spacing failed with an unrelated message about a NaN spacing.
    with pytest.raises(TypeError, match="max_cells must be an integer"):
        generate_voxel_grid(PLATE, spacing_m, max_cells=float("nan"))  # type: ignore[arg-type]


@pytest.mark.parametrize("max_cells", BOOLS + NOT_INTEGERS, ids=repr)
@pytest.mark.parametrize("spacing_m", [SPACING_M, None], ids=["explicit", "auto"])
def test_a_cell_limit_that_is_not_an_integer_is_refused(
    spacing_m: float | None, max_cells: object
) -> None:
    with pytest.raises(TypeError, match="max_cells must be an integer"):
        generate_voxel_grid(PLATE, spacing_m, max_cells=max_cells)  # type: ignore[arg-type]


def test_a_numpy_integer_cell_limit_is_recorded_as_an_int() -> None:
    expected = generate_voxel_grid(PLATE, SPACING_M, max_cells=10**8)
    generated = generate_voxel_grid(PLATE, SPACING_M, max_cells=np.int64(10**8))  # type: ignore[arg-type]
    assert type(generated.max_cells) is int
    assert type(generated.to_provenance()["generation"]["max_cells"]) is int
    _same_result(generated, expected)


# --- padding_voxels ----------------------------------------------------------------------


@pytest.mark.parametrize("padding", BOOLS + NOT_INTEGERS, ids=repr)
def test_a_padding_that_is_not_an_integer_is_refused_by_the_generator(padding: object) -> None:
    with pytest.raises(TypeError, match="padding_voxels must be an integer"):
        generate_voxel_grid(PLATE, SPACING_M, padding_voxels=padding)  # type: ignore[arg-type]


@pytest.mark.parametrize("padding", BOOLS + NOT_INTEGERS, ids=repr)
def test_a_padding_that_is_not_an_integer_is_refused_by_the_layout(padding: object) -> None:
    # On main a padding of 2.0 gave a float shape (38.0, 31.0, 11.0) and True was stored.
    with pytest.raises(TypeError, match="padding_voxels must be an integer"):
        layout_voxel_grid(BOUNDS, SPACING_M, Alignment.none(), padding_voxels=padding)  # type: ignore[arg-type]


@pytest.mark.parametrize("padding", BOOLS + NOT_INTEGERS, ids=repr)
def test_a_padding_that_is_not_an_integer_is_refused_by_the_grid(padding: object) -> None:
    with pytest.raises(TypeError, match="padding_voxels must be an integer"):
        VoxelGrid(MASK, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), padding_voxels=padding)  # type: ignore[arg-type]


def test_a_numpy_integer_padding_gives_the_int_layout() -> None:
    expected = layout_voxel_grid(BOUNDS, SPACING_M, Alignment.none(), padding_voxels=2)
    layout = layout_voxel_grid(BOUNDS, SPACING_M, Alignment.none(), padding_voxels=np.int64(2))  # type: ignore[arg-type]
    assert layout == expected
    assert all(type(n) is int for n in layout.shape)
    assert type(layout.padding_voxels) is int
    grid = VoxelGrid(MASK, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), padding_voxels=np.int32(2))  # type: ignore[arg-type]
    assert type(grid.padding_voxels) is int
    assert type(grid.to_provenance()["padding_voxels"]) is int
    generated = generate_voxel_grid(PLATE, SPACING_M, padding_voxels=np.int64(2))  # type: ignore[arg-type]
    _same_result(generated, generate_voxel_grid(PLATE, SPACING_M, padding_voxels=2))


# --- parallel ----------------------------------------------------------------------------


@pytest.mark.parametrize("parallel", BOOLS + NOT_INTEGERS, ids=repr)
def test_a_thread_count_that_is_not_an_integer_is_refused(parallel: object) -> None:
    with pytest.raises(TypeError, match="parallel must be an integer"):
        generate_voxel_grid(PLATE, SPACING_M, parallel=parallel)  # type: ignore[arg-type]


def test_a_numpy_integer_thread_count_gives_the_same_grid() -> None:
    generated = generate_voxel_grid(PLATE, SPACING_M, parallel=np.int64(1))  # type: ignore[arg-type]
    _same_result(generated, generate_voxel_grid(PLATE, SPACING_M, parallel=1))


@pytest.mark.parametrize("parallel", BOOLS + NOT_INTEGERS, ids=repr)
@pytest.mark.parametrize("given", [False, True], ids=["computed", "given"])
def test_a_thread_count_that_is_not_an_integer_is_refused_by_the_wall_estimate(
    given: bool, parallel: object
) -> None:
    # On main 2.0 and 2.5 ran on 2 threads and False on all of them (issue #1680).
    grid = VoxelGrid(MASK, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
    distance_m = np.ones(MASK.shape) if given else None
    with pytest.raises(TypeError, match="parallel must be an integer"):
        estimate_thinnest_wall(grid, distance_m=distance_m, parallel=parallel)  # type: ignore[arg-type]


def test_a_numpy_integer_thread_count_gives_the_same_wall_estimate() -> None:
    grid = generate_voxel_grid(PLATE, SPACING_M).grid
    expected = estimate_thinnest_wall(grid)
    assert expected is not None
    assert estimate_thinnest_wall(grid, parallel=2) == expected
    assert estimate_thinnest_wall(grid, parallel=np.int64(2)) == expected  # type: ignore[arg-type]


# --- spacing_m ---------------------------------------------------------------------------


SPACINGS_WITH_A_BOOL = [
    True,
    np.True_,
    (True, 0.01, 0.01),
    (np.array(True), 0.01, 0.01),
    np.array([True, True, True]),
]


@pytest.mark.parametrize("spacing_m", SPACINGS_WITH_A_BOOL + NOT_REALS, ids=repr)
def test_a_spacing_that_is_not_real_is_refused_by_the_generator(spacing_m: object) -> None:
    # On main True gave a 3 x 3 x 3 grid of 1 m voxels and "0.01" was parsed.
    with pytest.raises(TypeError, match="spacing_m must be a real number"):
        generate_voxel_grid(PLATE, spacing_m)  # type: ignore[arg-type]


@pytest.mark.parametrize("spacing_m", SPACINGS_WITH_A_BOOL + NOT_REALS, ids=repr)
def test_a_spacing_that_is_not_real_is_refused_by_the_layout(spacing_m: object) -> None:
    with pytest.raises(TypeError, match="spacing_m must be a real number"):
        layout_voxel_grid(BOUNDS, spacing_m, Alignment.none())  # type: ignore[arg-type]


@pytest.mark.parametrize("spacing_m", SPACINGS_WITH_A_BOOL + NOT_REALS, ids=repr)
def test_a_spacing_that_is_not_real_is_refused_by_the_grid(spacing_m: object) -> None:
    with pytest.raises(TypeError, match="spacing_m must be a real number"):
        VoxelGrid(MASK, (0.0, 0.0, 0.0), spacing_m)  # type: ignore[arg-type]


@pytest.mark.parametrize("origin_m", [True, (0.0, np.False_, 0.0), "0", 0j], ids=repr)
def test_an_origin_that_is_not_real_is_refused_by_the_grid(origin_m: object) -> None:
    with pytest.raises(TypeError, match="origin_m must be a real number"):
        VoxelGrid(MASK, origin_m, (1.0, 1.0, 1.0))  # type: ignore[arg-type]


@pytest.mark.parametrize("spacing_m", SPACINGS_WITH_A_BOOL + NOT_REALS, ids=repr)
def test_a_spacing_that_is_not_real_is_refused_by_the_boundary_surface(spacing_m: object) -> None:
    # On main True and "0.5" gave a surface of 1 m and 0.5 m voxels.
    with pytest.raises(TypeError, match="spacing_m must be a real number"):
        voxel_boundary_surface(MASK, 0.0, spacing_m)  # type: ignore[arg-type]


def test_an_origin_that_is_not_real_is_refused_by_the_boundary_surface() -> None:
    with pytest.raises(TypeError, match="origin_m must be a real number"):
        voxel_boundary_surface(MASK, True, 1.0)


@pytest.mark.parametrize(
    "spacing_m",
    [
        [SPACING_M] * 3,
        np.array([SPACING_M] * 3),
        np.float64(SPACING_M),
        np.array(SPACING_M),
        (np.array(SPACING_M),) * 3,
        Fraction(1, 100),
        np.array([SPACING_M] * 3, dtype=np.longdouble),
    ],
    ids=repr,
)
def test_a_spacing_of_another_real_type_acts_as_its_float(spacing_m: object) -> None:
    expected = generate_voxel_grid(PLATE, (SPACING_M, SPACING_M, SPACING_M))
    generated = generate_voxel_grid(PLATE, spacing_m)  # type: ignore[arg-type]
    _same_result(generated, expected)
    assert all(type(s) is float for s in generated.requested_spacing_m)


def test_a_float32_spacing_acts_as_its_float() -> None:
    value = np.float32(SPACING_M)
    expected = generate_voxel_grid(PLATE, float(value))
    _same_result(generate_voxel_grid(PLATE, value), expected)
    _same_result(generate_voxel_grid(PLATE, np.full(3, value)), expected)


# --- thinnest_wall_m and min_voxels_across_wall ------------------------------------------


@pytest.mark.parametrize("wall_m", BOOLS + NOT_REAL_SCALARS, ids=repr)
@pytest.mark.parametrize("spacing_m", [SPACING_M, None], ids=["explicit", "auto"])
def test_a_given_wall_that_is_not_real_is_refused(spacing_m: float | None, wall_m: object) -> None:
    # On main True was a given wall of 1 m, recorded as the JSON bool true.
    with pytest.raises(TypeError, match="thinnest_wall_m must be a real number"):
        generate_voxel_grid(PLATE, spacing_m, thinnest_wall_m=wall_m)  # type: ignore[arg-type]


@pytest.mark.parametrize("min_voxels", [*BOOLS, *NOT_REAL_SCALARS, None], ids=repr)
def test_a_voxel_count_that_is_not_real_is_refused(min_voxels: object) -> None:
    # On main True required 1.0 voxel across the wall, without a warning.
    with pytest.raises(TypeError, match="min_voxels_across_wall must be a real number"):
        generate_voxel_grid(PLATE, SPACING_M, min_voxels_across_wall=min_voxels)  # type: ignore[arg-type]


@pytest.mark.parametrize("spacing_m", [SPACING_M, None], ids=["explicit", "auto"])
@pytest.mark.parametrize(
    "wall_m", [np.float32(WALL_M), np.float16(WALL_M), Fraction(WALL_M)], ids=repr
)
def test_a_given_wall_of_another_real_type_is_recorded_as_its_float(
    spacing_m: float | None, wall_m: object
) -> None:
    # On main an np.float32 wall was kept as is and the provenance JSON failed.
    expected = generate_voxel_grid(PLATE, spacing_m, thinnest_wall_m=float(wall_m))  # type: ignore[arg-type]
    generated = generate_voxel_grid(PLATE, spacing_m, thinnest_wall_m=wall_m)  # type: ignore[arg-type]
    assert type(generated.thinnest_wall_m) is float
    assert all(type(s) is float for s in generated.requested_spacing_m)
    _same_result(generated, expected)


@pytest.mark.parametrize("min_voxels", [np.float32(4.0), np.int64(4), 4, Fraction(4)], ids=repr)
def test_a_voxel_count_of_another_real_type_is_recorded_as_its_float(min_voxels: object) -> None:
    # On main an np.float32 count gave a float32 thin-section threshold and the provenance
    # JSON failed.
    expected = generate_voxel_grid(PLATE, SPACING_M, min_voxels_across_wall=4.0)
    generated = generate_voxel_grid(PLATE, SPACING_M, min_voxels_across_wall=min_voxels)  # type: ignore[arg-type]
    assert type(generated.min_voxels_across_wall) is float
    assert generated.fill_check is not None
    assert type(generated.fill_check.thin_section_m) is float
    _same_result(generated, expected)


@pytest.mark.parametrize("wall_m", [10**400, -(10**400), Fraction(10**400)], ids=repr)
def test_a_given_wall_beyond_the_float_range_is_a_value_error(wall_m: object) -> None:
    with pytest.raises(ValueError, match="thinnest_wall_m must be positive and finite"):
        generate_voxel_grid(PLATE, SPACING_M, thinnest_wall_m=wall_m)  # type: ignore[arg-type]


def test_a_voxel_count_beyond_the_float_range_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="min_voxels_across_wall must be positive and finite"):
        generate_voxel_grid(PLATE, SPACING_M, min_voxels_across_wall=10**400)


def test_a_spacing_beyond_the_float_range_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="spacing must be positive and finite"):
        generate_voxel_grid(PLATE, 10**400)


# --- ReferencePlane.coordinate_m ---------------------------------------------------------


@pytest.mark.parametrize("coordinate_m", BOOLS + NOT_REAL_SCALARS, ids=repr)
def test_a_plane_coordinate_that_is_not_real_is_refused(coordinate_m: object) -> None:
    # On main True was a plane at 1 m and a Decimal was accepted.
    with pytest.raises(TypeError, match="coordinate_m must be a real number"):
        ReferencePlane("parting_plane", "z", coordinate_m)  # type: ignore[arg-type]


@pytest.mark.parametrize("coordinate_m", [10**400, -(10**400), Fraction(10**400)], ids=repr)
def test_a_plane_coordinate_beyond_the_float_range_is_a_value_error(coordinate_m: object) -> None:
    # On main this was an OverflowError of math.isfinite.
    with pytest.raises(ValueError, match="coordinate_m must be finite"):
        ReferencePlane("parting_plane", "z", coordinate_m)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "coordinate_m", [np.float32(0.25), np.float64(0.25), np.int64(0), 0, Fraction(1, 4)], ids=repr
)
def test_a_plane_coordinate_of_another_real_type_is_recorded_as_its_float(
    coordinate_m: object,
) -> None:
    plane = ReferencePlane("parting_plane", "z", coordinate_m)  # type: ignore[arg-type]
    assert type(plane.coordinate_m) is float
    assert plane == ReferencePlane("parting_plane", "z", float(coordinate_m))  # type: ignore[arg-type]
    json.dumps(plane.to_provenance(), allow_nan=False)
