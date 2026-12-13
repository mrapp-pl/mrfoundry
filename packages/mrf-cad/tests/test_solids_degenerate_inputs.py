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

import sys
from typing import Any

import pytest

from mrfoundry.cad.solids import make_box_with_cylinder, make_cylindrical_riser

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
