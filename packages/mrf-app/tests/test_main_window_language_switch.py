"""A language switch sets the texts of the window and of its panels at once, and once only.

Qt posts a ``LanguageChange`` event to every top-level widget when a translator is installed.
The window must not wait for it, and must not set the texts again when it comes (issue #2691).
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_PANEL_TITLES = {
    "project_panel": ("Project", "Projekt"),
    "parting_plane_panel": ("Parting plane", "Płaszczyzna podziału"),
    "workflow_steps_panel": ("Workflow steps", "Kroki pracy"),
    "model_panel": ("Casting model", "Model odlewu"),
    "field_panel": ("Distance field", "Pole odległości"),
    "feeding_zone_panel": ("Feeding zones", "Strefy zasilania"),
    "gating_input_panel": ("Gating inputs", "Dane układu wlewowego"),
    "gating_result_panel": ("Gating calculation", "Obliczenie układu wlewowego"),
    "riser_proposal_panel": ("Riser proposals", "Propozycje nadlewów"),
}


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.set_language("en")
    dispose_window(qapp, main_window)


@pytest.fixture
def calls(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Count the calls of ``retranslate_ui`` of the window, its panels and its dialog.

    Windows that other tests left alive get the event as well; their calls are not counted.
    """
    window.show_keyboard_shortcuts()
    counter: Counter[str] = Counter()
    for name in ("window", "shortcuts_dialog", *_PANEL_TITLES):
        target = window if name == "window" else getattr(window, name)
        kind: Any = type(target)

        def counted(
            widget: object,
            _name: str = name,
            _target: object = target,
            _set_texts: Callable[[object], None] = kind.retranslate_ui,
        ) -> None:
            if widget is _target:
                counter[_name] += 1
            _set_texts(widget)

        monkeypatch.setattr(kind, "retranslate_ui", counted)
    return counter


def _titles(window: MainWindow) -> dict[str, str]:
    return {name: getattr(window, name).windowTitle() for name in _PANEL_TITLES}


@pytest.mark.parametrize("floating", [False, True])
def test_a_switch_sets_the_texts_of_every_panel_once_and_at_once(
    qapp: QApplication, window: MainWindow, calls: Counter[str], floating: bool
) -> None:
    # A floating panel is a window of its own: Qt posts one more event to it.
    for name in ("project_panel", "feeding_zone_panel"):
        getattr(window, name).setFloating(floating)
        getattr(window, name).show()
    qapp.processEvents()
    once = dict.fromkeys(("window", "shortcuts_dialog", *_PANEL_TITLES), 1)
    for index, language in ((1, "pl"), (0, "en"), (1, "pl")):
        calls.clear()
        window.set_language(language)
        assert dict(calls) == once
        assert _titles(window) == {name: titles[index] for name, titles in _PANEL_TITLES.items()}
        assert window.file_menu.title() == ("&File", "&Plik")[index]
        dialog = window.shortcuts_dialog
        assert dialog is not None
        # The rows repeat the menu texts, so the window has to set those first.
        assert dialog.row_texts(0)[0] == window.new_project_action.text().replace("&", "")
        qapp.processEvents()
        assert dict(calls) == once, "the event that Qt posted set the texts again"


@pytest.mark.parametrize("name", ["window", "project_panel", "model_panel", "gating_result_panel"])
def test_an_error_in_the_texts_of_one_widget_is_reported_and_the_others_are_set(
    qapp: QApplication, window: MainWindow, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Without the report the process ends, or the log says nothing."""
    reported: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _kind, error, _trace: reported.append(error))
    error = RuntimeError("invented")

    def fail(_widget: object) -> None:
        raise error

    target = window if name == "window" else getattr(window, name)
    with monkeypatch.context() as patch:
        patch.setattr(type(target), "retranslate_ui", fail)
        window.set_language("pl")
        qapp.processEvents()
    assert error in reported
    expected = {panel: titles[1] for panel, titles in _PANEL_TITLES.items()}
    if name != "window":
        expected[name] = _PANEL_TITLES[name][0]
    assert _titles(window) == expected
    assert "retranslate_ui" not in vars(target)


def test_a_widget_outside_the_window_still_gets_the_event(
    qapp: QApplication, window: MainWindow
) -> None:
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QWidget

    class Watcher(QObject):
        changes = 0

        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.LanguageChange:
                self.changes += 1
            return super().eventFilter(watched, event)

    other = QWidget()
    watcher = Watcher()
    other.installEventFilter(watcher)
    try:
        window.set_language("pl")
        qapp.processEvents()
        assert watcher.changes == 1
    finally:
        other.deleteLater()
