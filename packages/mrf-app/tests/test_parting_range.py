"""The parting-height range shared by the parting-plane panel and ``mrf set-mold``."""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.app.parting_range import (
    model_range_along_m,
    parting_height_in_range,
    parting_height_text,
)

BLOCK_HEIGHT_M = 0.12
"""Height of the test block (120 mm)."""

FLOAT32_TOP_M = float(np.float32(BLOCK_HEIGHT_M))
"""The block top as a float32 vertex stores it: 0.11999999731... m (119.99999731 mm)."""


def _block_vertices_m(
    height_m: float, dtype: type[np.floating] = np.float64
) -> NDArray[np.float64]:
    """The corners of a 0.05 x 0.08 x ``height_m`` block, in float64 as a mesh holds them."""
    corners = [(x, y, z) for x in (0.0, 0.05) for y in (0.0, 0.08) for z in (0.0, height_m)]
    return np.asarray(corners, dtype=dtype).astype(np.float64)


# -- model_range_along_m ---------------------------------------------------------------


def test_the_range_along_plus_z_is_bottom_to_top() -> None:
    low_m, high_m = model_range_along_m(_block_vertices_m(BLOCK_HEIGHT_M), (0.0, 0.0, 1.0))
    assert (low_m, high_m) == (0.0, BLOCK_HEIGHT_M)


def test_the_range_along_minus_z_is_negated() -> None:
    low_m, high_m = model_range_along_m(_block_vertices_m(BLOCK_HEIGHT_M), (0.0, 0.0, -1.0))
    assert (low_m, high_m) == (-BLOCK_HEIGHT_M, 0.0)


def test_the_range_along_a_tilted_axis_projects_every_vertex() -> None:
    up = (0.0, math.sqrt(0.5), math.sqrt(0.5))
    low_m, high_m = model_range_along_m(_block_vertices_m(BLOCK_HEIGHT_M), up)
    assert low_m == pytest.approx(0.0, abs=1e-15)
    assert high_m == pytest.approx((0.08 + BLOCK_HEIGHT_M) * math.sqrt(0.5), rel=1e-12)


def test_the_range_returns_python_floats() -> None:
    low_m, high_m = model_range_along_m(_block_vertices_m(BLOCK_HEIGHT_M), (0.0, 0.0, 1.0))
    assert type(low_m) is float
    assert type(high_m) is float


def test_the_range_of_float32_vertices_keeps_the_float32_edge() -> None:
    vertices_m = _block_vertices_m(BLOCK_HEIGHT_M, dtype=np.float32)
    _, high_m = model_range_along_m(vertices_m, (0.0, 0.0, 1.0))
    assert high_m == FLOAT32_TOP_M
    assert high_m < BLOCK_HEIGHT_M


def test_the_range_of_a_flat_model_has_low_equal_to_high() -> None:
    vertices_m = _block_vertices_m(BLOCK_HEIGHT_M)
    vertices_m[:, 2] = 0.03
    low_m, high_m = model_range_along_m(vertices_m, (0.0, 0.0, 1.0))
    assert low_m == high_m == 0.03


# -- parting_height_in_range -----------------------------------------------------------


def test_the_nominal_top_is_accepted_for_a_float32_top() -> None:
    # 120 mm given, model top stored as 119.99999731 mm.
    assert parting_height_in_range(BLOCK_HEIGHT_M, 0.0, FLOAT32_TOP_M)


def test_the_float32_top_is_accepted_for_a_nominal_top() -> None:
    assert parting_height_in_range(FLOAT32_TOP_M, 0.0, BLOCK_HEIGHT_M)


def test_the_float32_range_from_the_helper_accepts_the_nominal_edges() -> None:
    vertices_m = _block_vertices_m(BLOCK_HEIGHT_M, dtype=np.float32)
    low_m, high_m = model_range_along_m(vertices_m, (0.0, 0.0, 1.0))
    assert parting_height_in_range(0.0, low_m, high_m)
    assert parting_height_in_range(BLOCK_HEIGHT_M, low_m, high_m)


@pytest.mark.parametrize("offset_m", [0.0, 0.06, BLOCK_HEIGHT_M])
def test_offsets_inside_the_range_are_accepted(offset_m: float) -> None:
    assert parting_height_in_range(offset_m, 0.0, BLOCK_HEIGHT_M)


@pytest.mark.parametrize("offset_m", [0.12001, -0.00001, 0.13, -0.01])
def test_offsets_just_outside_the_range_are_rejected(offset_m: float) -> None:
    # 0.01 mm is one step of the spin box (two decimals in mm).
    assert not parting_height_in_range(offset_m, 0.0, BLOCK_HEIGHT_M)


def test_low_equal_to_high_accepts_only_that_height() -> None:
    assert parting_height_in_range(0.03, 0.03, 0.03)
    assert not parting_height_in_range(0.03001, 0.03, 0.03)
    assert not parting_height_in_range(0.02999, 0.03, 0.03)


@pytest.mark.parametrize(
    ("offset_m", "low_m", "high_m"),
    [
        (math.nan, 0.0, BLOCK_HEIGHT_M),
        (0.06, math.nan, BLOCK_HEIGHT_M),
        (0.06, 0.0, math.nan),
    ],
)
def test_nan_is_rejected(offset_m: float, low_m: float, high_m: float) -> None:
    assert not parting_height_in_range(offset_m, low_m, high_m)


def test_a_tie_at_the_top_is_rounded_as_the_panel_rounds_it() -> None:
    # Both ends of the comparison round to 2512.13 mm, as the spin box shows them.
    assert parting_height_in_range(2.51212500001, 0.0, 2.512125)


def test_a_height_too_large_for_millimeters_is_rejected() -> None:
    assert not parting_height_in_range(1e306, 0.0, BLOCK_HEIGHT_M)


# -- parting_height_text ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset_m", "text"),
    [
        (12.34567, "12345.67"),  # six significant digits would read 12345.7
        (-12.34567, "-12345.67"),
        (1234.56789, "1234567.89"),
        (12.0, "12000"),
        (0.1234, "123.4"),
        (0.1200051, "120.01"),
        # Exact ties: away from zero, as Qt rounds them.
        (2.512125, "2512.13"),
        (-2.512125, "-2512.13"),
        (-0.000001, "0"),
        (-0.0, "0"),
        (1e297, "1e+300"),
    ],
)
def test_the_height_text_has_the_decimals_of_the_panel(offset_m: float, text: str) -> None:
    assert parting_height_text(offset_m) == text
