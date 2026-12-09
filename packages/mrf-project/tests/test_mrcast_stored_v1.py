"""A real project file written by the schema-1 code loads with the current code.

``data/v1_cube_import.mrcast`` was written by the code of commit ``ff47041`` (schema
version 1, the parent of the commit that raised the schema to 2) with this command, in a
throwaway worktree of that commit, on the same 20 mm ASCII STL cube as
``data/v2_with_analysis.mrcast`` (``data/README.md`` has the details)::

    uv run mrf import cube_20mm.stl --unit mm --name "Cube 20 mm" -o v1_cube.mrcast

and renamed when it was copied here. The schema-1 command-line tool had only ``import``
and ``info``, so the file holds no analysis. Every expected value below is copied from
that file, not computed. When the schema is raised again, the file must still load: the
migration chain v1 -> v2 -> ... runs on it.
"""

import hashlib
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    DEFAULT_MIGRATIONS,
    LoadedProject,
    RawDocuments,
    load_project,
    save_project,
)

STORED = Path(__file__).parent / "data" / "v1_cube_import.mrcast"
MODEL_FILE = "input/cube_20mm.stl"
MODEL_SHA256 = "89e9e458784d3683fa47f1d022f441ec2b1be9366d1ade42f38dd60747b8000c"
CREATED_AT = datetime(2026, 12, 9, 3, 27, 8, 147831, tzinfo=UTC)
IMPORTED_AT = datetime(2026, 12, 9, 3, 27, 8, 147614, tzinfo=UTC)


@pytest.fixture(scope="module")
def loaded() -> LoadedProject:
    return load_project(STORED)


def test_the_stored_file_was_written_with_schema_1() -> None:
    with zipfile.ZipFile(STORED) as archive:
        stored: dict[str, Any] = json.loads(archive.read("project.json"))
        names = sorted(archive.namelist())

    assert stored["schema_version"] == 1
    assert "analyses" not in stored
    assert "mold_orientation" not in stored["casting_model"]
    assert names == [MODEL_FILE, "project.json", "provenance.json"]


def test_load_migrates_the_file_to_the_current_schema(loaded: LoadedProject) -> None:
    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION


def test_the_project_fields_survive_the_migration(loaded: LoadedProject) -> None:
    project = loaded.project

    assert project.name == "Cube 20 mm"
    assert project.units == "SI"
    assert project.alloy_id is None
    assert project.created_at == CREATED_AT
    assert project.modified_at == CREATED_AT
    model = project.casting_model
    assert model is not None
    assert (model.path, model.original_units, model.scale_to_m) == (MODEL_FILE, "mm", 0.001)


def test_the_migration_chain_adds_the_fields_of_later_schemas_to_the_raw_documents() -> None:
    # The pydantic models default these fields, so only the raw documents show that the
    # migrations themselves ran.
    with zipfile.ZipFile(STORED) as archive:
        project: dict[str, Any] = json.loads(archive.read("project.json"))
        provenance: dict[str, Any] = json.loads(archive.read("provenance.json"))

    migrated = DEFAULT_MIGRATIONS.migrate(
        RawDocuments(project=project, provenance=provenance), 1, CURRENT_SCHEMA_VERSION
    )

    assert migrated.project["schema_version"] == CURRENT_SCHEMA_VERSION
    assert migrated.project["analyses"] == []
    model = migrated.project["casting_model"]
    assert model["mold_orientation"] is None
    assert model["parting_plane"] is None
    assert migrated.provenance == provenance
    assert "analyses" not in project


def test_the_fields_added_after_schema_1_are_empty_or_unset(loaded: LoadedProject) -> None:
    assert loaded.project.analyses == []
    model = loaded.project.casting_model
    assert model is not None
    assert model.mold_orientation is None
    assert model.parting_plane is None


def test_the_stored_provenance_is_read_back(loaded: LoadedProject) -> None:
    provenance = loaded.provenance

    assert provenance.constants_hash is None
    assert provenance.tool_versions == {
        "mrf-core": "0.0.0",
        "mrf-geometry": "0.0.0",
        "mrf-project": "0.0.0",
        "mrf-workflow": "0.0.0",
        "trimesh": "5.2.2",
    }
    (step,) = provenance.steps
    assert step.name == "import"
    assert step.timestamp == IMPORTED_AT
    assert step.outputs == [MODEL_FILE]
    assert step.parameters == {
        "source_file": "cube_20mm.stl",
        "source_sha256": MODEL_SHA256,
        "reader": "stl",
        "requested_unit": "mm",
        "source_unit": "mm",
        "scale_to_m": 0.001,
        "vertex_count": 8,
        "triangle_count": 12,
        "extent_x_m": 0.02,
        "extent_y_m": 0.02,
        "extent_z_m": 0.02,
        "warnings": "",
    }


def test_the_model_file_is_read_back(loaded: LoadedProject) -> None:
    assert sorted(loaded.files) == [MODEL_FILE]
    model_bytes = loaded.files[MODEL_FILE]
    assert hashlib.sha256(model_bytes).hexdigest() == MODEL_SHA256
    assert model_bytes.startswith(b"solid cube\n")
    assert loaded.cad_files == {}


def test_the_migrated_project_saves_with_the_current_schema(
    loaded: LoadedProject, tmp_path: Path
) -> None:
    target = tmp_path / "migrated.mrcast"

    save_project(loaded.project, target, loaded.files, provenance=loaded.provenance)

    reloaded = load_project(target)
    assert reloaded.project == loaded.project
    assert reloaded.provenance == loaded.provenance
    assert reloaded.files == loaded.files
    with zipfile.ZipFile(target) as archive:
        stored: dict[str, Any] = json.loads(archive.read("project.json"))
    assert stored["schema_version"] == CURRENT_SCHEMA_VERSION
    assert stored["analyses"] == []


def test_loading_does_not_change_the_stored_file() -> None:
    before = STORED.read_bytes()

    load_project(STORED)

    assert STORED.read_bytes() == before
