"""A failed ``write_step`` names the caller's path and the reason of the system (#1873).

The file is synced before it is moved into place (#2019).
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepError, StepVerificationError, step_io, write_step
from mrfoundry.project.archive import keep_owner_and_mode

EDGE_M = 0.1  # edge of the test box; any positive length works


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """An existing file that a failed write must leave as it is."""
    path = tmp_path / "part.step"
    path.write_bytes(b"keep me")
    return path


def _assert_untouched(target: Path) -> None:
    assert target.read_bytes() == b"keep me"
    assert [p.name for p in target.parent.iterdir()] == [target.name]


# The limit on the size of a file makes the real write fail, whoever does it (OCCT or Python),
# without a full file system. Python ignores SIGXFSZ, so the write returns EFBIG.
_LIMITED_WRITE = """
import resource, sys
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from mrfoundry.cad import write_step
resource.setrlimit(resource.RLIMIT_FSIZE, (1000, 1000))
try:
    write_step(BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape(), sys.argv[1])
except Exception as error:
    print(error)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no limit on the file size")
def test_a_write_the_system_stops_names_the_target_and_the_reason(target: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _LIMITED_WRITE, str(target)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert str(target) in result.stdout
    assert os.strerror(errno.EFBIG) in result.stdout
    assert ".tmp" not in result.stdout
    _assert_untouched(target)


def test_a_full_disk_is_named_as_the_reason(target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(self: Path, data: bytes) -> int:
        with self.open("wb") as file:
            file.write(data[:100])
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))  # a write error names no file

    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(OSError, match="cannot write the STEP file") as caught:
        write_step(_box(), target)
    monkeypatch.undo()

    assert caught.value.errno == errno.ENOSPC
    assert caught.value.filename == str(target)
    assert os.strerror(errno.ENOSPC) in str(caught.value)
    assert ".tmp" not in str(caught.value)
    _assert_untouched(target)


@pytest.mark.parametrize("step", ["create", "replace"])
def test_a_refused_temporary_file_is_not_named(
    target: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def refuse_create(directory: Path, prefix: str, suffix: str) -> tuple[int, str]:
        name = str(directory / f"{prefix}0{suffix}")
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), name)

    def refuse_replace(source: str, destination: Path) -> None:
        raise PermissionError(
            errno.EACCES, os.strerror(errno.EACCES), source, None, str(destination)
        )

    if step == "create":
        # Reported before OCCT translates the shape, which can take seconds.
        monkeypatch.setattr(step_io, "STEPControl_Writer", None)
        monkeypatch.setattr(step_io, "create_temp_file", refuse_create)
    else:
        monkeypatch.setattr(os, "replace", refuse_replace)
    with pytest.raises(PermissionError) as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.EACCES
    assert caught.value.filename == str(target)
    assert os.strerror(errno.EACCES) in str(caught.value)
    assert ".tmp" not in str(caught.value)
    _assert_untouched(target)


@pytest.mark.parametrize("kind", [StepError, FileNotFoundError])
def test_a_failed_read_back_names_the_target(
    target: Path, monkeypatch: pytest.MonkeyPatch, kind: type[Exception]
) -> None:
    def fail(path: str) -> TopoDS_Shape:
        raise kind(f"no STEP file: {path}")

    monkeypatch.setattr(step_io, "read_step", fail)
    expected = StepVerificationError if kind is StepError else kind
    with pytest.raises(expected) as caught:
        write_step(_box(), target, verify=True)

    assert f"no STEP file: {target}" in str(caught.value)
    assert "Errno None" not in str(caught.value)
    assert ".tmp" not in str(caught.value)
    _assert_untouched(target)


@pytest.mark.parametrize("exists", [False, True])
def test_the_temporary_file_is_synced_before_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exists: bool
) -> None:
    target = tmp_path / "part.step"
    if exists:
        target.write_bytes(b"old")
    calls: list[tuple[str, int, int]] = []
    real_fsync = os.fsync
    real_replace = os.replace

    def recording_keep_mode(fd: int, existing: os.stat_result) -> None:
        info = os.fstat(fd)
        calls.append(("mode", info.st_ino, info.st_size))
        keep_owner_and_mode(fd, existing)

    def recording_fsync(fd: int) -> None:
        os.write(fd, b"")  # fails on a read-only descriptor, which Windows cannot sync
        info = os.fstat(fd)
        # The size shows that the whole content was written before the sync.
        calls.append(("fsync", info.st_ino, info.st_size))
        real_fsync(fd)

    def recording_replace(source: str, destination: Path) -> None:
        info = os.stat(source)
        calls.append(("replace", info.st_ino, info.st_size))
        real_replace(source, destination)

    monkeypatch.setattr(step_io, "keep_owner_and_mode", recording_keep_mode)
    monkeypatch.setattr(os, "fsync", recording_fsync)
    monkeypatch.setattr(os, "replace", recording_replace)
    write_step(_box(), target)

    # The final mode is set before the sync, so the sync covers it too. Windows copies no mode.
    keeps_mode = exists and sys.platform != "win32"
    expected = ["mode", "fsync", "replace"] if keeps_mode else ["fsync", "replace"]
    assert [name for name, _inode, _size in calls] == expected
    (_, synced_inode, synced_size), (_, moved_inode, _) = calls[-2:]
    assert synced_inode == moved_inode
    assert synced_size == target.stat().st_size > 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no umask for reading")
def test_a_umask_without_owner_read_does_not_stop_the_write(tmp_path: Path) -> None:
    # Root may read any file, so this can only fail for an ordinary user (as on CI).
    target = tmp_path / "part.step"
    old_umask = os.umask(0o477)
    try:
        write_step(_box(), target)
    finally:
        os.umask(old_umask)
    assert target.stat().st_mode & 0o777 == 0o200
    assert target.stat().st_size > 0


def test_a_failed_sync_names_the_target_and_keeps_the_old_file(
    target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_fsync(_fd: int) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))  # a sync error names no file

    def forbidden_replace(_source: object, _destination: object) -> None:
        raise AssertionError("os.replace must not run after a failed fsync")

    monkeypatch.setattr(os, "fsync", broken_fsync)
    monkeypatch.setattr(os, "replace", forbidden_replace)
    with pytest.raises(OSError, match="cannot write the STEP file") as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.EIO
    assert caught.value.filename == str(target)
    assert os.strerror(errno.EIO) in str(caught.value)
    assert ".tmp" not in str(caught.value)
    _assert_untouched(target)
