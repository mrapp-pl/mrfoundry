"""The window's keyboard shortcuts come from one table (``mrfoundry.app.shortcuts``)."""

import os
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, Shortcut, key_sequences, shared_keys

if TYPE_CHECKING:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QApplication, QWidget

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
        if shortcut.standard_key is not None:  # else a custom key, checked below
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


# -- custom keys: an entry without a standard key (issue #788) -------------------------

_CUSTOM = "Ctrl+Shift+F12"
"""A custom key for the tests; the collision check below confirms no standard key binds it."""


def test_an_entry_with_neither_a_standard_key_nor_a_fallback_is_rejected() -> None:
    with pytest.raises(ValueError, match="standard key, a fallback key or both"):
        Shortcut()
    with pytest.raises(ValueError, match="standard key, a fallback key or both"):
        Shortcut(None)


def test_only_an_entry_without_a_standard_key_has_a_custom_key() -> None:
    assert Shortcut(fallback=_CUSTOM).custom_key == _CUSTOM
    assert Shortcut("Quit", fallback="Ctrl+Q").custom_key is None
    assert Shortcut("New").custom_key is None


def test_a_custom_key_is_bound_on_every_platform(qapp: "QApplication") -> None:
    from PySide6.QtGui import QKeySequence

    assert key_sequences(Shortcut(fallback=_CUSTOM)) == [QKeySequence(_CUSTOM)]


def test_an_empty_fallback_or_all_bindings_without_a_standard_key_is_rejected() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        Shortcut(fallback="")
    with pytest.raises(ValueError, match="must not be empty"):
        Shortcut("Quit", fallback="")
    # ``all_bindings`` is about a standard key's bindings; a custom key has one binding.
    with pytest.raises(ValueError, match="all_bindings needs a standard key"):
        Shortcut(fallback=_CUSTOM, all_bindings=True)


def _standard_bindings() -> dict[str, str]:
    """Every key that some ``QKeySequence.StandardKey`` binds here -> that standard key."""
    from PySide6.QtGui import QKeySequence

    bindings: dict[str, str] = {}
    for standard in QKeySequence.StandardKey:
        for key in _keys_as_text(QKeySequence.keyBindings(standard)):
            bindings.setdefault(key, standard.name)
    return bindings


def _custom_key_collisions(table: Mapping[str, Shortcut]) -> list[str]:
    """Describe each custom key of ``table`` that a standard key or another entry uses here.

    A key that acts only in the focused 3D view may be a standard key: those move the text
    cursor or the selection, and the 3D view has neither.
    """
    from PySide6.QtGui import QKeySequence

    standard = _standard_bindings()
    keys = {name: _keys_as_text(key_sequences(s)) for name, s in table.items()}
    found: list[str] = []
    for name, shortcut in table.items():
        if shortcut.custom_key is None:
            continue
        key = _keys_as_text([QKeySequence(shortcut.custom_key)])[0]
        if key in standard and not shortcut.view_3d_only:
            found.append(f"{name}: {key} is the standard key {standard[key]}")
        found.extend(
            f"{name}: {key} is a key of {other}"
            for other, other_keys in keys.items()
            if other != name and key in other_keys
        )
    return found


def test_no_custom_key_collides_with_a_standard_key_or_another_entry(
    qapp: "QApplication",
) -> None:
    assert _custom_key_collisions(WINDOW_SHORTCUTS) == []


def test_the_collision_check_finds_a_standard_key_and_a_shared_key(qapp: "QApplication") -> None:
    assert _custom_key_collisions({"a": Shortcut(fallback=_CUSTOM)}) == []
    assert _custom_key_collisions({"a": Shortcut(fallback="Ctrl+S")}) == [
        "a: Ctrl+S is the standard key Save"
    ]
    # A key of the 3D view may be a standard key, but not a key of another action.
    in_view = Shortcut(fallback="Left", view_3d_only=True)
    assert _custom_key_collisions({"a": in_view}) == []
    assert _custom_key_collisions({"a": Shortcut(fallback="Left")}) != []
    assert _custom_key_collisions({"a": in_view, "b": in_view}) == [
        "a: Left is a key of b",
        "b: Left is a key of a",
    ]
    shared = {"a": Shortcut(fallback=_CUSTOM), "b": Shortcut(fallback=_CUSTOM)}
    assert _custom_key_collisions(shared) == [
        f"a: {_CUSTOM} is a key of b",
        f"b: {_CUSTOM} is a key of a",
    ]


# -- the analysis keys (issue #1349) ---------------------------------------------------

_ANALYSIS_KEYS = {
    "export_step_action": "Ctrl+Shift+E",
    "open_model_action": "Ctrl+Shift+O",
    "find_hot_spots_action": "Shift+F5",
    "reset_view_action": "Ctrl+0",
    "keyboard_shortcuts_action": "Ctrl+F1",
}
"""The custom keys of issue #1349. Dropped as standard keys: F5 for Analyze (Refresh) and
Ctrl+E for Export report (MoveToEndOfLine in Qt's X11 key scheme, which CI does not use)."""


def test_the_analysis_actions_have_their_custom_keys() -> None:
    for name, key in _ANALYSIS_KEYS.items():
        assert WINDOW_SHORTCUTS[name] == Shortcut(fallback=key), name
    assert "analyze_action" not in WINDOW_SHORTCUTS
    assert "export_report_action" not in WINDOW_SHORTCUTS


def test_f5_is_a_standard_key_so_analyze_does_not_get_it(qapp: "QApplication") -> None:
    # Why Analyze has no key: F5 is bound to the standard Refresh key here.
    assert _standard_bindings().get("F5") == "Refresh"


@pytest.mark.gui
def test_the_table_is_in_the_order_of_the_window_menus(window: "MainWindow") -> None:
    menus = (
        window.file_menu,
        window.analysis_menu,
        window.orientation_menu,
        window.standard_views_menu,
        window.move_view_menu,
        window.view_menu,
        window.help_menu,
    )
    menu_order = [action for menu in menus for action in menu.actions()]
    table_actions = [getattr(window, name) for name in WINDOW_SHORTCUTS]
    assert all(action in menu_order for action in table_actions)
    assert table_actions == sorted(table_actions, key=menu_order.index)


def _click_ctrl_shift(widget: "QWidget", key: "Qt.Key") -> None:
    """Click Ctrl+Shift+``key`` and leave no modifier held for the next event or test."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ctrl_shift = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    QTest.keyClick(widget, key, ctrl_shift)
    QTest.keyRelease(widget, Qt.Key.Key_Shift)  # Qt keeps Shift as held after the click


_HELD_MODIFIER_TESTS = """
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget


def test_leaves_shift_held(qapp):
    modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    QTest.keyClick(QWidget(), Qt.Key.Key_O, modifiers)
    assert qapp.keyboardModifiers() == Qt.KeyboardModifier.ShiftModifier


def test_starts_clean(qapp):
    assert qapp.keyboardModifiers() == Qt.KeyboardModifier.NoModifier
"""


@pytest.mark.gui
def test_a_modifier_left_held_fails_only_the_test_that_left_it(tmp_path: Path) -> None:
    """The check of the root ``conftest.py``, in a pytest run of its own."""
    root = Path(__file__).parents[3]
    test_file = tmp_path / "test_held_modifier.py"
    test_file.write_text(_HELD_MODIFIER_TESTS, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers = gui\n", encoding="utf-8")
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "conftest",
            "-p",
            "no:cacheprovider",
            str(test_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
        timeout=120,
    )
    assert run.returncode == pytest.ExitCode.TESTS_FAILED, run.stdout + run.stderr
    assert "2 passed, 1 error" in run.stdout
    assert "ERROR at teardown of test_leaves_shift_held" in run.stdout
    assert "left a keyboard modifier held: ShiftModifier" in run.stdout


@pytest.mark.gui
def test_a_disabled_action_keeps_its_key_and_the_key_does_nothing(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest

    # No STEP solid: Export STEP is disabled and keeps its key.
    window._update_actions()
    assert not window.export_step_action.isEnabled()
    assert window.export_step_action.shortcuts() == [QKeySequence("Ctrl+Shift+E")]

    # Open model counts its triggers instead of opening a file dialog.
    fired: list[bool] = []
    window.open_model_action.triggered.disconnect()
    window.open_model_action.triggered.connect(lambda *_args: fired.append(True))
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "the window must be active for its shortcuts"
    _click_ctrl_shift(window, Qt.Key.Key_O)
    assert fired == [True]  # the key works while the action is enabled

    # While a job runs, Open model is disabled: it keeps its key, and the key does nothing.
    monkeypatch.setattr(type(window), "is_busy", property(lambda _self: True))
    window._update_actions()
    assert not window.open_model_action.isEnabled()
    assert window.open_model_action.shortcuts() == [QKeySequence("Ctrl+Shift+O")]
    _click_ctrl_shift(window, Qt.Key.Key_O)
    qapp.processEvents()
    assert fired == [True]
    # The shortcut list can still be opened while a job runs.
    assert window.keyboard_shortcuts_action.isEnabled()
