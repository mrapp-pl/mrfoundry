"""Tests of the warning about a modulus above the radius of a zone
(``mrfoundry.analysis.zone_radius``)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY,
    largest_radius_m,
    moduli_above_radius_warning,
    modulus_above_radius_warning,
)

RADIUS_M = 0.01379
SPACING_M = (0.0005, 0.0005, 0.0005)
LIMIT_M = RADIUS_M + math.sqrt(3.0) / 2.0 * 0.0005


def test_the_limit_is_half_a_voxel_diagonal_above_the_radius() -> None:
    assert largest_radius_m(RADIUS_M, SPACING_M) == pytest.approx(LIMIT_M, rel=1e-12)
    assert largest_radius_m(0.01, (0.002, 0.003, 0.006)) == pytest.approx(0.0135, rel=1e-12)


def test_the_warning_starts_just_above_the_limit() -> None:
    limit_m = largest_radius_m(RADIUS_M, SPACING_M)
    contact_m2 = 96e-4
    # Above the radius of the grid, but within its error.
    for modulus_m in (RADIUS_M * 1.01, limit_m):
        assert modulus_above_radius_warning(5, modulus_m, contact_m2, limit_m) is None
    modulus_m = float(np.nextafter(limit_m, 1.0))
    warning = modulus_above_radius_warning(5, modulus_m, contact_m2, limit_m)
    assert warning is not None
    assert warning.quantity == ZONE_ABOVE_RADIUS_QUANTITY
    assert warning.value == modulus_m
    assert warning.valid_range is not None
    assert warning.valid_range.max == limit_m
    # The two numbers never read the same.
    assert f"{limit_m * 1e3:.2f} mm, is larger" not in warning.message


def test_a_zone_without_contact_or_without_a_modulus_does_not_warn() -> None:
    # The block with narrow holes of issue #3186, cooled on all sides.
    assert modulus_above_radius_warning(1, 0.0316, 0.0, 0.0066) is None
    assert modulus_above_radius_warning(1, None, 1e-4, 0.0066) is None


def test_the_text_names_the_zone_and_both_numbers_and_calls_nothing_impossible() -> None:
    warning = modulus_above_radius_warning(5, 0.01729, 96e-4, LIMIT_M)
    assert warning is not None
    assert "the modulus of zone 5, 17.29 mm, is larger than the radius" in warning.message
    assert "at most 14.22 mm" in warning.message
    assert "need not be an error" in warning.message
    # Another warning can say to size the riser from its value and not from this modulus (#2528).
    assert "or the one for its thick part or its riser if another warning gives one" in (
        warning.message
    )


def test_one_warning_for_many_zones_has_the_largest_modulus() -> None:
    warning = moduli_above_radius_warning({2: (0.015, 0.014), 7: (0.018, 0.017), 9: (0.016, 0.01)})
    assert warning.quantity == ZONES_ABOVE_RADIUS_QUANTITY
    assert warning.value == 0.018
    assert warning.valid_range is not None
    assert warning.valid_range.max == 0.017
    assert "the moduli of 3 zones (2, 7, 9)" in warning.message
    assert "18.00 mm in zone 7, with a radius of at most 17.00 mm" in warning.message


def test_the_texts_fit_what_the_assistant_keeps_of_a_stored_text() -> None:
    one = modulus_above_radius_warning(383, 0.1234, 1.0, 0.1)
    assert one is not None
    many = moduli_above_radius_warning(dict.fromkeys(range(101, 484), (0.1234, 0.1)))
    assert max(len(one.message), len(many.message)) <= 500
