"""View menu: a panel closed with its title-bar button can be shown again.

The STL model is generated in ``tmp_path``; no CAD files are committed. The window has no
3D view, so it can be shown on every platform: a dock's toggle action follows the dock's
show and hide events, which a window that is not shown does not get.
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QDockWidget

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
_SPACING_MM = 5.0  # a coarse grid keeps the analysis quick


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en", view_3d=False)
    main_window.show()
    qapp.processEvents()
    yield main_window
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        main_window.set_language("en")
        dispose_window(qapp, main_window)


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    return path


def _panels(window: "MainWindow") -> list["QDockWidget"]:
    return [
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
    ]


def _open_view_menu(window: "MainWindow") -> None:
    """Do what opening the menu does before it is drawn."""
    window.view_menu.aboutToShow.emit()


def test_the_view_menu_is_translated_and_sits_before_the_language_menu(
    window: "MainWindow",
) -> None:
    menus = [action.menu() for action in window.menuBar().actions()]
    assert menus.index(window.view_menu) == menus.index(window.language_menu) - 1
    assert menus.index(window.view_menu) == menus.index(window.material_menu) + 1
    assert window.view_menu.title() == "&View"
    window.set_language("pl")
    assert window.view_menu.title() == "Wido&k"
    window.set_language("en")
    assert window.view_menu.title() == "&View"


def test_the_view_menu_lists_the_toggle_action_of_each_panel(window: "MainWindow") -> None:
    panels = _panels(window)
    panel_actions = window.view_menu.actions()[: len(panels)]
    assert panel_actions == [panel.toggleViewAction() for panel in panels]
    assert [action.text() for action in panel_actions] == [
        "Project",
        "Parting plane",
        "Workflow steps",
        "Casting model",
        "Distance field",
        "Feeding zones",
        "Gating inputs",
        "Gating calculation",
        "Risers",
        "Gating system",
        "Chills",
        "Riser proposals",
    ]
    window.set_language("pl")
    # Each entry is the panel title, in the current language.
    assert [action.text() for action in window.view_menu.actions()[: len(panels)]] == [
        panel.windowTitle() for panel in panels
    ]
    assert window.view_menu.actions()[0].text() != "Project"


def test_the_view_menu_ends_with_the_camera_commands_below_a_separator(
    window: "MainWindow",
) -> None:
    actions = window.view_menu.actions()
    assert len(actions) == len(_panels(window)) + 9
    assert actions[-9].isSeparator()
    assert actions[-8:-5] == list(window.display_actions.values())
    assert actions[-5].isSeparator()
    assert actions[-4] is window.standard_views_menu.menuAction()
    assert actions[-3] is window.move_view_menu.menuAction()
    assert actions[-2] is window.camera_actions["zoom_to_point_action"]
    # The same action as in the Orientation menu, not a copy: one key, one enabled state.
    assert actions[-1] is window.reset_view_action
    assert window.reset_view_action in window.orientation_menu.actions()
    # Opening the menu updates only the panel entries: Reset view stays where it is.
    _open_view_menu(window)
    assert window.view_menu.actions() == actions


def test_an_empty_panel_cannot_be_shown_from_the_view_menu(window: "MainWindow") -> None:
    _open_view_menu(window)
    for panel in _panels(window):
        action = panel.toggleViewAction()
        assert panel.isHidden()
        assert not action.isChecked()
        assert not action.isEnabled(), panel.objectName()
        action.trigger()  # a disabled action does nothing
        assert panel.isHidden()


def test_a_closed_panel_comes_back_through_the_view_menu(
    window: "MainWindow", qapp: "QApplication", tmp_path: Path
) -> None:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    assert window.project_path == project
    qapp.processEvents()

    for panel in (window.project_panel, window.model_panel, window.workflow_steps_panel):
        action = panel.toggleViewAction()
        assert not panel.isHidden()
        assert action.isChecked()
        assert action.isEnabled()

        # What the close button in the panel's title bar does.
        assert panel.close()
        qapp.processEvents()
        assert panel.isHidden()
        assert not action.isChecked()

        _open_view_menu(window)
        assert action.isEnabled()
        action.trigger()
        qapp.processEvents()
        assert not panel.isHidden()
        assert action.isChecked()

    # No analysis yet: the panels of its results stay hidden and their entries disabled.
    _open_view_menu(window)
    for result_panel in (window.field_panel, window.feeding_zone_panel):
        assert result_panel.isHidden()
        assert not result_panel.toggleViewAction().isEnabled()


def test_closing_the_project_disables_the_entries_of_its_panels(
    window: "MainWindow", qapp: "QApplication", tmp_path: Path
) -> None:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    # Open model closes the project; the panels of the project hide themselves.
    assert window.load_model(_stl_file(tmp_path / "other.stl"), "mm")
    _finish_job(window)
    qapp.processEvents()
    assert window.project_path is None
    _open_view_menu(window)
    for panel in (window.project_panel, window.parting_plane_panel, window.workflow_steps_panel):
        assert panel.isHidden()
        assert not panel.toggleViewAction().isEnabled()
    # The model panel shows the model opened without a project.
    assert not window.model_panel.isHidden()
    assert window.model_panel.toggleViewAction().isEnabled()


def test_an_entry_is_disabled_as_soon_as_its_panel_is_emptied(
    window: "MainWindow", qapp: "QApplication", tmp_path: Path
) -> None:
    """Without opening the View menu: the right-click menu of the panels holds the same entries."""
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _finish_job(window)
    assert window.find_hot_spots()
    _finish_job(window)
    qapp.processEvents()
    zones = window.feeding_zone_panel
    assert zones.analysis is not None
    assert not zones.isHidden()
    assert zones.toggleViewAction().isEnabled()
    assert window.field_panel.toggleViewAction().isEnabled()

    # Choosing the stored analysis in the Project panel shows it again without a background
    # job; it forgets the feeding zones and hides their panel.
    assert window.show_stored_analysis(0)
    qapp.processEvents()
    assert zones.analysis is None
    assert zones.isHidden()
    assert not zones.toggleViewAction().isEnabled()
    zones.toggleViewAction().trigger()
    assert zones.isHidden()

    # The distance field panel can be closed and shown again through its entry.
    field_action = window.field_panel.toggleViewAction()
    assert window.field_panel.close()
    qapp.processEvents()
    assert not field_action.isChecked()
    assert field_action.isEnabled()
    field_action.trigger()
    qapp.processEvents()
    assert not window.field_panel.isHidden()
    assert field_action.isChecked()


def test_the_right_click_menu_updates_the_panel_entries_first(window: "MainWindow") -> None:
    zones = window.feeding_zone_panel
    zones.toggleViewAction().setEnabled(True)  # a stale state
    menu = window.createPopupMenu()
    assert menu is not None
    assert zones.toggleViewAction() in menu.actions()
    assert not zones.toggleViewAction().isEnabled()
    menu.deleteLater()
