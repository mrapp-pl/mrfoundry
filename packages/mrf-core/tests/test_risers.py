"""Tests for mrfoundry.core.risers (RiserSpec version 1).

All dimensions and positions here are test values chosen to exercise the validation, not
engineering values for a real riser.
"""

import json
import math
import random
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import (
    RiserDimensions,
    RiserNeck,
    RiserPlacement,
    RiserSpec,
)

SCHEMA_SNAPSHOT = Path(__file__).with_name("riser_spec_v1.schema.json")

NON_FINITE = [math.nan, math.inf, -math.inf]
NOT_POSITIVE = [0.0, -0.0, -0.05, 0, -1]


def _spec_data(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "riser_1",
        "kind": "blind",
        "dimensions": {
            "body_d_m": 0.1,
            "body_h_m": 0.15,
            "neck": {"d_m": 0.05, "h_m": 0.02},
        },
        "placement": {"base_m": [0.1, -0.2, 0.3], "axis": [0.0, 0.0, 1.0]},
    }
    data.update(changes)
    return data


def _spec(**changes: Any) -> RiserSpec:
    return RiserSpec.model_validate(_spec_data(**changes))


def test_json_schema_matches_the_snapshot() -> None:
    schema = RiserSpec.model_json_schema()
    expected = json.loads(SCHEMA_SNAPSHOT.read_text(encoding="utf-8"))
    assert schema == expected, (
        "RiserSpec's JSON schema changed. A change to the v1 contract needs a new "
        "spec_version; if the change is intended, update the snapshot with: "
        'uv run python -c "import json; from mrfoundry.core.risers import RiserSpec; '
        'print(json.dumps(RiserSpec.model_json_schema(), indent=2))" '
        "> packages/mrf-core/tests/riser_spec_v1.schema.json"
    )


def test_defaults() -> None:
    spec = _spec()
    assert spec.spec_version == 1
    assert spec.sleeve_id is None
    assert spec.sources == ()


def test_a_riser_without_a_neck() -> None:
    spec = _spec(dimensions={"body_d_m": 0.1, "body_h_m": 0.15, "neck": None})
    assert spec.dimensions.neck is None


def test_the_neck_key_is_required() -> None:
    with pytest.raises(ValidationError, match="neck"):
        RiserDimensions.model_validate({"body_d_m": 0.1, "body_h_m": 0.15})


@pytest.mark.parametrize("field", ["d_m", "h_m"])
@pytest.mark.parametrize("value", NON_FINITE + NOT_POSITIVE)
def test_neck_rejects_non_finite_and_non_positive(field: str, value: float) -> None:
    data = {"d_m": 0.05, "h_m": 0.02, field: value}
    with pytest.raises(ValidationError, match=field):
        RiserNeck.model_validate(data)


@pytest.mark.parametrize("field", ["body_d_m", "body_h_m"])
@pytest.mark.parametrize("value", NON_FINITE + NOT_POSITIVE)
def test_body_rejects_non_finite_and_non_positive(field: str, value: float) -> None:
    data = {"body_d_m": 0.1, "body_h_m": 0.15, "neck": None, field: value}
    with pytest.raises(ValidationError, match=field):
        RiserDimensions.model_validate(data)


@pytest.mark.parametrize("value", [True, "0.1", None])
def test_dimensions_must_be_numbers(value: object) -> None:
    with pytest.raises(ValidationError, match="d_m"):
        RiserNeck.model_validate({"d_m": value, "h_m": 0.02})


def test_integer_dimensions_are_accepted() -> None:
    assert RiserNeck(d_m=1, h_m=2) == RiserNeck(d_m=1.0, h_m=2.0)


@pytest.mark.parametrize("field", ["base_m", "axis"])
@pytest.mark.parametrize("value", NON_FINITE)
def test_placement_rejects_non_finite_components(field: str, value: float) -> None:
    data: dict[str, Any] = {"base_m": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0]}
    data[field] = [1.0, 0.0, 0.0] if field == "axis" else [0.0, 0.0, 0.0]
    data[field][1] = value
    with pytest.raises(ValidationError, match=field):
        RiserPlacement.model_validate(data)


@pytest.mark.parametrize("value", [[0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [True, 0.0, 0.0]])
def test_vectors_have_three_numbers(value: list[object]) -> None:
    with pytest.raises(ValidationError, match="base_m"):
        RiserPlacement.model_validate({"base_m": value, "axis": [0.0, 0.0, 1.0]})


@pytest.mark.parametrize(
    "axis",
    [
        [0.0, 0.0, 1.0],
        [0.0, -1.0, 0.0],
        [1.0 / math.sqrt(3.0)] * 3,
        [0.6, 0.0, -0.8],
    ],
)
def test_unit_axes_are_accepted(axis: list[float]) -> None:
    placement = RiserPlacement.model_validate({"base_m": [0.0, 0.0, 0.0], "axis": axis})
    assert placement.axis == tuple(axis)


@pytest.mark.parametrize(
    ("axis", "unit"),
    [
        ([0.0, 0.0, 2.0], (0.0, 0.0, 1.0)),
        ([0.0, 0.0, -0.5], (0.0, 0.0, -1.0)),
        ([3.0, 0.0, 4.0], (0.6, 0.0, 0.8)),
        ([0.70710678, 0.70710678, 0.0], (math.sqrt(0.5), math.sqrt(0.5), 0.0)),  # typed digits
        ([1e300, 1e300, 0.0], (math.sqrt(0.5), math.sqrt(0.5), 0.0)),
        ([1.7e308, 1.7e308, 1.7e308], (math.sqrt(1 / 3),) * 3),  # the length overflows
        ([5e-324, 0.0, 0.0], (1.0, 0.0, 0.0)),  # the smallest positive float
    ],
)
def test_an_axis_of_any_length_is_normalized(
    axis: list[float], unit: tuple[float, float, float]
) -> None:
    placement = RiserPlacement.model_validate({"base_m": [0.0, 0.0, 0.0], "axis": axis})
    assert placement.axis == pytest.approx(unit, rel=1e-15, abs=0.0)


def test_a_normalized_axis_does_not_change_again() -> None:
    generator = random.Random(1)
    for _ in range(2000):
        axis = [generator.uniform(-1.0, 1.0) * 10.0 ** generator.randint(-3, 3) for _ in range(3)]
        spec = _spec(placement={"base_m": [0.0, 0.0, 0.0], "axis": axis})
        assert math.isclose(math.hypot(*spec.placement.axis), 1.0, rel_tol=1e-15)
        assert RiserSpec.model_validate_json(spec.model_dump_json()) == spec


def test_the_zero_axis_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must not be the zero vector"):
        RiserPlacement.model_validate({"base_m": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 0.0]})


@pytest.mark.parametrize("riser_id", ["r", "riser_1", "top_riser_2", "a1_b2"])
def test_valid_ids(riser_id: str) -> None:
    assert _spec(id=riser_id).id == riser_id


@pytest.mark.parametrize(
    "riser_id", ["", "1riser", "_riser", "Riser", "riser-1", "riser 1", "riser.1", "rïser"]
)
def test_invalid_ids(riser_id: str) -> None:
    with pytest.raises(ValidationError, match="id"):
        _spec(id=riser_id)


@pytest.mark.parametrize("riser_id", ["riser_1\n", "riser\n_1"])
def test_ids_with_a_newline_are_rejected(riser_id: str) -> None:
    with pytest.raises(ValidationError, match="id"):
        _spec(id=riser_id)


def test_a_sleeve_id_follows_the_pattern_of_a_riser_id() -> None:
    assert _spec(sleeve_id="sleeve_a").sleeve_id == "sleeve_a"
    assert _spec(sleeve_id=None).sleeve_id is None
    for sleeve_id in ("", " ", "Sleeve", "sleeve-1", "1sleeve", "sleeve_1\n"):
        with pytest.raises(ValidationError, match="sleeve_id"):
            _spec(sleeve_id=sleeve_id)


@pytest.mark.parametrize("kind", ["side", "OPEN", "", None])
def test_invalid_kinds(kind: object) -> None:
    with pytest.raises(ValidationError, match="kind"):
        _spec(kind=kind)


@pytest.mark.parametrize("version", [0, 2, "1"])
def test_only_spec_version_1(version: object) -> None:
    with pytest.raises(ValidationError, match="spec_version"):
        _spec(spec_version=version)


def test_extra_keys_are_rejected_at_every_level() -> None:
    with pytest.raises(ValidationError, match="color"):
        _spec(color="red")
    dimensions = {"body_d_m": 0.1, "body_h_m": 0.15, "neck": None, "ratio": 1.5}
    with pytest.raises(ValidationError, match="ratio"):
        _spec(dimensions=dimensions)
    neck = {"d_m": 0.05, "h_m": 0.02, "shape": "cone"}
    with pytest.raises(ValidationError, match="shape"):
        _spec(dimensions={"body_d_m": 0.1, "body_h_m": 0.15, "neck": neck})
    placement = {"base_m": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0], "up": [0.0, 0.0, 1.0]}
    with pytest.raises(ValidationError, match="up"):
        _spec(placement=placement)


def test_the_spec_is_frozen() -> None:
    spec = _spec()
    with pytest.raises(ValidationError, match="frozen"):
        spec.id = "other"


def test_json_round_trip() -> None:
    spec = _spec(
        kind="open",
        sleeve_id="sleeve_a",
        sources=[{"bibtex_key": "Fixture2000", "page": "12"}],
        placement={"base_m": [0.1, -0.2, 0.3], "axis": [0.6, 0.0, -0.8]},
    )
    assert spec.sources == (SourceRef(bibtex_key="Fixture2000", page="12"),)
    text = spec.model_dump_json()
    assert RiserSpec.model_validate_json(text) == spec
    assert json.loads(text)["spec_version"] == 1


def test_json_round_trip_without_a_neck() -> None:
    spec = _spec(dimensions={"body_d_m": 0.1, "body_h_m": 0.15, "neck": None})
    assert RiserSpec.model_validate_json(spec.model_dump_json()) == spec
