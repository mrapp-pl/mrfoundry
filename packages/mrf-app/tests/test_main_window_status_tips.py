"""Every entry of the File, Language and Help menus has a status tip in both languages (#1312).

Hovering a menu entry shows its status tip in the status bar. The entries of a submenu
(File > Open recent, File > Foundry profile) are checked as well; separators have no tip.
The window uses fresh settings in ``tmp_path``, so File > Open recent holds no projects.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMenu

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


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
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.set_language("en")
    dispose_window(qapp, main_window)


def _entries(menu: QMenu) -> list[QAction]:
    """Return the actions of ``menu`` and of its submenus, without separators.

    A submenu is replaced by its own entries: its title action opens it and needs no tip.
    """
    from PySide6.QtWidgets import QMenu

    entries: list[QAction] = []
    for action in menu.actions():
        if action.isSeparator():
            continue
        submenu = action.menu()
        if isinstance(submenu, QMenu):
            entries.extend(_entries(submenu))
        else:
            entries.append(action)
    return entries


def _tips(window: MainWindow) -> dict[str, str]:
    """Return the status tip of every File, Language and Help menu entry, by entry text."""
    menus = (window.file_menu, window.language_menu, window.help_menu)
    return {action.text(): action.statusTip() for menu in menus for action in _entries(menu)}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_file_language_and_help_entry_has_a_status_tip(
    window: MainWindow, language: str
) -> None:
    window.set_language(language)
    # a language that fails to load leaves the window in English: that must not pass as Polish
    assert window.language_actions[language].isChecked()
    tips = _tips(window)
    for action in (
        window.quit_action,
        window.about_action,
        window.licenses_action,
        window.about_qt_action,
        *window.language_actions.values(),
    ):
        assert action.text() in tips
    missing = sorted(text for text, tip in tips.items() if not tip.strip())
    assert missing == []


def test_the_new_status_tips_are_translated(window: MainWindow) -> None:
    actions = (
        window.quit_action,
        window.about_action,
        window.licenses_action,
        window.about_qt_action,
        *window.language_actions.values(),
    )
    english = [action.statusTip() for action in actions]
    window.set_language("pl")
    assert window.language_actions["pl"].isChecked()
    polish = [action.statusTip() for action in actions]
    for english_tip, polish_tip in zip(english, polish, strict=True):
        assert polish_tip
        assert polish_tip != english_tip


def test_each_language_entry_names_its_language(window: MainWindow) -> None:
    from mrfoundry.app.languages import LANGUAGE_NAMES

    for language in ("en", "pl"):
        window.set_language(language)
        for code, action in window.language_actions.items():
            assert LANGUAGE_NAMES[code] in action.statusTip()
        tips = [action.statusTip() for action in window.language_actions.values()]
        assert len(set(tips)) == len(tips)
