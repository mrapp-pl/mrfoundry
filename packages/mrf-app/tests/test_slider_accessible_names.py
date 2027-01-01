"""Accessible names of the slice slider and the parting-plane slider.

Screen readers read a slider by its accessible name; the names follow the UI language.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    yield main_window
    main_window.set_language("en")
    dispose_window(qapp, main_window)


def _names(window: "MainWindow") -> list[str]:
    return [
        window.field_panel.slider.accessibleName(),
        window.parting_plane_panel.offset_slider.accessibleName(),
    ]


def test_the_sliders_carry_accessible_names_in_both_languages(
    qapp: "QApplication", window: "MainWindow"
) -> None:
    assert _names(window) == ["Slice layer", "Height along the mold top"]
    window.set_language("pl")
    qapp.processEvents()
    assert _names(window) == ["Warstwa przekroju", "Wysokość w kierunku góry formy"]
    window.set_language("en")
    qapp.processEvents()
    assert _names(window) == ["Slice layer", "Height along the mold top"]
