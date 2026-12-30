"""No two entries of one menu of the main window share a keyboard mnemonic (needs Qt).

Alt+letter opens a menu of the menu bar, and a letter typed in an open menu picks its entry.
When two entries of one menu share the letter, the key only moves between them, so every menu
and submenu is checked in English and in Polish. The menu bar titles against the docked panels
are checked in ``test_app_projects.py``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

_RECENT_PROJECT_NAMES = ("first.mrf", "second.mrf")
"""Two entries in File > Open recent, so the list is checked with its numbered entries."""


def mnemonic(text: str) -> str | None:
    """The access key of a menu text in lower case, or ``None`` when it has none.

    ``&&`` is a literal ampersand; the first single ``&`` marks the key, as in Qt.
    """
    index = 0
    while index < len(text) - 1:
        if text[index] == "&":
            if text[index + 1] != "&":
                return text[index + 1].casefold()
            index += 2
        else:
            index += 1
    return None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("&File", "f"),
        ("Open &recent", "r"),
        ("Znajdź &gorące węzły", "g"),
        ("&Źródło", "ź"),
        ("Plain text", None),
        ("Fish && chips", None),
        ("Fish && &chips", "c"),
        ("&&&Odd", "o"),
        ("Trailing &", None),
    ],
)
def test_mnemonic_reads_the_access_key(text: str, expected: str | None) -> None:
    assert mnemonic(text) == expected


def _duplicates(widget: QWidget, path: str) -> list[str]:
    """Duplicate keys among the visible entries of ``widget`` and, recursively, its submenus."""
    from PySide6.QtWidgets import QMenu

    owners: dict[str, list[str]] = {}
    found: list[str] = []
    for action in widget.actions():
        if action.isSeparator() or not action.isVisible():
            continue
        key = mnemonic(action.text())
        if key is not None:
            owners.setdefault(key, []).append(action.text())
        submenu = action.menu()
        if isinstance(submenu, QMenu):
            found.extend(_duplicates(submenu, f"{path} > {action.text()}"))
    for key, texts in owners.items():
        if len(texts) > 1:
            found.append(f"{path}: {key!r} in {texts}")
    return found


def _menu_count(widget: QWidget) -> int:
    from PySide6.QtWidgets import QMenu

    count = 0
    for action in widget.actions():
        submenu = action.menu()
        if isinstance(submenu, QMenu):
            count += 1 + _menu_count(submenu)
    return count


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.recent_projects import add_recent_project

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    for name in _RECENT_PROJECT_NAMES:
        add_recent_project(settings, tmp_path / name)
    main_window = create_main_window(qapp, settings, language="en")
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # The window is really deleted, and before the language changes: every window that is left
    # alive is translated and laid out again at each change of the language in a later test.
    try:
        dispose_window(qapp, main_window)
    finally:
        main_window._switcher.set_language("en")


@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_two_entries_of_one_menu_share_a_mnemonic(window: MainWindow, language: str) -> None:
    window.set_language(language)
    # a language that fails to load leaves the window in English: that must not pass as Polish
    assert window.language_actions[language].isChecked()
    assert (window.file_menu.title() == "&File") == (language == "en")
    menu_bar = window.menuBar()
    # the walk reaches the menus and the submenus (Open recent, Foundry profile) of the window
    assert _menu_count(menu_bar) >= 8
    assert len(window.recent_project_actions) == len(_RECENT_PROJECT_NAMES)
    assert _duplicates(menu_bar, "menu bar") == []


@pytest.mark.gui
def test_a_duplicate_in_a_submenu_is_found(window: MainWindow) -> None:
    """The check itself: a second key in File > Open recent is reported."""
    window.clear_recent_action.setText("&1 again")
    found = _duplicates(window.menuBar(), "menu bar")
    assert len(found) == 1
    assert "'1'" in found[0]
    assert window.recent_menu.title() in found[0]
