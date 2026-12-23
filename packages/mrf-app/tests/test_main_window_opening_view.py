"""The viewing direction of a model or project that is opened after another one (issue #1969).

As in test_main_window_camera.py, the tests read the camera of a 3D view that need not render.
"""

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from numpy.typing import NDArray

from mrfoundry.app.main_window_mold import oblique_view_vector
from mrfoundry.project import MoldOrientation, MoldUpAxis

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en", view_3d=True)
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        dispose_window(qapp, window)


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


@pytest.fixture
def model(tmp_path: Path) -> Path:
    import trimesh

    path = tmp_path / "block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(path, file_type="stl")
    return path


def _open_model(window: "MainWindow", model: Path) -> None:
    assert window.load_model(model, "mm")
    _finish_job(window)


def _create_project(window: "MainWindow", model: Path, name: str, top: MoldUpAxis | None) -> Path:
    """Create a saved project of ``model`` with the mold top ``top`` and leave it open."""
    project = model.with_name(name)
    assert window.create_project(model, "mm", project)
    _finish_job(window)
    if top is not None:
        assert window.set_mold_top(top)
        window.save_project_action.trigger()
        _finish_job(window)
    assert not window.is_modified
    return project


def _open_project(window: "MainWindow", project: Path) -> None:
    assert window.open_project(project)
    _finish_job(window)


def _view(window: "MainWindow") -> NDArray[np.float64]:
    """Return the unit vectors from the model to the camera and up in the picture."""
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    return np.array([-np.array(camera.GetDirectionOfProjection()), camera.GetViewUp()])


def _isometric_view(axis: MoldUpAxis) -> NDArray[np.float64]:
    up = np.asarray(MoldOrientation.from_axis(axis).up, dtype=np.float64)
    direction = oblique_view_vector(up)
    return np.array([direction / np.linalg.norm(direction), up])


def _assert_view(window: "MainWindow", expected: NDArray[np.float64]) -> None:
    np.testing.assert_allclose(_view(window), expected, atol=1e-9)


@pytest.mark.parametrize("top", ["-z", "+x", "+y"])
def test_a_model_after_a_project_with_a_mold_top_is_shown_as_in_a_new_window(
    make_window: Callable[[], "MainWindow"], model: Path, top: MoldUpAxis
) -> None:
    new_window = make_window()
    _open_model(new_window, model)
    _assert_view(new_window, _isometric_view("+z"))

    window = make_window()
    _create_project(window, model, "top.mrcast", top)
    _assert_view(window, _isometric_view(top))

    _open_model(window, model)

    assert window.mold_top_actor is None
    _assert_view(window, _view(new_window))


def test_each_project_is_opened_with_its_own_mold_top_up(
    make_window: Callable[[], "MainWindow"], model: Path
) -> None:
    window = make_window()
    plain = _create_project(window, model, "plain.mrcast", None)
    top = _create_project(window, model, "top.mrcast", "-z")

    _open_project(window, plain)
    _assert_view(window, _isometric_view("+z"))

    _open_project(window, top)
    assert window.mold_top_actor is not None
    _assert_view(window, _isometric_view("-z"))


def test_a_view_turned_by_the_user_is_kept_by_reset_view_but_not_for_the_next_model(
    make_window: Callable[[], "MainWindow"], model: Path
) -> None:
    window = make_window()
    _open_model(window, model)
    window.camera_actions["front_view_action"].trigger()
    turned = _view(window)
    assert not np.allclose(turned, _isometric_view("+z"))

    window.reset_view_action.trigger()
    _assert_view(window, turned)

    _open_model(window, model)
    _assert_view(window, _isometric_view("+z"))
