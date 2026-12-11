"""Tests for saving a ``.mrcast`` project through a symbolic link."""

import errno
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.project import CastingModelRef, Project, archive, load_project, save_project

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
FILES = {"input/a.stl": b"solid\nendsolid\n"}


def _project(name: str) -> Project:
    return Project(
        name=name,
        casting_model=CastingModelRef(path="input/a.stl", original_units="mm", scale_to_m=1.0e-3),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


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


def test_save_through_a_link_updates_the_target_and_keeps_the_link(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "p.mrcast"
    link = links / "p.mrcast"
    save_project(_project("Old"), target, FILES)
    _symlink(os.path.join("..", "real", "p.mrcast"), link)

    save_project(_project("New"), link, FILES)

    assert link.is_symlink()
    assert os.readlink(link) == os.path.join("..", "real", "p.mrcast")
    assert load_project(target).project.name == "New"
    assert load_project(link).project.name == "New"
    assert sorted(p.name for p in links.iterdir()) == ["p.mrcast"]
    assert sorted(p.name for p in real.iterdir()) == ["p.mrcast"]


def test_save_through_a_dangling_link_creates_the_target_and_keeps_the_link(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "missing.mrcast"
    link = links / "dangling.mrcast"
    _symlink(os.path.join("..", "real", "missing.mrcast"), link)

    save_project(_project("New"), link, FILES)

    assert link.is_symlink()
    assert target.is_file()
    assert not target.is_symlink()
    assert load_project(target).project.name == "New"
    assert sorted(p.name for p in links.iterdir()) == ["dangling.mrcast"]


def test_save_through_a_chain_of_links_updates_the_last_target(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    target = real / "p.mrcast"
    first = links / "first.mrcast"
    second = links / "second.mrcast"
    save_project(_project("Old"), target, FILES)
    _symlink(os.path.join("..", "real", "p.mrcast"), second)
    _symlink("second.mrcast", first)

    save_project(_project("New"), first, FILES)

    assert first.is_symlink()
    assert second.is_symlink()
    assert load_project(target).project.name == "New"


def test_temp_file_is_created_in_the_target_directory(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, links = dirs
    link = links / "p.mrcast"
    save_project(_project("Old"), real / "p.mrcast", FILES)
    _symlink(os.path.join("..", "real", "p.mrcast"), link)
    temp_dirs: list[Path] = []

    def recording_create_temp_file(directory: Path, **kwargs: str) -> tuple[int, str]:
        temp_dirs.append(Path(directory))
        return create_temp_file(directory, **kwargs)

    monkeypatch.setattr(archive, "create_temp_file", recording_create_temp_file)
    save_project(_project("New"), link, FILES)

    assert [d.resolve() for d in temp_dirs] == [real.resolve()]


def test_save_through_a_link_loop_raises_before_creating_a_temp_file(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, links = dirs
    first = links / "a.mrcast"
    _symlink("b.mrcast", first)
    _symlink("a.mrcast", links / "b.mrcast")

    def no_temp_file(*args: object, **kwargs: object) -> None:
        raise AssertionError("save_project created a temp file for a link loop")

    monkeypatch.setattr(archive, "create_temp_file", no_temp_file)
    with pytest.raises(OSError, match=re.escape(os.strerror(errno.ELOOP))) as excinfo:
        save_project(_project("New"), first, FILES)

    assert excinfo.value.errno == errno.ELOOP
    assert excinfo.value.filename == str(first)
    assert first.is_symlink()
    assert os.readlink(first) == "b.mrcast"


def test_save_through_a_link_to_a_directory_raises_is_a_directory_error_naming_the_link(
    dirs: tuple[Path, Path],
) -> None:
    real, links = dirs
    directory = real / "p.mrcast"
    directory.mkdir()
    link = links / "p.mrcast"
    _symlink(os.path.join("..", "real", "p.mrcast"), link)

    with pytest.raises(IsADirectoryError) as excinfo:
        save_project(_project("New"), link, FILES)

    assert excinfo.value.filename == str(link)
    assert link.is_symlink()
    assert list(directory.iterdir()) == []
