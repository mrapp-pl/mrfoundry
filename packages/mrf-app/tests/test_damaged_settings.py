"""A damaged settings entry must not stop the app from starting.

PySide raises ``RuntimeError`` from ``QSettings.value()`` for an entry that holds a Python
object it cannot rebuild. Qt reads the entries of a section together, so the error of one key
comes up at the first read of any key of its section. Every test writes the INI file as text and
reads it with a new ``QSettings``, because a second read of the same section does not raise.
"""

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QSettings

from mrfoundry.app import languages
from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY, load_language, save_language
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

# As in ``mrfoundry.app.window_geometry``, which imports the widgets, so only the GUI tests do.
WINDOW_GEOMETRY_SETTINGS_KEY = "window/geometry"
WINDOW_STATE_SETTINGS_KEY = "window/state"

EVERY_KEY = pytest.mark.parametrize(
    "key",
    [
        RECENT_PROJECTS_SETTINGS_KEY,
        PROFILE_DIR_SETTINGS_KEY,
        LANGUAGE_SETTINGS_KEY,
        WINDOW_GEOMETRY_SETTINGS_KEY,
        WINDOW_STATE_SETTINGS_KEY,
    ],
)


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


@EVERY_KEY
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


@pytest.mark.parametrize("default", ["en", "pl"])
def test_a_damaged_language_reads_as_the_default_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, default: str
) -> None:
    monkeypatch.setattr(languages, "default_language", lambda: default)
    settings = _settings(tmp_path, {LANGUAGE_SETTINGS_KEY: DAMAGED})
    assert load_language(settings) == default


@pytest.mark.parametrize("stored", ["en", "pl"])
def test_the_language_is_read_next_to_a_damaged_entry(tmp_path: Path, stored: str) -> None:
    settings = _settings(tmp_path, {"ui/other": DAMAGED, LANGUAGE_SETTINGS_KEY: stored})
    assert load_language(settings) == stored


def _settings_after_a_failed_write(tmp_path: Path, damaged_key: str) -> QSettings:
    """Settings with a damaged entry whose last write failed and whose next one succeeds.

    A save then reads its values back, because the status keeps the earlier failure. The folder
    is replaced by a regular file for a while, as in ``test_window_geometry.py``.
    """
    folder = tmp_path / "config"
    folder.mkdir()
    settings = _settings(folder, {damaged_key: DAMAGED})
    assert settings.allKeys() == [damaged_key]  # read the file before its folder goes away
    shutil.rmtree(folder)
    folder.write_bytes(b"")
    settings.setValue("other/key", "value")
    settings.sync()
    assert settings.status() == QSettings.Status.AccessError
    folder.unlink()
    folder.mkdir()
    return settings


def test_the_language_is_saved_next_to_a_damaged_entry_after_a_failed_write(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings_after_a_failed_write(tmp_path, "ui/other")
    with caplog.at_level("WARNING"):
        save_language(settings, "pl")
    assert caplog.records == []
    assert "language=pl" in (tmp_path / "config" / "settings.ini").read_text(encoding="utf-8")


def test_a_value_that_never_reads_counts_as_missing(tmp_path: Path) -> None:
    """An INI file raises only once; this covers a backend that raises at every read."""

    class UnreadableSettings(QSettings):
        def value(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("unreadable")

    settings = UnreadableSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    assert load_recent_projects(settings) == []
    assert load_profile_dir(settings) is None
    assert load_language(settings) == languages.default_language()


@pytest.mark.gui
@pytest.mark.parametrize(
    ("damaged_keys", "restored"),
    [
        pytest.param([WINDOW_GEOMETRY_SETTINGS_KEY], (False, True), id="geometry"),
        pytest.param([WINDOW_STATE_SETTINGS_KEY], (True, False), id="state"),
        pytest.param(
            [WINDOW_GEOMETRY_SETTINGS_KEY, WINDOW_STATE_SETTINGS_KEY], (False, False), id="both"
        ),
        pytest.param(["window/other"], (True, True), id="another key"),
    ],
)
def test_only_the_damaged_part_of_the_window_layout_is_left_as_it_was(
    qapp: "QApplication", tmp_path: Path, damaged_keys: list[str], restored: tuple[bool, bool]
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app import window_geometry

    assert window_geometry.WINDOW_GEOMETRY_SETTINGS_KEY == WINDOW_GEOMETRY_SETTINGS_KEY
    assert window_geometry.WINDOW_STATE_SETTINGS_KEY == WINDOW_STATE_SETTINGS_KEY
    window = QMainWindow()
    window.resize(700, 500)
    good = tmp_path / "good.ini"
    writer = QSettings(str(good), QSettings.Format.IniFormat)
    writer.setValue(WINDOW_GEOMETRY_SETTINGS_KEY, window.saveGeometry())
    writer.setValue(
        WINDOW_STATE_SETTINGS_KEY, window.saveState(window_geometry.WINDOW_STATE_VERSION)
    )
    writer.sync()
    raw = dict(
        line.split("=", 1) for line in good.read_text(encoding="utf-8").splitlines() if "=" in line
    )
    entries = {f"window/{name}": text for name, text in raw.items()}
    assert set(entries) == {WINDOW_GEOMETRY_SETTINGS_KEY, WINDOW_STATE_SETTINGS_KEY}
    settings = _settings(tmp_path, entries | dict.fromkeys(damaged_keys, DAMAGED))
    window.resize(600, 400)

    assert window_geometry.restore_window_layout(settings, window) == restored

    size = (700, 500) if restored[0] else (600, 400)
    assert (window.width(), window.height()) == size
    window.deleteLater()


@pytest.mark.gui
def test_the_window_layout_is_saved_next_to_a_damaged_entry_after_a_failed_write(
    qapp: "QApplication", tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.window_geometry import save_window_layout

    settings = _settings_after_a_failed_write(tmp_path, "window/other")
    window = QMainWindow()
    with caplog.at_level("WARNING"):
        save_window_layout(settings, window)
    assert caplog.records == []
    text = (tmp_path / "config" / "settings.ini").read_text(encoding="utf-8")
    assert "geometry=" in text
    assert "state=" in text
    window.deleteLater()


@pytest.mark.gui
@EVERY_KEY
def test_the_main_window_starts_with_a_damaged_entry(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    from mrfoundry.app.main import create_main_window

    monkeypatch.setattr(languages, "default_language", lambda: "en")  # on any computer
    settings = _settings(tmp_path, {key: DAMAGED})
    window = create_main_window(qapp, settings, view_3d=False)
    try:
        assert window.recent_projects == []
    finally:
        dispose_window(qapp, window)
