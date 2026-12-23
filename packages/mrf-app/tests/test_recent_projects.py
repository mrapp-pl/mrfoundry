"""File > Open recent lists the recently opened and saved projects (BN14b).

The list logic (:mod:`mrfoundry.app.recent_projects`) is tested on a temporary ``QSettings``
INI file; the menu on a ``MainWindow`` with such a file. The STL models are generated in
``tmp_path``; no CAD files are committed. The file dialogs and questions are monkeypatched.
"""

import errno
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)


def _settings(path: Path) -> "QSettings":
    from PySide6.QtCore import QSettings

    return QSettings(str(path), QSettings.Format.IniFormat)


def _project_file(path: Path) -> Path:
    """An existing file to list; the list logic does not read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path.resolve()


# -- the list logic ----------------------------------------------------------------------


def test_an_empty_or_missing_list_reads_as_empty(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import load_recent_projects

    assert load_recent_projects(_settings(tmp_path / "settings.ini")) == []


def test_added_projects_are_listed_newest_first(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    settings = _settings(tmp_path / "settings.ini")
    first, second = _project_file(tmp_path / "a.mrcast"), _project_file(tmp_path / "b.mrcast")

    assert add_recent_project(settings, first) == [first]
    assert add_recent_project(settings, second) == [second, first]
    assert load_recent_projects(settings) == [second, first]


def test_a_project_added_again_moves_to_the_top_and_is_listed_once(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    settings = _settings(tmp_path / "settings.ini")
    first, second = _project_file(tmp_path / "a.mrcast"), _project_file(tmp_path / "b.mrcast")
    add_recent_project(settings, first)
    add_recent_project(settings, second)

    # The same file under another spelling of its path.
    add_recent_project(settings, tmp_path / "sub" / ".." / "a.mrcast")

    assert load_recent_projects(settings) == [first, second]


def test_a_relative_path_is_stored_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    project = _project_file(tmp_path / "a.mrcast")
    monkeypatch.chdir(tmp_path)
    settings = _settings(tmp_path / "settings.ini")

    add_recent_project(settings, Path("a.mrcast"))

    assert load_recent_projects(settings) == [project]


def test_the_list_keeps_at_most_the_limit_dropping_the_oldest(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        MAX_RECENT_PROJECTS,
        add_recent_project,
        load_recent_projects,
    )

    settings = _settings(tmp_path / "settings.ini")
    projects = [
        _project_file(tmp_path / f"p{index}.mrcast") for index in range(MAX_RECENT_PROJECTS + 2)
    ]
    for project in projects:
        add_recent_project(settings, project)

    listed = load_recent_projects(settings)
    assert len(listed) == MAX_RECENT_PROJECTS
    assert listed == projects[::-1][:MAX_RECENT_PROJECTS]


def test_the_docs_state_the_limit() -> None:
    from mrfoundry.app.recent_projects import MAX_RECENT_PROJECTS

    docs = Path(__file__).resolve().parents[3] / "docs" / "desktop-app.md"
    assert f"lists the last {MAX_RECENT_PROJECTS} projects" in docs.read_text(encoding="utf-8")


def test_reading_the_list_does_not_resolve_the_stored_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    settings = _settings(tmp_path / "settings.ini")
    project = _project_file(tmp_path / "a.mrcast")
    add_recent_project(settings, project)

    # A stored project on an unreachable network drive must not stall the window.
    def stalled(_path: Path, *_args: object, **_kwargs: object) -> Path:
        raise AssertionError("the stored path was resolved")

    monkeypatch.setattr(Path, "resolve", stalled)
    assert load_recent_projects(settings) == [project]


def test_remove_and_clear(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        add_recent_project,
        clear_recent_projects,
        load_recent_projects,
        remove_recent_project,
    )

    settings = _settings(tmp_path / "settings.ini")
    first, second = _project_file(tmp_path / "a.mrcast"), _project_file(tmp_path / "b.mrcast")
    add_recent_project(settings, first)
    add_recent_project(settings, second)

    assert remove_recent_project(settings, tmp_path / "." / "b.mrcast") == [first]
    assert load_recent_projects(settings) == [first]
    clear_recent_projects(settings)
    assert load_recent_projects(settings) == []


def test_a_missing_project_whose_folder_became_a_symlink_can_be_removed(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        add_recent_project,
        load_recent_projects,
        remove_recent_project,
    )

    path = tmp_path / "settings.ini"
    settings = _settings(path)
    root = tmp_path.resolve()
    project = _project_file(root / "old" / "p.mrcast")
    other = _project_file(root / "other.mrcast")
    add_recent_project(settings, other)
    add_recent_project(settings, project)

    # The folder was moved and a link keeps the old name; the project itself is gone.
    shutil.rmtree(root / "old")
    (root / "new").mkdir()
    try:
        (root / "old").symlink_to(root / "new", target_is_directory=True)
    except OSError as error:  # Windows without the right to create symlinks
        pytest.skip(f"cannot create a symlink: {error}")

    entry = load_recent_projects(settings)[0]
    assert entry == project
    assert not entry.exists()
    assert entry.resolve() != entry
    assert remove_recent_project(settings, entry) == [other]
    assert load_recent_projects(_settings(path)) == [other]


def test_a_stored_entry_with_dot_dot_can_be_removed(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        RECENT_PROJECTS_SETTINGS_KEY,
        load_recent_projects,
        remove_recent_project,
    )

    # A hand-edited (or older) entry is not resolved when the list is read.
    root = tmp_path.resolve()
    (root / "sub").mkdir()
    gone = root / "sub" / ".." / "gone.mrcast"
    other = _project_file(root / "other.mrcast")
    path = tmp_path / "settings.ini"
    settings = _settings(path)
    settings.setValue(RECENT_PROJECTS_SETTINGS_KEY, [str(gone), str(other)])
    settings.sync()

    settings = _settings(path)
    entry = load_recent_projects(settings)[0]
    assert entry == gone
    assert not entry.exists()
    assert remove_recent_project(settings, entry) == [other]
    assert load_recent_projects(_settings(path)) == [other]


def test_the_list_persists_in_the_settings_file(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    path = tmp_path / "settings.ini"
    first, second = _project_file(tmp_path / "a.mrcast"), _project_file(tmp_path / "b.mrcast")
    add_recent_project(_settings(path), first)
    # One entry: an INI file reads a list of one string back as that string.
    assert load_recent_projects(_settings(path)) == [first]
    add_recent_project(_settings(path), second)
    assert load_recent_projects(_settings(path)) == [second, first]


@pytest.mark.parametrize(
    "stored",
    [
        42,
        "",
        {"a": 1},
        [1, 2.5, None, ""],
    ],
    ids=["number", "empty-text", "mapping", "no-path-entries"],
)
def test_a_corrupt_stored_value_reads_as_empty(tmp_path: Path, stored: object) -> None:
    from mrfoundry.app.recent_projects import (
        RECENT_PROJECTS_SETTINGS_KEY,
        add_recent_project,
        load_recent_projects,
    )

    settings = _settings(tmp_path / "settings.ini")
    settings.setValue(RECENT_PROJECTS_SETTINGS_KEY, stored)
    settings.sync()

    assert load_recent_projects(_settings(tmp_path / "settings.ini")) == []
    project = _project_file(tmp_path / "a.mrcast")
    assert add_recent_project(settings, project) == [project]


def test_a_corrupt_settings_file_entry_reads_as_empty(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import load_recent_projects

    path = tmp_path / "settings.ini"
    path.write_text("[files]\nrecent_projects=@Variant(\\0\\0\\0\\x7f\\0garbage)\n")

    assert load_recent_projects(_settings(path)) == []


def test_valid_entries_of_a_partly_corrupt_list_are_kept(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        RECENT_PROJECTS_SETTINGS_KEY,
        load_recent_projects,
    )

    settings = _settings(tmp_path / "settings.ini")
    project = _project_file(tmp_path / "a.mrcast")
    settings.setValue(RECENT_PROJECTS_SETTINGS_KEY, [str(project), "  ", str(project)])

    assert load_recent_projects(settings) == [project]


def test_an_entry_with_a_nul_character_can_be_loaded_added_and_removed(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import (
        RECENT_PROJECTS_SETTINGS_KEY,
        add_recent_project,
        load_recent_projects,
        remove_recent_project,
    )

    # A hand-edited settings file can hold a path that no file system accepts. On POSIX
    # resolving it raises ValueError; on Windows it falls back to the absolute path.
    nul_entry = tmp_path.resolve() / "a\x00b.mrcast"
    path = tmp_path / "settings.ini"
    project = _project_file(tmp_path / "c.mrcast")
    settings = _settings(path)
    settings.setValue(RECENT_PROJECTS_SETTINGS_KEY, [str(nul_entry), str(project)])
    settings.sync()

    settings = _settings(path)
    assert load_recent_projects(settings) == [nul_entry, project]
    assert add_recent_project(settings, nul_entry) == [nul_entry, project]
    assert add_recent_project(settings, project) == [project, nul_entry]
    assert remove_recent_project(settings, nul_entry) == [project]
    assert load_recent_projects(_settings(path)) == [project]


# ``os.fsdecode`` makes the lone surrogate U+DCFF of the byte 0xFF, which UTF-8 never holds.
# The tests do not create the file, as not every file system accepts such a name.
_NON_UTF8_NAME = "pro\udcff.mrcast"


def test_a_path_that_is_not_utf8_is_not_stored_and_logs_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.recent_projects import (
        MAX_RECENT_PROJECTS,
        RECENT_PROJECTS_SETTINGS_KEY,
        add_recent_project,
        load_recent_projects,
    )

    path = tmp_path / "settings.ini"
    settings = _settings(path)
    listed = [_project_file(tmp_path / f"{n}.mrcast") for n in range(MAX_RECENT_PROJECTS)]
    for project in reversed(listed):
        add_recent_project(settings, project)

    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        # The full list keeps its oldest entry too.
        assert add_recent_project(settings, tmp_path / _NON_UTF8_NAME) == listed

    assert load_recent_projects(settings) == listed
    assert load_recent_projects(_settings(path)) == listed
    [record] = caplog.records
    message = record.getMessage()
    assert record.levelname == "WARNING"
    assert "pro\\udcff.mrcast" in message  # the escape, so that a UTF-8 log can hold it
    assert RECENT_PROJECTS_SETTINGS_KEY in message
    message.encode("utf-8")


def test_a_path_that_is_not_utf8_leaves_an_empty_list_empty(tmp_path: Path) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    settings = _settings(tmp_path / "settings.ini")

    assert add_recent_project(settings, tmp_path / _NON_UTF8_NAME) == []
    assert load_recent_projects(settings) == []


@pytest.mark.skipif(sys.platform != "linux", reason="needs a file name that is not UTF-8")
def test_a_symlink_to_a_path_that_is_not_utf8_is_stored_as_given(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.recent_projects import (
        add_recent_project,
        load_recent_projects,
        remove_recent_project,
    )

    path = tmp_path / "settings.ini"
    link = tmp_path.resolve() / "link.mrcast"
    link.symlink_to(_project_file(tmp_path / _NON_UTF8_NAME))

    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        assert add_recent_project(_settings(path), link) == [link]
        assert add_recent_project(_settings(path), link) == [link]

    assert load_recent_projects(_settings(path)) == [link]
    assert link.exists()
    assert caplog.records == []
    assert remove_recent_project(_settings(path), link) == []


def test_a_path_with_characters_outside_ascii_is_stored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, load_recent_projects

    path = tmp_path / "settings.ini"
    project = _project_file(tmp_path / "wa\u0142 \U0001f600.mrcast")

    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        assert add_recent_project(_settings(path), project) == [project]

    assert load_recent_projects(_settings(path)) == [project]
    assert caplog.records == []


def test_removing_an_entry_does_not_store_one_that_is_not_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app import recent_projects

    # A relative entry (only written by hand) in a current directory that is not UTF-8.
    first, second = tmp_path / "a.mrcast", tmp_path / "b.mrcast"
    damaged = tmp_path / _NON_UTF8_NAME
    settings = _settings(tmp_path / "settings.ini")
    monkeypatch.setattr(
        recent_projects, "load_recent_projects", lambda _settings: [first, damaged, second]
    )

    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        assert recent_projects.remove_recent_project(settings, first) == [second]

    monkeypatch.undo()
    assert recent_projects.load_recent_projects(settings) == [second]
    assert len(caplog.records) == 1


def _settings_that_cannot_be_written(folder: Path, project: Path) -> "QSettings":
    """Settings that hold ``project`` in their file, which then cannot be written.

    The file is written and read, then its folder is replaced by a regular file. This fails
    for every user, root included, unlike a read-only folder.
    """
    from mrfoundry.app.recent_projects import add_recent_project

    path = folder / "settings.ini"
    if folder.is_file():
        folder.unlink()
    folder.mkdir()
    add_recent_project(_settings(path), project)
    settings = _settings(path)
    assert settings.allKeys()  # read the file before its folder goes away
    shutil.rmtree(folder)
    folder.write_bytes(b"")
    return settings


def test_a_settings_file_that_cannot_be_written_logs_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.recent_projects import (
        RECENT_PROJECTS_SETTINGS_KEY,
        add_recent_project,
        clear_recent_projects,
        load_recent_projects,
        remove_recent_project,
    )

    folder = tmp_path / "config"
    path = folder / "settings.ini"
    project = _project_file(tmp_path / "a.mrcast")
    other = _project_file(tmp_path / "b.mrcast")

    # Fresh settings per change: their status keeps the first error, so reusing one object
    # would let a later call log because of an earlier failure.
    changes: list[Callable[[QSettings], object]] = [
        lambda settings: add_recent_project(settings, other),
        lambda settings: remove_recent_project(settings, project),
        clear_recent_projects,
    ]
    for change in changes:
        settings = _settings_that_cannot_be_written(folder, project)
        caplog.clear()
        with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
            change(settings)  # returns normally, so the window keeps working
        [record] = caplog.records
        assert record.levelname == "WARNING"
        assert path.as_posix() in record.getMessage()  # Qt names files with "/"
        assert RECENT_PROJECTS_SETTINGS_KEY in record.getMessage()
        assert not path.exists()
    assert load_recent_projects(_settings(path)) == []


def test_a_write_after_a_temporary_failure_logs_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One ``QSettings`` for the session, as in the window: it keeps reporting the failure."""
    from mrfoundry.app.recent_projects import (
        add_recent_project,
        clear_recent_projects,
        remove_recent_project,
    )

    folder = tmp_path / "config"
    path = folder / "settings.ini"
    project = _project_file(tmp_path / "a.mrcast")
    other = _project_file(tmp_path / "b.mrcast")
    settings = _settings_that_cannot_be_written(folder, project)
    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        add_recent_project(settings, other)
    assert len(caplog.records) == 1

    folder.unlink()  # the folder can be written again, e.g. a full disk was freed
    folder.mkdir()
    caplog.clear()
    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        # Fresh settings share the unsaved changes of ``settings``, so read the file itself
        # (by file name: an INI file writes a Windows path with its backslashes doubled).
        remove_recent_project(settings, project)
        assert project.name not in path.read_text()
        assert other.name in path.read_text()
        add_recent_project(settings, project)
        assert project.name in path.read_text()
        clear_recent_projects(settings)
        assert other.name not in path.read_text()
    assert caplog.records == []

    shutil.rmtree(folder)  # it fails again
    folder.write_bytes(b"")
    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        add_recent_project(settings, other)
    [record] = caplog.records
    assert path.as_posix() in record.getMessage()
    assert "AccessError" in record.getMessage()


def test_a_settings_file_that_can_be_written_logs_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.recent_projects import add_recent_project, clear_recent_projects

    settings = _settings(tmp_path / "settings.ini")
    with caplog.at_level("WARNING", logger="mrfoundry.app.recent_projects"):
        add_recent_project(settings, _project_file(tmp_path / "a.mrcast"))
        clear_recent_projects(settings)
    assert caplog.records == []


# -- the menu ----------------------------------------------------------------------------


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    """Make main windows that share one temporary settings file."""
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        window = create_main_window(qapp, _settings(tmp_path / "settings.ini"), language="en")
        # As in test_app_projects.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    return path


def _create_project(window: "MainWindow", project: Path) -> Path:
    model = project.with_suffix(".stl")
    if not model.exists():
        _stl_file(model)
    assert window.create_project(model, "mm", project)
    _finish_job(window)
    assert window.project_path == project
    return project.resolve()


def _entry_texts(window: "MainWindow") -> list[str]:
    return [action.text() for action in window.recent_project_actions]


def _record_warnings(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []

    def warning(_parent: object, title: str, text: str, *_args: object) -> object:
        shown.append((title, text))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "warning", warning)
    return shown


@pytest.mark.gui
def test_the_submenu_is_in_the_file_menu_and_disabled_while_empty(window: "MainWindow") -> None:
    menu_action = window.recent_menu.menuAction()
    assert menu_action in window.file_menu.actions()
    assert window.file_menu.actions().index(menu_action) == (
        window.file_menu.actions().index(window.open_project_action) + 1
    )
    assert window.recent_menu.title() == "Open &recent"
    assert window.recent_projects == []
    assert not menu_action.isEnabled()
    assert window.recent_menu.actions()[-1] is window.clear_recent_action
    assert window.clear_recent_action.text() == "&Clear list"


@pytest.mark.gui
def test_create_open_save_and_save_as_put_the_project_at_the_top(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    first = _create_project(window, tmp_path / "first.mrcast")
    assert window.recent_projects == [first]
    assert window.recent_menu.menuAction().isEnabled()
    second = _create_project(window, tmp_path / "second.mrcast")
    assert window.recent_projects == [second, first]
    assert _entry_texts(window) == ["&1 second.mrcast", "&2 first.mrcast"]
    assert window.recent_project_actions[0].statusTip() == str(second)

    # Open project: the opened file moves to the top, once.
    assert window.open_project(first)
    _finish_job(window)
    assert window.recent_projects == [first, second]

    # Save: the saved file is listed (the open file is already at the top, so empty first).
    window.clear_recent_action.trigger()
    window.mold_top_actions["+y"].trigger()
    window.save_project_action.trigger()
    _finish_job(window)
    assert window.recent_projects == [first]

    # Save as: the new file is at the top, the old one stays listed.
    copy = tmp_path / "copy.mrcast"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(copy), ""))
    window.save_project_as_action.trigger()
    _finish_job(window)
    assert window.recent_projects == [copy.resolve(), first]


@pytest.mark.gui
def test_choosing_an_entry_opens_it_after_the_unsaved_changes_question(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    first = _create_project(window, tmp_path / "first.mrcast")
    second = _create_project(window, tmp_path / "second.mrcast")
    window.mold_top_actions["+y"].trigger()
    assert window.is_modified
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Discard]
    asked: list[str] = []

    def question(_parent: object, title: str, *_args: object) -> QMessageBox.StandardButton:
        asked.append(title)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    entry = window.recent_project_actions[1]
    assert entry.text() == "&2 first.mrcast"

    entry.trigger()  # Cancel: the open project stays
    assert asked == ["Unsaved changes"]
    assert not window.is_busy
    assert window.project_path == tmp_path / "second.mrcast"

    entry = window.recent_project_actions[1]
    entry.trigger()  # Discard: the chosen project opens
    _finish_job(window)
    assert asked == ["Unsaved changes", "Unsaved changes"]
    assert window.project_path == first
    assert window.recent_projects == [first, second]


@pytest.mark.gui
def test_a_missing_project_gives_a_message_and_is_removed(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _create_project(window, tmp_path / "first.mrcast")
    second = _create_project(window, tmp_path / "second.mrcast")
    first.unlink()
    shown = _record_warnings(monkeypatch)

    window.recent_project_actions[1].trigger()

    assert not window.is_busy
    assert window.project_path == tmp_path / "second.mrcast"
    assert shown == [
        (
            "Project not found",
            f"The project first.mrcast no longer exists at {first}. It was removed from the "
            "list of recent projects.",
        )
    ]
    assert window.recent_projects == [second]
    assert _entry_texts(window) == ["&1 second.mrcast"]


@pytest.mark.gui
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (PermissionError(errno.EACCES, "Permission denied"), "Access to the file was denied."),
        (
            OSError(errno.ENAMETOOLONG, "File name too long"),
            "A file operation failed (disk, permissions, or the file is in use).",
        ),
    ],
)
def test_a_project_whose_path_cannot_be_checked_gives_a_message_and_is_kept(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
    reason: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    first = _create_project(window, tmp_path / "first.mrcast")
    second = _create_project(window, tmp_path / "second.mrcast")
    shown: list[tuple[str, str, str]] = []
    # Error dialogs are QMessageBox instances shown with exec (show_error_dialog).
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    uncaught: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: uncaught.append(value))
    # The system refuses the status of the project. Path.exists is patched to return False for
    # it, as Python 3.14 does (issue #1826): opening must not rely on it to raise.
    original_stat = Path.stat
    original_exists = Path.exists

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == first:
            raise error
        return original_stat(path, follow_symlinks=follow_symlinks)

    def exists(path: Path, *, follow_symlinks: bool = True) -> bool:
        return path != first and original_exists(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "exists", exists)

    window.recent_project_actions[1].trigger()
    assert not window.open_recent_project(first)

    assert uncaught == []
    assert not window.is_busy
    assert window.project_path == tmp_path / "second.mrcast"
    message = (
        "Cannot open project",
        f"The project first.mrcast at {first} cannot be reached:\n{reason}\n"
        "It stays in the list of recent projects.",
        f"{type(error).__name__}: {error}",
    )
    assert shown == [message, message]
    assert window.recent_projects == [second, first]
    assert _entry_texts(window) == ["&1 second.mrcast", "&2 first.mrcast"]


@pytest.mark.gui
def test_clear_list_empties_and_disables_the_submenu(window: "MainWindow", tmp_path: Path) -> None:
    _create_project(window, tmp_path / "first.mrcast")
    assert window.recent_menu.menuAction().isEnabled()

    window.clear_recent_action.trigger()

    assert window.recent_projects == []
    assert window.recent_project_actions == []
    assert not window.recent_menu.menuAction().isEnabled()


@pytest.mark.gui
def test_the_submenu_is_disabled_while_a_job_runs(window: "MainWindow", tmp_path: Path) -> None:
    first = _create_project(window, tmp_path / "first.mrcast")
    assert window.recent_menu.menuAction().isEnabled()

    assert window.open_project(first)
    assert window.is_busy
    assert not window.recent_menu.menuAction().isEnabled()
    assert not window.open_recent_project(first)
    _finish_job(window)
    assert window.recent_menu.menuAction().isEnabled()


@pytest.mark.gui
def test_the_list_persists_across_two_windows(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    first = _create_project(window, tmp_path / "first.mrcast")
    second = _create_project(window, tmp_path / "second.mrcast")

    later = make_window()

    assert later.recent_projects == [second, first]
    assert _entry_texts(later) == ["&1 second.mrcast", "&2 first.mrcast"]
    assert later.recent_menu.menuAction().isEnabled()


@pytest.mark.gui
def test_the_submenu_is_translated(window: "MainWindow") -> None:
    window.set_language("pl")
    assert window.recent_menu.title() == "Otwórz &ostatnie"
    assert window.clear_recent_action.text() == "&Wyczyść listę"
    window.set_language("en")
    assert window.recent_menu.title() == "Open &recent"
