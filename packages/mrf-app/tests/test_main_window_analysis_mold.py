"""The 3D view after Analyze, when ``mrf set-mold`` changed the open project file (issue #1968).

Analyze reads the project back from its file, so the window may hold other mold settings than
before. The 3D view need not render for these tests: they read its actors and its camera.
"""

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.analysis_resolution import AnalysisResolution

if TYPE_CHECKING:
    import pyvista as pv
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_BOX_M = (0.10, 0.08, 0.05)
_COARSE = AnalysisResolution(spacing_mm=5.0)
_TOLERANCE_M = 1e-7
"""The points of the actors are single precision."""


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
        # The Windows CI runners cannot create the VTK OpenGL context: there the window is
        # not shown, and the tests read its actors and its camera only.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        dispose_window(qapp, window)


@pytest.fixture(autouse=True)
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The titles of the message boxes, which close at once."""
    from PySide6.QtWidgets import QMessageBox

    titles: list[str] = []

    def close_at_once(box: QMessageBox) -> int:
        assert box.windowTitle() == "Project settings changed"
        titles.append(box.windowTitle())
        return 0

    monkeypatch.setattr(QMessageBox, "exec", close_at_once)
    return titles


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A box with its lower corner at the origin, mold top -Z and a parting plane."""
    box = trimesh.creation.box(extents=_BOX_M)
    box.apply_translation(np.array(_BOX_M) / 2)
    stl = tmp_path / "box.stl"
    box.export(stl, file_type="stl")
    path = tmp_path / "box.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    _set_mold(path, "--top=-z", "--parting-height=-20")
    return path


def _set_mold(path: Path, *options: str) -> None:
    assert cli.main(["set-mold", str(path), *options]) == cli.EXIT_OK


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _open(window: "MainWindow", path: Path) -> None:
    assert window.open_project(path)
    _finish_job(window)


def _analyze(window: "MainWindow") -> None:
    results: list[bool] = []
    window.analysis_finished.connect(results.append)
    assert window.start_analysis(_COARSE)
    _finish_job(window)
    window.analysis_finished.disconnect(results.append)
    assert results == [True]


def _bounds_m(actor: "pv.Actor | None") -> np.ndarray:
    assert actor is not None
    return np.asarray(actor.bounds, dtype=np.float64)


def _camera(window: "MainWindow") -> np.ndarray:
    """Position, focal point and up direction of the camera, one per row."""
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    return np.array([camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()])


def _drawn_actor_count(window: "MainWindow") -> int:
    assert window.plotter is not None
    return len(window.plotter.renderer.actors)


def test_analyze_draws_the_mold_top_and_the_plane_set_in_the_file(
    make_window: Callable[[], "MainWindow"], project: Path, told: list[str]
) -> None:
    window = make_window()
    _open(window, project)
    np.testing.assert_allclose(_camera(window)[2], (0, 0, -1), atol=1e-9)
    _set_mold(project, "--top", "+x", "--parting-height", "20")

    _analyze(window)

    assert told == ["Project settings changed"]
    assert window.mold_orientation is not None
    assert window.mold_orientation.axis == "+x"
    arrow = _bounds_m(window.mold_top_actor)
    assert arrow[0] == pytest.approx(_BOX_M[0], abs=_TOLERANCE_M)  # starts on the +x face
    assert arrow[1] > _BOX_M[0]
    plane = _bounds_m(window.parting_plane_actor)
    np.testing.assert_allclose(plane[:2], 0.02, atol=_TOLERANCE_M)
    np.testing.assert_allclose(_camera(window)[2], (1, 0, 0), atol=1e-9)

    # A new window that opens the same file shows the same.
    other = make_window()
    _open(other, project)
    np.testing.assert_allclose(arrow, _bounds_m(other.mold_top_actor), atol=_TOLERANCE_M)
    np.testing.assert_allclose(plane, _bounds_m(other.parting_plane_actor), atol=_TOLERANCE_M)
    np.testing.assert_allclose(_camera(window)[2], _camera(other)[2], atol=1e-9)


def test_analyze_moves_only_the_plane_for_another_height(
    make_window: Callable[[], "MainWindow"], project: Path, told: list[str]
) -> None:
    window = make_window()
    _open(window, project)
    window.camera_actions["front_view_action"].trigger()
    # The user's own camera: a view that is still as the app fitted it is fitted again.
    window.camera_actions["zoom_in_action"].trigger()
    camera = _camera(window)
    arrow = _bounds_m(window.mold_top_actor)
    _set_mold(project, "--parting-height=-30")

    _analyze(window)

    assert told == ["Project settings changed"]
    plane = _bounds_m(window.parting_plane_actor)
    np.testing.assert_allclose(plane[4:], 0.03, atol=_TOLERANCE_M)
    np.testing.assert_allclose(_bounds_m(window.mold_top_actor), arrow, atol=_TOLERANCE_M)
    np.testing.assert_allclose(_camera(window), camera, atol=1e-12)


def test_analyze_removes_the_plane_that_the_file_no_longer_has(
    make_window: Callable[[], "MainWindow"], project: Path, told: list[str]
) -> None:
    window = make_window()
    _open(window, project)
    _set_mold(project, "--no-parting-plane")

    _analyze(window)

    assert told == ["Project settings changed"]
    assert window.parting_plane is None
    assert window.parting_plane_actor is None


def test_an_ordinary_analysis_keeps_the_view(
    make_window: Callable[[], "MainWindow"], project: Path, told: list[str]
) -> None:
    window = make_window()
    _open(window, project)
    window.camera_actions["front_view_action"].trigger()
    window.camera_actions["rotate_left_15_action"].trigger()
    camera = _camera(window)
    arrow = _bounds_m(window.mold_top_actor)
    plane = _bounds_m(window.parting_plane_actor)
    _analyze(window)
    actors = _drawn_actor_count(window)

    _analyze(window)

    np.testing.assert_allclose(_camera(window), camera, atol=1e-12)
    np.testing.assert_allclose(_bounds_m(window.mold_top_actor), arrow, atol=_TOLERANCE_M)
    np.testing.assert_allclose(_bounds_m(window.parting_plane_actor), plane, atol=_TOLERANCE_M)
    assert _drawn_actor_count(window) == actors  # drawn again, not drawn twice
    assert told == []


def test_the_turned_view_does_not_fit_the_old_plane(
    make_window: Callable[[], "MainWindow"], project: Path
) -> None:
    cameras = []
    for old_plane in ("--parting-height=-20", "--no-parting-plane"):
        _set_mold(project, "--top=-z", old_plane)
        window = make_window()
        _open(window, project)
        _set_mold(project, "--top", "+x", "--parting-height", "20")
        _analyze(window)
        cameras.append(_camera(window))

    np.testing.assert_allclose(cameras[0], cameras[1], atol=_TOLERANCE_M)


def test_analyze_draws_a_mold_top_set_for_the_first_time(
    make_window: Callable[[], "MainWindow"], tmp_path: Path, project: Path, told: list[str]
) -> None:
    path = tmp_path / "unset.mrcast"
    stl = project.with_suffix(".stl")
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    window = make_window()
    _open(window, path)
    assert window.mold_top_actor is None
    _set_mold(path, "--top", "+x", "--parting-height", "20")

    _analyze(window)

    assert told == ["Project settings changed"]
    assert _bounds_m(window.mold_top_actor)[1] > _BOX_M[0]
    np.testing.assert_allclose(_bounds_m(window.parting_plane_actor)[:2], 0.02, atol=_TOLERANCE_M)
    np.testing.assert_allclose(_camera(window)[2], (1, 0, 0), atol=1e-9)
