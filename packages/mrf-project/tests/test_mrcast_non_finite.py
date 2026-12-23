"""Non-finite numbers (NaN and the infinities) are not part of the project format.

RFC 8259 has no ``NaN``, ``Infinity`` or ``-Infinity`` literals, and pydantic writes a
non-finite float as ``null``, so such a value would not survive a save and load. Loading
rejects the literals, and numbers too large for a float, as a damaged file. Every model
stored in the project rejects non-finite floats when it is built.
"""

import json
import math
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    CastingModelRef,
    CorruptedProjectError,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    load_project_bytes,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/part.stl"
NON_FINITE_LITERALS = ["NaN", "Infinity", "-Infinity"]
NON_FINITE_FLOATS = [math.nan, math.inf, -math.inf]
# NaN is already rejected by the gt=0 bound of scale_to_m; only the infinities pass it.
INFINITIES = [math.inf, -math.inf]
# 1e999 is valid JSON, but too large for a float: Python would read it as infinity.
OVERFLOWING_LITERALS = ["1e999", "-1e999"]
NUMBER_PLACEHOLDER = '"@NUMBER@"'


def _project_json(scale_to_m: str = "0.001") -> bytes:
    data = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "name": "Non-finite",
        "units": "SI",
        "casting_model": {
            "path": MODEL_PATH,
            "original_units": "mm",
            "scale_to_m": "@NUMBER@",
        },
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
        "analyses": [],
    }
    return json.dumps(data).replace(NUMBER_PLACEHOLDER, scale_to_m).encode("utf-8")


def _provenance_json(parameter: str = "1.5") -> bytes:
    data: dict[str, Any] = {
        "tool_versions": {},
        "constants_hash": None,
        "steps": [
            {
                "name": "import",
                "timestamp": CREATED_AT.isoformat(),
                "parameters": {"extent_x_m": "@NUMBER@"},
                "outputs": [],
            }
        ],
    }
    return json.dumps(data).replace(NUMBER_PLACEHOLDER, parameter).encode("utf-8")


def _write(path: Path, project_json: bytes, provenance_json: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", project_json)
        archive.writestr("provenance.json", provenance_json)
        archive.writestr(MODEL_PATH, b"solid\nendsolid\n")
    return path


def test_the_valid_documents_load(tmp_path: Path) -> None:
    # Guards the fixtures below: only the number under test makes them invalid.
    loaded = load_project(_write(tmp_path / "ok.mrcast", _project_json(), _provenance_json()))

    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.scale_to_m == 0.001
    assert loaded.provenance.steps[0].parameters == {"extent_x_m": 1.5}


@pytest.mark.parametrize("literal", NON_FINITE_LITERALS)
def test_load_rejects_a_non_finite_literal_in_project_json(tmp_path: Path, literal: str) -> None:
    path = _write(tmp_path / "p.mrcast", _project_json(literal), _provenance_json())

    with pytest.raises(CorruptedProjectError, match=rf"project\.json is not valid JSON.*{literal}"):
        load_project(path)


@pytest.mark.parametrize("literal", NON_FINITE_LITERALS)
def test_load_rejects_a_non_finite_literal_in_provenance_json(tmp_path: Path, literal: str) -> None:
    path = _write(tmp_path / "p.mrcast", _project_json(), _provenance_json(literal))

    with pytest.raises(
        CorruptedProjectError, match=rf"provenance\.json is not valid JSON.*{literal}"
    ):
        load_project(path)


@pytest.mark.parametrize("literal", OVERFLOWING_LITERALS)
def test_load_rejects_a_number_too_large_for_a_float(tmp_path: Path, literal: str) -> None:
    path = _write(tmp_path / "p.mrcast", _project_json(), _provenance_json(literal))

    with pytest.raises(
        CorruptedProjectError, match=r"provenance\.json is not valid JSON.*out of the floating"
    ):
        load_project(path)


def test_load_bytes_rejects_a_non_finite_literal(tmp_path: Path) -> None:
    path = _write(tmp_path / "p.mrcast", _project_json("NaN"), _provenance_json())

    with pytest.raises(CorruptedProjectError, match=r"project\.json is not valid JSON"):
        load_project_bytes(path.read_bytes(), name="p.mrcast")


@pytest.mark.parametrize("value", INFINITIES)
def test_casting_model_ref_rejects_a_non_finite_scale(value: float) -> None:
    with pytest.raises(ValidationError, match="finite number"):
        CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=value)


@pytest.mark.parametrize("value", INFINITIES)
def test_project_rejects_a_non_finite_casting_model_scale(value: float) -> None:
    data: dict[str, Any] = {
        "name": "Non-finite",
        "casting_model": {"path": MODEL_PATH, "original_units": "mm", "scale_to_m": value},
        "created_at": CREATED_AT,
        "modified_at": CREATED_AT,
    }

    with pytest.raises(ValidationError, match="finite number"):
        Project.model_validate(data)


@pytest.mark.parametrize("value", NON_FINITE_FLOATS)
def test_provenance_step_rejects_a_non_finite_parameter(value: float) -> None:
    with pytest.raises(ValidationError, match="finite number"):
        ProvenanceStep(name="import", timestamp=CREATED_AT, parameters={"extent_x_m": value})


@pytest.mark.parametrize("value", NON_FINITE_FLOATS)
def test_provenance_rejects_a_non_finite_step_parameter(value: float) -> None:
    step = {"name": "import", "timestamp": CREATED_AT, "parameters": {"extent_x_m": value}}

    with pytest.raises(ValidationError, match="finite number"):
        Provenance.model_validate({"steps": [step]})


@pytest.mark.parametrize(
    "model", [CastingModelRef, Project, ProvenanceStep, Provenance], ids=lambda m: m.__name__
)
def test_every_stored_model_forbids_non_finite_floats(model: type[Any]) -> None:
    assert model.model_config.get("allow_inf_nan") is False


def test_a_non_finite_literal_is_reported_as_damage_even_in_a_newer_schema(tmp_path: Path) -> None:
    # The newer-schema check reads schema_version only from valid JSON; a NaN literal
    # makes the document invalid, so the normal read reports it as damaged.
    project_json = _project_json("NaN").replace(
        f'"schema_version": {CURRENT_SCHEMA_VERSION}'.encode(),
        f'"schema_version": {CURRENT_SCHEMA_VERSION + 1}'.encode(),
    )
    path = _write(tmp_path / "p.mrcast", project_json, _provenance_json())

    with pytest.raises(CorruptedProjectError, match=r"project\.json is not valid JSON.*NaN"):
        load_project(path)
