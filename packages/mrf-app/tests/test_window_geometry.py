"""The main window's size, position and dock layout are remembered between runs.

The logic (:mod:`mrfoundry.app.window_geometry`) and the main window are tested with a
temporary ``QSettings`` INI file: a window is changed and closed, and a new window created
with the same settings file must look the same.
"""

import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_CHANGED_SIZE_PX = (700, 500)
"""Smaller than the offscreen test screen (800 x 800 px): Qt fits a restored geometry to the
screen."""
_CHANGED_POSITION_PX = (40, 60)


def _default_size_px() -> tuple[int, int]:
    from mrfoundry.app.main_window import _DEFAULT_WINDOW_SIZE_PX

    return _DEFAULT_WINDOW_SIZE_PX


def _settings(path: Path) -> "QSettings":
    from PySide6.QtCore import QSettings

    return QSettings(str(path), QSettings.Format.IniFormat)


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    """Create main windows that share one settings file in ``tmp_path``."""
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
    for window in windows:
        dispose_window(qapp, window)


def _close(qapp: "QApplication", window: "MainWindow") -> None:
    assert window.close()
    qapp.processEvents()


def test_a_new_window_has_the_size_and_position_of_the_last_closed_one(
    qapp: "QApplication", make_window: Callable[[], "MainWindow"]
) -> None:
    first = make_window()
    assert (first.width(), first.height()) == _default_size_px()
    first.resize(*_CHANGED_SIZE_PX)
    first.move(*_CHANGED_POSITION_PX)
    qapp.processEvents()
    position = (first.x(), first.y())
    _close(qapp, first)

    second = make_window()

    assert (second.width(), second.height()) == _CHANGED_SIZE_PX
    assert (second.x(), second.y()) == position


def test_a_dock_floated_in_one_window_floats_in_the_next(
    qapp: "QApplication", make_window: Callable[[], "MainWindow"]
) -> None:
    first = make_window()
    first.field_panel.show()
    first.field_panel.setFloating(True)
    qapp.processEvents()
    _close(qapp, first)

    second = make_window()

    assert second.field_panel.isFloating()
    assert not second.model_panel.isFloating()


def test_the_restored_layout_does_not_show_the_panels(
    qapp: "QApplication", make_window: Callable[[], "MainWindow"]
) -> None:
    """A panel is shown by what is loaded, not by the stored layout."""
    first = make_window()
    first.field_panel.show()
    first.field_panel.setFloating(True)
    first.model_panel.show()
    first.tool_bar.hide()  # as through the context menu of the menu bar
    qapp.processEvents()
    _close(qapp, first)

    second = make_window()

    assert second.field_panel.isHidden()
    assert second.model_panel.isHidden()
    assert not second.tool_bar.isHidden()
    second.field_panel.show()
    qapp.processEvents()
    assert second.field_panel.isFloating()


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("not a layout", id="text"),
        pytest.param(42, id="number"),
        pytest.param(["a", "b"], id="list"),
        pytest.param(b"\x00\x01garbage", id="bytes Qt rejects"),
    ],
)
def test_a_corrupt_stored_value_leaves_the_default_layout(
    qapp: "QApplication",
    tmp_path: Path,
    make_window: Callable[[], "MainWindow"],
    stored: object,
) -> None:
    from PySide6.QtCore import QByteArray

    from mrfoundry.app.window_geometry import (
        WINDOW_GEOMETRY_SETTINGS_KEY,
        WINDOW_STATE_SETTINGS_KEY,
    )

    value = QByteArray(stored) if isinstance(stored, bytes) else stored
    settings = _settings(tmp_path / "settings.ini")
    settings.setValue(WINDOW_GEOMETRY_SETTINGS_KEY, value)
    settings.setValue(WINDOW_STATE_SETTINGS_KEY, value)
    settings.sync()

    window = make_window()

    assert (window.width(), window.height()) == _default_size_px()
    assert not window.field_panel.isFloating()


# -- the logic on a plain QMainWindow ------------------------------------------------------


def test_restore_without_stored_values_restores_nothing(
    qapp: "QApplication", tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.window_geometry import restore_window_layout

    window = QMainWindow()
    window.resize(*_default_size_px())

    assert restore_window_layout(_settings(tmp_path / "settings.ini"), window) == (False, False)
    assert (window.width(), window.height()) == _default_size_px()
    window.deleteLater()


def test_save_then_restore_reports_both_parts_restored(
    qapp: "QApplication", tmp_path: Path
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDockWidget, QMainWindow

    from mrfoundry.app.window_geometry import restore_window_layout, save_window_layout

    def window_with_dock() -> tuple[QMainWindow, QDockWidget]:
        window = QMainWindow()
        dock = QDockWidget(window)
        dock.setObjectName("testDock")
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        return window, dock

    first, first_dock = window_with_dock()
    first.resize(*_CHANGED_SIZE_PX)
    first_dock.setFloating(True)
    save_window_layout(_settings(tmp_path / "settings.ini"), first)

    second, second_dock = window_with_dock()
    second.resize(*_default_size_px())
    second_dock.hide()

    assert restore_window_layout(_settings(tmp_path / "settings.ini"), second) == (True, True)
    assert (second.width(), second.height()) == _CHANGED_SIZE_PX
    assert second_dock.isFloating()
    assert second_dock.isHidden()
    first.deleteLater()
    second.deleteLater()


# -- a settings file that cannot be written -----------------------------------------------
# The language is saved the same way (:func:`mrfoundry.app.languages.save_language`), so its
# warning is tested here too.


def _settings_that_cannot_be_written(folder: Path) -> "QSettings":
    """Settings whose file exists and was read, and which then cannot be written.

    The folder is replaced by a regular file, as in ``test_recent_projects.py``. This fails
    for every user, root included, unlike a read-only folder.
    """
    from PySide6.QtCore import QSettings

    folder.mkdir()
    settings = _settings(folder / "settings.ini")
    settings.setValue("other/key", "value")
    settings.sync()
    assert settings.status() == QSettings.Status.NoError
    settings = _settings(folder / "settings.ini")
    assert settings.allKeys()  # read the file before its folder goes away
    shutil.rmtree(folder)
    folder.write_bytes(b"")
    return settings


def test_a_window_layout_that_cannot_be_saved_logs_a_warning(
    qapp: "QApplication", tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.window_geometry import (
        WINDOW_GEOMETRY_SETTINGS_KEY,
        WINDOW_STATE_SETTINGS_KEY,
        save_window_layout,
    )

    folder = tmp_path / "config"
    settings = _settings_that_cannot_be_written(folder)
    window = QMainWindow()
    with caplog.at_level("WARNING", logger="mrfoundry.app.window_geometry"):
        save_window_layout(settings, window)  # returns normally, so the window closes
    [record] = caplog.records
    message = record.getMessage()
    assert (folder / "settings.ini").as_posix() in message  # Qt names files with "/"
    assert WINDOW_GEOMETRY_SETTINGS_KEY in message
    assert WINDOW_STATE_SETTINGS_KEY in message
    assert "AccessError" in message
    assert not (folder / "settings.ini").exists()
    window.deleteLater()


def test_a_language_that_cannot_be_saved_logs_a_warning(
    qapp: "QApplication", tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY, save_language

    folder = tmp_path / "config"
    settings = _settings_that_cannot_be_written(folder)
    with caplog.at_level("WARNING", logger="mrfoundry.app.languages"):
        save_language(settings, "pl")  # returns normally, so the switch goes on
    [record] = caplog.records
    message = record.getMessage()
    assert (folder / "settings.ini").as_posix() in message
    assert LANGUAGE_SETTINGS_KEY in message
    assert "AccessError" in message
    assert not (folder / "settings.ini").exists()


def test_a_save_after_a_temporary_failure_logs_nothing(
    qapp: "QApplication", tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One ``QSettings`` for the session, as in the app: it keeps reporting the failure."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.languages import save_language
    from mrfoundry.app.window_geometry import save_window_layout

    folder = tmp_path / "config"
    path = folder / "settings.ini"
    settings = _settings_that_cannot_be_written(folder)
    window = QMainWindow()
    with caplog.at_level("WARNING"):
        save_language(settings, "pl")
        save_window_layout(settings, window)
    assert len(caplog.records) == 2

    folder.unlink()  # the folder can be written again, e.g. a full disk was freed
    folder.mkdir()
    caplog.clear()
    with caplog.at_level("WARNING"):
        save_language(settings, "en")
        save_window_layout(settings, window)
    assert caplog.records == []
    assert settings.status() != QSettings.Status.NoError
    # Fresh settings share the unsaved changes of ``settings``, so read the file itself.
    text = path.read_text()
    assert "language=en" in text
    assert "geometry=" in text
    window.deleteLater()


def test_saves_to_a_settings_file_that_can_be_written_log_nothing(
    qapp: "QApplication", tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from mrfoundry.app.languages import save_language
    from mrfoundry.app.window_geometry import save_window_layout

    settings = _settings(tmp_path / "settings.ini")
    window = QMainWindow()
    with caplog.at_level("WARNING"):
        save_language(settings, "pl")
        save_window_layout(settings, window)
    assert caplog.records == []
    window.deleteLater()
