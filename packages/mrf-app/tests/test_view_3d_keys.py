"""The 3D view passes no keys to pyvista or VTK; the mouse still turns the camera (#766).

By default pyvista and the VTK interactor style bind single keys in the render window
(``w`` wireframe, ``3`` stereo, ``v`` isometric view, the arrows zoom, and more). The
window's 3D view must leave every key to the app's own shortcuts. These tests need a shown
3D view with a VTK OpenGL context (as test_app_drop.py, they run under offscreen Qt on Linux),
so they are skipped on the Windows CI runners, which cannot create one.
"""

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [
    pytest.mark.gui,
    # As in test_legend_labels.py: the Windows CI runners cannot create the VTK OpenGL
    # context, and these tests need it (key and mouse events reach VTK only in a shown view).
    # A Windows machine with a screen runs them.
    pytest.mark.skipif(
        sys.platform == "win32" and "CI" in os.environ,
        reason="the Windows CI runners cannot create a VTK OpenGL context",
    ),
]

# The default keys of pyvista and of the VTK interactor style, as measured on Windows in
# #766, plus "i" (VTK's key that toggles interactor widgets) and "C" (pyvista's cell
# picking, sent with Shift). Each is pressed with the 3D view focused.
_DEFAULT_VIEW_KEYS = (
    "Key_W",
    "Key_S",
    "Key_V",
    "Key_R",
    "Key_B",
    "Key_F",
    "Key_P",
    "Key_J",
    "Key_T",
    "Key_3",
    "Key_E",
    "Key_Q",
    "Key_I",
    "Key_C",
    "Key_Plus",
    "Key_Minus",
    "Key_Up",
    "Key_Down",
)
_KEY_EVENTS = ("KeyPressEvent", "KeyReleaseEvent", "CharEvent")
# A turn of the camera before the keys, so the reset-camera key "r" would show as a change.
_AZIMUTH_DEG = 30.0
# A mouse drag across the view, as a fraction of its width; it must turn the camera.
_DRAG_FRACTION = 0.25


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    shown = create_main_window(qapp, settings, language="en", view_3d=True)
    shown.show()
    qapp.processEvents()
    yield shown
    dispose_window(qapp, shown)


def _camera(window: "MainWindow") -> tuple[tuple[float, ...], ...]:
    """Position, focal point, view-up and view angle of the 3D view's camera.

    The view angle is what pyvista's Up and Down keys change (``zoom_camera``).
    """
    plotter = window.plotter
    assert plotter is not None
    camera = plotter.camera
    return (
        camera.GetPosition(),
        camera.GetFocalPoint(),
        camera.GetViewUp(),
        (camera.GetViewAngle(),),
    )


def _view_state(window: "MainWindow") -> tuple[object, ...]:
    """Everything a default key changed in #766: camera, representation, stereo, actors."""
    plotter = window.plotter
    assert plotter is not None
    actor = window._model_actor
    assert actor is not None
    render_window = plotter.render_window
    assert render_window is not None
    return (
        _camera(window),
        plotter.camera.parallel_projection,
        actor.GetProperty().GetRepresentation(),
        render_window.GetStereoRender(),
        plotter.renderer.GetViewProps().GetNumberOfItems(),
        type(plotter.iren.style),
    )


def test_the_3d_view_has_no_pyvista_key_events(window: "MainWindow") -> None:
    plotter = window.plotter
    assert plotter is not None
    # pyvista's table of key callbacks (q, b, v, C, Up, Down, plus, minus by default).
    assert dict(plotter.iren._key_press_event_callbacks) == {}


def test_no_default_key_changes_the_3d_view(qapp: "QApplication", window: "MainWindow") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    plotter = window.plotter
    assert plotter is not None
    plotter.camera.Azimuth(_AZIMUTH_DEG)
    plotter.render()
    reached_vtk: list[str] = []
    interactor = plotter.iren.interactor
    tags = [
        interactor.AddObserver(name, lambda _caller, event: reached_vtk.append(event))
        for name in _KEY_EVENTS
    ]
    plotter.setFocus()
    qapp.processEvents()
    before = _view_state(window)
    try:
        for key_name in _DEFAULT_VIEW_KEYS:
            modifier = (
                Qt.KeyboardModifier.ShiftModifier
                if key_name == "Key_C"
                else Qt.KeyboardModifier.NoModifier
            )
            QTest.keyClick(plotter, getattr(Qt.Key, key_name), modifier)
            qapp.processEvents()
            assert _view_state(window) == before, key_name
    finally:
        for tag in tags:
            interactor.RemoveObserver(tag)
    assert reached_vtk == []
    assert window.isVisible()
    assert plotter.isVisible()


def test_a_mouse_drag_still_turns_the_camera(qapp: "QApplication", window: "MainWindow") -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    plotter = window.plotter
    assert plotter is not None
    before = _camera(window)
    center = plotter.rect().center()
    end = center + QPoint(round(plotter.width() * _DRAG_FRACTION), 0)
    QTest.mousePress(plotter, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseMove(plotter, end)
    QTest.mouseRelease(plotter, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    qapp.processEvents()
    assert _camera(window) != before
