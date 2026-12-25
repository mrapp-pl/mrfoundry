"""Help menu of the main window (:mod:`mrfoundry.app.main_window_help`).

The behavior of the Help menu actions is tested in ``test_main_window.py``; these tests
check that the ``MainWindow`` methods delegate to the module and that the texts keep the
``MainWindow`` translation context.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_HELP_FUNCTIONS = (
    "about_title",
    "about_text",
    "show_about",
    "show_user_guide",
    "show_keyboard_shortcuts",
    "show_third_party_notices",
    "show_about_qt",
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
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    created.set_language("en")
    dispose_window(qapp, created)


def test_about_texts_are_the_same_through_the_window_and_the_module(
    window: "MainWindow",
) -> None:
    from mrfoundry.app import main_window_help

    assert window.about_title() == main_window_help.about_title(window)
    assert window.about_text() == main_window_help.about_text(window)
    window.set_language("pl")  # the texts keep the MainWindow translation context
    assert window.about_title() == main_window_help.about_title(window)
    assert window.about_title() != "About mrFOUNDRY Cast Design"
    assert window.about_text() == main_window_help.about_text(window)


@pytest.mark.parametrize("name", _HELP_FUNCTIONS)
def test_every_help_method_delegates_to_the_module(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from mrfoundry.app import main_window_help

    calls: list[object] = []

    def record(w: object) -> str:
        calls.append(w)
        return name

    monkeypatch.setattr(main_window_help, name, record)
    result = getattr(window, name)()
    assert calls == [window]
    if name.startswith("about_"):
        assert result == name


def test_about_dialog_shows_the_window_texts(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[object, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "about",
        staticmethod(lambda parent, title, text: shown.append((parent, title, text))),
    )
    window.about_action.trigger()
    assert shown == [(window, window.about_title(), window.about_text())]


def test_a_guide_that_moved_replaces_the_open_guide_window(
    qapp: "QApplication",
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    from mrfoundry.app import main_window as main_window_module

    folders = [tmp_path / "old", tmp_path / "new"]
    for folder in folders:
        folder.mkdir()
        (folder / "README.md").write_text(f"The {folder.name} guide.\n", encoding="utf-8")

    viewers = []
    for folder in folders:
        monkeypatch.setattr(main_window_module, "user_guide_dir", lambda folder=folder: folder)
        window.user_guide_action.trigger()
        viewer = window.help_viewer
        assert viewer is not None
        assert viewer.isVisible()
        assert viewer.browser.toPlainText() == f"The {folder.name} guide."
        viewers.append(viewer)

    old, new = viewers
    assert old is not new
    assert not old.isVisible()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert not isValid(old)
    assert isValid(new)
