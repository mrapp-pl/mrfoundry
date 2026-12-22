"""The NFC and NFD forms of one model file name give the same member and project name."""

import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import Project, load_project
from mrfoundry.workflow import (
    IMPORT_STEP_NAME,
    create_project_from_import,
    import_casting_model,
)

NOW = datetime(2026, 12, 17, 9, 30, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
NFC_NAME = unicodedata.normalize("NFC", "café.stl")
NFD_NAME = unicodedata.normalize("NFD", "café.stl")


def _write_model(directory: Path, name: str) -> Path:
    directory.mkdir()
    path = directory / name
    block = trimesh.creation.box(extents=np.array([0.2, 0.1, 0.05]))
    block.export(path, file_type="stl")
    # A file system that normalizes names (HFS+ stores NFD) returns another form than
    # was written; then this test cannot hold the form it needs.
    (listed,) = [entry.name for entry in directory.iterdir()]
    if listed != name:
        pytest.skip(f"the file system stores {name!r} as {listed!r}")
    return path


def _import(tmp_path: Path, folder: str, name: str) -> tuple[Project, Path]:
    model = _write_model(tmp_path / folder, name)
    result = import_casting_model(model, "mm", registry=STL_ONLY, now=NOW)
    target = tmp_path / f"{folder}.mrcast"
    return create_project_from_import(result, target, now=NOW), target


def test_the_forms_differ() -> None:
    assert NFC_NAME != NFD_NAME


def test_nfc_and_nfd_names_give_the_same_member_and_project_name(tmp_path: Path) -> None:
    nfc_project, _ = _import(tmp_path, "nfc", NFC_NAME)
    nfd_project, nfd_target = _import(tmp_path, "nfd", NFD_NAME)

    assert nfc_project.casting_model is not None
    assert nfd_project.casting_model is not None
    assert nfd_project.casting_model.path == nfc_project.casting_model.path == "input/caf.stl"
    assert nfd_project.name == nfc_project.name == unicodedata.normalize("NFC", "café")

    loaded = load_project(nfd_target)
    assert loaded.project.name == nfc_project.name
    assert loaded.project.casting_model == nfd_project.casting_model
    (step,) = [s for s in loaded.provenance.steps if s.name == IMPORT_STEP_NAME]
    assert step.outputs == ["input/caf.stl"]


def test_the_recorded_source_file_keeps_the_name_as_given(tmp_path: Path) -> None:
    _, target = _import(tmp_path, "nfd", NFD_NAME)
    loaded = load_project(target)
    (step,) = [s for s in loaded.provenance.steps if s.name == IMPORT_STEP_NAME]
    assert step.parameters["source_file"] == NFD_NAME


def test_an_explicit_project_name_is_used_as_given(tmp_path: Path) -> None:
    model = _write_model(tmp_path / "named", NFD_NAME)
    result = import_casting_model(model, "mm", registry=STL_ONLY, now=NOW)
    nfd_stem = unicodedata.normalize("NFD", "café")
    project = create_project_from_import(result, tmp_path / "named.mrcast", name=nfd_stem, now=NOW)
    assert project.name == nfd_stem
