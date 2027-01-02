"""Accessible names of the scroll areas of the side panels and of the 3D view (#2365).

The window gives these widgets the keyboard focus to show a result or to let the user pick a
point, and Tab reaches the scroll areas, so a screen reader needs their names. The names follow
the UI language.
"""

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

# The title of every side panel, by its object name: English, Polish.
_TITLES = {
    "modelPanel": ("Casting model", "Model odlewu"),
    "projectPanel": ("Project", "Projekt"),
    "partingPlanePanel": ("Parting plane", "Płaszczyzna podziału"),
    "workflowStepsPanel": ("Workflow steps", "Kroki pracy"),
    "fieldPanel": ("Distance field", "Pole odległości"),
    "feedingZonePanel": ("Feeding zones", "Strefy zasilania"),
    "gatingInputPanel": ("Gating inputs", "Dane układu wlewowego"),
    "gatingResultPanel": ("Gating calculation", "Obliczenie układu wlewowego"),
    "riserPanel": ("Risers", "Nadlewy"),
    "gatingPartsPanel": ("Gating system", "Układ wlewowy"),
    "chillPanel": ("Chills", "Ochładzalniki"),
    "riserProposalPanel": ("Riser proposals", "Propozycje nadlewów"),
}


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[str, bool], "MainWindow"]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    windows: list[MainWindow] = []

    def make(language: str, view_3d: bool) -> "MainWindow":
        window = create_main_window(qapp, settings, language=language, view_3d=view_3d)
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.set_language("en")
        dispose_window(qapp, window)


def _scroll_area_names(window: "MainWindow") -> dict[str, str]:
    """The accessible name of the scroll area of every side panel, by the panel's object name."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea

    names = {}
    for dock in window.panel_view_actions:
        area = dock.widget()
        assert isinstance(area, QScrollArea), dock.objectName()
        assert area.focusPolicy() & Qt.FocusPolicy.TabFocus, dock.objectName()
        names[dock.objectName()] = area.accessibleName()
    return names


def _titles(column: int) -> dict[str, str]:
    return {panel: titles[column] for panel, titles in _TITLES.items()}


@pytest.mark.parametrize(("start", "other"), [("en", "pl"), ("pl", "en")])
def test_the_scroll_area_of_every_side_panel_has_the_title_of_its_panel(
    qapp: "QApplication",
    make_window: Callable[[str, bool], "MainWindow"],
    start: str,
    other: str,
) -> None:
    columns = {"en": 0, "pl": 1}
    window = make_window(start, False)
    assert _scroll_area_names(window) == _titles(columns[start])
    window.set_language(other)
    qapp.processEvents()
    assert _scroll_area_names(window) == _titles(columns[other])
    window.set_language(start)
    qapp.processEvents()
    assert _scroll_area_names(window) == _titles(columns[start])


# As in test_view_3d_keys.py: a Windows machine with a screen runs this test.
@pytest.mark.skipif(
    sys.platform == "win32" and "CI" in os.environ,
    reason="the Windows CI runners cannot create a VTK OpenGL context",
)
def test_the_3d_view_has_a_name_in_both_languages(
    qapp: "QApplication", make_window: Callable[[str, bool], "MainWindow"]
) -> None:
    window = make_window("en", True)
    assert window.plotter is not None
    assert window.plotter.accessibleName() == "3D view"
    window.set_language("pl")
    qapp.processEvents()
    assert window.plotter.accessibleName() == "Widok 3D"
    window.set_language("en")
    qapp.processEvents()
    assert window.plotter.accessibleName() == "3D view"
