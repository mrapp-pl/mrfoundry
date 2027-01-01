"""File > Quit has a key, and Reset view (Orientation and View menus) shows the whole model.

The STL model is generated in ``tmp_path``; no CAD files are committed.
"""

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
# Moving the camera away from the reset position: a pan by this fraction of the camera
# distance and a dolly by this factor, both far outside the comparison tolerance.
_PAN_FRACTION = 0.5
_DOLLY_FACTOR = 3.0
_REL_TOLERANCE = 1e-9


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[..., "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make(*, view_3d: bool = True) -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=view_3d)
        # As in test_main_window.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    # A test may leave unsaved changes: answer the "Unsaved changes" question with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        for window in windows:
            window.set_language("en")
            dispose_window(qapp, window)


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


def _camera(window: "MainWindow") -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Return the camera position and focal point of the window's 3D view."""
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    return tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())


def _move_camera(window: "MainWindow") -> None:
    """Pan and dolly the camera, keeping its viewing direction."""
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    distance = camera.GetDistance()
    shift = [_PAN_FRACTION * distance * component for component in camera.GetViewUp()]
    camera.SetPosition(*(p + s for p, s in zip(camera.GetPosition(), shift, strict=True)))
    camera.SetFocalPoint(*(f + s for f, s in zip(camera.GetFocalPoint(), shift, strict=True)))
    camera.Dolly(_DOLLY_FACTOR)


def _assert_same_camera(
    actual: tuple[tuple[float, ...], tuple[float, ...]],
    expected: tuple[tuple[float, ...], tuple[float, ...]],
    scale: float,
) -> None:
    for got, want in zip(actual, expected, strict=True):
        assert got == pytest.approx(want, rel=_REL_TOLERANCE, abs=_REL_TOLERANCE * scale)


def test_quit_uses_the_standard_quit_key_or_ctrl_q(
    make_window: Callable[..., "MainWindow"],
) -> None:
    from PySide6.QtGui import QKeySequence

    window = make_window()
    action = window.quit_action
    assert action in window.file_menu.actions()
    standard = QKeySequence.keyBindings(QKeySequence.StandardKey.Quit)
    # The platform's Quit keys, or Ctrl+Q where Qt has none (Windows).
    assert action.shortcuts() == (standard or [QKeySequence("Ctrl+Q")])
    assert action.shortcuts()
    assert action.isEnabled()


def test_the_quit_shortcut_is_disabled_while_a_job_runs_and_reset_view_is_not(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
    assert window.is_busy
    # The shortcut belongs to the action, so it is off while the action is disabled.
    assert window.quit_action.shortcuts()
    assert not window.quit_action.isEnabled()
    # Resetting the view moves only the camera: it stays available during a job.
    assert window.reset_view_action.isEnabled()
    _finish_job(window)
    assert window.quit_action.isEnabled()


def test_reset_view_is_in_the_orientation_menu_below_the_mold_top_choices(
    make_window: Callable[..., "MainWindow"],
) -> None:
    window = make_window()
    actions = window.orientation_menu.actions()
    assert actions[-1] is window.reset_view_action
    assert actions[-2].isSeparator()
    assert window.reset_view_action.text() == "&Reset view"
    assert window.reset_view_action.statusTip() == "Show the whole model in the 3D view"


def test_reset_view_is_in_the_view_menu_too_and_enabled_exactly_when_a_model_is_shown(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    for view_3d in (False, True):
        window = make_window(view_3d=view_3d)
        assert window.reset_view_action in window.orientation_menu.actions()
        assert window.reset_view_action in window.view_menu.actions()
        # Opening the View menu leaves the entry as the shown model makes it.
        window.view_menu.aboutToShow.emit()
        assert window.reset_view_action.isVisible()
        assert window.reset_view_action.isEnabled() == window.has_shown_model
        assert window.has_shown_model == view_3d  # the demo solid is shown in a 3D view
        assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
        assert window.is_busy
        window.view_menu.aboutToShow.emit()
        # A running job leaves it as it was: only the camera moves.
        assert window.reset_view_action.isEnabled() == window.has_shown_model
        _finish_job(window)
        window.view_menu.aboutToShow.emit()
        assert window.reset_view_action.isEnabled() == window.has_shown_model
        assert window.has_shown_model == view_3d


def test_reset_view_is_disabled_without_a_shown_model(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    # Without a 3D view no model is shown, not even after opening one.
    window = make_window(view_3d=False)
    assert not window.has_shown_model
    assert not window.reset_view_action.isEnabled()
    assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
    _finish_job(window)
    assert window.surface_mesh is not None
    assert not window.has_shown_model
    assert not window.reset_view_action.isEnabled()
    window.reset_view()  # does nothing without a 3D view


def test_reset_view_brings_the_camera_back_to_the_position_after_loading(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    # The demo solid is a shown model.
    assert window.has_shown_model
    assert window.reset_view_action.isEnabled()

    assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
    _finish_job(window)
    assert window.reset_view_action.isEnabled()
    assert window.plotter is not None
    loaded = _camera(window)
    scale = window.plotter.renderer.GetActiveCamera().GetDistance()

    _move_camera(window)
    moved = _camera(window)
    with pytest.raises(AssertionError):
        _assert_same_camera(moved, loaded, scale)

    window.reset_view_action.trigger()
    _assert_same_camera(_camera(window), loaded, scale)


def test_reset_view_keeps_the_direction_the_mold_top_turned_the_view_to(
    make_window: Callable[..., "MainWindow"], tmp_path: Path
) -> None:
    window = make_window()
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    assert window.project_path == project
    assert window.set_mold_top("+y")
    assert window.plotter is not None
    turned = _camera(window)
    scale = window.plotter.renderer.GetActiveCamera().GetDistance()

    _move_camera(window)
    window.reset_view_action.trigger()
    _assert_same_camera(_camera(window), turned, scale)


def test_reset_view_texts_are_translated(make_window: Callable[..., "MainWindow"]) -> None:
    from PySide6.QtCore import QCoreApplication

    window = make_window()
    window.set_language("pl")
    # The expected texts come from the installed Polish translation (no Polish here).
    for shown, source in (
        (window.reset_view_action.text(), "&Reset view"),
        (window.reset_view_action.statusTip(), "Show the whole model in the 3D view"),
    ):
        expected = QCoreApplication.translate("MainWindow", source)
        assert expected != source
        assert shown == expected
