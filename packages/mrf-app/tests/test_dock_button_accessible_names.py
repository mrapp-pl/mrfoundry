"""Accessible names of the title-bar buttons of the side panels after a language switch.

Qt names the float and close buttons of a dock widget from its own catalog only when the
dock is created; the window sets them again on a language change, so screen readers
announce them in the current language.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_BUTTONS = (
    ("qt_dockwidget_floatbutton", "Float", "Undocks and re-attaches the dock widget"),
    ("qt_dockwidget_closebutton", "Close", "Closes the dock widget"),
)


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


def _texts(window: "MainWindow") -> list[tuple[str, str, str, str]]:
    """``(panel, button, accessible name, accessible description)`` for every button."""
    from PySide6.QtWidgets import QAbstractButton

    texts = []
    for dock in window.panel_view_actions:
        for object_name, _, _ in _BUTTONS:
            button = dock.findChild(QAbstractButton, object_name)
            assert button is not None, (dock.objectName(), object_name)
            texts.append(
                (
                    dock.objectName(),
                    object_name,
                    button.accessibleName(),
                    button.accessibleDescription(),
                )
            )
    return texts


def _expected(window: "MainWindow") -> list[tuple[str, str, str, str]]:
    """The same list with Qt's texts in the current language."""
    from PySide6.QtCore import QCoreApplication

    return [
        (
            dock.objectName(),
            object_name,
            QCoreApplication.translate("QDockWidget", name),
            QCoreApplication.translate("QDockWidget", description),
        )
        for dock in window.panel_view_actions
        for object_name, name, description in _BUTTONS
    ]


def test_the_title_bar_buttons_follow_the_language(
    qapp: "QApplication", window: "MainWindow"
) -> None:
    from PySide6.QtCore import QCoreApplication

    assert len(window.panel_view_actions) == 8
    english = _texts(window)
    assert english == _expected(window)
    assert {(name, description) for _, _, name, description in english} == {
        ("Float", "Undocks and re-attaches the dock widget"),
        ("Close", "Closes the dock widget"),
    }

    window.set_language("pl")
    qapp.processEvents()
    float_pl = QCoreApplication.translate("QDockWidget", "Float")
    if float_pl == "Float":
        pytest.skip("Qt's own Polish catalog (qtbase_pl.qm) is not installed")
    assert _texts(window) == _expected(window)
    assert {
        name
        for _, object_name, name, _ in _texts(window)
        if object_name == "qt_dockwidget_floatbutton"
    } == {float_pl}

    window.set_language("en")
    qapp.processEvents()
    assert _texts(window) == english
