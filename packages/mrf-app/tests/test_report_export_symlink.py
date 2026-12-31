"""Writing a report through a symbolic link writes the file it points to (#1411).

Also: a replaced report keeps its mode and owner, through a link and for a plain path (#1624).
"""

import errno
import os
import re
import stat
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from mrfoundry.app import report_export
from mrfoundry.app.report_export import (
    OutputIsProjectFileError,
    check_report_arguments,
    write_project_report,
    write_report_bytes,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="symbolic links need extra rights on Windows"
)


def _symlink(target: str, link: Path) -> None:
    """Create ``link`` pointing to ``target``, or skip where symlinks are not permitted."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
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
    target = real / "report.html"
    target.write_bytes(b"old")
    link = links / "report.html"
    _symlink(os.path.join("..", "real", "report.html"), link)

    write_report_bytes(link, b"new")

    assert link.is_symlink()
    assert os.readlink(link) == os.path.join("..", "real", "report.html")
    assert target.read_bytes() == b"new"
    assert link.read_bytes() == b"new"
    assert sorted(p.name for p in links.iterdir()) == ["report.html"]
    assert sorted(p.name for p in real.iterdir()) == ["report.html"]


def test_write_through_a_chain_of_links_updates_the_last_target(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "report.html"
    target.write_bytes(b"old")
    middle = links / "middle.html"
    link = links / "report.html"
    _symlink(str(target), middle)
    _symlink("middle.html", link)

    write_report_bytes(link, b"new")

    assert link.is_symlink()
    assert middle.is_symlink()
    assert target.read_bytes() == b"new"


def test_write_through_a_dangling_link_creates_its_target(dirs: tuple[Path, Path]) -> None:
    real, links = dirs
    target = real / "report.html"
    link = links / "report.html"
    _symlink(str(target), link)

    write_report_bytes(link, b"new")

    assert link.is_symlink()
    assert target.read_bytes() == b"new"
    assert sorted(p.name for p in real.iterdir()) == ["report.html"]


def test_a_dangling_link_into_a_missing_folder_names_the_output(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, links = dirs
    missing = real / "missing"
    link = links / "report.html"
    _symlink(str(missing / "report.html"), link)

    def no_temp_file(*args: object, **kwargs: object) -> None:
        raise AssertionError("write_report_bytes created a temp file for an unusable folder")

    monkeypatch.setattr(report_export, "create_temp_file", no_temp_file)

    with pytest.raises(FileNotFoundError) as caught:
        write_report_bytes(link, b"new")

    message = str(caught.value)
    assert caught.value.filename == str(link)
    assert repr(str(missing)) in message
    assert "link target" in message
    assert "does not exist" in message
    assert ".tmp" not in message
    assert link.is_symlink()
    assert sorted(p.name for p in real.iterdir()) == []


@pytest.mark.parametrize("leads_into_loop", [False, True], ids=["in-loop", "into-loop"])
def test_a_link_loop_raises_eloop_naming_the_output(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, leads_into_loop: bool
) -> None:
    _, links = dirs
    _symlink("b.html", links / "a.html")
    _symlink("a.html", links / "b.html")
    output = links / "a.html"
    if leads_into_loop:
        # Only an output outside the loop differs from the path ``realpath`` stops at, so
        # only this case shows that the error names the output, not a link in the loop.
        output = links / "report.html"
        _symlink("a.html", output)
    before = {p.name: os.readlink(p) for p in links.iterdir()}

    def no_temp_file(*args: object, **kwargs: object) -> None:
        raise AssertionError("write_report_bytes created a temp file for a link loop")

    monkeypatch.setattr(report_export, "create_temp_file", no_temp_file)

    with pytest.raises(OSError, match=re.escape(os.strerror(errno.ELOOP))) as caught:
        write_report_bytes(output, b"new")

    assert caught.value.errno == errno.ELOOP
    assert caught.value.filename == str(output)
    assert {p.name: os.readlink(p) for p in links.iterdir()} == before


def test_a_folder_that_is_a_link_loop_is_said_to_be_unusable(dirs: tuple[Path, Path]) -> None:
    _, links = dirs
    folder = links / "loop"
    _symlink("loop", folder)
    output = folder / "report.html"

    with pytest.raises(OSError, match="cannot be used") as caught:
        write_report_bytes(output, b"new")

    assert caught.value.errno == errno.ELOOP
    assert caught.value.filename == str(output)
    assert caught.value.strerror == (
        "cannot write the report: its folder "
        f"{str(folder)!r} cannot be used: {os.strerror(errno.ELOOP)}"
    )


def test_a_link_to_the_project_file_is_still_refused(dirs: tuple[Path, Path]) -> None:
    real, links = dirs
    project = real / "p.mrcast"
    project.write_bytes(b"project")
    link = links / "report.html"
    _symlink(str(project), link)

    with pytest.raises(OutputIsProjectFileError):
        check_report_arguments(project, link, overwrite=True)

    assert project.read_bytes() == b"project"
    assert link.is_symlink()


def test_write_project_report_through_a_link_updates_the_target(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, links = dirs
    monkeypatch.setattr(report_export, "read_project_once", lambda _p: (None, ""))
    monkeypatch.setattr(
        report_export, "render_loaded_report_html", lambda *_a, **_k: "<html>new</html>"
    )
    project = real / "p.mrcast"
    project.write_bytes(b"project")
    target = real / "report.html"
    target.write_bytes(b"old")
    link = links / "report.html"
    _symlink(str(target), link)

    write_project_report(project, link, overwrite=True)

    assert link.is_symlink()
    assert target.read_bytes() == b"<html>new</html>"
    assert project.read_bytes() == b"project"


def _no_temp_file(*args: object, **kwargs: object) -> None:
    raise AssertionError("write_report_bytes created a temp file for a folder target")


def test_a_link_to_a_folder_raises_is_a_directory_naming_the_output(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, links = dirs
    folder = real / "folder"
    folder.mkdir()
    link = links / "report.html"
    _symlink(str(folder), link)
    monkeypatch.setattr(report_export, "create_temp_file", _no_temp_file)

    with pytest.raises(IsADirectoryError) as caught:
        write_report_bytes(link, b"new")

    message = str(caught.value)
    assert caught.value.errno == errno.EISDIR
    assert caught.value.filename == str(link)
    assert "link target" in message
    assert repr(str(folder)) in message
    assert "is a folder" in message
    assert ".tmp" not in message
    assert link.is_symlink()
    assert sorted(p.name for p in links.iterdir()) == ["report.html"]
    assert sorted(p.name for p in real.iterdir()) == ["folder"]
    assert list(folder.iterdir()) == []


def test_a_plain_folder_output_raises_is_a_directory_naming_the_output(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, _ = dirs
    folder = real / "report.html"
    folder.mkdir()
    monkeypatch.setattr(report_export, "create_temp_file", _no_temp_file)

    with pytest.raises(IsADirectoryError) as caught:
        write_report_bytes(folder, b"new")

    message = str(caught.value)
    assert caught.value.errno == errno.EISDIR
    assert caught.value.filename == str(folder)
    assert "is a folder" in message
    assert ".tmp" not in message
    assert sorted(p.name for p in real.iterdir()) == ["report.html"]
    assert list(folder.iterdir()) == []


@pytest.fixture
def umask_022() -> Iterator[None]:
    """Set the process umask to ``0o022`` for one test and restore it after."""
    previous = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(previous)


def _output(dirs: tuple[Path, Path], target: Path, through_link: bool) -> Path:
    """Return ``target``, or a new symbolic link to it when ``through_link`` is true."""
    if not through_link:
        return target
    link = dirs[1] / "report.html"
    _symlink(str(target), link)
    return link


@pytest.mark.usefixtures("umask_022")
@pytest.mark.parametrize("through_link", [False, True], ids=["plain", "symlink"])
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o664, 0o444], ids=oct)
def test_a_replaced_report_keeps_its_mode(
    dirs: tuple[Path, Path], through_link: bool, mode: int
) -> None:
    target = dirs[0] / "report.html"
    target.write_bytes(b"old")
    target.chmod(mode)
    output = _output(dirs, target, through_link)

    write_report_bytes(output, b"new")

    assert stat.S_IMODE(target.stat().st_mode) == mode
    assert target.read_bytes() == b"new"
    assert output.is_symlink() == through_link
    assert [p.name for p in dirs[0].iterdir()] == ["report.html"]


@pytest.mark.usefixtures("umask_022")
@pytest.mark.parametrize("through_link", [False, True], ids=["plain", "symlink"])
def test_a_new_report_follows_the_umask(dirs: tuple[Path, Path], through_link: bool) -> None:
    target = dirs[0] / "report.html"

    write_report_bytes(_output(dirs, target, through_link), b"new")

    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@pytest.mark.parametrize("through_link", [False, True], ids=["plain", "symlink"])
def test_a_report_replaced_by_root_keeps_its_owner_and_group(
    dirs: tuple[Path, Path], through_link: bool
) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.chown exists
        return
    if os.geteuid() != 0:
        pytest.skip("needs root to set owners")
    target = dirs[0] / "report.html"
    target.write_bytes(b"old")
    os.chown(target, 65534, 65533)
    target.chmod(0o600)

    write_report_bytes(_output(dirs, target, through_link), b"new")

    status = target.stat()
    assert (status.st_uid, status.st_gid) == (65534, 65533)
    assert stat.S_IMODE(status.st_mode) == 0o600
    assert target.read_bytes() == b"new"


def test_a_link_into_a_folder_that_takes_no_new_file_names_the_output(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, _ = dirs
    link = _output(dirs, real / "report.html", True)

    def refused(directory: Path, prefix: str, suffix: str) -> None:
        name = str(directory / f"{prefix}0123456789abcdef{suffix}")
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), name)

    monkeypatch.setattr(report_export, "create_temp_file", refused)
    with pytest.raises(PermissionError) as caught:
        write_report_bytes(link, b"new")

    message = str(caught.value)
    assert caught.value.errno == errno.EACCES
    assert caught.value.filename == str(link)
    assert f"the folder of its link target {str(real)!r}" in message
    assert ".tmp" not in message


@pytest.mark.parametrize("through_link", [False, True], ids=["plain", "symlink"])
@pytest.mark.parametrize("folder_mode", [0o555, 0o600], ids=["no-write", "no-search"])
def test_a_folder_without_permission_names_the_output(
    dirs: tuple[Path, Path], through_link: bool, folder_mode: int
) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.geteuid exists
        return
    if os.geteuid() == 0:
        pytest.skip("root may write to any folder")
    real = dirs[0]
    target = real / "report.html"
    target.write_bytes(b"old")
    output = _output(dirs, target, through_link)
    real.chmod(folder_mode)
    try:
        with pytest.raises(PermissionError) as caught:
            write_report_bytes(output, b"new")
    finally:
        real.chmod(0o755)

    message = str(caught.value)
    assert caught.value.errno == errno.EACCES
    assert caught.value.filename == str(output)
    assert repr(str(real)) in message
    assert ".tmp" not in message
    assert [p.name for p in real.iterdir()] == ["report.html"]
    assert target.read_bytes() == b"old"
