"""Riser table rows converted to and from RiserSpec v1 (mrfoundry.app.riser_rows).

All dimensions and positions here are test values chosen to exercise the conversion and the
messages, not engineering values for a real riser.
"""

from __future__ import annotations

import dataclasses
import math
import subprocess
import sys
from typing import Any

import pytest

from mrfoundry.app.riser_rows import (
    RiserProblem,
    RiserRow,
    RiserRowMessage,
    duplicate_id_messages,
    riser_volume_m3,
    row_from_spec,
    spec_from_row,
)
from mrfoundry.cad import volume_m3
from mrfoundry.cad.risers import CylinderRiserGeometry
from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec

NON_FINITE = [math.nan, math.inf, -math.inf]
NOT_POSITIVE = [0.0, -0.0, -50.0]


def _spec(*, neck: bool = True, **changes: Any) -> RiserSpec:
    values: dict[str, Any] = {
        "id": "riser_1",
        "kind": "blind",
        "dimensions": RiserDimensions(
            body_d_m=0.1,
            body_h_m=0.15,
            neck=RiserNeck(d_m=0.05, h_m=0.02) if neck else None,
        ),
        "placement": RiserPlacement(base_m=(0.1, -0.2, 0.0125), axis=(0.0, 0.0, 1.0)),
    }
    values.update(changes)
    return RiserSpec(**values)


def _row(**changes: Any) -> RiserRow:
    return dataclasses.replace(row_from_spec(_spec()), **changes)


def _messages(row: RiserRow) -> list[RiserRowMessage]:
    result = spec_from_row(row)
    assert isinstance(result, list), result
    return result


def _fields(row: RiserRow) -> list[str]:
    return [message.field for message in _messages(row)]


@pytest.mark.parametrize("neck", [True, False])
def test_round_trip_gives_an_equal_spec(neck: bool) -> None:
    spec = _spec(neck=neck)
    assert spec_from_row(row_from_spec(spec)) == spec


def test_round_trip_keeps_the_sleeve_and_the_sources() -> None:
    spec = _spec(
        kind="open",
        sleeve_id="sleeve_a",
        sources=(SourceRef(bibtex_key="Fixture2000", page="12"),),
    )
    row = row_from_spec(spec)
    assert row.sleeve_id == "sleeve_a"
    assert spec_from_row(row) == spec


def test_row_lengths_are_millimeters() -> None:
    row = row_from_spec(_spec())
    assert row.id == "riser_1"
    assert row.kind == "blind"
    assert (row.body_d_mm, row.body_h_mm) == (100.0, 150.0)
    assert (row.neck_d_mm, row.neck_h_mm) == (50.0, 20.0)
    assert row.base_mm == (100.0, -200.0, 12.5)
    assert row.axis == (0.0, 0.0, 1.0)


def test_row_without_neck_has_empty_neck_fields() -> None:
    row = row_from_spec(_spec(neck=False))
    assert (row.neck_d_mm, row.neck_h_mm) == (None, None)


def test_millimeters_become_meters() -> None:
    row = _row(body_d_mm=80.0, body_h_mm=120.0, neck_d_mm=40.0, neck_h_mm=12.5)
    row = dataclasses.replace(row, base_mm=(-5.0, 0.0, 250.0), axis=(1.0, 0.0, 0.0))
    spec = spec_from_row(row)
    assert isinstance(spec, RiserSpec)
    assert (spec.dimensions.body_d_m, spec.dimensions.body_h_m) == (0.08, 0.12)
    assert spec.dimensions.neck == RiserNeck(d_m=0.04, h_m=0.0125)
    assert spec.placement.base_m == (-0.005, 0.0, 0.25)
    assert spec.placement.axis == (1.0, 0.0, 0.0)


def test_empty_neck_gives_no_neck() -> None:
    spec = spec_from_row(_row(neck_d_mm=None, neck_h_mm=None))
    assert isinstance(spec, RiserSpec)
    assert spec.dimensions.neck is None


@pytest.mark.parametrize("riser_id", ["", "Riser_1", "1_riser", "riser-1", "riser 1", "_r"])
def test_bad_id_is_a_message(riser_id: str) -> None:
    [message] = _messages(_row(id=riser_id))
    assert message.field == "id"
    assert repr(riser_id) in message.text
    assert "lowercase" in message.text


def test_bad_kind_is_a_message() -> None:
    [message] = _messages(_row(kind="side"))
    assert message.field == "kind"
    assert message.text == "The kind 'side' must be 'open' or 'blind'."


@pytest.mark.parametrize("field", ["body_d_mm", "body_h_mm", "neck_d_mm", "neck_h_mm"])
@pytest.mark.parametrize("value_mm", NOT_POSITIVE)
def test_non_positive_length_is_a_message(field: str, value_mm: float) -> None:
    [message] = _messages(_row(**{field: value_mm}))
    assert message.field == field
    assert "must be greater than 0 mm" in message.text
    assert f"got {value_mm!r} mm" in message.text


@pytest.mark.parametrize("field", ["body_d_mm", "body_h_mm", "neck_d_mm", "neck_h_mm"])
@pytest.mark.parametrize("value_mm", NON_FINITE)
def test_non_finite_length_is_a_message(field: str, value_mm: float) -> None:
    [message] = _messages(_row(**{field: value_mm}))
    assert message.field == field
    assert "must be a finite number of millimeters" in message.text


def test_bool_length_is_a_message() -> None:
    [message] = _messages(_row(body_d_mm=True))
    assert message == RiserRowMessage(
        "body_d_mm", "The body diameter must be a finite number of millimeters, got True."
    )


def test_length_that_is_zero_in_meters_is_a_row_message() -> None:
    [message] = _messages(_row(body_h_mm=5e-324))
    assert message == RiserRowMessage(
        "body_h_mm", "The body height must be greater than 0 mm, got 5e-324 mm."
    )


def test_length_message_names_the_field() -> None:
    [message] = _messages(_row(neck_h_mm=0.0))
    assert message.text == "The neck height must be greater than 0 mm, got 0.0 mm."


@pytest.mark.parametrize(
    ("filled", "empty"), [("neck_d_mm", "neck_h_mm"), ("neck_h_mm", "neck_d_mm")]
)
def test_half_filled_neck_is_a_message_not_no_neck(filled: str, empty: str) -> None:
    [message] = _messages(_row(**{empty: None}))
    assert message.field == empty
    assert "fill both for a neck, or leave both empty" in message.text
    assert filled != empty


def test_half_filled_neck_with_a_bad_value_gives_both_messages() -> None:
    assert _fields(_row(neck_d_mm=-1.0, neck_h_mm=None)) == ["neck_d_mm", "neck_h_mm"]


@pytest.mark.parametrize("length", [0.5, 1.001, 3.0])
def test_an_axis_of_another_length_becomes_the_unit_vector_of_the_spec(length: float) -> None:
    spec = spec_from_row(_row(axis=(0.0, 0.6 * length, -0.8 * length)))

    assert isinstance(spec, RiserSpec)
    assert spec.placement.axis == pytest.approx((0.0, 0.6, -0.8))
    assert row_from_spec(spec).axis == spec.placement.axis


def test_an_empty_sleeve_id_is_a_message() -> None:
    assert _fields(_row(sleeve_id="")) == ["sleeve_id"]


def test_zero_axis_is_a_message() -> None:
    [message] = _messages(_row(axis=(0.0, 0.0, 0.0)))
    assert message.field == "axis"
    assert message.text == "The riser axis must not be the zero vector."


@pytest.mark.parametrize("value", NON_FINITE)
def test_non_finite_base_and_axis_are_one_message_each(value: float) -> None:
    messages = _messages(_row(base_mm=(value, 0.0, value), axis=(0.0, value, 1.0)))
    assert messages == [
        RiserRowMessage("base_mm", "x, z of the base point must be a finite number."),
        RiserRowMessage("axis", "y of the axis must be a finite number."),
    ]


def test_every_wrong_field_gets_a_message() -> None:
    row = _row(id="Bad", kind="side", body_d_mm=0.0, neck_h_mm=None, axis=(0.0, 0.0, 0.0))
    assert _fields(row) == ["id", "kind", "body_d_mm", "neck_h_mm", "axis"]


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("body_d_mm", "The body diameter is missing."),
        ("body_h_mm", "The body height is missing."),
    ],
)
def test_an_empty_size_is_missing(field: str, text: str) -> None:
    [message] = _messages(_row(**{field: None}))
    assert (message.field, message.text) == (field, text)
    assert message.problem is RiserProblem.MISSING


def test_an_empty_kind_is_missing() -> None:
    [message] = _messages(_row(kind=""))
    assert (message.field, message.text) == ("kind", "The kind is missing.")


def test_empty_components_are_named() -> None:
    base, axis = _messages(_row(base_mm=(None, 0.0, None), axis=(None, None, None)))
    assert (base.field, base.text) == ("base_mm", "Missing from the base point: x, z.")
    assert base.components == ("x", "z")
    assert (axis.field, axis.text) == ("axis", "Missing from the axis: x, y, z.")


def test_an_id_that_an_earlier_riser_has_is_a_message() -> None:
    messages = duplicate_id_messages(["a", "b", "", "a", "", "a"])
    assert {index: message.values["other"] for index, message in messages.items()} == {
        3: "1",
        5: "1",
    }
    assert messages[3].field == "id"
    assert messages[3].text == (
        "The id 'a' is also the id of riser 1: every riser needs an id of its own."
    )


def test_unchanged_lengths_keep_the_exact_value_of_the_original() -> None:
    # Lengths that a conversion to millimeters and back changes in the last digit.
    drifting = [n / 997 for n in range(1, 997) if n / 997 * 1000.0 / 1000.0 != n / 997][:7]
    assert len(drifting) == 7
    d, h, neck_d, neck_h, x, y, z = drifting
    spec = RiserSpec(
        id="riser_1",
        kind="blind",
        dimensions=RiserDimensions(body_d_m=d, body_h_m=h, neck=RiserNeck(d_m=neck_d, h_m=neck_h)),
        placement=RiserPlacement(base_m=(x, y, z), axis=(0.0, 0.0, 1.0)),
    )
    row = row_from_spec(spec)
    assert spec_from_row(row) != spec
    assert spec_from_row(row, spec) == spec
    changed = spec_from_row(dataclasses.replace(row, body_d_mm=80.0), spec)
    assert isinstance(changed, RiserSpec)
    assert changed.dimensions.body_d_m == 0.08
    assert changed.dimensions.body_h_m == h
    assert changed.placement == spec.placement


def test_importing_the_module_does_not_load_qt() -> None:
    probe = (
        "import sys\n"
        "import mrfoundry.app.riser_rows\n"
        "print(','.join(sorted(m for m in sys.modules if m.split('.')[0] in "
        "('PySide6', 'shiboken6', 'PyQt5', 'PyQt6'))))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""


def test_the_volume_is_that_of_the_body_and_the_neck() -> None:
    # By hand, in cm: pi/4 * 10**2 * 15 = 375 pi for the body, pi/4 * 5**2 * 2 = 12.5 pi for the
    # neck; 1 cm3 is 1e-6 m3.
    assert riser_volume_m3(_spec(neck=False)) == pytest.approx(375.0e-6 * math.pi, rel=1e-12)
    assert riser_volume_m3(_spec(neck=True)) == pytest.approx(387.5e-6 * math.pi, rel=1e-12)


@pytest.mark.parametrize("neck", [True, False])
@pytest.mark.parametrize("kind", ["open", "blind"])
def test_the_volume_is_that_of_the_solid(neck: bool, kind: str) -> None:
    placement = RiserPlacement(base_m=(0.1, -0.2, 0.3), axis=(1.0, 2.0, 2.0))
    spec = _spec(neck=neck, kind=kind, placement=placement)
    size = spec.dimensions
    solid = CylinderRiserGeometry(
        d_m=size.body_d_m,
        h_m=size.body_h_m,
        neck_d_m=size.body_d_m if size.neck is None else size.neck.d_m,
        neck_h_m=0.0 if size.neck is None else size.neck.h_m,
        position_m=placement.base_m,
        axis=placement.axis,
    ).solid()
    assert riser_volume_m3(spec) == pytest.approx(volume_m3(solid), rel=1e-9)
