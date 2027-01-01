"""Project files written by earlier schema versions keep their whole content on load.

The files in ``data/`` were written by the code of their time (``data/README.md``). Each test
compares the loaded project with the JSON in the file itself, so a migration that drops or
changes an analysis, the mold top, the parting plane or the alloy fails here.
"""

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import CURRENT_SCHEMA_VERSION, load_project, save_project

DATA = Path(__file__).parent / "data"
STORED = {
    1: DATA / "v1_cube_import.mrcast",
    2: DATA / "v2_with_analysis.mrcast",
    3: DATA / "v3_with_analysis.mrcast",
}


def _stored_json(path: Path, name: str) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        document: dict[str, Any] = json.loads(archive.read(name))
    return document


def _changes(stored: Any, loaded: Any, where: str = "project") -> list[str]:
    """What of ``stored`` is missing or different in ``loaded``; added keys do not count."""
    if isinstance(stored, dict) and isinstance(loaded, dict):
        return [
            change
            for key, value in stored.items()
            for change in (
                _changes(value, loaded[key], f"{where}.{key}")
                if key in loaded
                else [f"{where}.{key} is missing"]
            )
        ]
    if isinstance(stored, list) and isinstance(loaded, list) and len(stored) == len(loaded):
        return [
            change
            for index, (a, b) in enumerate(zip(stored, loaded, strict=True))
            for change in _changes(a, b, f"{where}[{index}]")
        ]
    return [] if stored == loaded else [f"{where}: {stored!r} became {loaded!r}"]


@pytest.mark.parametrize("version", STORED)
def test_every_stored_value_survives_load_and_save(version: int, tmp_path: Path) -> None:
    stored = _stored_json(STORED[version], "project.json")
    assert stored.pop("schema_version") == version
    provenance = _stored_json(STORED[version], "provenance.json")

    loaded = load_project(STORED[version])
    path = tmp_path / "saved.mrcast"
    save_project(loaded.project, path, loaded.files, provenance=loaded.provenance)

    assert loaded.stored_schema_version == version
    assert loaded.project.schema_version == CURRENT_SCHEMA_VERSION
    assert _changes(stored, loaded.project.model_dump(mode="json")) == []
    assert _changes(stored, _stored_json(path, "project.json")) == []
    assert _changes(provenance, _stored_json(path, "provenance.json")) == []
    with zipfile.ZipFile(STORED[version]) as archive:
        for name, content in loaded.files.items():
            assert archive.read(name) == content


def test_the_schema_3_file_holds_every_setting() -> None:
    """The comparison above proves nothing about a setting that the file does not have."""
    project = load_project(STORED[3]).project

    model = project.casting_model
    assert model is not None
    assert model.mold_orientation is not None
    assert model.mold_orientation.axis == "+z"
    assert model.parting_plane is not None
    assert model.parting_plane.offset_m == 0.01
    assert project.alloy_id == "fictitious_steel_a"
    (analysis,) = project.analyses
    assert analysis.modulus is not None
    assert analysis.feeding_zones is None


def test_changes_are_noticed() -> None:
    assert _changes({"a": [1, {"b": 2}]}, {"a": [1, {"b": 2, "c": 3}], "d": 4}) == []
    assert _changes({"a": [1, {"b": 2}]}, {"a": [1, {}]}) == ["project.a[1].b is missing"]
    assert _changes({"a": [1]}, {"a": []}) == ["project.a: [1] became []"]
