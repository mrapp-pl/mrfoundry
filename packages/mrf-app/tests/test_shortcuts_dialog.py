"""Help > Keyboard shortcuts and the user guide page list ``WINDOW_SHORTCUTS`` (issue #658)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, key_sequences, without_mnemonic

if TYPE_CHECKING:
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.shortcuts_dialog import ShortcutsDialog

REPO = Path(__file__).resolve().parents[3]
PAGE = REPO / "docs/user/keyboard-shortcuts.md"
GUIDE_INDEX = REPO / "docs/user/README.md"
_TABLE_HEADER = "| Menu | Action | Keys on Windows |"
_FALLBACK_MARK = " (fallback)"


def test_without_mnemonic_drops_the_ampersand_as_qt_draws_it() -> None:
    assert without_mnemonic("&New project from model...") == "New project from model..."
    assert without_mnemonic("About &Qt") == "About Qt"
    assert without_mnemonic("Zapi&sz") == "Zapisz"
    assert without_mnemonic("Drag && drop") == "Drag & drop"
    assert without_mnemonic("&&&Edit") == "&Edit"
    assert without_mnemonic("Trailing&") == "Trailing"
    assert without_mnemonic("") == ""


def _page_rows() -> list[tuple[str, str, str]]:
    """The rows of the table of the page: menu, action and the keys on Windows."""
    lines = PAGE.read_text(encoding="utf-8").splitlines()
    start = lines.index(_TABLE_HEADER) + 2  # skip the header and its |---| line
    rows: list[tuple[str, str, str]] = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        assert len(cells) == 3, line
        rows.append((cells[0], cells[1], cells[2]))
    return rows


def test_the_user_guide_links_the_page() -> None:
    assert re.search(r"\]\(keyboard-shortcuts\.md\)", GUIDE_INDEX.read_text(encoding="utf-8"))


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield window
    window.set_language("en")
    dispose_window(qapp, window)


def _labels(window: MainWindow) -> list[str]:
    return [without_mnemonic(getattr(window, name).text()) for name in WINDOW_SHORTCUTS]


def _native(keys: list[QKeySequence]) -> list[str]:
    from PySide6.QtGui import QKeySequence

    return [key.toString(QKeySequence.SequenceFormat.NativeText) for key in keys]


@pytest.mark.gui
def test_the_page_names_exactly_the_actions_of_the_table(window: MainWindow) -> None:
    page_actions = [action for _menu, action, _keys in _page_rows()]
    labels = _labels(window)
    for label in labels:
        assert label in page_actions, f"{label!r} is missing from {PAGE.name}"
    for action in page_actions:
        assert action in labels, f"{PAGE.name} names {action!r}, which has no shortcut"
    assert page_actions == labels  # and in table order, as the dialog shows them


@pytest.mark.gui
def test_the_page_gives_the_fallback_keys(window: MainWindow) -> None:
    rows = {action: keys for _menu, action, keys in _page_rows()}
    for label, shortcut in zip(_labels(window), WINDOW_SHORTCUTS.values(), strict=True):
        if shortcut.custom_key is not None:  # the same key everywhere: not a fallback
            assert rows[label] == shortcut.custom_key, label
        elif shortcut.fallback is None:
            assert not rows[label].endswith(_FALLBACK_MARK), label
        else:
            assert rows[label] == shortcut.fallback + _FALLBACK_MARK, label


def test_the_reference_page_names_every_custom_key() -> None:
    # docs/desktop-app.md describes the menus; it must not miss or deny a custom key.
    text = " ".join((REPO / "docs/desktop-app.md").read_text(encoding="utf-8").split())
    for name, shortcut in WINDOW_SHORTCUTS.items():
        if shortcut.custom_key is not None:
            assert shortcut.custom_key in text, name
    assert "The entry itself has no key" not in text


@pytest.mark.gui
def test_the_help_menu_opens_the_shortcut_list(window: MainWindow) -> None:
    from mrfoundry.app.shortcuts_dialog import ShortcutsDialog

    help_actions = window.help_menu.actions()
    user_guide = help_actions.index(window.user_guide_action)
    assert help_actions[user_guide + 1] is window.keyboard_shortcuts_action
    assert window.keyboard_shortcuts_action.text() == "&Keyboard shortcuts"
    assert window.keyboard_shortcuts_action.statusTip() == (
        "List the keyboard shortcuts of the window"
    )
    # Its custom key comes from the table (issue #1349).
    assert window.keyboard_shortcuts_action.shortcuts() == key_sequences(
        WINDOW_SHORTCUTS["keyboard_shortcuts_action"]
    )
    assert window.shortcuts_dialog is None

    window.keyboard_shortcuts_action.trigger()
    dialog = window.shortcuts_dialog
    assert isinstance(dialog, ShortcutsDialog)
    assert dialog.isVisible()
    assert not dialog.isModal()
    assert dialog.windowTitle() == "Keyboard shortcuts"
    window.keyboard_shortcuts_action.trigger()  # a second time shows the same window
    assert window.shortcuts_dialog is dialog


@pytest.mark.gui
def test_the_rows_are_the_table_with_menu_texts_and_native_keys(window: MainWindow) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    assert dialog.shortcut_list.headerItem().text(0) == "Action"
    assert dialog.shortcut_list.headerItem().text(1) == "Keys"
    assert dialog.row_count() == len(WINDOW_SHORTCUTS)
    for index, (label, shortcut) in enumerate(
        zip(_labels(window), WINDOW_SHORTCUTS.values(), strict=True)
    ):
        keys = _native(key_sequences(shortcut))
        assert keys, label  # every action of the table has a key on this platform
        action_text, keys_text, _condition = dialog.row_texts(index)
        assert action_text == label
        assert "&" not in action_text
        assert keys_text.split("; ") == keys
    assert dialog.row_texts(0)[0] == "New project from model..."


@pytest.mark.gui
def test_an_action_without_a_key_says_so(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    last = list(WINDOW_SHORTCUTS.values())[-1]
    monkeypatch.setattr(
        "mrfoundry.app.shortcuts_dialog.key_sequences",
        lambda s: [] if s is last else key_sequences(s),
    )
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    assert dialog.row_texts(dialog.row_count() - 1)[1] == "No key on this system"
    assert all(dialog.row_texts(index)[1] for index in range(dialog.row_count()))
    window.set_language("pl")
    assert dialog.row_texts(dialog.row_count() - 1)[1] == "Brak skrótu w tym systemie"


@pytest.mark.gui
def test_the_list_follows_a_language_switch(window: MainWindow, qapp: QApplication) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    window.set_language("pl")
    qapp.processEvents()  # the LanguageChange event that Qt posts too
    assert window.keyboard_shortcuts_action.text() == "&Skróty klawiszowe"
    assert window.keyboard_shortcuts_action.statusTip() == ("Pokaż listę skrótów klawiszowych okna")
    assert dialog.windowTitle() == "Skróty klawiszowe"
    assert dialog.shortcut_list.headerItem().text(0) == "Polecenie"
    assert dialog.shortcut_list.headerItem().text(1) == "Klawisze"
    assert dialog.row_texts(0)[0] == "Nowy projekt z modelu..."
    assert [dialog.row_texts(i)[0] for i in range(dialog.row_count())] == _labels(window)
    for index, shortcut in enumerate(WINDOW_SHORTCUTS.values()):
        assert dialog.row_texts(index)[1].split("; ") == _native(key_sequences(shortcut))
    window.set_language("en")
    assert dialog.windowTitle() == "Keyboard shortcuts"
    assert dialog.row_texts(0)[0] == "New project from model..."


@pytest.mark.gui
def test_the_list_is_named_after_the_dialog_in_both_languages(
    window: MainWindow, qapp: QApplication
) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    assert dialog.shortcut_list.accessibleName() == "Keyboard shortcuts"
    assert dialog.shortcut_list.accessibleName() == dialog.windowTitle()
    window.set_language("pl")
    qapp.processEvents()  # the LanguageChange event that Qt posts too
    assert dialog.shortcut_list.accessibleName() == "Skróty klawiszowe"
    assert dialog.shortcut_list.accessibleName() == dialog.windowTitle()
    window.set_language("en")
    assert dialog.shortcut_list.accessibleName() == "Keyboard shortcuts"


@pytest.mark.gui
def test_an_entry_with_a_custom_key_is_listed_with_it(
    window: MainWindow, qapp: QApplication
) -> None:
    from PySide6.QtGui import QKeySequence

    from mrfoundry.app.shortcuts import Shortcut
    from mrfoundry.app.shortcuts_dialog import ShortcutsDialog

    # A table of the test, not the window's: no action of the window gets a new key here.
    custom = "Ctrl+Shift+F12"
    table = {
        "save_project_action": WINDOW_SHORTCUTS["save_project_action"],
        "user_guide_action": Shortcut(fallback=custom),
    }
    actions = {name: getattr(window, name) for name in table}
    dialog = ShortcutsDialog(actions, window, shortcuts=table)
    try:
        assert dialog.row_count() == len(table)
        assert dialog.row_texts(1) == ["User guide", _native([QKeySequence(custom)])[0], ""]
        assert dialog.row_texts(0)[1].split("; ") == _native(
            key_sequences(table["save_project_action"])
        )
        window.set_language("pl")
        qapp.processEvents()  # the LanguageChange event that reaches the dialog
        assert dialog.row_texts(1) == [
            "Podręcznik użytkownika",
            _native([QKeySequence(custom)])[0],
            "",
        ]
    finally:
        dialog.deleteLater()
    # The window's own shortcuts are unchanged.
    assert window.user_guide_action.shortcuts() == key_sequences(
        WINDOW_SHORTCUTS["user_guide_action"]
    )


_CONDITION = {
    "en": "Only while the 3D view has the focus",
    "pl": "Tylko gdy widok 3D ma fokus",
}


def _assert_conditions(dialog: ShortcutsDialog, expected: list[str]) -> None:
    """Check the condition of each row, on the screen and as a screen reader gets it.

    The screen reader gets the keys and the condition with the action, the only cell of the
    row that the arrow keys reach.
    """
    from PySide6.QtGui import QAccessible

    interface = QAccessible.queryAccessibleInterface(dialog.shortcut_list)
    columns = dialog.shortcut_list.columnCount()
    assert dialog.row_count() == len(expected)
    for index, condition in enumerate(expected):
        action, keys, shown = dialog.row_texts(index)
        assert shown == condition, action
        cell = interface.child((index + 1) * columns)  # the header is the first row
        assert cell.text(QAccessible.Text.Name) == action
        assert cell.text(QAccessible.Text.Description) == (
            f"{keys}. {condition}" if condition else keys
        )


@pytest.mark.gui
def test_the_keys_that_need_the_focused_3d_view_are_marked(
    window: MainWindow, qapp: QApplication
) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    limited = [shortcut.view_3d_only for shortcut in WINDOW_SHORTCUTS.values()]
    assert any(limited)
    assert not all(limited)
    for language, header in (("en", "Condition"), ("pl", "Warunek"), ("en", "Condition")):
        window.set_language(language)
        qapp.processEvents()  # the LanguageChange event that Qt posts too
        assert dialog.shortcut_list.headerItem().text(2) == header
        _assert_conditions(dialog, [_CONDITION[language] if only else "" for only in limited])


@pytest.mark.gui
def test_the_mark_comes_from_the_entry_and_not_from_its_name(window: MainWindow) -> None:
    from mrfoundry.app.shortcuts import Shortcut
    from mrfoundry.app.shortcuts_dialog import ShortcutsDialog

    # The marks are the other way round than in the window's table.
    table = {
        "rotate_left_15_action": Shortcut(fallback="Left"),
        "user_guide_action": Shortcut("HelpContents", view_3d_only=True),
    }
    actions = {name: getattr(window, name) for name in table}
    dialog = ShortcutsDialog(actions, window, shortcuts=table)
    try:
        _assert_conditions(dialog, ["", _CONDITION["en"]])
    finally:
        dialog.deleteLater()


@pytest.mark.gui
def test_every_column_is_visible_without_scrolling(window: MainWindow, qapp: QApplication) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    for language in ("en", "pl"):
        window.set_language(language)
        qapp.processEvents()  # the layout follows the new texts
        assert dialog.shortcut_list.horizontalScrollBar().maximum() == 0, language
    # The width is no minimum: the user can make the dialog narrower, and the list scrolls.
    fitted = dialog.width()
    dialog.resize(dialog.minimumSizeHint())
    qapp.processEvents()
    assert dialog.width() < fitted
    assert dialog.shortcut_list.horizontalScrollBar().maximum() > 0


@pytest.mark.gui
def test_a_large_font_does_not_make_the_dialog_wider_than_the_screen(window: MainWindow) -> None:
    window.show_keyboard_shortcuts()
    dialog = window.shortcuts_dialog
    assert dialog is not None
    font = dialog.font()
    font.setPointSizeF(font.pointSizeF() * 3)
    dialog.setFont(font)
    before = dialog.width()
    dialog.retranslate_ui()
    assert before < dialog.width() <= dialog.screen().availableGeometry().width()
