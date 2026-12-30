"""The main window builds and switches its language at runtime (needs a Qt platform)."""

import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.logging_setup import ROOT_LOGGER_NAME, configure_file_logging
from mrfoundry.core.units import LENGTH_UNITS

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
    ("view_menu", "&View"),
    ("language_menu", "&Language"),
    ("help_menu", "&Help"),
]
_ACTION_TEXTS = [
    ("new_project_action", "&New project from model..."),
    ("open_project_action", "Open &project..."),
    ("save_project_action", "&Save"),
    ("open_model_action", "Open &model..."),
    ("quit_action", "&Quit"),
    ("analyze_action", "&Analyze"),
    ("user_guide_action", "&User guide"),
    ("about_action", "&About"),
    ("licenses_action", "&Third-party licenses"),
    ("about_qt_action", "About &Qt"),
]
_READY_STATUS = "Ready. Showing a demo solid."
_NOT_SAVED = "Without a project, analysis results are not saved."
_VIEW_UNAVAILABLE = (
    "The 3D view is not available: this computer does not support OpenGL {version}. "
    "Install or update the graphics card driver."
)
_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (here the model import) has ended."""
    import time

    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


_ABOUT_TITLE = "About {app}"
_ABOUT_TEXT = (
    "{app}, version {version}.\n\n"
    "Design of risers and gating systems for castings, with a source for every number."
)
_ABOUT_LICENSE = (
    "Source-available under the {license}. Commercial use needs a separate license: {contact}"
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
def window(
    qapp: "QApplication",
    settings_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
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
    try:
        dispose_window(qapp, main_window)
    finally:
        # Translators are installed application-wide: leave the next test in English.
        main_window._switcher.set_language("en")


def test_window_builds_with_menus_status_bar_and_3d_view(window: "MainWindow") -> None:
    assert window.windowTitle() == "mrFOUNDRY Cast Design"
    assert window.file_menu.title() == "&File"
    assert window.language_menu.title() == "&Language"
    assert window.help_menu.title() == "&Help"
    assert window.statusBar().currentMessage() == _READY_STATUS
    assert window.centralWidget() is window.plotter
    assert _plotter(window).renderer.actors
    assert window.view_unavailable_label is None


def test_window_has_the_application_icon(qapp: "QApplication", window: "MainWindow") -> None:
    from mrfoundry.app.app_icon import ICON_SIZES

    assert sorted(size.width() for size in qapp.windowIcon().availableSizes()) == sorted(ICON_SIZES)
    assert not window.windowIcon().isNull()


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


def test_about_dialog_shows_the_log_file(
    window: "MainWindow", translated: Translate, tmp_path: Path
) -> None:
    log_file = configure_file_logging(tmp_path)
    try:
        window.set_language("en")
        assert window.about_text().endswith(f"\n\nLog file: {log_file}")
        window.set_language("pl")
        expected = translated("pl", "Log file: {path}").format(path=log_file)
        assert window.about_text().endswith("\n\n" + expected)
    finally:
        logger = logging.getLogger(ROOT_LOGGER_NAME)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


def test_about_dialog_text_in_both_languages(window: "MainWindow", translated: Translate) -> None:
    from mrfoundry.app.main_window import APP_NAME, app_version

    assert window.about_title() == "About mrFOUNDRY Cast Design"
    assert "Design of risers and gating systems for castings" in window.about_text()
    license_values = {
        "license": "PolyForm Noncommercial License 1.0.0",
        "contact": "kontakt@mrapp.pl",
    }
    assert window.about_text() == "\n\n".join(
        [
            _ABOUT_TEXT.format(app=APP_NAME, version=app_version()),
            _ABOUT_LICENSE.format(**license_values),
        ]
    )

    window.set_language("pl")
    assert window.about_title() == translated("pl", _ABOUT_TITLE).format(app=APP_NAME)
    assert window.about_text() == "\n\n".join(
        [
            translated("pl", _ABOUT_TEXT).format(app=APP_NAME, version=app_version()),
            translated("pl", _ABOUT_LICENSE).format(**license_values),
        ]
    )


def test_stored_language_is_used_on_the_next_start(
    qapp: "QApplication",
    tmp_path: Path,
    translated: Translate,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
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
        try:
            dispose_window(qapp, window)
        finally:
            window._switcher.set_language("en")


def _write_cube_stl(path: Path, edge: float) -> Path:
    """Write a closed cube with edges of ``edge`` file units, corner at the origin."""
    import trimesh

    cube = trimesh.creation.box(extents=(edge, edge, edge))
    cube.apply_translation((edge / 2, edge / 2, edge / 2))
    cube.export(path, file_type="stl")
    return path


def test_loading_an_stl_file_goes_through_the_workflow_import(
    window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.geometry import SurfaceMesh

    edge_mm = 50.0
    path = _write_cube_stl(tmp_path / "part.stl", edge_mm)
    assert window.load_model(path, "mm")
    _finish_job(window)
    assert window.statusBar().currentMessage() == f"Casting model: part.stl. {_NOT_SAVED}"
    result = window.import_result
    assert result is not None
    assert result.reader == "stl"
    assert result.source_unit == "mm"
    assert result.provenance.parameters["source_file"] == "part.stl"
    # The window keeps the imported surface mesh, in meters, for Analyze.
    assert isinstance(window.surface_mesh, SurfaceMesh)
    assert window.surface_mesh is result.mesh
    assert window.surface_mesh.extent_m == pytest.approx([0.05, 0.05, 0.05])
    assert window.model_panel.isVisibleTo(window)
    assert "No import warnings." in window.model_panel.warnings_label.text()
    if sys.platform != "win32":
        assert _plotter(window).renderer.actors
        xmin, xmax = _plotter(window).bounds[0], _plotter(window).bounds[1]
        assert xmax - xmin == pytest.approx(0.05)


def test_import_warnings_reach_the_side_panel_and_the_status_bar(
    window: "MainWindow", tmp_path: Path, translated: Translate
) -> None:
    # A 50 mm cube read as meters: 50 m, an implausible size for a casting.
    path = _write_cube_stl(tmp_path / "huge.stl", 50.0)
    assert window.load_model(path, "m")
    _finish_job(window)
    model = "Casting model: {name}."
    warnings = "Import warnings: {count}, see the Casting model panel."
    expected = [model.format(name="huge.stl"), warnings.format(count=1), _NOT_SAVED]
    assert window.statusBar().currentMessage() == " ".join(expected)
    panel = window.model_panel
    message = "The model size is implausible for a casting; check the length unit."
    assert f"• {message}" in panel.warnings_label.text()
    assert "check the length unit of the file" in panel.warnings_label.toolTip()

    window.set_language("pl")
    expected = [
        translated("pl", model).format(name="huge.stl"),
        translated("pl", warnings).format(count=1),
        translated("pl", _NOT_SAVED),
    ]
    assert window.statusBar().currentMessage() == " ".join(expected)
    assert message not in panel.warnings_label.text()


def test_open_dialog_offers_stl_and_step(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QFileDialog

    filters: list[str] = []

    def get_open_file_name(*args: object) -> tuple[str, str]:
        filters.append(str(args[3]))
        return "", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", get_open_file_name)
    window.open_model_dialog()
    (offered,) = filters
    for pattern in ("*.stl", "*.step", "*.stp"):
        assert pattern in offered
    assert {".stl", ".step", ".stp"} <= window.reader_registry.suffixes


@pytest.mark.parametrize("choice", range(len(LENGTH_UNITS)))
def test_open_dialog_asks_for_the_stl_unit(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path, choice: int
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    from mrfoundry.app.main_window import STL_UNITS

    path = tmp_path / "part.stl"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    names = window.stl_unit_names()
    asked: list[tuple[str, int]] = []

    def get_item(*args: object) -> tuple[str, bool]:
        asked.append((str(args[2]), int(str(args[4]))))
        return names[choice], True

    monkeypatch.setattr(QInputDialog, "getItem", get_item)
    loaded: list[tuple[Path, str | None]] = []

    def load_model(path: Path, source_unit: str | None = None) -> bool:
        loaded.append((path, source_unit))
        return True

    monkeypatch.setattr(window, "load_model", load_model)
    window.open_model_dialog()
    # Millimeters are preselected.
    assert asked == [("Length unit of the coordinates in part.stl:", 0)]
    assert STL_UNITS[0] == "mm"
    assert loaded == [(path, STL_UNITS[choice])]


def test_gui_stl_units_match_the_cli_and_all_have_a_label(window: "MainWindow") -> None:
    from mrfoundry.app.main_window import STL_UNITS

    assert STL_UNITS == LENGTH_UNITS
    labels = window.stl_unit_labels()
    assert set(labels) == set(LENGTH_UNITS)
    names = window.stl_unit_names()
    assert len(names) == len(LENGTH_UNITS)
    assert len(set(names)) == len(names)
    assert names[-1] == "inches (in)"


def test_open_dialog_does_not_ask_the_unit_of_a_step_file(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    path = tmp_path / "part.STEP"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    asked: list[object] = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: asked.append(args))
    loaded: list[tuple[Path, str | None]] = []

    def load_model(path: Path, source_unit: str | None = None) -> bool:
        loaded.append((path, source_unit))
        return True

    monkeypatch.setattr(window, "load_model", load_model)
    window.open_model_dialog()
    assert asked == []
    assert loaded == [(path, None)]


def test_cancelled_unit_dialog_loads_nothing(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_args: (str(tmp_path / "part.stl"), "")
    )
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: ("", False))
    loaded: list[object] = []
    monkeypatch.setattr(window, "load_model", lambda *args, **kwargs: loaded.append(args))
    window.open_model_dialog()
    assert loaded == []
    assert window.statusBar().currentMessage() == _READY_STATUS


def test_unreadable_model_file_shows_a_warning_and_keeps_the_view(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: warnings.append((box.windowTitle(), box.text()))
    )
    surface_before = window.surface_mesh
    actors_before = list(_plotter(window).renderer.actors) if window.plotter else []
    corrupt = tmp_path / "corrupt.stl"
    corrupt.write_bytes(b"this is not an STL file\x00\x01")
    missing = tmp_path / "missing.stl"
    broken_step = tmp_path / "broken.step"
    broken_step.write_text("not a step file\n", encoding="ascii")
    unsupported = tmp_path / "part.igs"
    unsupported.write_text("IGES\n", encoding="ascii")

    for path, unit in ((corrupt, "mm"), (missing, "mm"), (broken_step, None), (unsupported, None)):
        assert window.load_model(path, unit)
        _finish_job(window)
        title, text = warnings[-1]
        assert title == "Cannot open model"
        assert text.startswith(f"The file {path.name} could not be opened as a casting model:\n")
        assert window.statusBar().currentMessage() == _READY_STATUS
        assert window.surface_mesh is surface_before
        assert window.import_result is None
        if window.plotter is not None:
            assert list(window.plotter.renderer.actors) == actors_before
    assert warnings[-1][1].endswith("This file format is not supported.")
    assert "no reader for" not in warnings[-1][1]
    assert len(warnings) == 4


def test_cancelled_open_dialog_changes_nothing(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: ("", ""))
    loaded: list[Path] = []
    monkeypatch.setattr(window, "load_model", loaded.append)
    window.open_model_dialog()
    assert loaded == []
    assert window.statusBar().currentMessage() == _READY_STATUS


def test_window_without_3d_view_shows_why_in_both_languages(
    qapp: "QApplication",
    tmp_path: Path,
    translated: Translate,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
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
        path = _write_cube_stl(tmp_path / "part.stl", 0.05)
        assert window.load_model(path, "m")
        _finish_job(window)
        assert window.statusBar().currentMessage() == " ".join(
            [
                translated("pl", "Casting model: {name}.").format(name="part.stl"),
                translated("pl", _NOT_SAVED),
            ]
        )
    finally:
        try:
            dispose_window(qapp, window)
        finally:
            window._switcher.set_language("en")


def test_third_party_notices_open_the_installed_file(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    from mrfoundry.app import main_window as main_window_module

    notices = tmp_path / "THIRD-PARTY-NOTICES.txt"
    notices.write_text("notices", encoding="utf-8")
    opened: list[QUrl] = []
    monkeypatch.setattr(main_window_module, "notices_file", lambda: notices)

    def fake_open(url: QUrl) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", fake_open)
    window.licenses_action.trigger()
    assert opened == [QUrl.fromLocalFile(str(notices))]


def test_third_party_notices_missing_file_is_explained(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import main_window as main_window_module

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(main_window_module, "notices_file", lambda: None)
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda _parent, title, text: shown.append((title, text))),
    )
    window.licenses_action.trigger()
    assert len(shown) == 1
    assert shown[0][0] == "Third-party licenses"
    assert "not available in this run" in shown[0][1]


def test_third_party_notices_open_failure_is_reported(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import main_window as main_window_module

    shown: list[str] = []
    monkeypatch.setattr(main_window_module, "notices_file", lambda: tmp_path / "x.txt")
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda _url: False)
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda _parent, _title, text: shown.append(text))
    )
    window.licenses_action.trigger()
    assert shown == [f"The file could not be opened: {tmp_path / 'x.txt'}"]


def test_user_guide_opens_at_its_index(window: "MainWindow") -> None:
    from mrfoundry.app.help_viewer import user_guide_index

    window.user_guide_action.trigger()
    viewer = window.help_viewer
    assert viewer is not None
    assert viewer.isVisible()
    assert viewer.current_page() == user_guide_index()
    window.user_guide_action.trigger()  # a second time: the same window, shown again
    assert window.help_viewer is viewer


def test_help_actions_restore_a_minimized_window(window: "MainWindow") -> None:
    # Issue #804: the action only called show(), raise_() and activateWindow(), so a
    # minimized guide or shortcut list stayed minimized and nothing seemed to happen.
    from PySide6.QtCore import Qt

    for action, opened in (
        (window.user_guide_action, lambda: window.help_viewer),
        (window.keyboard_shortcuts_action, lambda: window.shortcuts_dialog),
    ):
        action.trigger()
        shown = opened()
        assert shown is not None
        shown.setWindowState(shown.windowState() | Qt.WindowState.WindowMaximized)
        shown.showMinimized()
        assert shown.windowState() & Qt.WindowState.WindowMinimized
        action.trigger()
        assert opened() is shown
        assert shown.isVisible()
        assert not shown.windowState() & Qt.WindowState.WindowMinimized
        assert shown.windowState() & Qt.WindowState.WindowMaximized  # other bits are kept


def test_user_guide_stays_available_while_a_job_runs(window: "MainWindow") -> None:
    window._worker = object()  # type: ignore[assignment]  # is_busy without a real job
    try:
        window._update_actions()
        assert window.is_busy
        assert not window.open_model_action.isEnabled()
        assert window.user_guide_action.isEnabled()
    finally:
        window._worker = None
        window._update_actions()


def test_user_guide_missing_is_explained(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import main_window as main_window_module

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(main_window_module, "user_guide_dir", lambda: tmp_path)
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, text: shown.append((title, text))),
    )
    window.user_guide_action.trigger()
    assert shown == [("User guide", f"The user guide is missing: {tmp_path}")]
    assert window.help_viewer is None


def test_user_guide_with_an_unreadable_first_page_is_explained(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import main_window as main_window_module

    index = tmp_path / "README.md"
    index.write_bytes(b"# Guide \xff\xfe")
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(main_window_module, "user_guide_dir", lambda: tmp_path)
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, text: shown.append((title, text))),
    )
    window.user_guide_action.trigger()
    assert shown == [("User guide", f"The file could not be opened: {index}")]
    assert window.help_viewer is None
    assert any("codec can't decode byte 0xff" in message for message in caplog.messages)


def test_about_qt_action_shows_the_qt_dialog(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    parents: list[object] = []
    monkeypatch.setattr(QMessageBox, "aboutQt", staticmethod(lambda parent: parents.append(parent)))
    window.about_qt_action.trigger()
    assert parents == [window]


def test_finding_hot_spots_twice_replaces_the_markers(window: "MainWindow") -> None:
    """The second analysis removes the first one's sphere and label actors."""
    from mrfoundry.app.analysis_resolution import AnalysisResolution
    from mrfoundry.geometry import SurfaceMesh, t0

    boxes = (
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
        ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
    )
    mesh = t0.boxes_union_mesh(boxes)
    window.show_surface(SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False))
    assert window.start_analysis(AnalysisResolution(spacing_mm=5.0))
    _finish_job(window)

    assert window.find_hot_spots()
    _finish_job(window)
    first = window.zone_markers
    assert first is not None
    assert first.actor_count > 0
    actors_after_first = len(_plotter(window).renderer.actors)

    assert window.find_hot_spots()
    _finish_job(window)
    second = window.zone_markers
    assert second is not None
    assert second is not first
    assert first.actor_count == 0
    assert len(_plotter(window).renderer.actors) == actors_after_first
