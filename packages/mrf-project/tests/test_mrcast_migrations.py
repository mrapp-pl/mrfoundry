"""Tests for schema versions and migrations of ``.mrcast`` project files.

Schema version 0 never shipped. The ``v0`` layout below is a made-up example that
exercises the migration hook; it exists only in these tests.
"""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    DEFAULT_MIGRATIONS,
    CorruptedProjectError,
    MigrationRegistry,
    RawDocuments,
    UnsupportedSchemaVersionError,
    load_project,
    migrate_v1_to_v2,
    migrate_v2_to_v3,
    migrate_v3_to_v4,
)

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
STL_BYTES = b"solid cube\nendsolid cube\n"


def _example_migration_v0_to_v1(documents: RawDocuments) -> RawDocuments:
    """Example migration: v0 used ``title``, ``created`` and a flat ``input`` object."""
    old = documents.project
    model = old.get("input")
    project = {
        "name": old["title"],
        "created_at": old["created"],
        "modified_at": old["created"],
        "casting_model": None
        if model is None
        else {
            "path": model["file"],
            "original_units": model["units"],
            "scale_to_m": model["scale_to_m"],
        },
    }
    provenance = {"tool_versions": documents.provenance.get("versions", {})}
    return RawDocuments(project=project, provenance=provenance)


@pytest.fixture
def registry() -> MigrationRegistry:
    registry = MigrationRegistry()
    registry.register(0)(_example_migration_v0_to_v1)
    registry.register(1)(migrate_v1_to_v2)
    registry.register(2)(migrate_v2_to_v3)
    registry.register(3)(migrate_v3_to_v4)
    return registry


def _v0_project() -> dict[str, Any]:
    return {
        "schema_version": 0,
        "title": "Legacy bracket",
        "created": CREATED_AT.isoformat(),
        "input": {"file": "input/bracket.stl", "units": "mm", "scale_to_m": 1.0e-3},
    }


def _write_archive(path: Path, project: dict[str, Any], provenance: dict[str, Any]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", json.dumps(provenance))
        archive.writestr("input/bracket.stl", STL_BYTES)
    return path


def test_current_schema_version_is_four() -> None:
    assert CURRENT_SCHEMA_VERSION == 4


def test_load_migrates_a_v0_project(tmp_path: Path, registry: MigrationRegistry) -> None:
    path = _write_archive(tmp_path / "v0.mrcast", _v0_project(), {"versions": {"mrfoundry": "0"}})

    loaded = load_project(path, migrations=registry)

    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION
    assert loaded.project.name == "Legacy bracket"
    assert loaded.project.created_at == CREATED_AT
    assert loaded.project.modified_at == CREATED_AT
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.path == "input/bracket.stl"
    assert loaded.project.casting_model.original_units == "mm"
    assert loaded.project.casting_model.scale_to_m == pytest.approx(1.0e-3)
    assert loaded.provenance.tool_versions == {"mrfoundry": "0"}
    assert dict(loaded.files) == {"input/bracket.stl": STL_BYTES}
    assert loaded.project.analyses == []


def test_load_without_a_migration_path_is_a_clear_error(tmp_path: Path) -> None:
    path = _write_archive(tmp_path / "v0.mrcast", _v0_project(), {})

    with pytest.raises(UnsupportedSchemaVersionError, match=r"no migration from .* version 0 to 1"):
        load_project(path)


def test_a_missing_migration_names_the_file(tmp_path: Path) -> None:
    path = _write_archive(tmp_path / "v0.mrcast", _v0_project(), {})

    with pytest.raises(UnsupportedSchemaVersionError) as excinfo:
        load_project(path)

    assert type(excinfo.value) is UnsupportedSchemaVersionError
    assert str(excinfo.value).startswith(f"{path}: no migration from project schema version 0")


def test_a_migration_error_keeps_its_class_and_names_the_file(tmp_path: Path) -> None:
    class StepFailedError(UnsupportedSchemaVersionError):
        pass

    def failing_step(documents: RawDocuments) -> RawDocuments:
        msg = "step failed"
        raise StepFailedError(msg)

    registry = MigrationRegistry()
    registry.register(0)(failing_step)
    path = _write_archive(tmp_path / "v0.mrcast", _v0_project(), {})

    with pytest.raises(StepFailedError, match="step failed") as excinfo:
        load_project(path, migrations=registry)

    assert str(excinfo.value) == f"{path}: step failed"
    assert isinstance(excinfo.value.__cause__, StepFailedError)


def test_load_rejects_a_future_schema_version(tmp_path: Path) -> None:
    project = {"schema_version": CURRENT_SCHEMA_VERSION + 1, "name": "From the future"}
    path = _write_archive(tmp_path / "future.mrcast", project, {})

    with pytest.raises(
        UnsupportedSchemaVersionError,
        match=(
            rf"schema version {CURRENT_SCHEMA_VERSION + 1}, but this version of mrFOUNDRY "
            rf"supports up to version {CURRENT_SCHEMA_VERSION}"
        ),
    ):
        load_project(path)


def test_default_registry_starts_at_the_first_released_version() -> None:
    documents = RawDocuments(project={"schema_version": 0}, provenance={})
    with pytest.raises(UnsupportedSchemaVersionError):
        DEFAULT_MIGRATIONS.migrate(documents, 0, 1)
    migrated = DEFAULT_MIGRATIONS.migrate(
        RawDocuments(project={"schema_version": 1}, provenance={}), 1, CURRENT_SCHEMA_VERSION
    )
    assert migrated.project["schema_version"] == CURRENT_SCHEMA_VERSION


def test_migrate_chains_steps_and_sets_the_version() -> None:
    registry = MigrationRegistry()

    @registry.register(0)
    def _add_a(documents: RawDocuments) -> RawDocuments:
        return RawDocuments({**documents.project, "a": 1}, documents.provenance)

    @registry.register(1)
    def _add_b(documents: RawDocuments) -> RawDocuments:
        return RawDocuments({**documents.project, "b": documents.project["a"] + 1}, {})

    original = RawDocuments(project={"schema_version": 0}, provenance={"x": 1})
    migrated = registry.migrate(original, 0, 2)

    assert migrated.project == {"schema_version": 2, "a": 1, "b": 2}
    assert original.project == {"schema_version": 0}
    assert original.provenance == {"x": 1}


def test_migrate_does_not_mutate_its_input() -> None:
    registry = MigrationRegistry()

    @registry.register(0)
    def _in_place(documents: RawDocuments) -> RawDocuments:
        documents.project["touched"] = True
        return documents

    original = RawDocuments(project={"schema_version": 0}, provenance={})
    registry.migrate(original, 0, 1)

    assert original.project == {"schema_version": 0}


@pytest.mark.parametrize("nested_in", ["project.json", "provenance.json"])
def test_migrate_reports_a_document_too_deeply_nested_to_copy(nested_in: str) -> None:
    nesting = 900  # json.loads parses this depth; copy.deepcopy overflows the stack
    nested = json.loads("[" * nesting + "]" * nesting)
    project: dict[str, Any] = {"schema_version": 1}
    provenance: dict[str, Any] = {}
    (project if nested_in == "project.json" else provenance)["x"] = nested

    with pytest.raises(CorruptedProjectError, match=rf"^{nested_in} is nested too deeply$"):
        DEFAULT_MIGRATIONS.migrate(RawDocuments(project, provenance), 1, CURRENT_SCHEMA_VERSION)


def test_migrate_refuses_to_go_down() -> None:
    with pytest.raises(UnsupportedSchemaVersionError, match="cannot migrate down"):
        MigrationRegistry().migrate(RawDocuments({}, {}), 2, 1)


def test_register_rejects_duplicates_and_negative_versions() -> None:
    registry = MigrationRegistry()
    registry.register(0)(_example_migration_v0_to_v1)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(0)
    with pytest.raises(ValueError, match="non-negative"):
        registry.register(-1)


def _v1_project() -> dict[str, Any]:
    """A project.json exactly as schema version 1 wrote it."""
    return {
        "schema_version": 1,
        "name": "Bracket",
        "units": "SI",
        "casting_model": {
            "path": "input/bracket.stl",
            "original_units": "mm",
            "scale_to_m": 1.0e-3,
        },
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
    }


def test_migrate_v1_to_v2_adds_an_empty_analyses_list() -> None:
    original = RawDocuments(project=_v1_project(), provenance={"steps": []})

    migrated = DEFAULT_MIGRATIONS.migrate(original, 1, 2)

    assert migrated.project == {**_v1_project(), "schema_version": 2, "analyses": []}
    assert migrated.provenance == {"steps": []}
    assert "analyses" not in original.project


def test_load_migrates_a_v1_project_with_the_default_registry(tmp_path: Path) -> None:
    path = _write_archive(tmp_path / "v1.mrcast", _v1_project(), {"tool_versions": {}})

    loaded = load_project(path)

    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION
    assert loaded.project.name == "Bracket"
    assert loaded.project.analyses == []
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == "mm"
