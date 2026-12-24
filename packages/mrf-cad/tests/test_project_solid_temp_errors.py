"""Errors of the temporary STEP file of a project solid never name that file (#1913)."""

from __future__ import annotations

import errno
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    StepError,
    StepVerificationError,
    add_cad_solid,
    read_cad_solid,
    shape_from_step_bytes,
    shape_to_step_bytes,
    step_io,
    step_read_process,
)

EDGE_M = 0.1  # edge of the test box; any positive length works
NAME = "cad/casting.step"


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


@pytest.fixture
def temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder for temporary files, empty."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _make() -> object:
    return add_cad_solid({}, NAME, _box())


def _read() -> object:
    return read_cad_solid({NAME: b"never parsed"}, NAME)


def _assert_no_temporary_path(message: str, temp_folder: Path) -> None:
    message = message.replace(repr(str(temp_folder)), "")  # the folder itself may be named
    assert str(temp_folder) not in message
    assert "solid.step" not in message
    assert ".tmp" not in message
    assert list(temp_folder.iterdir()) == []


@pytest.mark.parametrize(("action", "name"), [(_make, "casting.step"), (_read, NAME)])
def test_a_full_disk_names_the_solid_and_the_folder_for_temporary_files(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch, action: Callable[[], object], name: str
) -> None:
    def full(self: Path, data: bytes) -> int:
        with self.open("wb") as file:
            file.write(data[:5])
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))  # a write error names no file

    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(OSError, match=os.strerror(errno.ENOSPC)) as caught:
        action()
    monkeypatch.undo()

    message = str(caught.value)
    assert type(caught.value) is OSError
    assert caught.value.errno == errno.ENOSPC
    assert f"the STEP file '{name}' failed in the folder for temporary files: " in message
    assert caught.value.filename == str(temp_folder)
    _assert_no_temporary_path(message, temp_folder)


@pytest.mark.parametrize("action", [_make, _read])
def test_a_refused_temporary_folder_keeps_the_class_and_errno(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]
) -> None:
    def refuse(path: str, mode: int = 0o777) -> None:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)

    # On Windows ``mkdtemp`` retries a refused name in a folder it may write to, so replace it.
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *_, **__: refuse(str(temp_folder / "tmp1")))
    with pytest.raises(PermissionError, match="folder for temporary files") as caught:
        action()

    assert caught.value.errno == errno.EACCES
    assert os.strerror(errno.EACCES) in str(caught.value)
    _assert_no_temporary_path(str(caught.value), temp_folder)


def test_no_usable_folder_for_temporary_files_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def none_usable() -> str:
        raise FileNotFoundError(errno.ENOENT, "No usable temporary directory found in ['/x']")

    monkeypatch.setattr(tempfile, "gettempdir", none_usable)
    with pytest.raises(FileNotFoundError, match="No usable temporary directory") as caught:
        _make()

    assert caught.value.errno == errno.ENOENT
    assert "making the STEP file 'casting.step' failed" in str(caught.value)


@pytest.mark.parametrize("kind", [StepError, FileNotFoundError])
def test_a_failed_read_back_names_the_solid(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch, kind: type[Exception]
) -> None:
    def fail(path: str) -> TopoDS_Shape:
        raise kind(f"no STEP file: {path}")

    monkeypatch.setattr(step_io, "read_step", fail)
    expected = StepVerificationError if kind is StepError else kind
    with pytest.raises(expected, match="no STEP file") as caught:
        _make()

    assert type(caught.value) is expected
    assert "the STEP file 'casting.step'" in str(caught.value)
    assert "Errno None" not in str(caught.value)
    _assert_no_temporary_path(str(caught.value), temp_folder)


def test_a_folder_removed_during_the_write_is_not_named(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = step_io._check_target_path

    def remove_first(path: Path) -> None:
        path.parent.rmdir()
        check(path)

    monkeypatch.setattr(step_io, "_check_target_path", remove_first)
    with pytest.raises(FileNotFoundError, match="does not exist") as caught:
        _make()

    assert caught.value.errno == errno.ENOENT
    _assert_no_temporary_path(str(caught.value), temp_folder)


def test_bytes_without_a_name_are_called_a_step_file(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(self: Path, data: bytes) -> int:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(self))

    content = shape_to_step_bytes(_box())
    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(OSError, match="reading a STEP file failed") as caught:
        shape_from_step_bytes(content)
    _assert_no_temporary_path(str(caught.value), temp_folder)


def _fail_read(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    """Make every read of a STEP file by the reader process fail with ``error``."""

    def fail(*_: object, **__: object) -> object:
        raise error

    monkeypatch.setattr(step_read_process._StepReader, "read", fail)


@pytest.mark.parametrize("action", [_make, _read])
def test_an_error_that_is_not_of_the_disk_does_not_blame_the_folder(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]
) -> None:
    _fail_read(monkeypatch, OSError(errno.EMFILE, os.strerror(errno.EMFILE)))
    with pytest.raises(OSError, match=os.strerror(errno.EMFILE)) as caught:
        action()

    assert caught.value.errno == errno.EMFILE
    assert caught.value.filename is None
    assert "the STEP file" in str(caught.value)
    assert "folder for temporary files" not in str(caught.value)
    _assert_no_temporary_path(str(caught.value), temp_folder)


@pytest.mark.parametrize("action", [_make, _read])
def test_another_file_the_error_names_is_kept(
    temp_folder: Path, monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]
) -> None:
    _fail_read(monkeypatch, FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), "locked"))
    with pytest.raises(FileNotFoundError, match="the STEP file") as caught:
        action()

    assert caught.value.filename == "locked"
    assert "folder for temporary files" not in str(caught.value)
    _assert_no_temporary_path(str(caught.value), temp_folder)
