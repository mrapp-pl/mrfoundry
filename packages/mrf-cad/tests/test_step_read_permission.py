"""``read_step`` names a permission problem or a non-regular file, not a parse error (#1556).

The container that runs these tests in the cloud runs as root, which reads any file. The
permission tests therefore come in two kinds: one that denies the access through a patched
``Path.open`` or ``Path.stat`` (runs everywhere), and one with real file modes, skipped as
root and on Windows (where ``chmod`` cannot take away the read permission).
"""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.cad import StepError, StepReader, make_box_with_cylinder, read_step, write_step
from mrfoundry.cad import read_step_with_unit as _read_step_with_unit
from mrfoundry.geometry.model_readers import ModelImportError

READERS: list[Callable[[Path], object]] = [read_step, _read_step_with_unit]
READER_IDS = ["read_step", "read_step_with_unit"]


def _modes_restrict_this_user() -> bool:
    """Whether a file mode of 000 keeps this process from reading the file."""
    if sys.platform == "win32":
        return False
    return os.geteuid() != 0


_REAL_MODES = pytest.mark.skipif(
    not _modes_restrict_this_user(), reason="needs POSIX file modes and a user that is not root"
)


@pytest.fixture
def step_file(tmp_path: Path) -> Path:
    path = tmp_path / "box.step"
    write_step(make_box_with_cylinder(), path)
    return path


def _deny(monkeypatch: pytest.MonkeyPatch, method: str, denied: Path) -> None:
    """Make ``Path.<method>`` raise ``PermissionError`` for ``denied`` only."""
    original = getattr(Path, method)

    def patched(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == denied:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, patched)


def _assert_names_permission(error: PermissionError, path: Path) -> None:
    assert error.errno == errno.EACCES
    assert error.filename == str(path)
    assert "cannot read the STEP file" in str(error)
    assert "cannot parse" not in str(error)


@pytest.mark.parametrize("reader", READERS, ids=READER_IDS)
def test_a_file_that_cannot_be_opened_is_a_permission_error(
    step_file: Path, monkeypatch: pytest.MonkeyPatch, reader: Callable[[Path], object]
) -> None:
    _deny(monkeypatch, "open", step_file)

    with pytest.raises(PermissionError) as caught:
        reader(step_file)

    _assert_names_permission(caught.value, step_file)


@pytest.mark.parametrize("reader", READERS, ids=READER_IDS)
def test_a_path_that_cannot_be_checked_is_a_permission_error(
    step_file: Path, monkeypatch: pytest.MonkeyPatch, reader: Callable[[Path], object]
) -> None:
    _deny(monkeypatch, "stat", step_file)

    with pytest.raises(PermissionError) as caught:
        reader(step_file)

    _assert_names_permission(caught.value, step_file)


def test_the_permission_check_comes_before_the_reader_process(
    step_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.cad import step_io

    def no_reader() -> None:
        raise AssertionError("the reader process must not be asked for an unreadable file")

    monkeypatch.setattr(step_io, "_take_step_reader", no_reader)
    _deny(monkeypatch, "open", step_file)

    with pytest.raises(PermissionError):
        read_step(step_file)


@_REAL_MODES
@pytest.mark.parametrize("reader", READERS, ids=READER_IDS)
def test_a_file_without_read_permission_is_a_permission_error(
    step_file: Path, reader: Callable[[Path], object]
) -> None:
    step_file.chmod(0)
    try:
        with pytest.raises(PermissionError) as caught:
            reader(step_file)
    finally:
        step_file.chmod(0o600)

    _assert_names_permission(caught.value, step_file)


@_REAL_MODES
@pytest.mark.parametrize("reader", READERS, ids=READER_IDS)
def test_a_file_in_a_folder_without_search_permission_is_a_permission_error(
    tmp_path: Path, reader: Callable[[Path], object]
) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    path = folder / "in.step"
    write_step(make_box_with_cylinder(), path)
    folder.chmod(0)
    try:
        with pytest.raises(PermissionError) as caught:
            reader(path)
    finally:
        folder.chmod(0o700)

    _assert_names_permission(caught.value, path)


def _named_pipe(tmp_path: Path) -> Path:
    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipes need os.mkfifo (not on Windows)")
    path = tmp_path / "fifo.step"
    os.mkfifo(path)
    return path


@pytest.mark.parametrize("reader", READERS, ids=READER_IDS)
def test_a_named_pipe_is_reported_as_not_a_regular_file(
    tmp_path: Path, reader: Callable[[Path], object]
) -> None:
    # Opening a named pipe for reading would block; the check must not open it.
    path = _named_pipe(tmp_path)

    with pytest.raises(StepError, match="not a regular file") as caught:
        reader(path)

    assert str(path) in str(caught.value)
    assert "not found" not in str(caught.value)


@pytest.mark.skipif(
    sys.platform == "win32" or not Path("/dev/null").exists(), reason="needs a POSIX /dev/null"
)
def test_a_device_is_reported_as_not_a_regular_file() -> None:
    with pytest.raises(StepError, match=r"not a regular file.*: /dev/null$"):
        read_step("/dev/null")


def test_a_missing_file_is_still_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"^STEP file not found: "):
        read_step(tmp_path / "missing.step")


def test_a_path_through_a_file_is_not_found(step_file: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"^STEP file not found: "):
        read_step(step_file / "inner.step")


def test_a_readable_file_is_still_read(step_file: Path) -> None:
    assert not read_step(step_file).IsNull()


def test_the_step_reader_turns_a_permission_error_into_a_model_import_error(
    step_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deny(monkeypatch, "open", step_file)

    with pytest.raises(ModelImportError, match="cannot read the STEP file") as caught:
        StepReader().read(step_file, None)

    assert isinstance(caught.value.__cause__, PermissionError)


def test_the_step_reader_turns_an_unreadable_folder_into_a_model_import_error(
    step_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deny(monkeypatch, "stat", step_file)

    with pytest.raises(ModelImportError, match="cannot read the STEP file") as caught:
        StepReader().read(step_file, None)

    assert isinstance(caught.value.__cause__, PermissionError)


def test_the_step_reader_reports_a_named_pipe_as_not_a_regular_file(tmp_path: Path) -> None:
    path = _named_pipe(tmp_path)

    with pytest.raises(ModelImportError, match="not a regular file") as caught:
        StepReader().read(path, None)

    assert isinstance(caught.value.__cause__, StepError)
