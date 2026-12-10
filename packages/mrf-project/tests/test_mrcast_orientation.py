"""Tests for the mold orientation of the casting model (schema version 3)."""

import json
import math
import zipfile
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    AXIS_DIRECTIONS,
    CURRENT_SCHEMA_VERSION,
    DEFAULT_MIGRATIONS,
    CastingModelRef,
    CorruptedProjectError,
    MoldOrientation,
    MoldUpAxis,
    Project,
    RawDocuments,
    load_project,
    migrate_v2_to_v3,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
MODEL_PATH = "input/bracket.stl"


def _project(orientation: MoldOrientation | None) -> Project:
    return Project(
        name="Bracket",
        casting_model=CastingModelRef(
            path=MODEL_PATH,
            original_units="mm",
            scale_to_m=1.0e-3,
            mold_orientation=orientation,
        ),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


def _v2_project(*, with_model: bool = True) -> dict[str, Any]:
    """A project.json exactly as schema version 2 wrote it."""
    return {
        "schema_version": 2,
        "name": "Bracket",
        "units": "SI",
        "casting_model": {"path": MODEL_PATH, "original_units": "mm", "scale_to_m": 1.0e-3}
        if with_model
        else None,
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
        "analyses": [],
    }


@pytest.mark.parametrize("axis", get_args(MoldUpAxis))
def test_every_axis_round_trips_through_a_file(axis: MoldUpAxis, tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(_project(MoldOrientation.from_axis(axis)), path, {MODEL_PATH: STL_BYTES})

    model = load_project(path).project.casting_model

    assert model is not None
    assert model.mold_orientation is not None
    assert model.mold_orientation.axis == axis
    assert model.mold_orientation.up == AXIS_DIRECTIONS[axis]


def test_orientation_is_stored_as_a_vector_in_project_json(tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(_project(MoldOrientation.from_axis("-y")), path, {MODEL_PATH: STL_BYTES})

    with zipfile.ZipFile(path) as archive:
        stored = json.loads(archive.read("project.json"))

    assert stored["schema_version"] == CURRENT_SCHEMA_VERSION
    assert stored["casting_model"]["mold_orientation"] == {"up": [0.0, -1.0, 0.0]}


def test_an_unset_orientation_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(_project(None), path, {MODEL_PATH: STL_BYTES})

    model = load_project(path).project.casting_model

    assert model is not None
    assert model.mold_orientation is None


def test_an_arbitrary_unit_vector_is_accepted_without_an_axis() -> None:
    component = 1.0 / math.sqrt(2.0)
    orientation = MoldOrientation(up=(component, 0.0, component))

    assert orientation.axis is None


@pytest.mark.parametrize(
    ("up", "message"),
    [
        ((0.0, 0.0, 0.0), "zero vector"),
        ((0.0, 0.0, 2.0), "unit vector, got length 2"),
        ((1.0, 1.0, 0.0), "unit vector"),
        ((0.0, 0.0, math.nan), "finite"),
        ((0.0, 0.0, math.inf), "finite"),
    ],
)
def test_a_vector_that_is_not_unit_is_rejected(
    up: tuple[float, float, float], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        MoldOrientation(up=up)


def test_a_damaged_orientation_in_a_file_is_rejected(tmp_path: Path) -> None:
    project = {**_v2_project(), "schema_version": CURRENT_SCHEMA_VERSION}
    project["casting_model"]["mold_orientation"] = {"up": [0.0, 0.0, 0.0]}
    path = tmp_path / "zero.mrcast"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", "{}")
        archive.writestr(MODEL_PATH, STL_BYTES)

    with pytest.raises(CorruptedProjectError, match="zero vector"):
        load_project(path)


@pytest.mark.parametrize(
    "up",
    [
        (True, False, False),
        (0.0, 0.0, True),
        [False, 1.0, False],
        deque([True, False, False]),
        (component for component in (True, False, False)),
    ],
)
def test_a_bool_component_is_rejected(up: Any) -> None:
    with pytest.raises(ValidationError, match="must be an int or a float"):
        MoldOrientation(up=up)


def test_a_string_component_in_json_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must be an int or a float"):
        MoldOrientation.model_validate_json('{"up": ["1", "0", "0"]}')


def test_int_components_are_still_accepted() -> None:
    orientation = MoldOrientation(up=(0, 0, 1))

    assert orientation.up == (0.0, 0.0, 1.0)
    assert orientation.axis == "+z"


def test_a_bool_orientation_in_a_file_is_rejected(tmp_path: Path) -> None:
    project = {**_v2_project(), "schema_version": CURRENT_SCHEMA_VERSION}
    project["casting_model"]["mold_orientation"] = {"up": [True, False, False]}
    path = tmp_path / "bool.mrcast"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", "{}")
        archive.writestr(MODEL_PATH, STL_BYTES)

    with zipfile.ZipFile(path) as archive:
        assert b'"up": [true, false, false]' in archive.read("project.json")
    with pytest.raises(CorruptedProjectError, match="must be an int or a float"):
        load_project(path)


def test_migrate_v2_to_v3_sets_the_orientation_to_not_set() -> None:
    original = RawDocuments(project=_v2_project(), provenance={"steps": []})

    migrated = DEFAULT_MIGRATIONS.migrate(original, 2, 3)

    expected = _v2_project()
    expected["schema_version"] = 3
    expected["casting_model"]["mold_orientation"] = None
    expected["casting_model"]["parting_plane"] = None
    assert migrated.project == expected
    assert migrated.provenance == {"steps": []}
    assert "mold_orientation" not in original.project["casting_model"]


def test_migrate_v2_to_v3_keeps_an_existing_orientation() -> None:
    project = _v2_project()
    project["casting_model"]["mold_orientation"] = {"up": [0.0, 0.0, -1.0]}
    original = RawDocuments(project=project, provenance={})

    migrated = migrate_v2_to_v3(original)

    assert migrated.project["casting_model"]["mold_orientation"] == {"up": [0.0, 0.0, -1.0]}


def test_migrate_v2_to_v3_without_a_casting_model() -> None:
    original = RawDocuments(project=_v2_project(with_model=False), provenance={})

    migrated = migrate_v2_to_v3(original)

    assert migrated.project["casting_model"] is None


def test_load_migrates_a_v2_project(tmp_path: Path) -> None:
    path = tmp_path / "v2.mrcast"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(_v2_project()))
        archive.writestr("provenance.json", json.dumps({"tool_versions": {}}))
        archive.writestr(MODEL_PATH, STL_BYTES)

    loaded = load_project(path)

    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.mold_orientation is None


def test_the_length_in_the_unit_vector_error_has_no_exponent() -> None:
    with pytest.raises(ValueError, match=r"got length 0\.00001\b"):
        MoldOrientation(up=(0.0, 0.0, 1e-5))
