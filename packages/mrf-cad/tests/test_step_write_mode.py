"""``write_step`` over an existing file keeps its permission bits and owner (#1960)."""

from __future__ import annotations

import errno
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepVerificationError, step_io, write_step

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX owners and file modes only")

EDGE_M = 0.1  # edge of the test box; any positive length works
STEP_MAGIC = b"ISO-10303-21;"  # first line of every STEP Part 21 file
OLD_CONTENT = b"old content\n"


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture(autouse=True)
def umask_value(request: pytest.FixtureRequest) -> Iterator[int]:
    """Set the process umask (0o022, or the parameter) for one test and restore it after."""
    value: int = getattr(request, "param", 0o022)
    previous = os.umask(value)
    try:
        yield value
    finally:
        os.umask(previous)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    path = tmp_path / "part.step"
    path.write_bytes(OLD_CONTENT)
    return path


@pytest.mark.parametrize("umask_value", [0o022, 0o002], indirect=True, ids=oct)
@pytest.mark.parametrize("verify", [False, True], ids=["plain", "verify"])
@pytest.mark.parametrize("mode", [0o600, 0o660, 0o640, 0o444, 0o200], ids=oct)
def test_a_replaced_file_keeps_its_mode(target: Path, mode: int, verify: bool) -> None:
    # 0o200: its owner may not read it, but the read-back of ``verify`` still works.
    target.chmod(mode)

    write_step(_box(), target, verify=verify)

    assert _mode(target) == mode
    target.chmod(0o600)
    assert target.read_bytes().startswith(STEP_MAGIC)
    assert [p.name for p in target.parent.iterdir()] == [target.name]


@pytest.mark.parametrize("mode", [0o600, 0o660, 0o444], ids=oct)
def test_a_write_through_a_link_keeps_the_mode_of_the_linked_file(
    tmp_path: Path, target: Path, mode: int
) -> None:
    target.chmod(mode)
    link = tmp_path / "link.step"
    link.symlink_to(target)

    write_step(_box(), link)

    assert link.is_symlink()
    assert _mode(target) == mode
    target.chmod(0o600)
    assert target.read_bytes().startswith(STEP_MAGIC)


@pytest.mark.parametrize("umask_value", [0o022, 0o077], indirect=True, ids=oct)
def test_a_new_file_still_follows_the_umask(tmp_path: Path, umask_value: int) -> None:
    path = tmp_path / "new.step"
    write_step(_box(), path)
    assert _mode(path) == 0o666 & ~umask_value


def test_set_id_bits_are_not_copied(target: Path) -> None:
    target.chmod(0o640 | stat.S_ISUID)
    if _mode(target) != 0o640 | stat.S_ISUID:
        pytest.skip("the file system does not keep the set-user-ID bit")
    write_step(_box(), target)
    assert _mode(target) == 0o640


def test_root_keeps_the_owner_and_group(target: Path) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.chown exists
        return
    if os.geteuid() != 0:
        pytest.skip("needs root to set owners")
    os.chown(target, 65534, 65533)
    target.chmod(0o660)

    write_step(_box(), target)

    status = target.stat()
    assert (status.st_uid, status.st_gid) == (65534, 65533)
    assert _mode(target) == 0o660


def test_the_temporary_file_is_private_while_it_is_checked(
    target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target.chmod(0o600)
    modes: list[int] = []

    def record_and_fail(shape: TopoDS_Shape, path: str) -> None:
        modes.append(_mode(Path(path)))
        raise StepVerificationError("stop")

    monkeypatch.setattr(step_io, "verify_step_file", record_and_fail)
    with pytest.raises(StepVerificationError):
        write_step(_box(), target, verify=True)

    assert modes == [0o600]
    assert target.read_bytes() == OLD_CONTENT
    assert _mode(target) == 0o600


def test_a_mode_set_during_the_export_is_kept(
    target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target.chmod(0o644)

    def make_target_private(shape: TopoDS_Shape, path: str) -> None:
        target.chmod(0o600)

    monkeypatch.setattr(step_io, "verify_step_file", make_target_private)
    write_step(_box(), target, verify=True)

    assert _mode(target) == 0o600
    assert target.read_bytes().startswith(STEP_MAGIC)


def test_an_error_from_setting_the_mode_names_the_target(
    target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(fd: int, mode: int) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "fchmod", fail)
    with pytest.raises(OSError, match="cannot write the STEP file") as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.EIO
    assert caught.value.filename == str(target)
    assert target.read_bytes() == OLD_CONTENT
    assert [p.name for p in target.parent.iterdir()] == [target.name]
