"""The Language menu entries carry a keyboard mnemonic; the language names stay plain (#1266).

Alt+L opens the Language menu and a letter picks its entry. The ``&`` is added when the
actions are built, so :data:`~mrfoundry.app.languages.LANGUAGE_NAMES` keeps the plain names
that the user docs quote (see ``test_docs_ui_quotes.py``).
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.languages import LANGUAGE_NAMES

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


def test_the_language_names_stay_plain() -> None:
    # test_docs_ui_quotes.py allows these two quotes as the plain names, without "&"
    assert LANGUAGE_NAMES == {"en": "English", "pl": "Polski"}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("English", "&English"),
        ("Polski", "&Polski"),
        ("Bokmål", "&Bokmål"),
        ("A&B", "&A&&B"),
        ("&Odd", "&&&Odd"),
    ],
)
def test_language_menu_text_marks_the_first_letter(name: str, expected: str) -> None:
    from mrfoundry.app.main_window import language_menu_text

    assert language_menu_text(name) == expected


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.set_language("en")
    main_window.close()
    qapp.processEvents()


@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_language_entries_have_mnemonics(window: MainWindow, language: str) -> None:
    window.set_language(language)
    # a language that fails to load leaves the window in English: that must not pass as Polish
    assert window.language_actions[language].isChecked()
    assert window.language_menu.title() == ("&Language" if language == "en" else "&Język")
    texts = [action.text() for action in window.language_menu.actions()]
    assert texts == ["&English", "&Polski"]
    assert window.language_actions["en"].text() == "&English"
    assert window.language_actions["pl"].text() == "&Polski"
    # the plain names, as the docs quote them, are unchanged
    assert LANGUAGE_NAMES == {"en": "English", "pl": "Polski"}
