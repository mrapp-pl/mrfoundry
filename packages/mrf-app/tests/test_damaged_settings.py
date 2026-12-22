"""A damaged settings entry must not stop the app from starting.

PySide raises ``RuntimeError`` from ``QSettings.value()`` for an entry that holds a Python
object it cannot rebuild. Qt reads the entries of a section together, so the error of one key
comes up at the first read of any key of its section. Every test writes the INI file as text and
reads it with a new ``QSettings``, because a second read of the same section does not raise.
"""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QSettings

from mrfoundry.app.profile_setting import PROFILE_DIR_SETTINGS_KEY, load_profile_dir
from mrfoundry.app.recent_projects import (
    RECENT_PROJECTS_SETTINGS_KEY,
    add_recent_project,
    load_recent_projects,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

DAMAGED = r"@Variant(\0\0\0\x7f\0\0\0\x18PySide::PyObjectWrapper\0)"

BOTH_KEYS = pytest.mark.parametrize("key", [RECENT_PROJECTS_SETTINGS_KEY, PROFILE_DIR_SETTINGS_KEY])


def _settings(tmp_path: Path, entries: dict[str, str]) -> QSettings:
    """Return new settings on an INI file with ``entries`` (``section/name`` to raw text)."""
    sections: dict[str, list[str]] = {}
    for key, text in entries.items():
        section, name = key.split("/")
        sections.setdefault(section, []).append(f"{name}={text}")
    lines = [line for name, body in sections.items() for line in (f"[{name}]", *body)]
    path = tmp_path / "settings.ini"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return QSettings(str(path), QSettings.Format.IniFormat)


@BOTH_KEYS
def test_pyside_raises_for_the_damaged_entry(tmp_path: Path, key: str) -> None:
    """The premise of this file: without it the other tests would pass for no reason."""
    settings = _settings(tmp_path, {key: DAMAGED})
    with pytest.raises(RuntimeError):
        settings.value(key)


def test_a_damaged_list_of_recent_projects_reads_as_empty(tmp_path: Path) -> None:
    settings = _settings(tmp_path, {RECENT_PROJECTS_SETTINGS_KEY: DAMAGED})
    assert load_recent_projects(settings) == []


def test_recent_projects_are_read_next_to_a_damaged_entry(tmp_path: Path) -> None:
    project = tmp_path / "part.mrcast"
    settings = _settings(
        tmp_path, {"files/other": DAMAGED, RECENT_PROJECTS_SETTINGS_KEY: project.as_posix()}
    )
    assert load_recent_projects(settings) == [project]


def test_a_project_is_added_over_a_damaged_list(tmp_path: Path) -> None:
    project = tmp_path.resolve() / "part.mrcast"
    settings = _settings(tmp_path, {RECENT_PROJECTS_SETTINGS_KEY: DAMAGED})
    assert add_recent_project(settings, project) == [project]
    assert load_recent_projects(settings) == [project]


def test_a_project_is_added_next_to_a_damaged_entry(tmp_path: Path) -> None:
    folder = tmp_path.resolve()
    old, new = folder / "old.mrcast", folder / "new.mrcast"
    settings = _settings(
        tmp_path, {"files/other": DAMAGED, RECENT_PROJECTS_SETTINGS_KEY: old.as_posix()}
    )
    assert add_recent_project(settings, new) == [new, old]
    assert load_recent_projects(settings) == [new, old]


def test_a_damaged_profile_directory_reads_as_nothing_stored(tmp_path: Path) -> None:
    settings = _settings(tmp_path, {PROFILE_DIR_SETTINGS_KEY: DAMAGED})
    assert load_profile_dir(settings) is None


def test_the_profile_directory_is_read_next_to_a_damaged_entry(tmp_path: Path) -> None:
    directory = tmp_path / "foundry"
    settings = _settings(
        tmp_path, {"profile/other": DAMAGED, PROFILE_DIR_SETTINGS_KEY: directory.as_posix()}
    )
    assert load_profile_dir(settings) == directory


def test_a_value_that_never_reads_counts_as_missing(tmp_path: Path) -> None:
    """An INI file raises only once; this covers a backend that raises at every read."""

    class UnreadableSettings(QSettings):
        def value(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("unreadable")

    settings = UnreadableSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    assert load_recent_projects(settings) == []
    assert load_profile_dir(settings) is None


@pytest.mark.gui
@BOTH_KEYS
def test_the_main_window_starts_with_a_damaged_entry(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
    key: str,
) -> None:
    from mrfoundry.app.main import create_main_window

    settings = _settings(tmp_path, {key: DAMAGED})
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        assert window.recent_projects == []
    finally:
        dispose_window(qapp, window)
