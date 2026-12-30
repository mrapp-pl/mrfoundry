"""Import of a casting model whose file name is not valid UTF-8 (Linux and macOS)."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    IMPORT_STEP_NAME,
    create_project_from_import,
    import_casting_model,
)

NOW = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
# 0xFF never occurs in UTF-8, so ``os.fsdecode`` turns it into the lone surrogate U+DCFF.
NON_UTF8_NAME = b"\xffpart.stl"
REPLACED_NAME = "\ufffdpart.stl"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows file names are UTF-16, so no name holds bytes that are not valid UTF-8",
)


@pytest.fixture
def model_path(tmp_path: Path) -> Path:
    path = Path(os.fsdecode(os.path.join(os.fsencode(tmp_path), NON_UTF8_NAME)))
    block = trimesh.creation.box(extents=np.array([0.2, 0.1, 0.05]))
    try:
        block.export(path, file_type="stl")
    except (OSError, UnicodeEncodeError) as error:
        pytest.skip(f"the file system refuses a file name that is not valid UTF-8: {error}")
    return path


def test_the_recorded_source_file_is_valid_utf8(model_path: Path) -> None:
    result = import_casting_model(model_path, "mm", registry=STL_ONLY, now=NOW)
    assert result.provenance.parameters["source_file"] == REPLACED_NAME
    assert result.source_path == model_path


def test_the_default_project_name_is_valid_utf8(model_path: Path, tmp_path: Path) -> None:
    result = import_casting_model(model_path, "mm", registry=STL_ONLY, now=NOW)
    target = tmp_path / "default.mrcast"
    project = create_project_from_import(result, target, now=NOW)
    assert project.name == "\ufffdpart"
    loaded = load_project(target)
    assert loaded.project.name == "\ufffdpart"
    (step,) = [s for s in loaded.provenance.steps if s.name == IMPORT_STEP_NAME]
    assert step.parameters["source_file"] == REPLACED_NAME
    assert loaded.project.casting_model is not None
    assert loaded.files[loaded.project.casting_model.path] == model_path.read_bytes()


def test_an_explicit_project_name_saves(model_path: Path, tmp_path: Path) -> None:
    result = import_casting_model(model_path, "mm", registry=STL_ONLY, now=NOW)
    target = tmp_path / "named.mrcast"
    project = create_project_from_import(result, target, name="part", now=NOW)
    assert project.name == "part"
    loaded = load_project(target)
    assert loaded.project.name == "part"
    (step,) = [s for s in loaded.provenance.steps if s.name == IMPORT_STEP_NAME]
    assert step.parameters["source_file"] == REPLACED_NAME
