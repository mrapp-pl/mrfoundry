"""``path_checks`` tells a missing path from one that cannot be checked (issues #1826, #1847).

``Path.exists``, ``is_file`` and ``is_dir`` raise for the latter on Python 3.13 and return
``False`` on Python 3.14, so these tests use real paths where the system allows it and never
patch those methods.
"""

import errno
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.app.path_checks import path_exists, path_is_dir, path_is_file

_TOO_LONG_NAME = "x" * 300 + ".mrcast"
"""Longer than the 255 bytes the usual file systems allow for a name."""

_every_check = pytest.mark.parametrize("check", [path_exists, path_is_file, path_is_dir])

_posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows reports other errors")


def _stat_raises(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def stat(_path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        raise error

    monkeypatch.setattr(Path, "stat", stat)


def test_a_file_and_a_folder_exist(tmp_path: Path) -> None:
    file = tmp_path / "block.mrcast"
    file.write_bytes(b"")

    assert path_exists(file)
    assert path_is_file(file)
    assert not path_is_dir(file)
    assert path_exists(tmp_path)
    assert not path_is_file(tmp_path)
    assert path_is_dir(tmp_path)


@_every_check
def test_a_missing_file_and_a_path_below_a_file_do_not_exist(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    file = tmp_path / "block.mrcast"
    file.write_bytes(b"")

    assert not check(tmp_path / "missing.mrcast")
    assert not check(tmp_path / "missing" / "block.mrcast")
    assert not check(file / "below.mrcast")


@_every_check
def test_a_path_with_a_nul_character_does_not_exist(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    assert not check(tmp_path / "a\0b.mrcast")


@_posix_only
@_every_check
def test_a_link_without_a_target_and_a_link_loop_do_not_exist(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    dangling = tmp_path / "dangling.mrcast"
    dangling.symlink_to(tmp_path / "missing.mrcast")
    loop = tmp_path / "loop.mrcast"
    loop.symlink_to(loop)

    assert not check(dangling)
    assert not check(loop)


@_posix_only
@_every_check
def test_a_name_that_is_too_long_cannot_be_checked(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    with pytest.raises(OSError, match=_TOO_LONG_NAME) as caught:
        check(tmp_path / _TOO_LONG_NAME)

    assert caught.value.errno == errno.ENAMETOOLONG


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="Windows and the superuser do not follow chmod",
)
@_every_check
def test_a_file_in_a_folder_without_access_cannot_be_checked(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    folder = tmp_path / "closed"
    folder.mkdir()
    file = folder / "block.mrcast"
    file.write_bytes(b"")
    folder.chmod(0)
    try:
        with pytest.raises(PermissionError):
            check(file)
    finally:
        folder.chmod(0o700)


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO, errno.ETIMEDOUT])
@_every_check
def test_an_error_that_does_not_mean_missing_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: Callable[[Path], bool], code: int
) -> None:
    error = OSError(code, os.strerror(code))
    _stat_raises(monkeypatch, error)

    with pytest.raises(OSError, match=re.escape(os.strerror(code))) as caught:
        check(tmp_path)

    assert caught.value is error


@pytest.mark.parametrize(
    ("winerror", "missing"), [(21, True), (123, True), (1921, True), (5, False)]
)
@_every_check
def test_windows_errors_are_told_apart_by_winerror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check: Callable[[Path], bool],
    winerror: int,
    missing: bool,
) -> None:
    error = OSError(errno.EINVAL, "a Windows error")
    monkeypatch.setattr(error, "winerror", winerror, raising=False)
    _stat_raises(monkeypatch, error)

    if missing:
        assert not check(tmp_path)
    else:
        with pytest.raises(OSError, match="a Windows error"):
            check(tmp_path)


@_posix_only
def test_save_as_reports_an_open_file_that_cannot_be_checked(tmp_path: Path) -> None:
    from mrfoundry.app.background_jobs import save_project_as
    from mrfoundry.project import LoadedProject, Project, Provenance, load_project

    now = datetime(2026, 12, 22, tzinfo=UTC)
    held = LoadedProject(Project(name="block", created_at=now, modified_at=now), Provenance())
    target = tmp_path / "rescue.mrcast"

    saved = save_project_as(tmp_path / _TOO_LONG_NAME, target, held, lambda _stage: None)

    assert isinstance(saved.not_merged, OSError)
    assert saved.not_merged.errno == errno.ENAMETOOLONG
    assert load_project(target).project.name == "block"
