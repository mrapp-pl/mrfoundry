"""The folder of the program while a child process starts (``current_folder``)."""

import os
import pickle
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.core import current_folder as module
from mrfoundry.core.current_folder import FolderForStart, absolute_path, current_folder


@pytest.fixture
def deleted_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current folder is one that was deleted."""
    if sys.platform == "win32":
        pytest.skip("Windows does not delete the current folder of a program")
    folder = tmp_path / "gone"
    folder.mkdir()
    monkeypatch.chdir(folder)
    folder.rmdir()


def _assert_in_the_deleted_folder() -> None:
    """The program is there, where a relative path names no file, and the lock is free."""
    with pytest.raises(FileNotFoundError):
        os.getcwd()
    assert not module._CURRENT_FOLDER_LOCK.locked()


def test_an_existing_folder_stays_the_current_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    before = os.getcwd()
    with FolderForStart():
        assert os.getcwd() == before
    assert current_folder() == os.getcwd() == before
    assert absolute_path(Path("part.mrcast")) == Path(before, "part.mrcast")


@pytest.mark.usefixtures("deleted_folder")
def test_the_program_has_a_folder_only_during_the_block() -> None:
    with FolderForStart():
        assert os.getcwd() == os.sep
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_the_program_goes_back_when_the_block_fails() -> None:
    with pytest.raises(OSError, match="no process"), FolderForStart():
        raise OSError("no process")
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_the_program_goes_back_when_the_object_is_pickled() -> None:
    with FolderForStart() as folder:
        data = pickle.dumps(folder)
        _assert_in_the_deleted_folder()
        with FolderForStart():  # the end of the outer block must not end this one
            folder.__exit__()
            assert os.getcwd() == os.sep
    _assert_in_the_deleted_folder()
    assert pickle.loads(data) is None


@pytest.mark.usefixtures("deleted_folder")
def test_the_object_can_be_used_again_in_another_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = FolderForStart()
    with folder:
        pass
    monkeypatch.chdir(tmp_path)
    with folder:
        pass
    assert os.path.samefile(os.getcwd(), tmp_path)


@pytest.mark.usefixtures("deleted_folder")
def test_the_lock_is_free_when_the_program_cannot_leave_the_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(module, "_FALLBACK_FOLDER", os.path.join(os.sep, "no such folder"))
    with pytest.raises(FileNotFoundError), FolderForStart():
        pytest.fail("the block must not run")
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_the_descriptor_of_the_deleted_folder_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":  # the fixture has skipped the test; this is for mypy
        return
    used: list[int] = []
    go_to = os.fchdir

    def recording_fchdir(descriptor: int) -> None:
        used.append(descriptor)
        go_to(descriptor)

    monkeypatch.setattr(os, "fchdir", recording_fchdir)
    with FolderForStart():
        pass
    assert len(used) == 1
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(used[0])


def _outcome(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except FileNotFoundError as error:
        return error


@pytest.mark.usefixtures("deleted_folder")
def test_the_folder_of_a_start_is_never_taken_for_the_current_one() -> None:
    folders: list[Any] = []
    paths: list[Any] = []
    threads = [
        threading.Thread(target=lambda: folders.append(current_folder())),
        threading.Thread(
            target=lambda: paths.append(_outcome(lambda: absolute_path(Path("part.mrcast"))))
        ),
    ]
    with FolderForStart():
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(0.2)
        assert folders == paths == []  # they wait
    for thread in threads:
        thread.join()
    assert folders == [None]
    assert isinstance(paths[0], FileNotFoundError)


def test_the_module_imports_only_the_standard_library() -> None:
    # Every child process loads it (#2793).
    assert module.__file__ is not None
    source = Path(module.__file__).read_text(encoding="utf-8")
    imported = set(re.findall(r"^\s*(?:from|import) (\w+)", source, flags=re.MULTILINE))
    assert imported <= sys.stdlib_module_names
