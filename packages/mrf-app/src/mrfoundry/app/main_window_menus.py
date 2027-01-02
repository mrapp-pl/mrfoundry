"""Menus, tool bar and keyboard shortcuts of the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_texts` and :mod:`mrfoundry.app.main_window_camera`:
module-level functions that take the window as their first argument, and ``MainWindow``
imported only for type checking.

:func:`build_menus` runs once, in ``MainWindow.__init__``, after the panels and the 3D view
exist. It creates the menus and actions as attributes of the window; ``MainWindow`` declares
their types, because mypy does not take them from assignments outside the class. The actions
get their texts in ``MainWindow.retranslate_ui`` and their enabled state in
``MainWindow._update_actions``.
"""

from typing import TYPE_CHECKING

from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QDockWidget, QMenu, QToolBar

from mrfoundry.app import (
    main_window_camera,
    main_window_display,
    main_window_parts_page,
    main_window_solidification,
)
from mrfoundry.app.languages import LANGUAGE_NAMES, SUPPORTED_LANGUAGES
from mrfoundry.app.project_panel import MOLD_TOP_LABELS
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS, key_sequences

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow


def build_menus(window: "MainWindow") -> None:
    """Create the menus of the menu bar, in their order, and the tool bar."""
    _add_file_menu(window)
    _add_analysis_menu_and_tool_bar(window)
    _add_orientation_menu(window)
    _add_material_menu(window)
    _add_view_menu(window)
    _add_language_menu(window)
    _add_help_menu(window)


def set_shortcuts(window: "MainWindow") -> None:
    """Give the actions of :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS` their keys."""
    for name, shortcut in WINDOW_SHORTCUTS.items():
        action: QAction = getattr(window, name)
        action.setShortcuts(key_sequences(shortcut))
    main_window_camera.limit_keys_to_view(window)


def _add_file_menu(window: "MainWindow") -> None:
    """Add the File menu with its Open recent and Foundry profile submenus."""
    window.file_menu = window.menuBar().addMenu("")
    window.new_project_action = QAction(window)
    window.new_project_action.triggered.connect(window.new_project_dialog)
    window.file_menu.addAction(window.new_project_action)
    window.open_project_action = QAction(window)
    window.open_project_action.triggered.connect(window.open_project_dialog)
    window.file_menu.addAction(window.open_project_action)
    window.recent_menu = QMenu(window)
    window.file_menu.addMenu(window.recent_menu)
    window.recent_project_actions = []
    window.clear_recent_action = QAction(window)
    window.clear_recent_action.triggered.connect(window.clear_recent_projects)
    window.save_project_action = QAction(window)
    window.save_project_action.triggered.connect(
        lambda _checked=False: window.save_current_project()
    )
    window.file_menu.addAction(window.save_project_action)
    window.save_project_as_action = QAction(window)
    window.save_project_as_action.triggered.connect(window.save_as_dialog)
    window.file_menu.addAction(window.save_project_as_action)
    window.export_report_action = QAction(window)
    window.export_report_action.triggered.connect(window.export_report_dialog)
    window.file_menu.addAction(window.export_report_action)
    window.export_report_with_gating_action = QAction(window)
    window.export_report_with_gating_action.triggered.connect(
        window.export_report_with_gating_dialog
    )
    window.file_menu.addAction(window.export_report_with_gating_action)
    # Its tool tip says why it is disabled: not every style shows the status tip of such an entry.
    window.file_menu.setToolTipsVisible(True)
    window.export_step_action = QAction(window)
    window.export_step_action.triggered.connect(window.export_step_dialog)
    window.file_menu.addAction(window.export_step_action)
    window.file_menu.addSeparator()
    window.open_model_action = QAction(window)
    window.open_model_action.triggered.connect(window.open_model_dialog)
    window.file_menu.addAction(window.open_model_action)
    window.file_menu.addSeparator()
    # The foundry profile is a data source opened from a directory, like a project or a
    # model, and is kept for the next start like Open recent; the app has no settings menu.
    window.profile_menu = QMenu(window)
    window.choose_profile_action = QAction(window)
    window.choose_profile_action.triggered.connect(window.choose_profile_dialog)
    window.profile_menu.addAction(window.choose_profile_action)
    window.forget_profile_action = QAction(window)
    window.forget_profile_action.triggered.connect(window.forget_profile_dir)
    window.profile_menu.addAction(window.forget_profile_action)
    window.file_menu.addMenu(window.profile_menu)
    window.file_menu.addSeparator()
    window.quit_action = QAction(window)
    window.quit_action.triggered.connect(window.close)
    window.file_menu.addAction(window.quit_action)


def _add_analysis_menu_and_tool_bar(window: "MainWindow") -> None:
    """Add the Analysis menu and the tool bar."""
    window.analysis_menu = window.menuBar().addMenu("")
    window.analyze_action = QAction(window)
    window.analyze_action.triggered.connect(window._analyze_with_chosen_resolution)
    window.analysis_menu.addAction(window.analyze_action)
    window.find_hot_spots_action.triggered.connect(window.find_hot_spots)
    window.analysis_menu.addAction(window.find_hot_spots_action)
    window.analysis_menu.addAction(window.propose_risers_action)
    # Shown only while a job runs that can be canceled, as the button that
    # MainWindow.__init__ puts next to the progress bar (main_window_jobs.show_cancel_controls).
    window.cancel_job_action.triggered.connect(window.cancel_job)
    window.analysis_menu.addAction(window.cancel_job_action)
    window.analysis_menu.addSeparator()
    window.gating_inputs_action.triggered.connect(window.show_gating_inputs)
    window.analysis_menu.addAction(window.gating_inputs_action)
    window.calculate_gating_action.triggered.connect(window.calculate_gating)
    window.analysis_menu.addAction(window.calculate_gating_action)
    window.export_gating_action.triggered.connect(window.export_gating_page_dialog)
    window.analysis_menu.addAction(window.export_gating_action)
    window.analysis_menu.addAction(window.risers_action)
    window.analysis_menu.addAction(window.gating_parts_action)
    main_window_parts_page.add_export_action(window)
    window.analysis_menu.addAction(window.chills_action)
    window.analysis_menu.addSeparator()
    window.solidification_action.triggered.connect(window.show_solidification_dialog)
    window.analysis_menu.addAction(window.solidification_action)
    window.solidification_list_action.triggered.connect(
        lambda: main_window_solidification.show_list(window)
    )
    window.analysis_menu.addAction(window.solidification_list_action)
    window.open_solidification_results_action.triggered.connect(
        window.open_solidification_results_dialog
    )
    window.analysis_menu.addAction(window.open_solidification_results_action)
    window.compare_solidification_results_action.triggered.connect(
        lambda: main_window_solidification.show_comparison(window)
    )
    window.analysis_menu.addAction(window.compare_solidification_results_action)
    window.analysis_menu.addSeparator()
    window.compute_settings_action = QAction(window)
    window.compute_settings_action.triggered.connect(window.choose_compute_settings_dialog)
    window.analysis_menu.addAction(window.compute_settings_action)
    window.tool_bar = QToolBar(window)
    window.tool_bar.setObjectName("mainToolBar")
    window.tool_bar.setMovable(False)
    window.tool_bar.addAction(window.analyze_action)
    window.addToolBar(window.tool_bar)


def _add_orientation_menu(window: "MainWindow") -> None:
    """Add the Orientation menu: the mold tops and Reset view."""
    # TODO(orientation-proposal): workflow step 2 also has the program propose 2-3
    # orientations. That analysis belongs to mrfoundry.analysis (partner A); when it
    # exists, list its proposals in this menu above the axis choices.
    window.orientation_menu = window.menuBar().addMenu("")
    window.orientation_menu.setToolTipsVisible(True)
    window._mold_top_group = QActionGroup(window)
    window._mold_top_group.setExclusive(True)
    window.mold_top_actions = {}
    for axis in MOLD_TOP_LABELS:
        action = QAction(window)
        action.setCheckable(True)
        action.triggered.connect(lambda _checked=False, up=axis: window.set_mold_top(up))
        window._mold_top_group.addAction(action)
        window.orientation_menu.addAction(action)
        window.mold_top_actions[axis] = action
    window.orientation_menu.addSeparator()
    window.reset_view_action = QAction(window)
    window.reset_view_action.triggered.connect(window.reset_view)
    window.orientation_menu.addAction(window.reset_view_action)


def _add_material_menu(window: "MainWindow") -> None:
    """Add the Material menu."""
    # Workflow step 4 (alloy and mold) gets a menu of its own, right after the menu of
    # steps 2 and 3: the alloy is a property of the project, not of the profile it comes
    # from (File > Foundry profile), and the mold material of the same step belongs here
    # too once the project stores it.
    window.material_menu = window.menuBar().addMenu("")
    window.choose_alloy_action = QAction(window)
    window.choose_alloy_action.triggered.connect(window.choose_alloy_dialog)
    window.material_menu.addAction(window.choose_alloy_action)


def _add_view_menu(window: "MainWindow") -> None:
    """Add the View menu: the panels, the display of the model and the camera commands."""
    # A panel closed with its title-bar button comes back through this menu. Each entry is
    # the panel's own toggle action: its text is the panel title and its check mark follows
    # whether the panel is shown. The panels still appear and hide by themselves as before.
    window.view_menu = window.menuBar().addMenu("")
    window.panel_view_actions = {}
    dock: QDockWidget
    for dock in (
        window.project_panel,
        window.parting_plane_panel,
        window.workflow_steps_panel,
        window.model_panel,
        window.field_panel,
        window.feeding_zone_panel,
        window.gating_input_panel,
        window.gating_result_panel,
        window.riser_panel,
        window.gating_parts_panel,
        window.chill_panel,
        window.riser_proposal_panel,
    ):
        action = dock.toggleViewAction()
        window.view_menu.addAction(action)
        window.panel_view_actions[dock] = action
        # A panel is emptied just before it hides itself, by code that does not always
        # call _update_actions: its entry is updated when its visibility changes.
        dock.visibilityChanged.connect(window._on_panel_visibility_changed)
    window.view_menu.addSeparator()
    window.display_actions = main_window_display.add_display_actions(window)
    # The camera commands. Reset view is also here, where users look for it: the same
    # action as in the Orientation menu, so it keeps one key, one enabled state and one text.
    window.view_menu.addSeparator()
    window.standard_views_menu = QMenu(window)
    window.view_menu.addMenu(window.standard_views_menu)
    window.move_view_menu = QMenu(window)
    window.view_menu.addMenu(window.move_view_menu)
    window.camera_actions = main_window_camera.add_camera_actions(window)
    window.view_menu.addAction(window.camera_actions["zoom_to_point_action"])
    window.view_menu.addAction(window.reset_view_action)
    window.view_menu.aboutToShow.connect(window._update_view_actions)


def _add_language_menu(window: "MainWindow") -> None:
    """Add the Language menu."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    window.language_menu = window.menuBar().addMenu("")
    window._language_group = QActionGroup(window)
    window._language_group.setExclusive(True)
    window.language_actions = {}
    for language in SUPPORTED_LANGUAGES:
        # &English and &Polski: their letters are unique in this menu in both languages.
        action = QAction(main_window.language_menu_text(LANGUAGE_NAMES[language]), window)
        action.setCheckable(True)
        action.setData(language)
        action.triggered.connect(lambda _checked=False, lang=language: window.set_language(lang))
        window._language_group.addAction(action)
        window.language_menu.addAction(action)
        window.language_actions[language] = action
    window.language_actions[window._switcher.language].setChecked(True)


def _add_help_menu(window: "MainWindow") -> None:
    """Add the Help menu."""
    window.help_menu = window.menuBar().addMenu("")
    # Never disabled by _update_actions: the guide can be read while a job runs.
    window.user_guide_action = QAction(window)
    window.user_guide_action.triggered.connect(window.show_user_guide)
    window.help_menu.addAction(window.user_guide_action)
    window.help_viewer = None
    # Never disabled either: its key (WINDOW_SHORTCUTS) works while a job runs.
    window.keyboard_shortcuts_action = QAction(window)
    window.keyboard_shortcuts_action.triggered.connect(window.show_keyboard_shortcuts)
    window.help_menu.addAction(window.keyboard_shortcuts_action)
    window.shortcuts_dialog = None
    window.about_action = QAction(window)
    window.about_action.triggered.connect(window.show_about)
    window.help_menu.addAction(window.about_action)
    window.licenses_action = QAction(window)
    window.licenses_action.triggered.connect(window.show_third_party_notices)
    window.help_menu.addAction(window.licenses_action)
    window.about_qt_action = QAction(window)
    window.about_qt_action.triggered.connect(window.show_about_qt)
    window.help_menu.addAction(window.about_qt_action)
