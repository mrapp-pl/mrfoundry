"""The main window builds and switches its language at runtime (needs a Qt platform)."""

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    return tmp_path / "settings.ini"


@pytest.fixture
def window(qapp: "QApplication", settings_path: Path) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    # Showing the window creates the VTK OpenGL context. The Windows CI runners have no
    # OpenGL 3.2 driver and crash there, so on Windows the tests check the unshown window.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    main_window.close()
    qapp.processEvents()


def test_window_builds_with_menus_status_bar_and_3d_view(window: "MainWindow") -> None:
    assert window.windowTitle() == "mrFOUNDRY Cast Design"
    assert window.file_menu.title() == "&File"
    assert window.language_menu.title() == "&Language"
    assert window.help_menu.title() == "&Help"
    assert window.statusBar().currentMessage() == "Ready. Showing a demo solid."
    assert window.centralWidget() is window.plotter
    assert window.plotter.renderer.actors


def test_switching_to_polish_and_back_changes_visible_texts(
    window: "MainWindow", settings_path: Path
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import load_language

    window.language_actions["pl"].trigger()
    assert window.file_menu.title() == "&Plik"
    assert window.open_stl_action.text() == "&Otwórz STL..."
    assert window.statusBar().currentMessage() == "Gotowe. Wyświetlana jest przykładowa bryła."
    assert window.language_actions["pl"].isChecked()
    assert load_language(QSettings(str(settings_path), QSettings.Format.IniFormat)) == "pl"

    window.language_actions["en"].trigger()
    assert window.file_menu.title() == "&File"
    assert window.open_stl_action.text() == "&Open STL..."
    assert window.language_actions["en"].isChecked()
    assert load_language(QSettings(str(settings_path), QSettings.Format.IniFormat)) == "en"


def test_about_dialog_text_in_both_languages(window: "MainWindow") -> None:
    assert window.about_title() == "About mrFOUNDRY Cast Design"
    assert "Design of risers and gating systems for castings" in window.about_text()

    window.set_language("pl")
    assert window.about_title() == "O programie mrFOUNDRY Cast Design"
    assert "Projektowanie nadlewów i układów wlewowych odlewów" in window.about_text()
    assert "wersja" in window.about_text()


def test_stored_language_is_used_on_the_next_start(qapp: "QApplication", tmp_path: Path) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY
    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(LANGUAGE_SETTINGS_KEY, "pl")
    window = create_main_window(qapp, settings)
    try:
        assert window.file_menu.title() == "&Plik"
        assert window.language_actions["pl"].isChecked()
    finally:
        window.set_language("en")
        window.close()


def test_loading_an_stl_file_updates_the_view_and_status(
    window: "MainWindow", tmp_path: Path
) -> None:
    import pyvista as pv

    path = tmp_path / "part.stl"
    pv.Cube(x_length=0.05, y_length=0.05, z_length=0.05).triangulate().save(path)
    window.load_stl(path)
    assert window.statusBar().currentMessage() == "Casting model: part.stl"
    assert window.plotter.renderer.actors
