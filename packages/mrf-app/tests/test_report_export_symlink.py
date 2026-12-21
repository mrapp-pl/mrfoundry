"""Writing a report through a symbolic link writes the file it points to (#1411)."""

import errno
import os
import sys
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


def test_a_link_loop_raises_eloop_naming_the_output(dirs: tuple[Path, Path]) -> None:
    _, links = dirs
    first = links / "a.html"
    second = links / "b.html"
    _symlink("b.html", first)
    _symlink("a.html", second)

    with pytest.raises(OSError, match=os.strerror(errno.ELOOP)) as caught:
        write_report_bytes(first, b"new")

    assert caught.value.errno == errno.ELOOP
    assert caught.value.filename == str(first)
    assert first.is_symlink()
    assert second.is_symlink()
    assert sorted(p.name for p in links.iterdir()) == ["a.html", "b.html"]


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
    monkeypatch.setattr(report_export, "render_project_file", lambda _p, **_kw: "<html>new</html>")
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
