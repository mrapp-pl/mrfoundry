"""``write_step`` through a symbolic link writes the linked file and keeps the link (#863)."""

from __future__ import annotations

import errno
import os
import re
import sys
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import step_io, write_step
from mrfoundry.core.tempfiles import create_temp_file

EDGE_M = 0.1  # edge of the test box; any positive length works
STEP_MAGIC = b"ISO-10303-21;"  # first line of every STEP Part 21 file
OLD_CONTENT = b"old content\n"


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


def _symlink(target: str, link: Path) -> None:
    """Create ``link`` pointing to ``target``, or skip where symlinks are not permitted."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # Windows without developer mode
        pytest.skip(f"cannot create a symbolic link here: {exc}")


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    real = tmp_path / "real"
    links = tmp_path / "links"
    real.mkdir()
    links.mkdir()
    return real, links


def test_write_through_a_link_updates_the_target_and_keeps_the_link(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "part.step"
    target.write_bytes(OLD_CONTENT)
    link = links / "part.step"
    _symlink(os.path.join("..", "real", "part.step"), link)

    write_step(_box(), link)

    assert link.is_symlink()
    assert os.readlink(link) == os.path.join("..", "real", "part.step")
    assert target.read_bytes().startswith(STEP_MAGIC)
    assert sorted(p.name for p in links.iterdir()) == ["part.step"]
    assert sorted(p.name for p in real.iterdir()) == ["part.step"]


def test_write_through_a_dangling_link_creates_the_target_and_keeps_the_link(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "missing.step"
    link = links / "dangling.step"
    _symlink(os.path.join("..", "real", "missing.step"), link)

    write_step(_box(), link)

    assert link.is_symlink()
    assert target.is_file()
    assert not target.is_symlink()
    assert target.read_bytes().startswith(STEP_MAGIC)
    assert sorted(p.name for p in links.iterdir()) == ["dangling.step"]
    assert sorted(p.name for p in real.iterdir()) == ["missing.step"]


def test_write_through_a_chain_of_links_updates_the_last_target(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "part.step"
    target.write_bytes(OLD_CONTENT)
    first = links / "first.step"
    second = links / "second.step"
    _symlink(os.path.join("..", "real", "part.step"), second)
    _symlink("second.step", first)

    write_step(_box(), first)

    assert first.is_symlink()
    assert second.is_symlink()
    assert target.read_bytes().startswith(STEP_MAGIC)


def test_temp_file_is_created_in_the_target_directory(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, links = dirs
    (real / "part.step").write_bytes(OLD_CONTENT)
    link = links / "part.step"
    _symlink(os.path.join("..", "real", "part.step"), link)
    temp_dirs: list[Path] = []

    def recording_create_temp_file(directory: Path, **kwargs: str) -> tuple[int, str]:
        temp_dirs.append(Path(directory))
        return create_temp_file(directory, **kwargs)

    monkeypatch.setattr(step_io, "create_temp_file", recording_create_temp_file)
    write_step(_box(), link)

    assert [d.resolve() for d in temp_dirs] == [real.resolve()]


def test_write_through_a_link_loop_raises_before_creating_a_temp_file(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, links = dirs
    first = links / "a.step"
    _symlink("b.step", first)
    _symlink("a.step", links / "b.step")

    def no_temp_file(*args: object, **kwargs: object) -> None:
        raise AssertionError("write_step created a temp file for a link loop")

    monkeypatch.setattr(step_io, "create_temp_file", no_temp_file)
    with pytest.raises(OSError, match=re.escape(os.strerror(errno.ELOOP))) as excinfo:
        write_step(_box(), first)

    assert excinfo.value.errno == errno.ELOOP
    assert excinfo.value.filename == str(first)
    assert first.is_symlink()
    assert os.readlink(first) == "b.step"
    assert sorted(p.name for p in links.iterdir()) == ["a.step", "b.step"]


def test_write_through_a_link_to_a_directory_keeps_the_existing_error(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    directory = real / "part.step"
    directory.mkdir()
    link = links / "part.step"
    _symlink(os.path.join("..", "real", "part.step"), link)

    with pytest.raises(IsADirectoryError, match="the target is a directory") as excinfo:
        write_step(_box(), link)

    assert excinfo.value.filename == str(link)
    assert link.is_symlink()
    assert list(directory.iterdir()) == []


@pytest.mark.parametrize(
    ("link_target", "error", "message"),
    [
        (os.path.join("..", "nope", "part.step"), FileNotFoundError, "does not exist"),
        (os.path.join("..", "real", "file", "part.step"), NotADirectoryError, "not a directory"),
    ],
)
def test_a_dangling_link_into_a_missing_folder_is_rejected_by_name(
    dirs: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    link_target: str,
    error: type[OSError],
    message: str,
) -> None:
    real, links = dirs
    (real / "file").write_bytes(OLD_CONTENT)
    link = links / "part.step"
    _symlink(link_target, link)

    def no_temp_file(*args: object, **kwargs: object) -> None:
        raise AssertionError("write_step created a temp file for an unwritable link target")

    monkeypatch.setattr(step_io, "create_temp_file", no_temp_file)
    with pytest.raises(error, match=message) as excinfo:
        write_step(_box(), link)

    assert excinfo.value.filename == str(link)
    assert ".tmp" not in str(excinfo.value)
    assert link.is_symlink()
    assert (real / "file").read_bytes() == OLD_CONTENT


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
@pytest.mark.parametrize("through_link", [False, True])
def test_write_refuses_to_replace_a_file_that_is_not_regular(
    dirs: tuple[Path, Path], through_link: bool
) -> None:
    # Issue #2574. The pipe stands for a device, which a write must never replace.
    real, links = dirs
    pipe = real / "part.step"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)
    path = pipe
    if through_link:
        path = links / "part.step"
        _symlink(str(pipe), path)

    with pytest.raises(
        OSError, match=r"cannot write the STEP file: .*not a regular file"
    ) as caught:
        write_step(_box(), path)

    assert caught.value.errno == errno.EINVAL
    assert caught.value.filename == str(path)
    assert pipe.is_fifo()
    assert list(real.iterdir()) == [pipe]
