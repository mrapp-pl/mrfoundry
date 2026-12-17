"""Degenerate inputs to the solid builders: ``bool``, subnormal floats and huge ``int``.

``bool`` is an ``int`` subclass, so without an explicit check ``True`` passes as ``1``
and builds a 1 m solid. A subnormal float (below ``sys.float_info.min``) is positive
and finite, but OCCT cannot build a solid from it: it fails later with a misleading
error or does not return at all. An ``int`` beyond the float range, such as
``10**400``, makes ``math.isfinite`` raise ``OverflowError``. All of them must be
rejected up front with a ``ValueError`` that names the parameter. A subnormal value
gets the same message as in the rules (``mrfoundry.rules``), from the shared check
``mrfoundry.core.validity.is_normal_positive``.
"""

import math
import sys
from typing import Any

import pytest

from mrfoundry.cad import solids as solids_module
from mrfoundry.cad.solids import (
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    volume_m3,
)
from mrfoundry.cad.step_io import STEP_VERIFY_RTOL

SUBNORMAL_VALUES = [5e-324, sys.float_info.min / 2.0]
"""The smallest subnormal and one just below the smallest normal float."""

SUBNORMAL_MESSAGE = (
    "must be a normal float, not subnormal "
    r"\(below the smallest normal float, so it has lost precision\)"
)
"""The message of a subnormal input, the same as in the rules."""

RISER_KWARGS: dict[str, Any] = {
    "d_m": 0.1,
    "h_m": 0.15,
    "neck_d_m": 0.06,
    "neck_h_m": 0.02,
    "position_m": (0.0, 0.0, 0.0),
    "axis": (0.0, 0.0, 1.0),
}
"""A valid riser; each test replaces one argument."""


def _riser(**overrides: Any) -> None:
    make_cylindrical_riser(**{**RISER_KWARGS, **overrides})


@pytest.mark.parametrize("field", ["d_m", "h_m", "neck_d_m", "neck_h_m"])
def test_riser_rejects_bool_dimension(field: str) -> None:
    with pytest.raises(ValueError, match=rf"{field} must be a number, not a bool"):
        _riser(**{field: True})


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
@pytest.mark.parametrize("field", ["d_m", "h_m", "neck_d_m"])
def test_riser_rejects_subnormal_dimension(field: str, value: float) -> None:
    with pytest.raises(ValueError, match=rf"{field} = .* {SUBNORMAL_MESSAGE}"):
        _riser(**{field: value})


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
def test_riser_rejects_subnormal_neck_height(value: float) -> None:
    with pytest.raises(ValueError, match=rf"neck_h_m = .* {SUBNORMAL_MESSAGE}"):
        _riser(neck_h_m=value)


@pytest.mark.parametrize("field", ["position_m", "axis"])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_riser_rejects_bool_vector_component(field: str, index: int) -> None:
    vector: list[Any] = list(RISER_KWARGS[field])
    vector[index] = True
    with pytest.raises(ValueError, match=rf"{field} must be three finite numbers"):
        _riser(**{field: tuple(vector)})


def test_riser_without_neck_is_still_accepted() -> None:
    _riser(neck_h_m=0.0)


def test_riser_far_outside_casting_scale_keeps_the_occt_runtime_error() -> None:
    with pytest.raises(RuntimeError, match="boolean union failed"):
        _riser(d_m=1e300)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_box_rejects_bool_size_component(index: int) -> None:
    size: list[Any] = [0.1, 0.08, 0.05]
    size[index] = True
    with pytest.raises(ValueError, match=r"box_size_m must be three finite numbers"):
        make_box_with_cylinder(box_size_m=(size[0], size[1], size[2]))


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
@pytest.mark.parametrize(("index", "name"), [(0, "box x"), (1, "box y"), (2, "box z")])
def test_box_rejects_subnormal_size_component(index: int, name: str, value: float) -> None:
    size = [0.1, 0.08, 0.05]
    size[index] = value
    with pytest.raises(ValueError, match=rf"{name} = .* {SUBNORMAL_MESSAGE}"):
        make_box_with_cylinder(box_size_m=(size[0], size[1], size[2]))


@pytest.mark.parametrize("field", ["cylinder_d_m", "cylinder_h_m"])
def test_box_rejects_bool_cylinder_dimension(field: str) -> None:
    kwargs: dict[str, Any] = {field: True}
    with pytest.raises(ValueError, match=rf"{field} must be a number, not a bool"):
        make_box_with_cylinder(**kwargs)


@pytest.mark.parametrize("value", SUBNORMAL_VALUES)
@pytest.mark.parametrize("field", ["cylinder_d_m", "cylinder_h_m"])
def test_box_rejects_subnormal_cylinder_dimension(field: str, value: float) -> None:
    kwargs: dict[str, Any] = {field: value}
    with pytest.raises(ValueError, match=rf"{field} = .* {SUBNORMAL_MESSAGE}"):
        make_box_with_cylinder(**kwargs)


BEYOND_FLOAT_INTS = [10**400, -(10**400), 10**5000]
"""Integers that ``float()`` cannot convert: it raises ``OverflowError``.

``10**5000`` also has more digits than the default ``sys.int_max_str_digits`` (4300), so
``repr`` of it raises ``ValueError``; the message must still name the argument.
"""

BEYOND_FLOAT_IDS = ["10**400", "-10**400", "10**5000"]
"""Short test ids; the default id would print all 401 digits."""


@pytest.mark.parametrize("value", BEYOND_FLOAT_INTS, ids=BEYOND_FLOAT_IDS)
@pytest.mark.parametrize("field", ["d_m", "h_m", "neck_d_m"])
def test_riser_rejects_int_beyond_float_range(field: str, value: int) -> None:
    with pytest.raises(ValueError, match=rf"{field} must be a finite positive number"):
        _riser(**{field: value})


@pytest.mark.parametrize("value", BEYOND_FLOAT_INTS, ids=BEYOND_FLOAT_IDS)
def test_riser_rejects_neck_height_int_beyond_float_range(value: int) -> None:
    with pytest.raises(ValueError, match=r"neck_h_m must be a finite non-negative number"):
        _riser(neck_h_m=value)


@pytest.mark.parametrize("value", BEYOND_FLOAT_INTS, ids=BEYOND_FLOAT_IDS)
@pytest.mark.parametrize("field", ["position_m", "axis"])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_riser_rejects_vector_component_int_beyond_float_range(
    field: str, index: int, value: int
) -> None:
    vector: list[Any] = list(RISER_KWARGS[field])
    vector[index] = value
    with pytest.raises(ValueError, match=rf"{field} must be three finite numbers"):
        _riser(**{field: tuple(vector)})


@pytest.mark.parametrize("value", BEYOND_FLOAT_INTS, ids=BEYOND_FLOAT_IDS)
@pytest.mark.parametrize("index", [0, 1, 2])
def test_box_rejects_size_component_int_beyond_float_range(index: int, value: int) -> None:
    size: list[Any] = [0.1, 0.08, 0.05]
    size[index] = value
    with pytest.raises(ValueError, match=r"box_size_m must be three finite numbers"):
        make_box_with_cylinder(box_size_m=(size[0], size[1], size[2]))


@pytest.mark.parametrize("value", BEYOND_FLOAT_INTS, ids=BEYOND_FLOAT_IDS)
@pytest.mark.parametrize("field", ["cylinder_d_m", "cylinder_h_m"])
def test_box_rejects_cylinder_dimension_int_beyond_float_range(field: str, value: int) -> None:
    kwargs: dict[str, Any] = {field: value}
    with pytest.raises(ValueError, match=rf"{field} must be a finite positive number"):
        make_box_with_cylinder(**kwargs)


# --- sizes near the OCCT confusion tolerance (#1416) -------------------------------------
#
# OCCT's confusion tolerance (``Precision::Confusion``) is 1e-7 m. A length not larger than
# it is rejected before building. For lengths a few times larger, OCCT can drop one of the
# fused primitives (a valid solid with the wrong volume) or build an invalid solid; the
# builders must raise a ``RuntimeError`` instead of returning it. The inputs are the rows
# of #1416.

TOO_CLOSE_MESSAGE = "probably too close to the OCCT confusion tolerance"
"""Part of the message of a result that fails the check after building."""


def test_riser_rejects_dimension_at_the_occt_tolerance() -> None:
    with pytest.raises(ValueError, match=r"^h_m is 1e-07 m, not larger than the OCCT"):
        _riser(h_m=1e-7)


@pytest.mark.parametrize("field", ["d_m", "neck_d_m", "neck_h_m"])
def test_riser_rejects_built_dimension_below_the_occt_tolerance(field: str) -> None:
    with pytest.raises(ValueError, match=rf"^{field} is 5e-08 m, not larger than the OCCT"):
        _riser(**{field: 5e-8})


def test_riser_without_neck_ignores_a_tiny_neck_diameter() -> None:
    """``neck_d_m`` is not built without a neck, so the tolerance check skips it."""
    _riser(neck_h_m=0.0, neck_d_m=5e-8)


@pytest.mark.parametrize("h_m", [1.5e-7, 2e-7, 3e-7])
def test_riser_with_a_lost_body_raises_instead_of_a_wrong_volume(h_m: float) -> None:
    with pytest.raises(
        RuntimeError, match=rf"^OCCT built riser with a volume of .*{TOO_CLOSE_MESSAGE}"
    ):
        make_cylindrical_riser(0.05, h_m, 0.03, 0.01, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def test_riser_just_above_the_lost_body_range_has_the_closed_form_volume() -> None:
    solid = make_cylindrical_riser(0.05, 4e-7, 0.03, 0.01, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    expected = math.pi * 0.025**2 * 4e-7 + math.pi * 0.015**2 * 0.01
    assert is_valid(solid)
    assert volume_m3(solid) == pytest.approx(expected, rel=STEP_VERIFY_RTOL)


def test_riser_with_an_invalid_neck_raises() -> None:
    with pytest.raises(
        RuntimeError, match=rf"^OCCT built an invalid solid for riser .*{TOO_CLOSE_MESSAGE}"
    ):
        make_cylindrical_riser(0.05, 0.05, 2e-7, 0.01, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def test_riser_without_neck_with_an_invalid_body_raises() -> None:
    with pytest.raises(
        RuntimeError, match=rf"^OCCT built an invalid solid for riser .*{TOO_CLOSE_MESSAGE}"
    ):
        make_cylindrical_riser(2e-7, 0.05, 2e-7, 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def test_riser_without_neck_far_outside_casting_scale_raises() -> None:
    """OCCT builds an invalid body for ``d_m = 1e300``; it was returned before #1416."""
    with pytest.raises(
        RuntimeError, match=r"^OCCT built an invalid solid for riser .*casting scale"
    ):
        _riser(d_m=1e300, neck_h_m=0.0)


@pytest.mark.parametrize(("index", "name"), [(0, "box x"), (1, "box y"), (2, "box z")])
def test_box_rejects_size_component_below_the_occt_tolerance(index: int, name: str) -> None:
    size = [0.1, 0.08, 0.05]
    size[index] = 1e-7
    with pytest.raises(ValueError, match=rf"^{name} is 1e-07 m, not larger than the OCCT"):
        make_box_with_cylinder(box_size_m=(size[0], size[1], size[2]))


@pytest.mark.parametrize("field", ["cylinder_d_m", "cylinder_h_m"])
def test_box_rejects_cylinder_dimension_below_the_occt_tolerance(field: str) -> None:
    """``cylinder_d_m = 5e-8`` gave an undocumented "has 2 solids" ``ValueError`` before."""
    kwargs: dict[str, Any] = {field: 5e-8}
    with pytest.raises(ValueError, match=rf"^{field} is 5e-08 m, not larger than the OCCT"):
        make_box_with_cylinder(**kwargs)


@pytest.mark.parametrize("z_m", [1.5e-7, 3e-7])
def test_box_with_a_lost_box_raises_instead_of_a_wrong_volume(z_m: float) -> None:
    with pytest.raises(
        RuntimeError, match=rf"^OCCT built box with cylinder with a volume of .*{TOO_CLOSE_MESSAGE}"
    ):
        make_box_with_cylinder((0.1, 0.08, z_m), 0.04, 0.04)


def test_box_with_an_invalid_cylinder_raises() -> None:
    with pytest.raises(
        RuntimeError,
        match=rf"^OCCT built an invalid solid for box with cylinder .*{TOO_CLOSE_MESSAGE}",
    ):
        make_box_with_cylinder((0.1, 0.08, 0.05), 2e-7, 0.04)


def test_union_with_more_than_one_solid_is_a_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """The primitives touch by construction, so a union of two solids is an OCCT failure."""

    def two_solids(_first: object, _second: object, what: str) -> None:
        raise ValueError(f"{what} has 2 solids, expected exactly 1")

    monkeypatch.setattr(solids_module, "_fuse", two_solids)
    with pytest.raises(RuntimeError, match=r"^OCCT boolean union for riser is not one solid: "):
        _riser()
    with pytest.raises(RuntimeError, match=r"^OCCT boolean union for box with cylinder is not"):
        make_box_with_cylinder()
