"""Number mnemonics of the Orientation > Mold top entries (needs Qt).

The six mold-top entries share their first letters (+X and -X, +Y and -Y, +Z and -Z) in
English and in Polish, so a letter cannot pick one of them in the open menu. Each entry gets
a number mnemonic ``&1`` ... ``&6`` in the order of ``MOLD_TOP_LABELS`` instead, the way
File > Open recent numbers its entries. The number is added outside ``tr()``, so the
translated text of each entry is unchanged apart from the prefix.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


def mnemonic(text: str) -> str | None:
    """The access key of a menu text in lower case, or ``None`` (as in ``test_menu_mnemonics``).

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


def _translate(language: str, context: str, source: str) -> str:
    """``source`` translated with the compiled translation file of ``language``."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary(language)))
    text = translator.translate(context, source)
    assert text, f"no {language} translation for {source!r}"
    return text


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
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


def _expected_texts(language: str) -> list[str]:
    from mrfoundry.app.project_panel import MOLD_TOP_LABELS

    template = "Mold top: {direction}"
    if language != "en":
        template = _translate(language, "MainWindow", template)
        assert template != "Mold top: {direction}"
    return [
        f"&{number} {template.format(direction=label)}"
        for number, label in enumerate(MOLD_TOP_LABELS.values(), start=1)
    ]


@pytest.mark.gui
def test_mold_top_entries_are_numbered_in_both_languages(window: MainWindow) -> None:
    from mrfoundry.app.project_panel import MOLD_TOP_LABELS

    assert list(window.mold_top_actions) == list(MOLD_TOP_LABELS)
    expected_en = _expected_texts("en")
    assert expected_en[0] == "&1 Mold top: +X"
    assert expected_en[-1] == "&6 Mold top: \N{MINUS SIGN}Z"

    def texts() -> list[str]:
        return [action.text() for action in window.mold_top_actions.values()]

    assert texts() == expected_en
    window.set_language("pl")
    assert window.language_actions["pl"].isChecked()
    assert texts() == _expected_texts("pl")
    # switching back gives the English texts again, with one prefix each (not "&1 &1 ...")
    window.set_language("en")
    assert window.language_actions["en"].isChecked()
    assert texts() == expected_en


@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_two_orientation_entries_share_a_mnemonic(window: MainWindow, language: str) -> None:
    window.set_language(language)
    assert window.language_actions[language].isChecked()
    entries = [
        action
        for action in window.orientation_menu.actions()
        if not action.isSeparator() and action.isVisible()
    ]
    keys = [mnemonic(action.text()) for action in entries]
    # every mold-top entry has its number, and no key is used twice in the menu
    assert [mnemonic(action.text()) for action in window.mold_top_actions.values()] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
    ]
    present = [key for key in keys if key is not None]
    assert len(present) == len(set(present)), [action.text() for action in entries]
