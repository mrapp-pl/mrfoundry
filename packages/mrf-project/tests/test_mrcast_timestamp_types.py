"""The timestamps of the stored models refuse JSON numbers and digit strings.

Lax pydantic reads a JSON number, and a string of digits, as Unix time in UTC, so a
damaged ``project.json`` holding ``"created_at": 0`` would load as 1970-01-01. The
published JSON Schemas say these fields are ``date-time`` strings, so each timestamp
must be an ISO 8601 date-time string with a UTC offset, or a ``datetime`` in Python.
"""

import io
import json
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CasterRemark,
    CastingModelRef,
    CorruptedProjectError,
    Project,
    Provenance,
    ProvenanceStep,
    load_project_bytes,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
ANALYZED_AT = datetime(2027, 1, 15, 10, 0, 0, 123456, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
SHA256 = "0" * 63 + "a"

# 1767225600 is 2026-01-01T00:00:00Z as Unix time.
BAD_VALUES: list[Any] = [
    1767225600,
    0,
    -1,
    1767225600.5,
    0.0,
    "1767225600",
    "0",
    "-1",
    "+5",
    "1767225600.5",
    "0.",
    ".5",
    "-.5",
    "1.5e9",
    "1.e9",
    "+1.5e+9",
]
JSON_BAD_VALUES = [
    "1767225600",
    "0",
    "-1",
    "1767225600.5",
    '"1767225600"',
    '"0"',
    '".5"',
    '"1.5e9"',
]
OTHER_TYPES: list[Any] = [True, None, [2026, 1, 1], {"year": 2026}]


def _record() -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="1",
        created_at=ANALYZED_AT,
        input_model=AnalysisInputRef(
            path="input/cube.stl", sha256=SHA256, source_unit="mm", scale_to_m=1.0e-3
        ),
        grid={"kind": "voxel_grid"},
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.005,
        min_voxels_across_wall=4.0,
    )


def _project() -> Project:
    return Project(
        name="Cube",
        casting_model=CastingModelRef(path="input/cube.stl", original_units="mm", scale_to_m=1e-3),
        created_at=CREATED_AT,
        modified_at=ANALYZED_AT,
        analyses=[_record()],
    )


def _provenance() -> Provenance:
    return Provenance(steps=[ProvenanceStep(name="import", timestamp=CREATED_AT)])


def _saved(tmp_path: Path) -> bytes:
    path = tmp_path / "cube.mrcast"
    save_project(_project(), path, {"input/cube.stl": STL_BYTES}, provenance=_provenance())
    return path.read_bytes()


def _set_project_created_at(project: dict[str, Any], provenance: dict[str, Any], v: Any) -> None:
    project["created_at"] = v


def _set_project_modified_at(project: dict[str, Any], provenance: dict[str, Any], v: Any) -> None:
    project["modified_at"] = v


def _set_step_timestamp(project: dict[str, Any], provenance: dict[str, Any], v: Any) -> None:
    provenance["steps"][0]["timestamp"] = v


def _set_analysis_created_at(project: dict[str, Any], provenance: dict[str, Any], v: Any) -> None:
    project["analyses"][0]["created_at"] = v


Setter = Callable[[dict[str, Any], dict[str, Any], Any], None]
FIELDS: dict[str, Setter] = {
    "Project.created_at": _set_project_created_at,
    "Project.modified_at": _set_project_modified_at,
    "ProvenanceStep.timestamp": _set_step_timestamp,
    "AnalysisRecord.created_at": _set_analysis_created_at,
}


def _rewritten(archive: bytes, setter: Setter, value: Any) -> bytes:
    """Return ``archive`` with one timestamp of its JSON documents set to ``value``."""
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        entries = {info.filename: source.read(info) for info in source.infolist()}
    project = json.loads(entries["project.json"])
    provenance = json.loads(entries["provenance.json"])
    setter(project, provenance, value)
    entries["project.json"] = json.dumps(project).encode("utf-8")
    entries["provenance.json"] = json.dumps(provenance).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for name, content in entries.items():
            target.writestr(name, content)
    return buffer.getvalue()


def test_the_saved_file_loads(tmp_path: Path) -> None:
    loaded = load_project_bytes(_saved(tmp_path), name="cube.mrcast")

    assert loaded.project == _project()
    assert loaded.provenance == _provenance()


@pytest.mark.parametrize("value", BAD_VALUES + OTHER_TYPES, ids=repr)
@pytest.mark.parametrize("field", FIELDS)
def test_a_number_or_digit_string_timestamp_makes_the_file_damaged(
    tmp_path: Path, field: str, value: Any
) -> None:
    damaged = _rewritten(_saved(tmp_path), FIELDS[field], value)

    with pytest.raises(CorruptedProjectError, match="ISO 8601 date-time string"):
        load_project_bytes(damaged, name="cube.mrcast")


@pytest.mark.parametrize("value", ["2027-01-15T09:30:00Z", "2027-01-15T09:30:00+00:00"])
@pytest.mark.parametrize("field", FIELDS)
def test_an_iso_date_time_string_loads(tmp_path: Path, field: str, value: str) -> None:
    loaded = load_project_bytes(
        _rewritten(_saved(tmp_path), FIELDS[field], value), name="cube.mrcast"
    )

    stamps = {
        "Project.created_at": loaded.project.created_at,
        "Project.modified_at": loaded.project.modified_at,
        "ProvenanceStep.timestamp": loaded.provenance.steps[0].timestamp,
        "AnalysisRecord.created_at": loaded.project.analyses[0].created_at,
    }
    assert stamps[field] == CREATED_AT


ModelCase = tuple[type[BaseModel], Callable[[], dict[str, Any]], str]
MODEL_CASES: list[ModelCase] = [
    (Project, lambda: _project().model_dump(mode="json"), "created_at"),
    (Project, lambda: _project().model_dump(mode="json"), "modified_at"),
    (ProvenanceStep, lambda: {"name": "import", "timestamp": "2027-01-15T09:30:00Z"}, "timestamp"),
    (AnalysisRecord, lambda: _record().model_dump(mode="json"), "created_at"),
    (CasterRemark, lambda: {"text": "x", "created_at": "2027-01-15T10:00:00Z"}, "created_at"),
]


def _model_case_id(case: ModelCase) -> str:
    return f"{case[0].__name__}.{case[2]}"


@pytest.mark.parametrize("value", BAD_VALUES, ids=repr)
@pytest.mark.parametrize("case", MODEL_CASES, ids=_model_case_id)
def test_a_number_or_digit_string_is_rejected_in_python(case: ModelCase, value: Any) -> None:
    model, document, field = case
    with pytest.raises(ValidationError, match="ISO 8601 date-time string"):
        model.model_validate({**document(), field: value})


@pytest.mark.parametrize("value", JSON_BAD_VALUES)
@pytest.mark.parametrize("case", MODEL_CASES, ids=_model_case_id)
def test_a_number_or_digit_string_is_rejected_in_json(case: ModelCase, value: str) -> None:
    model, document, field = case
    marker = "__timestamp__"
    text = json.dumps({**document(), field: marker}).replace(f'"{marker}"', value)
    with pytest.raises(ValidationError, match="ISO 8601 date-time string"):
        model.model_validate_json(text)


@pytest.mark.parametrize("case", MODEL_CASES, ids=_model_case_id)
def test_a_datetime_is_accepted_in_python(case: ModelCase) -> None:
    model, document, field = case
    # Keep Project.modified_at not earlier than created_at whichever field is set.
    stamp = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
    loaded = model.model_validate({**document(), field: stamp})

    assert getattr(loaded, field) == stamp


def test_a_naive_datetime_is_still_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone info"):
        ProvenanceStep(name="import", timestamp=datetime(2027, 1, 15, 9, 30))


def test_a_local_offset_still_loads_where_it_did() -> None:
    stamp = datetime(2027, 1, 15, 10, 30, tzinfo=timezone(timedelta(hours=1)))
    step = ProvenanceStep.model_validate({"name": "import", "timestamp": stamp.isoformat()})

    assert step.timestamp == stamp
