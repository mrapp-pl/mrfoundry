"""Tests for mrfoundry.rules.riser: sizing a cylindrical riser by the modulus method.

The margins, ratios, efficiencies and shrinkages below are test inputs chosen for easy hand
arithmetic, not literature values. The source keys are made up and are not real references.
"""

import math
import random
import re
import sys
from collections.abc import Callable, Generator
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from mrfoundry.core.validity import Result, ValidityRange, WarningCode
from mrfoundry.rules.riser import (
    CHVORINOV_EXPONENT_QUANTITY,
    FEED_EFFICIENCY_QUANTITY,
    FEED_VOLUME_RATIO_QUANTITY,
    HEIGHT_TO_DIAMETER_QUANTITY,
    MODULUS_MARGIN_QUANTITY,
    SHRINKAGE_QUANTITY,
    TIME_MARGIN_QUANTITY,
    CylindricalRiser,
    FeedVolumeCheck,
    RiserDiameterRange,
    cylinder_modulus_m,
    modulus_under_riser_m,
    required_riser_modulus_m,
    riser_diameters_on_zone,
    riser_feed_volume_check,
    size_cylindrical_riser,
)

KEY = ("Fixture2000",)
OTHER_KEY = ("Fixture2001",)
EXPONENT_KEY = ("Fixture2002",)

lengths_m = st.floats(min_value=1e-3, max_value=10.0, allow_nan=False, allow_infinity=False)
ratios = st.floats(min_value=0.1, max_value=10.0, allow_nan=False, allow_infinity=False)


def direct_v_over_a(diameter_m: float, height_m: float, end_faces: int) -> float:
    """V/A of a cylinder computed from its volume and area, without simplifying."""
    volume = math.pi * diameter_m**2 / 4.0 * height_m
    area = math.pi * diameter_m * height_m + end_faces * math.pi * diameter_m**2 / 4.0
    return volume / area


def codes(result: object) -> set[tuple[WarningCode, str]]:
    warnings = getattr(result, "warnings", ())
    return {(warning.code, warning.quantity) for warning in warnings}


# ---------------------------------------------------------------------------
# cylinder_modulus_m
# ---------------------------------------------------------------------------


def test_modulus_h_equals_d_lateral_and_top() -> None:
    # H = D, one cooling end face: M = D H / (4 H + D) = D / 5.
    result = cylinder_modulus_m(0.1, 0.1, top_cools=True, bottom_cools=False)
    assert result.value == pytest.approx(0.1 / 5.0, rel=1e-15)
    assert result.value == pytest.approx(direct_v_over_a(0.1, 0.1, 1), rel=1e-14)
    assert result.unit == "m"
    assert result.warnings == ()
    assert result.source_keys == ()


def test_modulus_h_equals_d_both_ends() -> None:
    result = cylinder_modulus_m(0.12, 0.12, top_cools=True, bottom_cools=True)
    assert result.value == pytest.approx(0.12 / 6.0, rel=1e-15)


@pytest.mark.parametrize(
    ("contact_diameter_m", "expected_m"),
    # D = H = 0.12 m, top cools, the ring of the base outside the contact cools. Dividing
    # V = pi D^3 / 4 and A = pi D^2 + pi D^2 / 4 + pi (D^2 - d^2) / 4 by pi D^2 / 4 gives
    # M = D / (6 - (d / D)^2): 0.12 / 5.4375, 0.12 / 5.75 and 0.12 / (53 / 9).
    [(0.09, 0.0220690), (0.06, 0.0208696), (0.04, 0.0203774)],
)
def test_modulus_of_a_riser_on_a_neck_lies_between_the_two_bottom_flags(
    contact_diameter_m: float, expected_m: float
) -> None:
    """The docstring of cylinder_modulus_m says so, and which flag is on the safe side."""
    size_m = 0.12
    volume = math.pi * size_m**3 / 4.0
    ring = math.pi * (size_m**2 - contact_diameter_m**2) / 4.0
    true_m = volume / (math.pi * size_m**2 + math.pi * size_m**2 / 4.0 + ring)
    assert true_m == pytest.approx(expected_m, rel=1e-5)
    low = cylinder_modulus_m(size_m, size_m, top_cools=True, bottom_cools=True).value
    high = cylinder_modulus_m(size_m, size_m, top_cools=True, bottom_cools=False).value
    assert low == pytest.approx(0.020)
    assert high == pytest.approx(0.024)
    assert low < true_m < high


def test_modulus_lateral_only_is_infinite_cylinder() -> None:
    # No cooling end face: V/A = r / 2 = D / 4 for any height.
    for height_m in (0.01, 0.2, 5.0):
        result = cylinder_modulus_m(0.2, height_m, top_cools=False, bottom_cools=False)
        assert result.value == pytest.approx(0.2 / 4.0, rel=1e-15)


def test_modulus_h_twice_d_top_only() -> None:
    # H = 2 D, one end face: M = D (2 D) / (8 D + D) = 2 D / 9.
    result = cylinder_modulus_m(0.09, 0.18, top_cools=True, bottom_cools=False)
    assert result.value == pytest.approx(2.0 * 0.09 / 9.0, rel=1e-15)


def test_modulus_top_and_bottom_are_symmetric() -> None:
    top = cylinder_modulus_m(0.1, 0.07, top_cools=True, bottom_cools=False)
    bottom = cylinder_modulus_m(0.1, 0.07, top_cools=False, bottom_cools=True)
    assert top.value == bottom.value


NOT_BOOLS = ["False", None, 0, 1]


@pytest.mark.parametrize("flag", NOT_BOOLS)
@pytest.mark.parametrize("face", ["top_cools", "bottom_cools"])
def test_modulus_rejects_cooling_flags_that_are_not_bools(face: str, flag: object) -> None:
    # Regression: any truthy value counted as a cooling face, so "False" gave D/5.
    flags: dict[str, object] = {"top_cools": False, "bottom_cools": False, face: flag}
    with pytest.raises(TypeError, match=f"{face} must be a bool"):
        cylinder_modulus_m(0.1, 0.1, **flags)  # type: ignore[arg-type]


class _BoolLike:
    """Stands in for a bool of another library, such as ``numpy.bool``, named ``bool``."""

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "False"


_BoolLike.__name__ = _BoolLike.__qualname__ = "bool"


def test_cooling_flag_error_names_the_full_type() -> None:
    # A bare type name would read "must be a bool, got bool" for numpy.bool.
    with pytest.raises(TypeError) as error:
        cylinder_modulus_m(0.1, 0.1, top_cools=_BoolLike(), bottom_cools=False)  # type: ignore[arg-type]
    assert str(error.value) == f"top_cools must be a bool, got {_BoolLike.__module__}.bool False"


@given(diameter_m=lengths_m, height_m=lengths_m, top=st.booleans(), bottom=st.booleans())
def test_modulus_matches_direct_v_over_a(
    diameter_m: float, height_m: float, top: bool, bottom: bool
) -> None:
    result = cylinder_modulus_m(diameter_m, height_m, top_cools=top, bottom_cools=bottom)
    assert result.value == pytest.approx(
        direct_v_over_a(diameter_m, height_m, int(top) + int(bottom)), rel=1e-12
    )


@pytest.mark.parametrize(
    ("diameter_m", "height_m"),
    [(-0.1, 0.1), (0.1, -0.1), (0.0, 0.1), (0.1, 0.0), (math.nan, 0.1), (0.1, math.inf)],
)
def test_modulus_rejects_invalid_dimensions(diameter_m: float, height_m: float) -> None:
    with pytest.raises(ValueError, match=r"positive|finite"):
        cylinder_modulus_m(diameter_m, height_m, top_cools=True, bottom_cools=False)


@pytest.mark.parametrize(
    ("diameter_m", "height_m"),
    [
        (1e200, 1e200),  # D H overflows to inf
        (1e-170, 1e-170),  # D H underflows to 0
        (10**400, 1.0),  # an int no float can hold
    ],
)
def test_modulus_rejects_dimensions_outside_float_range(diameter_m: float, height_m: float) -> None:
    # Regression: these returned inf or 0.0 without a warning, or raised OverflowError.
    with pytest.raises(ValueError, match=r"floating-point range|finite"):
        cylinder_modulus_m(diameter_m, height_m, top_cools=True, bottom_cools=False)


# ---------------------------------------------------------------------------
# required_riser_modulus_m
# ---------------------------------------------------------------------------


def test_required_modulus_on_modulus_basis() -> None:
    result = required_riser_modulus_m(0.02, margin=1.2, basis="modulus", source_keys=KEY)
    assert result.value == pytest.approx(1.2 * 0.02, rel=1e-15)
    assert result.unit == "m"
    assert result.source_keys == KEY
    assert result.warnings == ()


def test_required_modulus_on_time_basis_is_square_root() -> None:
    result = required_riser_modulus_m(
        0.02,
        margin=1.21,
        basis="time",
        source_keys=KEY,
        chvorinov_exponent=2.0,
        chvorinov_exponent_source_keys=EXPONENT_KEY,
    )
    # sqrt(1.21) = 1.1 exactly: the time ratio (M_R / M_C)^2 equals the margin.
    assert result.value == pytest.approx(1.1 * 0.02, rel=1e-15)
    assert (result.value / 0.02) ** 2 == pytest.approx(1.21, rel=1e-15)
    assert result.source_keys == (*KEY, *EXPONENT_KEY)
    assert result.warnings == ()


def test_time_basis_uses_the_given_exponent() -> None:
    # n = 1.5: M_R = margin^(1/1.5) M_C, so (M_R / M_C)^1.5 equals the margin.
    result = required_riser_modulus_m(
        0.02,
        margin=1.3,
        basis="time",
        source_keys=KEY,
        chvorinov_exponent=1.5,
        chvorinov_exponent_source_keys=EXPONENT_KEY,
    )
    assert result.value == pytest.approx(1.3 ** (1.0 / 1.5) * 0.02, rel=1e-15)
    assert (result.value / 0.02) ** 1.5 == pytest.approx(1.3, rel=1e-14)


def test_time_basis_exponent_without_source_warns() -> None:
    result = required_riser_modulus_m(
        0.02, margin=1.21, basis="time", chvorinov_exponent=2.0, source_keys=KEY
    )
    assert result.source_keys == KEY
    assert codes(result) == {(WarningCode.MISSING_SOURCE, CHVORINOV_EXPONENT_QUANTITY)}
    (warning,) = result.warnings
    assert warning.value == 2.0


def test_time_basis_requires_the_exponent() -> None:
    # No built-in literature exponent (rule 2): the caller has to pass it.
    with pytest.raises(ValueError, match="needs chvorinov_exponent"):
        required_riser_modulus_m(0.02, margin=1.21, basis="time", source_keys=KEY)


@pytest.mark.parametrize(
    ("exponent", "exponent_keys"), [(2.0, ()), (2.0, EXPONENT_KEY), (None, EXPONENT_KEY)]
)
def test_modulus_basis_rejects_an_exponent(
    exponent: float | None, exponent_keys: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError, match="only on the 'time' basis"):
        required_riser_modulus_m(
            0.02,
            margin=1.2,
            basis="modulus",
            source_keys=KEY,
            chvorinov_exponent=exponent,
            chvorinov_exponent_source_keys=exponent_keys,
        )


@pytest.mark.parametrize("exponent", [0.0, -2.0, math.nan, math.inf])
def test_time_basis_rejects_invalid_exponent(exponent: float) -> None:
    with pytest.raises(ValueError, match=r"positive|finite"):
        required_riser_modulus_m(
            0.02,
            margin=1.21,
            basis="time",
            source_keys=KEY,
            chvorinov_exponent=exponent,
            chvorinov_exponent_source_keys=EXPONENT_KEY,
        )


@pytest.mark.parametrize("exponent", [0.01, 0.5, 100.0])
def test_time_basis_does_not_check_the_range_of_the_exponent(exponent: float) -> None:
    # No source for a validity range of n is known yet (issue #1675), so a mistyped exponent
    # gives no warning, as the docstring states.
    result = required_riser_modulus_m(
        0.02,
        margin=1.2,
        basis="time",
        source_keys=KEY,
        chvorinov_exponent=exponent,
        chvorinov_exponent_source_keys=EXPONENT_KEY,
    )
    assert result.value == pytest.approx(1.2 ** (1.0 / exponent) * 0.02, rel=1e-12)
    assert result.warnings == ()


def test_time_basis_needs_a_smaller_riser_than_modulus_basis() -> None:
    by_time = required_riser_modulus_m(
        0.03, margin=1.2, basis="time", chvorinov_exponent=2.0, source_keys=KEY
    )
    by_modulus = required_riser_modulus_m(0.03, margin=1.2, basis="modulus", source_keys=KEY)
    assert 0.03 < by_time.value < by_modulus.value


def test_required_modulus_without_source_warns() -> None:
    result = required_riser_modulus_m(0.02, margin=1.2, basis="modulus", source_keys=())
    assert result.value == pytest.approx(0.024, rel=1e-15)
    assert result.source_keys == ()
    assert codes(result) == {(WarningCode.MISSING_SOURCE, MODULUS_MARGIN_QUANTITY)}
    (warning,) = result.warnings
    assert warning.value == 1.2
    assert "TODO(source)" in warning.message


def test_time_margin_without_source_warns_on_its_own_quantity() -> None:
    result = required_riser_modulus_m(
        0.02,
        margin=1.21,
        basis="time",
        source_keys=(),
        chvorinov_exponent=2.0,
        chvorinov_exponent_source_keys=EXPONENT_KEY,
    )
    assert result.source_keys == EXPONENT_KEY
    assert codes(result) == {(WarningCode.MISSING_SOURCE, TIME_MARGIN_QUANTITY)}
    (warning,) = result.warnings
    assert warning.value == 1.21


@pytest.mark.parametrize(
    ("basis", "exponent", "quantity", "message"),
    [
        (
            "modulus",
            None,
            MODULUS_MARGIN_QUANTITY,
            "riser_modulus_margin = 0.9 is outside the validity range [1.0, inf]: with a "
            "margin below 1 on the modulus the riser solidifies before the zone it should "
            "feed",
        ),
        (
            "time",
            2.0,
            TIME_MARGIN_QUANTITY,
            "riser_time_margin = 0.9 is outside the validity range [1.0, inf]: with a "
            "margin below 1 on the solidification time the riser solidifies before the "
            "zone it should feed",
        ),
    ],
)
def test_margin_below_one_warns(
    basis: str, exponent: float | None, quantity: str, message: str
) -> None:
    result = required_riser_modulus_m(
        0.02,
        margin=0.9,
        basis=basis,  # type: ignore[arg-type]
        source_keys=KEY,
        chvorinov_exponent=exponent,
        chvorinov_exponent_source_keys=EXPONENT_KEY if exponent is not None else (),
    )
    assert result.value < 0.02
    # The quantity and the message say which basis the margin was on (issue #246).
    (warning,) = result.warnings
    assert warning.code is WarningCode.OUT_OF_RANGE
    assert warning.quantity == quantity
    assert warning.value == 0.9
    assert warning.message == message


def test_margin_just_below_one_warns() -> None:
    # Pins the bound of the margin range at exactly 1.
    margin = math.nextafter(1.0, 0.0)
    result = required_riser_modulus_m(0.02, margin=margin, basis="modulus", source_keys=KEY)
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, MODULUS_MARGIN_QUANTITY)}


def test_margin_of_one_does_not_warn() -> None:
    result = required_riser_modulus_m(0.02, margin=1.0, basis="modulus", source_keys=KEY)
    assert result.value == 0.02
    assert result.warnings == ()


def test_duplicate_source_keys_are_merged() -> None:
    result = required_riser_modulus_m(
        0.02, margin=1.2, basis="modulus", source_keys=(*KEY, *OTHER_KEY, *KEY)
    )
    assert result.source_keys == (*KEY, *OTHER_KEY)


@pytest.mark.parametrize(
    ("zone_modulus_m", "margin"),
    [(-0.02, 1.2), (0.0, 1.2), (math.nan, 1.2), (0.02, 0.0), (0.02, -1.2), (0.02, math.inf)],
)
def test_required_modulus_rejects_invalid_numbers(zone_modulus_m: float, margin: float) -> None:
    with pytest.raises(ValueError, match=r"positive|finite"):
        required_riser_modulus_m(zone_modulus_m, margin=margin, basis="modulus", source_keys=KEY)


@pytest.mark.parametrize(
    ("basis", "margin", "exponent"),
    [
        ("modulus", 1e10, None),  # 1e300 * 1e10 overflows
        ("time", 2.0, 1e-300),  # 2 ** 1e300 overflows (OverflowError in float **)
    ],
)
def test_required_modulus_rejects_results_outside_float_range(
    basis: str, margin: float, exponent: float | None
) -> None:
    # Regression: the modulus basis returned inf without a warning.
    with pytest.raises(ValueError, match="floating-point range"):
        required_riser_modulus_m(
            1e300,
            margin=margin,
            basis=basis,  # type: ignore[arg-type]
            source_keys=KEY,
            chvorinov_exponent=exponent,
        )


def test_required_modulus_rejects_unknown_basis() -> None:
    with pytest.raises(ValueError, match="basis"):
        required_riser_modulus_m(
            0.02,
            margin=1.2,
            basis="volume",  # type: ignore[arg-type]
            source_keys=KEY,
        )


# ---------------------------------------------------------------------------
# size_cylindrical_riser
# ---------------------------------------------------------------------------


def test_size_h_equals_d_top_cooling() -> None:
    # M = D / 5 for H = D and a cooling top, so M = 0.02 m gives D = H = 0.1 m.
    result = size_cylindrical_riser(
        0.02,
        height_to_diameter=1.0,
        height_to_diameter_source_keys=KEY,
        top_cools=True,
        bottom_cools=False,
    )
    riser = result.value
    assert riser.diameter_m == pytest.approx(0.1, rel=1e-15)
    assert riser.height_m == pytest.approx(0.1, rel=1e-15)
    assert riser.volume_m3 == pytest.approx(math.pi * 0.1**3 / 4.0, rel=1e-15)
    assert riser.modulus_m == pytest.approx(0.02, rel=1e-15)
    assert result.unit == "m"
    assert result.source_keys == KEY
    assert result.warnings == ()


def test_size_closed_form_for_other_ratio() -> None:
    # r = 1.5, n = 1: D = M (4 r + n) / r = 0.02 * 7 / 1.5, H = 1.5 D = 0.14 m.
    result = size_cylindrical_riser(
        0.02,
        height_to_diameter=1.5,
        height_to_diameter_source_keys=KEY,
        top_cools=True,
        bottom_cools=False,
    )
    assert result.value.diameter_m == pytest.approx(0.02 * 7.0 / 1.5, rel=1e-15)
    assert result.value.height_m == pytest.approx(0.14, rel=1e-15)


@given(
    modulus_m=st.floats(min_value=1e-4, max_value=1.0),
    ratio=ratios,
    top=st.booleans(),
    bottom=st.booleans(),
)
def test_size_round_trip(modulus_m: float, ratio: float, top: bool, bottom: bool) -> None:
    riser = size_cylindrical_riser(
        modulus_m,
        height_to_diameter=ratio,
        height_to_diameter_source_keys=KEY,
        top_cools=top,
        bottom_cools=bottom,
    ).value
    assert riser.height_m == pytest.approx(ratio * riser.diameter_m, rel=1e-12)
    assert riser.modulus_m == pytest.approx(modulus_m, rel=1e-12)
    assert riser.modulus_m >= modulus_m
    recomputed = cylinder_modulus_m(
        riser.diameter_m, riser.height_m, top_cools=top, bottom_cools=bottom
    )
    assert recomputed.value == pytest.approx(modulus_m, rel=1e-12)
    # The smallest such cylinder: a slightly smaller one of the same ratio falls short.
    smaller = cylinder_modulus_m(
        riser.diameter_m * 0.999,
        riser.height_m * 0.999,
        top_cools=top,
        bottom_cools=bottom,
    )
    assert smaller.value < modulus_m


def test_size_without_source_warns() -> None:
    result = size_cylindrical_riser(
        0.02,
        height_to_diameter=1.0,
        height_to_diameter_source_keys=(),
        top_cools=True,
        bottom_cools=False,
    )
    assert codes(result) == {(WarningCode.MISSING_SOURCE, HEIGHT_TO_DIAMETER_QUANTITY)}
    assert result.warnings[0].value == 1.0
    assert result.source_keys == ()


@pytest.mark.parametrize(
    ("modulus_m", "ratio"),
    [
        (0.023, 1.0),  # closed form D = H = 0.11499999999999999, modulus 0.022999999999999996
        (0.023, 1.5),
        (0.029, 2.0),
    ],
)
def test_sized_riser_reaches_the_required_modulus(modulus_m: float, ratio: float) -> None:
    # Regression (issue #246): the closed form gave a modulus a last digit below the
    # required one, so the riser failed a plain modulus_m >= required check.
    riser = size_cylindrical_riser(
        modulus_m,
        height_to_diameter=ratio,
        height_to_diameter_source_keys=KEY,
        top_cools=True,
        bottom_cools=False,
    ).value
    assert riser.modulus_m >= modulus_m
    recomputed = cylinder_modulus_m(
        riser.diameter_m, riser.height_m, top_cools=True, bottom_cools=False
    )
    assert recomputed.value == riser.modulus_m
    assert not _one_step_smaller_reaches(riser, modulus_m, top=True, bottom=False)


def _one_step_smaller_reaches(
    riser: CylindricalRiser, modulus_m: float, *, top: bool, bottom: bool
) -> bool:
    # Whether D and H, each one float step smaller, still reach the modulus.
    smaller = cylinder_modulus_m(
        math.nextafter(riser.diameter_m, 0.0),
        math.nextafter(riser.height_m, 0.0),
        top_cools=top,
        bottom_cools=bottom,
    )
    return smaller.value >= modulus_m


def test_sized_riser_reaches_the_required_modulus_in_random_cases() -> None:
    rng = random.Random(246)
    for _ in range(20_000):
        modulus_m = 10.0 ** rng.uniform(-4.0, 0.0)
        ratio = 10.0 ** rng.uniform(-2.0, 2.0)
        top, bottom = rng.choice([True, False]), rng.choice([True, False])
        riser = size_cylindrical_riser(
            modulus_m,
            height_to_diameter=ratio,
            height_to_diameter_source_keys=KEY,
            top_cools=top,
            bottom_cools=bottom,
        ).value
        assert riser.modulus_m >= modulus_m
        # The smallest such cylinder: one float step less of D and H falls short.
        assert not _one_step_smaller_reaches(riser, modulus_m, top=top, bottom=bottom)
        assert riser.modulus_m == pytest.approx(modulus_m, rel=1e-14)
        # H / D stays within two float steps of the ratio; raising only D, or only H,
        # drifts by hundreds of them when the modulus hardly depends on that dimension.
        ratio_error = abs(riser.height_m / riser.diameter_m - ratio)
        assert ratio_error <= 2.0 * math.ulp(ratio)
        diameter_m, height_m = riser.diameter_m, riser.height_m
        assert riser.volume_m3 == math.pi * diameter_m * diameter_m * height_m / 4.0


@pytest.mark.parametrize("flag", NOT_BOOLS)
@pytest.mark.parametrize("face", ["top_cools", "bottom_cools"])
def test_size_rejects_cooling_flags_that_are_not_bools(face: str, flag: object) -> None:
    # Regression: top_cools="false" gave a 50 % larger diameter without a warning.
    flags: dict[str, object] = {"top_cools": False, "bottom_cools": False, face: flag}
    with pytest.raises(TypeError, match=f"{face} must be a bool"):
        size_cylindrical_riser(
            0.02,
            height_to_diameter=1.0,
            height_to_diameter_source_keys=KEY,
            **flags,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("modulus_m", "ratio"),
    [(-0.02, 1.0), (0.0, 1.0), (math.inf, 1.0), (0.02, 0.0), (0.02, -1.0), (0.02, math.nan)],
)
def test_size_rejects_invalid_numbers(modulus_m: float, ratio: float) -> None:
    with pytest.raises(ValueError, match=r"positive|finite"):
        size_cylindrical_riser(
            modulus_m,
            height_to_diameter=ratio,
            height_to_diameter_source_keys=KEY,
            top_cools=True,
            bottom_cools=False,
        )


@pytest.mark.parametrize(
    ("modulus_m", "ratio"),
    [
        (1e120, 1.0),  # D^2 H overflows the volume to inf
        (0.02, 1e-300),  # D is about 1e298: D**2 raised OverflowError
        (1e-300, 1e-3),  # D H underflows to zero
    ],
)
def test_size_rejects_results_outside_float_range(modulus_m: float, ratio: float) -> None:
    # Regression: an infinite volume came back without a warning, or OverflowError.
    with pytest.raises(ValueError, match="floating-point range"):
        size_cylindrical_riser(
            modulus_m,
            height_to_diameter=ratio,
            height_to_diameter_source_keys=KEY,
            top_cools=True,
            bottom_cools=False,
        )


def test_size_does_not_step_a_dimension_down_to_zero() -> None:
    # This ratio made H the smallest float, so one step lower was 0, where D and H have no
    # modulus (0 / 0 without cooling end faces). Subnormal ratios are now rejected at the
    # input (issue #504), so no ZeroDivisionError can escape; the zero guard in the float
    # steps is defensive only.
    with pytest.raises(
        ValueError, match=r"height_to_diameter = .* must be a normal float, not subnormal"
    ):
        size_cylindrical_riser(
            0.25,
            height_to_diameter=math.ulp(0.0),
            height_to_diameter_source_keys=KEY,
            top_cools=False,
            bottom_cools=False,
        )


def test_full_chain_from_zone_modulus() -> None:
    required = required_riser_modulus_m(0.025, margin=1.2, basis="modulus", source_keys=KEY)
    sized = size_cylindrical_riser(
        required.value,
        height_to_diameter=1.0,
        height_to_diameter_source_keys=OTHER_KEY,
        top_cools=True,
        bottom_cools=False,
    )
    # M_R = 0.03 m, H = D = 5 M_R = 0.15 m.
    assert sized.value.diameter_m == pytest.approx(0.15, rel=1e-14)
    combined = sized.with_source_keys(*required.source_keys).with_warnings(*required.warnings)
    assert set(combined.source_keys) == {*KEY, *OTHER_KEY}


# ---------------------------------------------------------------------------
# riser_feed_volume_check
# ---------------------------------------------------------------------------


def test_feed_volume_sufficient() -> None:
    # eta V_R = 0.2 * 4e-4 = 8e-5; beta (V_C + V_R) = 0.05 * 1.4e-3 = 7e-5.
    result = riser_feed_volume_check(
        4e-4,
        1e-3,
        feed_efficiency=0.2,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.05,
        shrinkage_source_keys=OTHER_KEY,
    )
    check = result.value
    assert check.available_m3 == pytest.approx(8e-5, rel=1e-14)
    assert check.required_m3 == pytest.approx(7e-5, rel=1e-14)
    assert check.sufficient
    # V_R,min = beta V_C / (eta - beta) = 5e-5 / 0.15.
    assert check.minimum_riser_volume_m3 == pytest.approx(5e-5 / 0.15, rel=1e-14)
    assert result.unit == "m3"
    assert result.warnings == ()
    assert result.source_keys == (*KEY, *OTHER_KEY)


def test_feed_volume_insufficient_warns() -> None:
    # eta V_R = 6e-5 < beta (V_C + V_R) = 6.5e-5.
    result = riser_feed_volume_check(
        3e-4,
        1e-3,
        feed_efficiency=0.2,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.05,
        shrinkage_source_keys=OTHER_KEY,
    )
    assert not result.value.sufficient
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, FEED_VOLUME_RATIO_QUANTITY)}
    (warning,) = result.warnings
    assert warning.value == pytest.approx(6e-5 / 6.5e-5, rel=1e-14)
    # The volumes balance at a ratio of 1; anything above is enough.
    assert warning.valid_range == ValidityRange(min=1.0, max=math.inf, unit="1")
    assert "at least" in warning.message


def test_the_volumes_of_the_warning_have_no_needless_digits() -> None:
    # Issue #2990. By hand: 0.3 * pi/4 * 0.11^3 = 3.13609e-4 m3, 0.1 * (5e-3 + V_R) = 6.04536e-4 m3,
    # 0.1 * 5e-3 / (0.3 - 0.1) = 2.5e-3 m3.
    def message(riser_volume_m3: float) -> str:
        return (
            riser_feed_volume_check(
                riser_volume_m3,
                5e-3,
                feed_efficiency=0.3,
                feed_efficiency_source_keys=KEY,
                shrinkage=0.1,
                shrinkage_source_keys=OTHER_KEY,
            )
            .warnings[0]
            .message
        )

    assert message(math.pi / 4 * 0.11**3) == (
        "the riser can give 313.609 cm3 but the fed zone and the riser need 604.536 cm3; "
        "the riser needs at least 2500 cm3"
    )
    # A riser just too small: the volume it needs does not read as the one it has.
    assert "needs at least 2500 cm3" in message(0.0025 * (1 - 1e-8))
    assert "can give 749.99999 cm3" in message(0.0025 * (1 - 1e-8))


def test_the_volume_that_the_warning_names_is_enough() -> None:
    def check(riser_volume_m3: float) -> Result[FeedVolumeCheck]:
        return riser_feed_volume_check(
            riser_volume_m3,
            0.2636121050707155,
            feed_efficiency=0.8819824761466344,
            feed_efficiency_source_keys=KEY,
            shrinkage=0.1,
            shrinkage_source_keys=OTHER_KEY,
        )

    # 0.1 * 0.2636121... / (0.8819825... - 0.1) = 0.03371074; 0.0337107 would not be enough.
    (warning,) = check(0.029).warnings
    assert "needs at least 33710.8 cm3" in warning.message
    assert check(0.0337108).value.sufficient
    assert not check(0.0337107).value.sufficient


def test_minimum_riser_volume_is_the_balance_point() -> None:
    first = riser_feed_volume_check(
        1e-4,
        2e-3,
        feed_efficiency=0.3,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.06,
        shrinkage_source_keys=KEY,
    ).value
    minimum = first.minimum_riser_volume_m3
    assert minimum is not None
    at_minimum = riser_feed_volume_check(
        minimum,
        2e-3,
        feed_efficiency=0.3,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.06,
        shrinkage_source_keys=KEY,
    ).value
    assert at_minimum.available_m3 == pytest.approx(at_minimum.required_m3, rel=1e-12)
    assert at_minimum.sufficient


@pytest.mark.parametrize(
    ("fed_volume_m3", "efficiency", "shrinkage"),
    [(2e-3, 0.15, 0.045), (5e-3, 0.17, 0.03)],
)
def test_minimum_riser_volume_passes_its_own_check(
    fed_volume_m3: float, efficiency: float, shrinkage: float
) -> None:
    # Regression: for these inputs eta V_R,min rounds a last digit below
    # beta (V_C + V_R,min), and the check rejected the minimum it had returned itself.
    minimum = riser_feed_volume_check(
        1e-4,
        fed_volume_m3,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=KEY,
        shrinkage=shrinkage,
        shrinkage_source_keys=KEY,
    ).value.minimum_riser_volume_m3
    assert minimum is not None
    result = riser_feed_volume_check(
        minimum,
        fed_volume_m3,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=KEY,
        shrinkage=shrinkage,
        shrinkage_source_keys=KEY,
    )
    assert result.value.sufficient
    assert result.warnings == ()


@given(
    fed_volume_m3=st.floats(min_value=1e-6, max_value=1.0),
    efficiency=st.floats(min_value=0.05, max_value=1.0),
    shrinkage=st.floats(min_value=0.001, max_value=0.2),
)
def test_minimum_riser_volume_is_always_sufficient(
    fed_volume_m3: float, efficiency: float, shrinkage: float
) -> None:
    def check(riser_volume_m3: float) -> FeedVolumeCheck:
        return riser_feed_volume_check(
            riser_volume_m3,
            fed_volume_m3,
            feed_efficiency=efficiency,
            feed_efficiency_source_keys=KEY,
            shrinkage=shrinkage,
            shrinkage_source_keys=KEY,
        ).value

    minimum = check(1e-4).minimum_riser_volume_m3
    if efficiency <= shrinkage:
        assert minimum is None
        return
    assert minimum is not None
    assert check(minimum).sufficient
    # Just below the minimum the shortfall is 1e-9 (eta - beta) / eta of the needed volume;
    # keep it well above the rounding error of the two volumes.
    if efficiency - shrinkage > 1e-3:
        assert not check(minimum * (1.0 - 1e-9)).sufficient


def test_efficiency_not_above_shrinkage_can_never_feed() -> None:
    result = riser_feed_volume_check(
        1.0,
        1e-3,
        feed_efficiency=0.05,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.05,
        shrinkage_source_keys=KEY,
    )
    assert not result.value.sufficient
    assert result.value.minimum_riser_volume_m3 is None
    (warning,) = result.warnings
    assert warning.quantity == FEED_VOLUME_RATIO_QUANTITY
    assert "no riser volume" in warning.message
    assert result.source_keys == KEY


@pytest.mark.parametrize(
    ("riser_volume_m3", "fed_volume_m3", "efficiency", "shrinkage"),
    [
        # The example of issue #1673.
        (1.0, 1e-20, 0.5, 0.5),
        # V_C / V_R just below 2**-53, half the last digit of V_R.
        (1.0, math.nextafter(2.0**-53, 0.0), 0.5, 0.5),
        # eta one float below beta: eta V_R and beta V_R round to the same float.
        (0.005, 1e-20, math.nextafter(0.2, 0.0), 0.2),
    ],
)
def test_efficiency_not_above_shrinkage_is_rejected_when_the_volumes_round_equal(
    riser_volume_m3: float, fed_volume_m3: float, efficiency: float, shrinkage: float
) -> None:
    # V_C is lost in the rounding of V_C + V_R, so the reported volumes show no shortfall.
    # The riser is still rejected, with a warning that says why.
    result = riser_feed_volume_check(
        riser_volume_m3,
        fed_volume_m3,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=KEY,
        shrinkage=shrinkage,
        shrinkage_source_keys=KEY,
    )
    assert result.value.available_m3 == result.value.required_m3
    assert not result.value.sufficient
    assert result.value.minimum_riser_volume_m3 is None
    assert codes(result) == {(WarningCode.OUT_OF_RANGE, FEED_VOLUME_RATIO_QUANTITY)}
    (warning,) = result.warnings
    assert warning.value == 1.0
    assert "no riser volume is enough" in warning.message


def test_zero_shrinkage_needs_no_feed() -> None:
    result = riser_feed_volume_check(
        1e-4,
        1e-3,
        feed_efficiency=0.2,
        feed_efficiency_source_keys=KEY,
        shrinkage=0.0,
        shrinkage_source_keys=KEY,
    )
    assert result.value.sufficient
    assert result.value.required_m3 == 0.0
    assert result.value.minimum_riser_volume_m3 == 0.0
    assert result.warnings == ()


def test_feed_volume_without_sources_warns() -> None:
    result = riser_feed_volume_check(
        4e-4,
        1e-3,
        feed_efficiency=0.2,
        feed_efficiency_source_keys=(),
        shrinkage=0.05,
        shrinkage_source_keys=(),
    )
    assert codes(result) == {
        (WarningCode.MISSING_SOURCE, FEED_EFFICIENCY_QUANTITY),
        (WarningCode.MISSING_SOURCE, SHRINKAGE_QUANTITY),
    }
    values = {warning.quantity: warning.value for warning in result.warnings}
    assert values == {FEED_EFFICIENCY_QUANTITY: 0.2, SHRINKAGE_QUANTITY: 0.05}
    assert result.source_keys == ()


@given(
    riser_volume_m3=st.floats(min_value=1e-6, max_value=1.0),
    fed_volume_m3=st.floats(min_value=1e-6, max_value=1.0),
    efficiency=st.floats(min_value=0.01, max_value=1.0),
    # No shrinkage, or a physical one. A subnormal shrinkage such as 5e-324 is rejected
    # (test_subnormal_inputs_are_rejected), and a tiny normal one can make the required
    # volume underflow to zero (test_feed_volume_refuses_an_underflowing_required_volume).
    shrinkage=st.one_of(st.just(0.0), st.floats(min_value=1e-6, max_value=0.2)),
)
# Far outside the strategies: V_C is below the last digit of V_R (issue #1673).
@example(riser_volume_m3=1.0, fed_volume_m3=1e-20, efficiency=0.5, shrinkage=0.5)
def test_feed_volume_balance_agrees_with_minimum(
    riser_volume_m3: float, fed_volume_m3: float, efficiency: float, shrinkage: float
) -> None:
    check = riser_feed_volume_check(
        riser_volume_m3,
        fed_volume_m3,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=KEY,
        shrinkage=shrinkage,
        shrinkage_source_keys=KEY,
    ).value
    minimum = check.minimum_riser_volume_m3
    if minimum is None:
        # The two volumes can be equal after rounding
        # (test_efficiency_not_above_shrinkage_is_rejected_when_the_volumes_round_equal).
        assert not check.sufficient
        assert check.available_m3 <= check.required_m3
    else:
        if not check.sufficient:
            # The volumes it reports show the shortfall.
            assert check.available_m3 < check.required_m3
        assert check.sufficient == (
            riser_volume_m3 >= minimum or check.available_m3 >= check.required_m3
        )
        if not math.isclose(riser_volume_m3, minimum, rel_tol=1e-9):
            assert check.sufficient == (riser_volume_m3 > minimum)
            assert check.sufficient == (check.available_m3 >= check.required_m3)


def test_feed_volume_refuses_an_underflowing_required_volume() -> None:
    # shrinkage * (V_C + V_R) = 1e-200 * 2e-200 rounds to zero.
    with pytest.raises(
        ValueError, match=r"required_m3 = 0\.0 is outside the normal floating-point"
    ):
        riser_feed_volume_check(
            1e-200,
            1e-200,
            feed_efficiency=0.5,
            feed_efficiency_source_keys=KEY,
            shrinkage=1e-200,
            shrinkage_source_keys=KEY,
        )


def test_feed_volume_rejects_results_outside_float_range() -> None:
    # V_C + V_R overflows to inf.
    with pytest.raises(ValueError, match="floating-point range"):
        riser_feed_volume_check(
            1.5e308,
            1.5e308,
            feed_efficiency=1.0,
            feed_efficiency_source_keys=KEY,
            shrinkage=0.5,
            shrinkage_source_keys=KEY,
        )


@pytest.mark.parametrize(
    ("riser_volume_m3", "fed_volume_m3", "efficiency", "shrinkage"),
    [
        (-1e-4, 1e-3, 0.2, 0.05),
        (0.0, 1e-3, 0.2, 0.05),
        (1e-4, -1e-3, 0.2, 0.05),
        (1e-4, 0.0, 0.2, 0.05),
        (1e-4, math.nan, 0.2, 0.05),
        (1e-4, 1e-3, 0.0, 0.05),
        (1e-4, 1e-3, 1.1, 0.05),
        (1e-4, 1e-3, 0.2, -0.01),
        (1e-4, 1e-3, 0.2, 1.0),
        (1e-4, 1e-3, 0.2, math.inf),
    ],
)
def test_feed_volume_rejects_invalid_numbers(
    riser_volume_m3: float, fed_volume_m3: float, efficiency: float, shrinkage: float
) -> None:
    with pytest.raises(ValueError, match=r"positive|finite|above 1|below 1|negative"):
        riser_feed_volume_check(
            riser_volume_m3,
            fed_volume_m3,
            feed_efficiency=efficiency,
            feed_efficiency_source_keys=KEY,
            shrinkage=shrinkage,
            shrinkage_source_keys=KEY,
        )


# ---------------------------------------------------------------------------
# Subnormal values (issue #504)
# ---------------------------------------------------------------------------


def _feed(
    riser_volume_m3: float = 1e-3,
    fed_volume_m3: float = 1e-2,
    *,
    efficiency: float = 0.5,
    shrinkage: float = 0.05,
) -> FeedVolumeCheck:
    return riser_feed_volume_check(
        riser_volume_m3,
        fed_volume_m3,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=KEY,
        shrinkage=shrinkage,
        shrinkage_source_keys=KEY,
    ).value


def _size(modulus_m: float = 0.02, *, ratio: float = 1.0) -> CylindricalRiser:
    return size_cylindrical_riser(
        modulus_m,
        height_to_diameter=ratio,
        height_to_diameter_source_keys=KEY,
        top_cools=False,
        bottom_cools=False,
    ).value


def _required(
    zone_modulus_m: float = 0.02, *, margin: float = 1.2, exponent: float | None = None
) -> float:
    return required_riser_modulus_m(
        zone_modulus_m,
        margin=margin,
        basis="modulus" if exponent is None else "time",
        source_keys=KEY,
        chvorinov_exponent=exponent,
        chvorinov_exponent_source_keys=() if exponent is None else EXPONENT_KEY,
    ).value


def _subnormal_calls() -> list[tuple[str, Callable[[], object]]]:
    # Normal inputs whose result, or a partial product inside one formula, is a subnormal
    # float: a nonzero value below sys.float_info.min that has lost precision. At least
    # one call per rule.
    return [
        # The example of issue #504: M = D / 4 for H = 1 and two cooling end faces.
        (
            "modulus_m",
            lambda: cylinder_modulus_m(5e-308, 1.0, top_cools=True, bottom_cools=True),
        ),
        # D H = 1e-320 is subnormal, M = D H / (4 H) = 2.5e-161 is normal again.
        (
            "D H in modulus_m",
            lambda: cylinder_modulus_m(1e-160, 1e-160, top_cools=False, bottom_cools=False),
        ),
        ("required_modulus_m", lambda: _required(1e-300, margin=1e-10)),
        # margin^(1/n) = (1e-155)^2 is subnormal, times M_C = 1e10 it is normal again.
        (
            "margin^(1/n) in required_modulus_m",
            lambda: _required(1e10, margin=1e-155, exponent=0.5),
        ),
        # D = H = 4e-160: D H is subnormal, the modulus D / 4 is normal.
        ("D H in modulus_m", lambda: _size(1e-160)),
        # H = 4e140, D = 4e-160: pi D^2 is subnormal, the volume pi D^2 H / 4 is normal.
        ("pi D^2 in volume_m3", lambda: _size(1e-160, ratio=1e300)),
        ("available_m3", lambda: _feed(1e-300, efficiency=1e-10)),
        ("required_m3", lambda: _feed(1e-3, 1e-3, shrinkage=3e-308)),
        # beta V_C = 1e-310 is subnormal; divided by eta - beta = 1e-300 it is normal.
        (
            "beta V_C in minimum_riser_volume_m3",
            lambda: _feed(1.0, 1e-10, efficiency=2e-300, shrinkage=1e-300),
        ),
    ]


@pytest.mark.parametrize(("name", "call"), _subnormal_calls())
def test_subnormal_results_are_rejected(name: str, call: Callable[[], object]) -> None:
    pattern = f"{re.escape(name)} = .* is outside the normal floating-point range"
    with pytest.raises(ValueError, match=pattern):
        call()


def test_the_smallest_normal_result_is_returned() -> None:
    # sys.float_info.min itself is a normal float and is kept.
    assert _required(sys.float_info.min, margin=1.0) == sys.float_info.min


def _input_calls() -> list[tuple[str, Callable[[float], object]]]:
    return [
        ("diameter_m", lambda x: cylinder_modulus_m(x, 1.0, top_cools=True, bottom_cools=True)),
        ("height_m", lambda x: cylinder_modulus_m(1.0, x, top_cools=True, bottom_cools=True)),
        ("zone_modulus_m", lambda x: _required(x)),
        ("margin", lambda x: _required(margin=x)),
        ("chvorinov_exponent", lambda x: _required(exponent=x)),
        ("required_modulus_m", lambda x: _size(x)),
        ("height_to_diameter", lambda x: _size(ratio=x)),
        ("riser_volume_m3", lambda x: _feed(x)),
        ("fed_volume_m3", lambda x: _feed(fed_volume_m3=x)),
        ("feed_efficiency", lambda x: _feed(efficiency=x)),
        ("shrinkage", lambda x: _feed(shrinkage=x)),
    ]


SUBNORMALS = [
    math.ulp(0.0),  # the smallest subnormal float, 5e-324
    1e-310,
    math.nextafter(sys.float_info.min, 0.0),  # the largest subnormal float
]


@pytest.mark.parametrize("subnormal", SUBNORMALS)
@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_subnormal_inputs_are_rejected(
    name: str, call: Callable[[float], object], subnormal: float
) -> None:
    with pytest.raises(ValueError, match=f"{name} = .* must be a normal float, not subnormal"):
        call(subnormal)


def test_zero_shrinkage_is_still_allowed() -> None:
    check = _feed(shrinkage=0.0)
    assert check.required_m3 == 0.0
    assert check.minimum_riser_volume_m3 == 0.0
    assert check.sufficient


# ---------------------------------------------------------------------------
# Number types (issue #1672)
# ---------------------------------------------------------------------------

# A number is any numbers.Real but a bool, as in mrf-core, so a NumPy scalar is accepted and
# used as the float it converts to. 0.25 is a valid value of every input (and exact in a
# float16).


@pytest.mark.parametrize("kind", ["float16", "float32", "float64"])
@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_a_numpy_number_gives_the_result_of_its_python_float(
    name: str, call: Callable[[float], object], kind: str
) -> None:
    value = getattr(np, kind)(0.25)
    # repr, not ==: it also shows that no NumPy scalar reaches the result.
    assert repr(call(value)) == repr(call(float(value)))


def test_a_numpy_margin_without_a_source_gives_the_result_of_its_python_float() -> None:
    # The example of issue #1672, with its warnings: the margin they carry is a float too.
    margin = np.float32(0.9)
    result = required_riser_modulus_m(
        0.02,
        margin=margin,  # type: ignore[arg-type]
        basis="modulus",
        source_keys=(),
    )
    expected = required_riser_modulus_m(0.02, margin=float(margin), basis="modulus", source_keys=())
    assert repr(result) == repr(expected)
    assert codes(result) == {
        (WarningCode.OUT_OF_RANGE, MODULUS_MARGIN_QUANTITY),
        (WarningCode.MISSING_SOURCE, MODULUS_MARGIN_QUANTITY),
    }
    assert all(type(warning.value) is float for warning in result.warnings)


@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_a_negative_numpy_number_is_shown_as_given(
    name: str, call: Callable[[float], object]
) -> None:
    # The message shows -0.1, the value as given, as for a Python float, not
    # -0.10000000149011612, the float it converts to.
    shown = rf"^{name} = -0\.1 must "
    with pytest.raises(ValueError, match=shown) as numpy_error:
        call(np.float32(-0.1))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match=shown) as float_error:
        call(-0.1)
    assert str(numpy_error.value) == str(float_error.value)


# None is left out: it is how chvorinov_exponent is not given.
@pytest.mark.parametrize("value", ["0.25", [0.25], True, Decimal("0.25")])
@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_an_input_that_is_not_a_number_is_a_type_error(
    name: str, call: Callable[[float], object], value: object
) -> None:
    with pytest.raises(TypeError, match=rf"^{name} must be a number, got {type(value).__name__}$"):
        call(value)  # type: ignore[arg-type]


@pytest.fixture
def default_int_max_str_digits() -> Generator[None]:
    """Run a test with Python's default int-to-str digit limit and restore the limit after."""
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.default_max_str_digits)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(previous)


# About -10, but written with more digits than Python turns into a str by default: the sign
# check describes it instead of failing on the digit limit while it formats its message.
LONG_NEGATIVE_FRACTION = Fraction(-(10**5000) - 1, 10**4999)


@pytest.mark.usefixtures("default_int_max_str_digits")
@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_a_negative_fraction_too_large_to_show_is_described(
    name: str, call: Callable[[float], object]
) -> None:
    with pytest.raises(
        ValueError, match=rf"^{name} = a Fraction too large to show must (be positive|not be)"
    ):
        call(LONG_NEGATIVE_FRACTION)  # type: ignore[arg-type]


@pytest.mark.parametrize(("name", "call"), _input_calls())
def test_a_nonzero_input_that_rounds_to_zero_is_rejected(
    name: str, call: Callable[[float], object]
) -> None:
    # Not taken as a zero, not even for shrinkage, which may be zero.
    with pytest.raises(ValueError, match=rf"^{name} = .* is too small for a float: it rounds"):
        call(Fraction(1, 10**400))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# modulus_under_riser_m and riser_diameters_on_zone
# ---------------------------------------------------------------------------


def on_zone(
    modulus_m: float, area_m2: float, **changes: object
) -> Result[RiserDiameterRange | None]:
    values: dict[str, object] = {
        "cooling_area_m2": area_m2,
        "height_to_diameter": 1.0,
        "height_to_diameter_source_keys": KEY,
        "top_cools": True,
        **changes,
    }
    return riser_diameters_on_zone(modulus_m, **values)  # type: ignore[arg-type]


def test_modulus_under_a_riser_by_hand() -> None:
    """V = 6, A = 4 and a base of pi / 4 x 2^2 = pi: 6 / (4 - pi)."""
    result = modulus_under_riser_m(6.0, 4.0, riser_diameter_m=2.0)
    assert result.value == pytest.approx(6.0 / (4.0 - math.pi))
    assert (result.unit, result.warnings, result.source_keys) == ("m", (), ())


def test_the_base_must_be_smaller_than_the_cooling_surface() -> None:
    with pytest.raises(ValueError, match="is not smaller than the cooling surface"):
        modulus_under_riser_m(1.0, math.pi / 4.0, riser_diameter_m=1.0)


@pytest.mark.parametrize("bad", [0.0, -1.0, math.nan, math.inf, 5e-324])
def test_the_contact_rules_reject_bad_numbers(bad: float) -> None:
    for call in (
        lambda: modulus_under_riser_m(bad, 1.0, riser_diameter_m=0.1),
        lambda: modulus_under_riser_m(1.0, bad, riser_diameter_m=0.1),
        lambda: modulus_under_riser_m(1.0, 1.0, riser_diameter_m=bad),
        lambda: on_zone(bad, 1.0),
        lambda: on_zone(0.1, bad),
        lambda: on_zone(0.1, 1.0, height_to_diameter=bad),
    ):
        with pytest.raises(ValueError, match=r"must be|finite|is not"):
            call()


def test_diameters_on_a_zone_by_hand() -> None:
    """H = D and a cooling top: the riser has D / 5. With A = pi, the base takes D^2 / 4 of it.

    For D = 1: 1 / 5 x (1 - 1 / 4) = 0.15. The other positive root of D - D^3 / 4 = 0.75 follows
    from D^3 - 4 D + 3 = (D - 1) (D^2 + D - 3): D = (sqrt(13) - 1) / 2.
    """
    result = on_zone(0.15, math.pi)
    assert result.value is not None
    assert result.value.smallest_m == pytest.approx(1.0, rel=1e-14)
    assert result.value.largest_m == pytest.approx((math.sqrt(13.0) - 1.0) / 2.0, rel=1e-14)
    assert (result.unit, result.warnings, result.source_keys) == ("m", (), KEY)


def test_a_top_that_does_not_cool_makes_the_riser_smaller() -> None:
    """The riser then has D / 4, so 1 / 4 x (1 - 1 / 4) = 0.1875 belongs to D = 1."""
    result = on_zone(0.1875, math.pi, top_cools=False)
    assert result.value is not None
    assert result.value.smallest_m == pytest.approx(1.0)


def test_no_diameter_is_enough_above_the_limit() -> None:
    """D / 5 (1 - D^2 / 4) is largest at D = 2 / sqrt(3): 4 / (15 sqrt(3))."""
    limit_m = 4.0 / (15.0 * math.sqrt(3.0))
    below = on_zone(limit_m * (1.0 - 1e-9), math.pi).value
    assert below is not None
    assert below.smallest_m < 2.0 / math.sqrt(3.0) < below.largest_m
    assert on_zone(limit_m * (1.0 + 1e-9), math.pi).value is None


def test_the_diameters_without_a_source_of_the_ratio() -> None:
    for modulus_m in (0.15, 1.0):  # with and without a result
        result = on_zone(modulus_m, math.pi, height_to_diameter_source_keys=())
        assert codes(result) == {(WarningCode.MISSING_SOURCE, HEIGHT_TO_DIAMETER_QUANTITY)}


@given(share=st.floats(1e-6, 0.999), area_m2=st.floats(1e-6, 1e3), ratio=ratios, top=st.booleans())
def test_the_diameters_are_where_the_riser_just_outlasts_the_zone(
    share: float, area_m2: float, ratio: float, top: bool
) -> None:
    """At both ends the riser modulus is the one required over the zone under the riser."""
    best_m = math.sqrt(4.0 * area_m2 / (3.0 * math.pi))
    limit_m = cylinder_modulus_m(best_m, ratio * best_m, top_cools=top, bottom_cools=False).value
    modulus_m = share * limit_m * 2.0 / 3.0
    found = on_zone(modulus_m, area_m2, height_to_diameter=ratio, top_cools=top).value
    assert found is not None
    assert found.smallest_m < best_m < found.largest_m
    for diameter_m in (found.smallest_m, found.largest_m):
        riser_m = cylinder_modulus_m(
            diameter_m, ratio * diameter_m, top_cools=top, bottom_cools=False
        ).value
        under_m = modulus_under_riser_m(
            modulus_m * area_m2, area_m2, riser_diameter_m=diameter_m
        ).value
        # Near D = L the zone keeps almost no surface, so its modulus is lost in the rounding.
        base_m2 = math.pi * diameter_m**2 / 4.0
        assert under_m / riser_m == pytest.approx(1.0, rel=1e-12 * area_m2 / (area_m2 - base_m2))
