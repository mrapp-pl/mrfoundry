"""Menus and tool bar of the main window (:mod:`mrfoundry.app.main_window_menus`).

What the actions do is tested with their features; these tests check which actions each menu
and the tool bar hold and in which order, and that ``MainWindow`` delegates to the module.
"""

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_SEPARATOR: Final = "---"

# Attribute names of the window, in menu order. A submenu stands for the entry that opens it.
_MENUS: Final[dict[str, list[str]]] = {
    "file_menu": [
        "new_project_action",
        "open_project_action",
        "recent_menu",
        "save_project_action",
        "save_project_as_action",
        "export_report_action",
        "export_report_with_gating_action",
        "export_step_action",
        _SEPARATOR,
        "open_model_action",
        _SEPARATOR,
        "profile_menu",
        _SEPARATOR,
        "quit_action",
    ],
    "analysis_menu": [
        "analyze_action",
        "find_hot_spots_action",
        "propose_risers_action",
        "cancel_job_action",
        _SEPARATOR,
        "gating_inputs_action",
        "calculate_gating_action",
        "export_gating_action",
        "risers_action",
        "gating_parts_action",
        "export_parts_action",
        "chills_action",
        _SEPARATOR,
        "solidification_action",
        "solidification_list_action",
        "open_solidification_results_action",
        "compare_solidification_results_action",
        _SEPARATOR,
        "compute_settings_action",
    ],
    "orientation_menu": [
        "mold_top_actions[+x]",
        "mold_top_actions[-x]",
        "mold_top_actions[+y]",
        "mold_top_actions[-y]",
        "mold_top_actions[+z]",
        "mold_top_actions[-z]",
        _SEPARATOR,
        "reset_view_action",
    ],
    "material_menu": ["choose_alloy_action"],
    "view_menu": [
        "project_panel",
        "parting_plane_panel",
        "workflow_steps_panel",
        "model_panel",
        "field_panel",
        "feeding_zone_panel",
        "gating_input_panel",
        "gating_result_panel",
        "riser_panel",
        "gating_parts_panel",
        "chill_panel",
        "riser_proposal_panel",
        _SEPARATOR,
        "wireframe_action",
        "outline_action",
        "stereo_action",
        _SEPARATOR,
        "standard_views_menu",
        "move_view_menu",
        "zoom_to_point_action",
        "reset_view_action",
    ],
    "language_menu": ["language_actions[en]", "language_actions[pl]"],
    "help_menu": [
        "user_guide_action",
        "keyboard_shortcuts_action",
        "about_action",
        "licenses_action",
        "about_qt_action",
    ],
}
_PROFILE_MENU: Final = ["choose_profile_action", "forget_profile_action"]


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
    dispose_window(qapp, created)


def _names(window: "MainWindow", actions: Sequence["QAction"]) -> list[str]:
    """Return the window attribute that holds each of ``actions``."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QDockWidget, QMenu

    known: list[tuple[QAction, str]] = []
    for name, value in vars(window).items():
        if isinstance(value, QAction):
            known.append((value, name))
        elif isinstance(value, QMenu):
            known.append((value.menuAction(), name))
        elif isinstance(value, QDockWidget):
            known.append((value.toggleViewAction(), name))
    for axis, action in window.mold_top_actions.items():
        known.append((action, f"mold_top_actions[{axis}]"))
    for language, action in window.language_actions.items():
        known.append((action, f"language_actions[{language}]"))

    names = []
    for action in actions:
        if action.isSeparator():
            names.append(_SEPARATOR)
        else:
            [name] = [name for held, name in known if held is action]
            names.append(name)
    return names


def test_the_menu_bar_holds_the_menus_in_order(window: "MainWindow") -> None:
    assert _names(window, window.menuBar().actions()) == list(_MENUS)


@pytest.mark.parametrize("menu", list(_MENUS))
def test_every_menu_holds_its_actions_in_order(window: "MainWindow", menu: str) -> None:
    assert _names(window, getattr(window, menu).actions()) == _MENUS[menu]


def test_the_profile_menu_and_the_tool_bar_hold_their_actions(window: "MainWindow") -> None:
    assert _names(window, window.profile_menu.actions()) == _PROFILE_MENU
    assert _names(window, window.tool_bar.actions()) == ["analyze_action"]
    assert window.tool_bar.objectName() == "mainToolBar"  # the saved window layout uses it


def test_set_shortcuts_delegates_to_the_module(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_menus

    calls: list[object] = []
    with monkeypatch.context() as patch:
        patch.setattr(main_window_menus, "set_shortcuts", calls.append)
        window._set_shortcuts()
    assert calls == [window]
