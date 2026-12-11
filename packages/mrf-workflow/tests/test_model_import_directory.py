"""A directory as the model or the project target is reported as a directory (#796)."""

from __future__ import annotations

import errno
import os
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.workflow import ImportResult, create_project_from_import, import_casting_model

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
EXTENT_MM = (20.0, 10.0, 5.0)  # any small block works


def _link_to_directory(tmp_path: Path, name: str) -> Path:
    target = tmp_path / "folder"
    target.mkdir()
    link = tmp_path / name
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as error:  # for example Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link: {error}")
    return link


def _imported(tmp_path: Path) -> ImportResult:
    path = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=EXTENT_MM)
    vertices = np.asarray(block.vertices) + np.asarray(EXTENT_MM) / 2
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return import_casting_model(path, "mm", registry=STL_ONLY, now=NOW)


def _assert_names(error: IsADirectoryError, path: Path) -> None:
    assert error.errno == errno.EISDIR
    assert error.filename == str(path)
    # str() of an OSError shows the filename as its repr (doubled backslashes on Windows).
    assert repr(str(path)) in str(error)
    assert error.strerror is not None
    assert "directory" in error.strerror


def test_a_directory_model_is_reported_as_a_directory(tmp_path: Path) -> None:
    directory = tmp_path / "m.stl"
    directory.mkdir()

    with pytest.raises(IsADirectoryError) as caught:
        import_casting_model(directory, "mm", registry=STL_ONLY, now=NOW)

    _assert_names(caught.value, directory)


def test_a_link_to_a_directory_model_is_reported_as_a_directory(tmp_path: Path) -> None:
    link = _link_to_directory(tmp_path, "m.stl")

    with pytest.raises(IsADirectoryError) as caught:
        import_casting_model(link, "mm", registry=STL_ONLY, now=NOW)

    _assert_names(caught.value, link)


def test_a_missing_model_is_still_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        import_casting_model(tmp_path / "missing.stl", "mm", registry=STL_ONLY, now=NOW)


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_directory_project_target_is_reported_as_a_directory(
    tmp_path: Path, overwrite: bool
) -> None:
    result = _imported(tmp_path)
    target = tmp_path / "p.mrcast"
    target.mkdir()
    # The target is checked before the model file is read again: without the model file,
    # only that check can raise IsADirectoryError.
    result.source_path.unlink()

    with pytest.raises(IsADirectoryError) as caught:
        create_project_from_import(result, target, now=NOW, overwrite=overwrite)

    _assert_names(caught.value, target)
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_link_to_a_directory_project_target_is_reported_as_a_directory(
    tmp_path: Path, overwrite: bool
) -> None:
    result = _imported(tmp_path)
    link = _link_to_directory(tmp_path, "p.mrcast")
    result.source_path.unlink()

    with pytest.raises(IsADirectoryError) as caught:
        create_project_from_import(result, link, now=NOW, overwrite=overwrite)

    _assert_names(caught.value, link)


def test_an_existing_project_file_still_needs_overwrite(tmp_path: Path) -> None:
    result = _imported(tmp_path)
    target = tmp_path / "p.mrcast"
    create_project_from_import(result, target, now=NOW)

    with pytest.raises(FileExistsError):
        create_project_from_import(result, target, now=NOW)
