"""The view of a model or project that is opened: its direction (issue #1969) and fit (#1970).

Also the view after a save that takes over the mold settings of the file (issue #2054), and after
a language switch (issue #2168).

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

from mrfoundry.app import cli
from mrfoundry.app.main_window_mold import oblique_view_vector
from mrfoundry.project import MoldOrientation, MoldUpAxis

if TYPE_CHECKING:
    import pyvista as pv
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]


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
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The titles of the message boxes, which close at once."""
    from PySide6.QtWidgets import QMessageBox

    titles: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: titles.append(box.windowTitle()))
    return titles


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


# -- the fit of the camera (issue #1970) --------------------------------------------------


@pytest.fixture
def make_sized_window(
    make_window: Callable[[], "MainWindow"],
) -> Callable[[tuple[int, int]], "MainWindow"]:
    """Make a window of a given size whose render window has the size of the 3D view.

    The camera is fitted to the size of the render window. ``QOpenGLWidget`` passes a resize on
    to it (``resizeGL``) only when it has an OpenGL context, which the ``offscreen`` platform
    does not give it; there an event filter passes the size on, in the same resize event.

    A window that is not shown (Windows, see ``make_window``) gets no resize events, so its
    render window keeps one size: there the tests of the panel width cannot catch a wrong fit,
    and only the parting-plane test can.
    """
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QResizeEvent
    from pyvistaqt import QtInteractor

    class SizeToRenderWindow(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if isinstance(watched, QtInteractor) and isinstance(event, QResizeEvent):
                assert watched.render_window is not None
                watched.render_window.SetSize(event.size().width(), event.size().height())
            return False

    def make(size: tuple[int, int]) -> "MainWindow":
        window = make_window()
        assert window.plotter is not None
        if not window.plotter.isValid():  # no OpenGL context
            window.plotter.installEventFilter(SizeToRenderWindow(window.plotter))
        _settle(window, size)
        return window

    return make


def _settle(window: "MainWindow", size: tuple[int, int] | None = None) -> None:
    """Resize ``window`` if asked, and let Qt finish the layout of its panels and 3D view."""
    from PySide6.QtWidgets import QApplication

    if size is not None:
        window.resize(*size)
    for _ in range(10):
        QApplication.processEvents()


def _camera(window: "MainWindow") -> NDArray[np.float64]:
    """Return the position, the focal point and the up vector of the camera."""
    assert window.plotter is not None
    camera = window.plotter.renderer.GetActiveCamera()
    return np.array([camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()])


def _picture_extent(window: "MainWindow", points_m: NDArray[np.float64]) -> float:
    """Return how far ``points_m`` reach from the center of the picture; its edges are at 1."""
    assert window.plotter is not None
    renderer = window.plotter.renderer
    matrix = renderer.GetActiveCamera().GetCompositeProjectionTransformMatrix(
        renderer.GetTiledAspectRatio(), -1.0, 1.0
    )
    transform = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
    points = np.column_stack([points_m, np.ones(len(points_m))]) @ transform.T
    return float(np.abs(points[:, :2] / points[:, 3:]).max())


def _model_corners_m(window: "MainWindow") -> NDArray[np.float64]:
    assert window.surface_mesh is not None
    x_m, y_m, z_m = np.asarray(window.surface_mesh.bounds_m).T
    return np.array([[x, y, z] for x in x_m for y in y_m for z in z_m])


def _assert_fitted(window: "MainWindow") -> None:
    """The whole model is in the picture, exactly as Reset view would show it."""
    _settle(window)
    assert _picture_extent(window, _model_corners_m(window)) < 1.0
    fitted = _camera(window)
    window.reset_view()
    np.testing.assert_allclose(fitted, _camera(window), atol=1e-9)


@pytest.mark.parametrize("size", [(1280, 800), (1600, 1000), (1920, 1080)])
def test_the_first_opened_project_is_shown_whole_although_its_panels_narrow_the_view(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path, size: tuple[int, int]
) -> None:
    project = _create_project(make_sized_window(size), model, "plain.mrcast", None)
    window = make_sized_window(size)
    assert window.plotter is not None
    assert window.model_panel.isHidden()
    width_before_px = window.plotter.width()

    _open_project(window, project)

    _assert_fitted(window)
    if window.isVisible():  # a hidden window is laid out only when the camera is fitted
        assert window.plotter.width() < width_before_px

    _open_project(window, project)  # the panels are shown already
    _assert_fitted(window)


def test_a_model_after_a_project_fills_the_view_that_the_hidden_panels_leave(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> None:
    window = make_sized_window((1600, 1000))
    _open_model(window, model)
    _assert_fitted(window)
    _create_project(window, model, "plain.mrcast", None)
    _assert_fitted(window)
    assert window.plotter is not None
    width_before_px = window.plotter.width()

    _open_model(window, model)

    _assert_fitted(window)
    if window.isVisible():
        assert window.plotter.width() > width_before_px


def test_a_project_with_a_parting_plane_is_opened_with_the_whole_plane_in_the_view(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> None:
    window = make_sized_window((1600, 1000))
    project = _create_project(window, model, "plane.mrcast", "+z")
    assert window.set_parting_plane(0.0)
    window.save_project_action.trigger()
    _finish_job(window)
    assert not window.is_modified

    _open_project(window, project)

    assert window.mold_top_actor is not None
    assert window.parting_plane_actor is not None
    _assert_view(window, _isometric_view("+z"))
    _assert_fitted(window)
    plane_m = np.asarray(window.parting_plane_actor.GetMapper().GetInput().points)
    assert _picture_extent(window, plane_m) < 1.0


def test_a_later_resize_does_not_move_the_camera_the_user_has_set(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> None:
    window = make_sized_window((1600, 1000))
    project = _create_project(window, model, "plain.mrcast", None)
    _open_project(window, project)
    # At once, before Qt has run the event loop again.
    window.camera_actions["zoom_in_action"].trigger()
    window.camera_actions["rotate_left_15_action"].trigger()
    chosen = _camera(window)

    _settle(window)
    np.testing.assert_array_equal(_camera(window), chosen)
    _settle(window, (1280, 800))
    np.testing.assert_array_equal(_camera(window), chosen)
    window.model_panel.hide()
    _settle(window)
    np.testing.assert_array_equal(_camera(window), chosen)


# -- a save that takes over mold settings changed in the file (issue #2054) ---------------


@pytest.fixture
def project_window(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> tuple["MainWindow", Path]:
    """A window that has a project with the mold top +Z and a parting plane open."""
    window = make_sized_window((1600, 1000))
    project = _create_project(window, model, "plane.mrcast", "+z")
    assert window.set_parting_plane(0.0)
    _save(window)
    return window, project


def _save(window: "MainWindow") -> None:
    window.save_project_action.trigger()
    _finish_job(window)
    assert not window.is_modified


def _run_cli(*arguments: str) -> None:
    assert cli.main(list(arguments)) == cli.EXIT_OK


def _drawn_points_m(actor: "pv.Actor | None") -> NDArray[np.float64]:
    assert actor is not None
    return np.asarray(actor.GetMapper().GetInput().points, dtype=np.float64)


# The model reaches from -50 mm to 50 mm along X and from -40 mm to 40 mm along Y.
@pytest.mark.parametrize(("top", "height_mm"), [("+x", "50"), ("-x", "-50"), ("+y", "-40")])
def test_a_save_that_adopts_another_mold_top_and_plane_shows_both_whole(
    project_window: tuple["MainWindow", Path], top: MoldUpAxis, height_mm: str, told: list[str]
) -> None:
    window, project = project_window
    _run_cli("set-mold", str(project), f"--top={top}", f"--parting-height={height_mm}")

    _save(window)

    assert window.mold_orientation == MoldOrientation.from_axis(top)
    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == pytest.approx(float(height_mm) / 1000)
    _assert_view(window, _isometric_view(top))
    assert _picture_extent(window, _drawn_points_m(window.parting_plane_actor)) < 1.0
    assert _picture_extent(window, _drawn_points_m(window.mold_top_actor)) < 1.0
    _assert_fitted(window)
    assert told == ["Project settings changed"]


@pytest.mark.parametrize("height_mm", ["20", None])
def test_a_save_that_adopts_no_other_mold_top_does_not_move_the_camera(
    project_window: tuple["MainWindow", Path], height_mm: str | None, told: list[str]
) -> None:
    window, project = project_window
    window.camera_actions["zoom_in_action"].trigger()
    window.camera_actions["rotate_left_15_action"].trigger()
    chosen = _camera(window)
    if height_mm is not None:
        _run_cli("set-mold", str(project), f"--parting-height={height_mm}")

    _save(window)

    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == pytest.approx(float(height_mm or "0") / 1000)
    np.testing.assert_array_equal(_camera(window), chosen)
    assert told == ([] if height_mm is None else ["Project settings changed"])


def test_a_save_that_adopts_a_removed_mold_top_draws_the_view_without_its_arrow(
    project_window: tuple["MainWindow", Path],
    model: Path,
    monkeypatch: pytest.MonkeyPatch,
    told: list[str],
) -> None:
    window, project = project_window
    assert window.plotter is not None
    plotter = window.plotter
    arrow = window.mold_top_actor
    assert arrow is not None
    arrow_drawn: list[bool] = []
    monkeypatch.setattr(
        plotter, "render", lambda: arrow_drawn.append(bool(plotter.renderer.HasViewProp(arrow)))
    )
    _run_cli("import", str(model), "--unit", "mm", "-o", str(project), "--force")

    _save(window)

    assert window.mold_orientation is None
    assert window.mold_top_actor is None
    assert window.parting_plane_actor is None
    assert arrow_drawn
    assert not arrow_drawn[-1]
    assert told == ["Project settings changed"]


# -- the fit of the camera when an analysis opens the Distance field panel (issue #2055) ----


def _analyze(window: "MainWindow") -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    assert window.start_analysis(AnalysisResolution(spacing_mm=10.0))
    _finish_job(window)
    assert window.shown_analysis is not None
    assert not window.field_panel.isHidden()


def _drag_mouse(
    window: "MainWindow", to_px: tuple[int, int] = (230, 215), *, ctrl: bool = False
) -> None:
    """Drag with the left mouse button from (200, 200) to ``to_px``, through VTK's own style."""
    assert window.plotter is not None
    render_window = window.plotter.render_window
    assert render_window is not None
    if 0 in render_window.GetSize():  # a window that is not shown (Windows, see make_window)
        # VTK divides the mouse movement by the size.
        render_window.SetSize(window.plotter.width(), window.plotter.height())
    interactor = window.plotter.iren.interactor
    interactor.SetEventInformation(200, 200, int(ctrl), 0, "\0", 0, None)
    interactor.LeftButtonPressEvent()
    interactor.SetEventInformation(*to_px, int(ctrl), 0, "\0", 0, None)
    interactor.MouseMoveEvent()
    interactor.LeftButtonReleaseEvent()
    assert np.isfinite(_camera(window)).all()


def _spin_with_mouse(window: "MainWindow") -> None:
    """Turn the picture around the line of sight (Ctrl and drag): only the up vector changes."""
    before = _camera(window)
    _drag_mouse(window, ctrl=True)
    np.testing.assert_array_equal(_camera(window)[:2], before[:2])


def _turn_mouse_wheel(window: "MainWindow") -> None:
    assert window.plotter is not None
    window.plotter.iren.interactor.MouseWheelForwardEvent()


def _zoom_to_corner(window: "MainWindow") -> None:
    """Zoom to a point of the model, without the mouse cursor that zoom_to_cursor reads."""
    from functools import partial

    from mrfoundry.app import main_window_camera

    assert window.surface_mesh is not None
    main_window_camera._move_camera(
        window,
        partial(
            main_window_camera.pose_at_point,
            point_m=_model_corners_m(window)[0],
            diagonal_m=window.surface_mesh.diagonal_m,
        ),
    )


@pytest.mark.parametrize("view", ["reset_view_action", "isometric_view_action", "mold_top"])
def test_the_whole_model_stays_in_the_view_when_an_analysis_opens_its_panel(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path, view: str
) -> None:
    window = make_sized_window((1600, 1000))
    _open_project(window, _create_project(window, model, "plain.mrcast", None))
    # Beside the Model panel, the Distance field panel takes no more width from the 3D view.
    window.model_panel.hide()
    _settle(window)
    if view == "mold_top":
        assert window.set_mold_top("+x")
    else:
        getattr(window, view).trigger()
    _assert_fitted(window)
    direction = _view(window)
    assert window.plotter is not None
    width_before_px = window.plotter.width()

    _analyze(window)

    _settle(window)
    if window.isVisible():  # a window that is not shown gets no resize events
        assert window.plotter.width() < width_before_px
    _assert_fitted(window)
    _assert_view(window, direction)

    # A stored analysis opens the panel in the same way.
    window.field_panel.hide()
    _settle(window)
    window.reset_view()
    assert window.show_stored_analysis(0)
    _assert_fitted(window)
    _assert_view(window, direction)


def test_an_analysis_of_a_project_just_opened_shows_the_whole_model(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> None:
    window = make_sized_window((1600, 1000))
    _open_project(window, _create_project(window, model, "plain.mrcast", None))

    _analyze(window)

    _assert_fitted(window)
    _assert_view(window, _isometric_view("+z"))


def test_a_click_that_does_not_move_the_camera_does_not_keep_the_model_cropped(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path
) -> None:
    window = make_sized_window((1600, 1000))
    _open_project(window, _create_project(window, model, "plain.mrcast", None))
    window.model_panel.hide()
    _settle(window)
    window.reset_view()
    fitted = _camera(window)
    _drag_mouse(window, (200, 200))
    clicked = _camera(window)
    np.testing.assert_array_equal(clicked[:2], fitted[:2])
    assert not np.allclose(clicked[2], fitted[2])  # VTK made it perpendicular to the view

    _analyze(window)

    _assert_fitted(window)


@pytest.mark.parametrize(
    "move",
    [
        lambda window: window.camera_actions["zoom_in_action"].trigger(),
        lambda window: window.camera_actions["pan_left_action"].trigger(),
        lambda window: window.camera_actions["rotate_up_15_action"].trigger(),
        _drag_mouse,
        _spin_with_mouse,
        _turn_mouse_wheel,
        _zoom_to_corner,
    ],
    ids=["zoom", "pan", "rotate", "mouse drag", "mouse spin", "mouse wheel", "zoom to point"],
)
def test_an_analysis_does_not_move_the_camera_the_user_has_set(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"],
    model: Path,
    move: Callable[["MainWindow"], None],
) -> None:
    window = make_sized_window((1600, 1000))
    _open_project(window, _create_project(window, model, "plain.mrcast", None))
    window.model_panel.hide()  # the Distance field panel then narrows the 3D view
    _settle(window)
    fitted = _camera(window)
    move(window)
    chosen = _camera(window)
    assert not np.allclose(chosen, fitted)

    _analyze(window)
    _settle(window)
    np.testing.assert_array_equal(_camera(window), chosen)

    assert window.show_stored_analysis(0)
    _settle(window)
    np.testing.assert_array_equal(_camera(window), chosen)


def test_an_analysis_fits_the_view_to_the_parting_plane_set_in_the_file(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"], model: Path, told: list[str]
) -> None:
    window = make_sized_window((1600, 1000))
    project = _create_project(window, model, "plane.mrcast", "+z")
    _open_project(window, project)
    _run_cli("set-mold", str(project), "--parting-height=0")

    _analyze(window)

    _assert_fitted(window)
    assert _picture_extent(window, _drawn_points_m(window.parting_plane_actor)) < 1.0
    assert told == ["Project settings changed"]


# -- a language switch, which changes the width of the panels (issue #2168) ---------------


@pytest.fixture
def english_after() -> Iterator[Callable[["MainWindow"], None]]:
    """Switch the window passed to it back to English: the translators belong to the app."""
    windows: list[MainWindow] = []
    yield windows.append
    for window in windows:
        window.set_language("en")


@pytest.mark.parametrize("size", [(1280, 800), (1600, 1000)])
def test_the_whole_model_stays_in_the_view_after_a_language_switch(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"],
    english_after: Callable[["MainWindow"], None],
    model: Path,
    size: tuple[int, int],
) -> None:
    window = make_sized_window(size)
    english_after(window)
    _open_project(window, _create_project(window, model, "top.mrcast", "+x"))
    _assert_fitted(window)
    direction = _view(window)
    assert window.plotter is not None
    width_before_px = window.plotter.width()

    window.language_actions["pl"].trigger()

    _settle(window)
    if window.isVisible():  # a window that is not shown gets no resize events
        assert window.plotter.width() < width_before_px
    _assert_fitted(window)
    _assert_view(window, direction)

    window.language_actions["en"].trigger()

    _assert_fitted(window)
    _assert_view(window, direction)


def test_a_language_switch_does_not_move_the_camera_the_user_has_set(
    make_sized_window: Callable[[tuple[int, int]], "MainWindow"],
    english_after: Callable[["MainWindow"], None],
    model: Path,
) -> None:
    window = make_sized_window((1280, 800))
    english_after(window)
    _open_project(window, _create_project(window, model, "plain.mrcast", None))
    _settle(window)
    window.camera_actions["zoom_in_action"].trigger()
    chosen = _camera(window)

    for language in ("pl", "en"):
        window.language_actions[language].trigger()
        _settle(window)
        np.testing.assert_array_equal(_camera(window), chosen)
