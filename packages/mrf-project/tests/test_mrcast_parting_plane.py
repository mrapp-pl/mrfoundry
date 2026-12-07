"""Tests for the flat parting plane of the casting model (schema version 3)."""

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
    DEFAULT_MIGRATIONS,
    CastingModelRef,
    CorruptedProjectError,
    MoldOrientation,
    PartingPlane,
    Project,
    RawDocuments,
    load_project,
    migrate_v2_to_v3,
    save_project,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"
MODEL_PATH = "input/bracket.stl"


def _model(
    orientation: MoldOrientation | None, plane: PartingPlane | None = None
) -> CastingModelRef:
    return CastingModelRef(
        path=MODEL_PATH,
        original_units="mm",
        scale_to_m=1.0e-3,
        mold_orientation=orientation,
        parting_plane=plane,
    )


def _project(model: CastingModelRef) -> Project:
    return Project(
        name="Bracket", casting_model=model, created_at=CREATED_AT, modified_at=CREATED_AT
    )


def _v3_project_without_plane() -> dict[str, Any]:
    """A project.json as the first schema-3 build (mold orientation only) wrote it."""
    return {
        "schema_version": 3,
        "name": "Bracket",
        "units": "SI",
        "casting_model": {
            "path": MODEL_PATH,
            "original_units": "mm",
            "scale_to_m": 1.0e-3,
            "mold_orientation": {"up": [0.0, 0.0, 1.0]},
        },
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
        "analyses": [],
    }


def _write(path: Path, project: dict[str, Any]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", "{}")
        archive.writestr(MODEL_PATH, STL_BYTES)
    return path


@pytest.mark.parametrize("offset_m", [0.0, 0.0125, -0.04])
def test_parting_plane_round_trips_through_a_file(offset_m: float, tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    orientation = MoldOrientation.from_axis("-y")
    model = _model(orientation, PartingPlane(offset_m=offset_m))
    save_project(_project(model), path, {MODEL_PATH: STL_BYTES})

    loaded = load_project(path).project.casting_model

    assert loaded is not None
    assert loaded.mold_orientation == orientation
    assert loaded.parting_plane == PartingPlane(offset_m=offset_m)


def test_parting_plane_is_stored_as_an_offset_in_project_json(tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    model = _model(MoldOrientation.from_axis("+z"), PartingPlane(offset_m=0.025))
    save_project(_project(model), path, {MODEL_PATH: STL_BYTES})

    with zipfile.ZipFile(path) as archive:
        stored = json.loads(archive.read("project.json"))

    assert stored["schema_version"] == CURRENT_SCHEMA_VERSION
    assert stored["casting_model"]["parting_plane"] == {"offset_m": 0.025}


def test_an_unset_parting_plane_is_stored_as_null(tmp_path: Path) -> None:
    path = tmp_path / "bracket.mrcast"
    save_project(_project(_model(MoldOrientation.from_axis("+z"))), path, {MODEL_PATH: STL_BYTES})

    with zipfile.ZipFile(path) as archive:
        stored = json.loads(archive.read("project.json"))
    loaded = load_project(path).project.casting_model

    assert stored["casting_model"]["parting_plane"] is None
    assert loaded is not None
    assert loaded.parting_plane is None


def test_a_parting_plane_needs_a_mold_orientation() -> None:
    with pytest.raises(ValidationError, match="needs a mold orientation"):
        _model(None, PartingPlane(offset_m=0.0))


@pytest.mark.parametrize("offset_m", [math.nan, math.inf, -math.inf])
def test_a_non_finite_offset_is_rejected(offset_m: float) -> None:
    with pytest.raises(ValidationError, match="finite"):
        PartingPlane(offset_m=offset_m)


def test_a_file_with_a_parting_plane_but_no_orientation_is_rejected(tmp_path: Path) -> None:
    project = _v3_project_without_plane()
    project["casting_model"]["mold_orientation"] = None
    project["casting_model"]["parting_plane"] = {"offset_m": 0.01}
    path = _write(tmp_path / "plane-only.mrcast", project)

    with pytest.raises(CorruptedProjectError, match="needs a mold orientation"):
        load_project(path)


def test_a_v3_file_without_the_parting_plane_key_loads_as_not_set(tmp_path: Path) -> None:
    path = _write(tmp_path / "orientation-only.mrcast", _v3_project_without_plane())

    loaded = load_project(path).project.casting_model

    assert loaded is not None
    assert loaded.mold_orientation == MoldOrientation.from_axis("+z")
    assert loaded.parting_plane is None


def test_migrate_v2_to_v3_keeps_an_existing_parting_plane() -> None:
    project = _v3_project_without_plane()
    project["schema_version"] = 2
    project["casting_model"]["parting_plane"] = {"offset_m": 0.01}
    original = RawDocuments(project=project, provenance={})

    migrated = migrate_v2_to_v3(original)

    assert migrated.project["casting_model"]["parting_plane"] == {"offset_m": 0.01}


def test_a_v2_file_loads_without_a_parting_plane(tmp_path: Path) -> None:
    project = _v3_project_without_plane()
    project["schema_version"] = 2
    del project["casting_model"]["mold_orientation"]
    migrated = DEFAULT_MIGRATIONS.migrate(RawDocuments(project=project, provenance={}), 2, 3)
    path = _write(tmp_path / "v2.mrcast", project)

    loaded = load_project(path).project.casting_model

    assert migrated.project["casting_model"]["parting_plane"] is None
    assert loaded is not None
    assert loaded.mold_orientation is None
    assert loaded.parting_plane is None
