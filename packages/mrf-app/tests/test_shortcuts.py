"""The window's keyboard shortcuts come from one table (``mrfoundry.app.shortcuts``)."""

import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, Shortcut, key_sequences, shared_keys

if TYPE_CHECKING:
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_PROBE = (
    "import sys\n"
    "import mrfoundry.app.shortcuts\n"
    "names = ('PySide6', 'PyQt5', 'PyQt6', 'shiboken6')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def test_importing_the_module_loads_no_qt() -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""


def test_shared_keys_names_the_actions_that_share_a_key() -> None:
    keys = {"a": ["Ctrl+A", "F1"], "b": ["Ctrl+B"], "c": ["F1"]}
    assert shared_keys(keys) == {"F1": ["a", "c"]}
    assert shared_keys({"a": ["Ctrl+A"], "b": ["Ctrl+B"]}) == {}


def test_shared_keys_does_not_count_a_key_twice_within_one_action() -> None:
    assert shared_keys({"a": ["Ctrl+A", "Ctrl+A"]}) == {}


def test_every_standard_key_and_fallback_is_known_to_qt(qapp: "QApplication") -> None:
    from PySide6.QtGui import QKeySequence

    for name, shortcut in WINDOW_SHORTCUTS.items():
        assert hasattr(QKeySequence.StandardKey, shortcut.standard_key), name
        if shortcut.fallback is not None:
            assert not QKeySequence(shortcut.fallback).isEmpty(), name


def _keys_as_text(keys: list["QKeySequence"]) -> list[str]:
    from PySide6.QtGui import QKeySequence

    return [key.toString(QKeySequence.SequenceFormat.PortableText) for key in keys]


def test_no_two_actions_share_a_key(qapp: "QApplication") -> None:
    keys = {name: _keys_as_text(key_sequences(s)) for name, s in WINDOW_SHORTCUTS.items()}
    assert shared_keys(keys) == {}
    # The fallbacks too, so the table holds on a platform that uses them.
    fallbacks = {name: [s.fallback] for name, s in WINDOW_SHORTCUTS.items() if s.fallback}
    assert shared_keys(fallbacks) == {}


def test_a_fallback_is_used_where_the_platform_has_no_key(qapp: "QApplication") -> None:
    # A standard key the window does not use: its bindings here, or the fallback without.
    shortcut = Shortcut("Deselect", fallback="Ctrl+Shift+F12", all_bindings=True)
    from PySide6.QtGui import QKeySequence

    standard = QKeySequence.keyBindings(QKeySequence.StandardKey.Deselect)
    expected = standard or [QKeySequence("Ctrl+Shift+F12")]
    assert key_sequences(shortcut) == expected


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    yield window
    dispose_window(qapp, window)


@pytest.mark.gui
def test_every_action_in_the_table_exists_on_the_window(window: "MainWindow") -> None:
    from PySide6.QtGui import QAction

    for name, shortcut in WINDOW_SHORTCUTS.items():
        action = getattr(window, name, None)
        assert isinstance(action, QAction), name
        assert action.shortcuts() == key_sequences(shortcut), name


@pytest.mark.gui
def test_the_window_keeps_the_keys_it_had_before_the_table(window: "MainWindow") -> None:
    from PySide6.QtGui import QKeySequence

    standard = QKeySequence.StandardKey

    def first(key: QKeySequence.StandardKey) -> list[QKeySequence]:
        # QAction.setShortcut(StandardKey) sets the first key the platform binds.
        sequence = QKeySequence(key)
        return [] if sequence.isEmpty() else [sequence]

    assert window.new_project_action.shortcuts() == first(standard.New)
    assert window.open_project_action.shortcuts() == first(standard.Open)
    assert window.save_project_action.shortcuts() == first(standard.Save)
    assert window.save_project_as_action.shortcuts() == (
        QKeySequence.keyBindings(standard.SaveAs) or [QKeySequence("Ctrl+Shift+S")]
    )
    assert window.quit_action.shortcuts() == (
        QKeySequence.keyBindings(standard.Quit) or [QKeySequence("Ctrl+Q")]
    )
    assert window.user_guide_action.shortcuts() == first(standard.HelpContents)
    # No other action of the window has a key: the table lists them all.
    with_keys = {
        name
        for name, value in vars(window).items()
        if hasattr(value, "shortcuts") and callable(value.shortcuts) and value.shortcuts()
    }
    assert with_keys == set(WINDOW_SHORTCUTS)
