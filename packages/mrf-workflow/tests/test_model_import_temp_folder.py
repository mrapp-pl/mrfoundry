"""A folder for temporary files that fails is named as the cause (issue #1961)."""

import errno
import os
import pickle
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.workflow import (
    TemporaryFolderError,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
    model_import,
)

NOW = datetime(2026, 12, 23, 9, 30, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
MEMBER = "input/block.stl"
FAILED = f"reading the casting model '{MEMBER}' failed in the folder for temporary files: "


@pytest.fixture
def loaded(tmp_path: Path) -> LoadedProject:
    source = tmp_path / "block.stl"
    trimesh.creation.box(extents=[10.0, 10.0, 10.0]).export(source, file_type="stl")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    return load_project(tmp_path / "p.mrcast")


@pytest.fixture
def temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder for temporary files, empty."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _failure(loaded: LoadedProject) -> TemporaryFolderError:
    with pytest.raises(TemporaryFolderError) as caught:
        import_casting_model_from_project(loaded, STL_ONLY)
    error = caught.value
    assert isinstance(error.__cause__, OSError)
    assert not isinstance(error, (FileNotFoundError, PermissionError))
    assert "mrfoundry-model-" not in str(error)  # nothing in the folder is named
    return error


@pytest.mark.parametrize("names_the_file", [False, True])
def test_a_full_disk(
    loaded: LoadedProject, temp_folder: Path, monkeypatch: pytest.MonkeyPatch, names_the_file: bool
) -> None:
    def full(self: Path, data: bytes) -> int:
        with self.open("wb") as file:
            file.write(data[:5])
        named = (str(self),) if names_the_file else ()  # an error of ``write`` names no file
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), *named)

    monkeypatch.setattr(Path, "write_bytes", full)
    error = _failure(loaded)

    assert error.errno == errno.ENOSPC
    assert error.filename == str(temp_folder)
    assert FAILED + os.strerror(errno.ENOSPC) in str(error)
    assert list(temp_folder.iterdir()) == []


def test_no_usable_folder(loaded: LoadedProject, monkeypatch: pytest.MonkeyPatch) -> None:
    def none_usable() -> str:
        raise FileNotFoundError(errno.ENOENT, "No usable temporary directory found in ['/x']")

    monkeypatch.setattr(tempfile, "gettempdir", none_usable)
    error = _failure(loaded)

    assert error.errno == errno.ENOENT
    assert str(error).endswith(FAILED + "No usable temporary directory found in ['/x']")


@pytest.mark.parametrize("code", [errno.ENOENT, errno.EACCES, errno.EROFS])
def test_a_folder_that_refuses_a_new_directory(
    loaded: LoadedProject, temp_folder: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    def refuse(*_: object, **__: object) -> str:
        raise OSError(code, os.strerror(code), str(temp_folder / "mrfoundry-model-abc"))

    monkeypatch.setattr(tempfile, "mkdtemp", refuse)
    error = _failure(loaded)

    assert error.errno == code
    assert error.filename == str(temp_folder)
    assert FAILED + os.strerror(code) in str(error)


def test_a_temporary_file_that_disappears(
    loaded: LoadedProject, temp_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The error has only a text, without ``errno``, and the text holds the temporary path.
    check = model_import.require_casting_model_file

    def remove_first(path: Path) -> None:
        path.unlink()
        check(path)

    monkeypatch.setattr(model_import, "require_casting_model_file", remove_first)
    error = _failure(loaded)

    assert error.errno is None
    assert str(error) == f"{FAILED}casting model file not found: {MEMBER}: {str(temp_folder)!r}"


@pytest.mark.parametrize("named", [("library.py",), ()])
def test_an_error_of_another_file_is_not_blamed_on_the_folder(
    loaded: LoadedProject,
    temp_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    named: tuple[str, ...],
) -> None:
    # For example, too many files are open when the reader loads its library.
    cause = OSError(errno.EMFILE, os.strerror(errno.EMFILE), *named)

    def fail(*_: object) -> object:
        raise cause

    monkeypatch.setattr(StlReader, "read", fail)
    with pytest.raises(OSError, match=os.strerror(errno.EMFILE)) as caught:
        import_casting_model_from_project(loaded, STL_ONLY)

    assert caught.value is cause
    assert list(temp_folder.iterdir()) == []


def test_the_error_survives_pickling() -> None:
    # The app runs the analysis in another process, which sends its error back.
    error = TemporaryFolderError(errno.ENOSPC, "reason", "folder")
    copy = pickle.loads(pickle.dumps(error))

    assert type(copy) is TemporaryFolderError
    assert (copy.errno, copy.filename, str(copy)) == (error.errno, "folder", str(error))
