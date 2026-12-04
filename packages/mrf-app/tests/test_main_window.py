"""The main window builds and switches its language at runtime (needs a Qt platform)."""

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication
    from pyvistaqt import QtInteractor

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

Translate = Callable[[str, str], str]
"""Signature of the ``translated`` fixture: (language, English source) -> translation."""

# (attribute of MainWindow, English source text) of every menu title and menu action.
_MENU_TEXTS = [
    ("file_menu", "&File"),
    ("analysis_menu", "A&nalysis"),
    ("language_menu", "&Language"),
    ("help_menu", "&Help"),
]
_ACTION_TEXTS = [
    ("open_stl_action", "&Open STL..."),
    ("quit_action", "&Quit"),
    ("analyze_action", "&Analyze"),
    ("about_action", "&About"),
]
_READY_STATUS = "Ready. Showing a demo solid."
_VIEW_UNAVAILABLE = (
    "The 3D view is not available: this computer does not support OpenGL {version}. "
    "Install or update the graphics card driver."
)
_ABOUT_TITLE = "About {app}"
_ABOUT_TEXT = (
    "{app}, version {version}.\n\n"
    "Design of risers and gating systems for castings, with a source for every number."
)


def _plotter(window: "MainWindow") -> "QtInteractor":
    assert window.plotter is not None
    return window.plotter


def _assert_visible_texts(window: "MainWindow", translate: Callable[[str], str]) -> None:
    """Check every menu title, menu action and the status bar against ``translate``."""
    for attribute, source in _MENU_TEXTS:
        assert getattr(window, attribute).title() == translate(source), source
    for attribute, source in _ACTION_TEXTS:
        assert getattr(window, attribute).text() == translate(source), source
    assert window.statusBar().currentMessage() == translate(_READY_STATUS)


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def translated() -> Translate:
    """Look up main window translations in the app's compiled translation files.

    Expected non-English texts come from there (``test_translations.py`` checks that the
    compiled files match the committed .ts sources), so this module holds no UI strings in
    other languages. The lookup fails when a text is untranslated or equals the English
    source, so comparing a visible text with it really checks that the language changed.
    """
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translators: dict[str, QTranslator] = {}

    def translate(language: str, source: str) -> str:
        if language not in translators:
            translator = QTranslator()
            assert translator.load(str(translation_binary(language)))
            translators[language] = translator
        text = translators[language].translate("MainWindow", source)
        assert text, f"no {language} translation for {source!r}"
        assert text != source, f"the {language} translation equals the source {source!r}"
        return text

    return translate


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
    assert window.statusBar().currentMessage() == _READY_STATUS
    assert window.centralWidget() is window.plotter
    assert _plotter(window).renderer.actors
    assert window.view_unavailable_label is None


def test_switching_to_polish_and_back_changes_visible_texts(
    window: "MainWindow", settings_path: Path, translated: Translate
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import load_language

    window.language_actions["pl"].trigger()
    _assert_visible_texts(window, lambda source: translated("pl", source))
    assert window.language_actions["pl"].isChecked()
    assert load_language(QSettings(str(settings_path), QSettings.Format.IniFormat)) == "pl"

    window.language_actions["en"].trigger()
    _assert_visible_texts(window, lambda source: source)
    assert window.language_actions["en"].isChecked()
    assert load_language(QSettings(str(settings_path), QSettings.Format.IniFormat)) == "en"


def test_about_dialog_text_in_both_languages(window: "MainWindow", translated: Translate) -> None:
    from mrfoundry.app.main_window import APP_NAME, app_version

    assert window.about_title() == "About mrFOUNDRY Cast Design"
    assert "Design of risers and gating systems for castings" in window.about_text()
    assert window.about_text() == _ABOUT_TEXT.format(app=APP_NAME, version=app_version())

    window.set_language("pl")
    assert window.about_title() == translated("pl", _ABOUT_TITLE).format(app=APP_NAME)
    assert window.about_text() == translated("pl", _ABOUT_TEXT).format(
        app=APP_NAME, version=app_version()
    )


def test_stored_language_is_used_on_the_next_start(
    qapp: "QApplication", tmp_path: Path, translated: Translate
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY
    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(LANGUAGE_SETTINGS_KEY, "pl")
    window = create_main_window(qapp, settings)
    try:
        assert window.file_menu.title() == translated("pl", "&File")
        assert window.language_actions["pl"].isChecked()
    finally:
        window.set_language("en")
        window.close()


def test_loading_an_stl_file_updates_the_view_and_status(
    window: "MainWindow", tmp_path: Path
) -> None:
    import pyvista as pv

    from mrfoundry.app.main_window import STL_UNITS_M

    path = tmp_path / "part.stl"
    edge_mm = 50.0
    pv.Cube(x_length=edge_mm, y_length=edge_mm, z_length=edge_mm).triangulate().save(path)
    millimeter_m = STL_UNITS_M[0]
    assert window.load_stl(path, unit_m=millimeter_m)
    assert window.statusBar().currentMessage() == "Casting model: part.stl"
    assert _plotter(window).renderer.actors
    # The model is shown (and analyzed) in meters.
    xmin, xmax = _plotter(window).bounds[0], _plotter(window).bounds[1]
    assert xmax - xmin == pytest.approx(edge_mm * millimeter_m)


@pytest.mark.parametrize("choice", [0, 1, 2])
def test_open_dialog_asks_for_the_stl_unit(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path, choice: int
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    from mrfoundry.app.main_window import STL_UNITS_M

    path = tmp_path / "part.stl"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    names = window.stl_unit_names()
    asked: list[str] = []

    def get_item(*args: object) -> tuple[str, bool]:
        asked.append(str(args[2]))
        return names[choice], True

    monkeypatch.setattr(QInputDialog, "getItem", get_item)
    loaded: list[tuple[Path, float]] = []

    def load_stl(path: Path, *, unit_m: float) -> bool:
        loaded.append((path, unit_m))
        return True

    monkeypatch.setattr(window, "load_stl", load_stl)
    window.open_stl_dialog()
    assert asked == ["Length unit of the coordinates in part.stl:"]
    assert loaded == [(path, STL_UNITS_M[choice])]


def test_cancelled_unit_dialog_loads_nothing(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_args: (str(tmp_path / "part.stl"), "")
    )
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: ("", False))
    loaded: list[object] = []
    monkeypatch.setattr(window, "load_stl", lambda *args, **kwargs: loaded.append(args))
    window.open_stl_dialog()
    assert loaded == []
    assert window.statusBar().currentMessage() == _READY_STATUS


def test_unreadable_stl_file_shows_a_warning_and_keeps_the_view(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: warnings.append((title, text))
    )
    actors_before = list(_plotter(window).renderer.actors)
    corrupt = tmp_path / "corrupt.stl"
    corrupt.write_bytes(b"this is not an STL file\x00\x01")
    missing = tmp_path / "missing.stl"

    for path in (corrupt, missing):
        assert not window.load_stl(path, unit_m=1.0)
        assert warnings[-1] == (
            "Cannot open STL",
            f"The file {path.name} could not be read as an STL model.",
        )
        assert window.statusBar().currentMessage() == _READY_STATUS
        assert list(_plotter(window).renderer.actors) == actors_before
    assert len(warnings) == 2


def test_cancelled_open_dialog_changes_nothing(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: ("", ""))
    loaded: list[Path] = []
    monkeypatch.setattr(window, "load_stl", loaded.append)
    window.open_stl_dialog()
    assert loaded == []
    assert window.statusBar().currentMessage() == _READY_STATUS


def test_window_without_3d_view_shows_why_in_both_languages(
    qapp: "QApplication", tmp_path: Path, translated: Translate
) -> None:
    import pyvista as pv
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.opengl import REQUIRED_OPENGL_VERSION

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        label = window.view_unavailable_label
        assert label is not None
        assert window.plotter is None
        assert window.centralWidget() is label
        assert label.text() == _VIEW_UNAVAILABLE.format(version=REQUIRED_OPENGL_VERSION)
        _assert_visible_texts(window, lambda source: source)

        window.set_language("pl")
        assert label.text() == translated("pl", _VIEW_UNAVAILABLE).format(
            version=REQUIRED_OPENGL_VERSION
        )

        # Opening a model still works; only the view is missing.
        path = tmp_path / "part.stl"
        pv.Cube(x_length=0.05, y_length=0.05, z_length=0.05).triangulate().save(path)
        assert window.load_stl(path, unit_m=1.0)
        assert window.statusBar().currentMessage() == translated(
            "pl", "Casting model: {name}"
        ).format(name="part.stl")
    finally:
        window.set_language("en")
        window.close()
