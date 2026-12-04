"""Check whether VTK can render here, before the 3D view is created.

VTK needs OpenGL 3.2 or later. A computer without a GPU driver (for example a fresh Windows
install, a virtual machine or a CI runner) may offer only Windows' built-in OpenGL 1.1, and
rendering a 3D view there can crash the process. The app checks first and, when OpenGL is
not good enough, shows the rest of the window without the 3D view.
"""

import os
from dataclasses import dataclass

from vtkmodules.vtkCommonCore import vtkOutputWindow, vtkStringOutputWindow
from vtkmodules.vtkRenderingCore import vtkRenderWindow

# Registers the OpenGL implementation of vtkRenderWindow (the factory override).
import vtkmodules.vtkRenderingOpenGL2  # noqa: F401  # isort: skip

DISABLE_3D_VIEW_ENV = "MRF_APP_DISABLE_3D_VIEW"
"""Environment variable that, set to ``1``, makes the app start without the 3D view.

A workaround for a graphics driver that crashes, and a way to test the app without OpenGL.
"""

REQUIRED_OPENGL_VERSION = "3.2"
"""Lowest OpenGL version VTK's OpenGL2 backend renders with (a VTK requirement)."""


@dataclass(frozen=True)
class OpenGLStatus:
    """Result of :func:`probe_opengl`."""

    available: bool
    """``True`` when VTK can create an OpenGL context good enough to render."""

    reason: str
    """Why it is not available, or which render window class will be used (for the log)."""

    vtk_messages: str = ""
    """Errors and warnings VTK reported during the check (for the log)."""


def probe_opengl() -> OpenGLStatus:
    """Return whether VTK can create an OpenGL 3.2 (or later) context here.

    Uses the render window class VTK picks for this platform, the same one the 3D view uses.
    The check creates and destroys a small hidden context. It is skipped, and the result is
    "not available", when the environment variable :data:`DISABLE_3D_VIEW_ENV` is ``1``.
    """
    if os.environ.get(DISABLE_3D_VIEW_ENV) == "1":
        return OpenGLStatus(False, f"the 3D view is disabled by {DISABLE_3D_VIEW_ENV}=1")
    # Collect VTK's messages instead of letting VTK show them (on Windows, in a window).
    previous_output = vtkOutputWindow.GetInstance()
    captured = vtkStringOutputWindow()
    vtkOutputWindow.SetInstance(captured)
    try:
        window = vtkRenderWindow()
        window_class = window.GetClassName()
        try:
            supported = bool(window.SupportsOpenGL())
        finally:
            window.Finalize()
    finally:
        vtkOutputWindow.SetInstance(previous_output)
    messages = " ".join(captured.GetOutput().split())
    if supported:
        return OpenGLStatus(
            True, f"{window_class} supports OpenGL {REQUIRED_OPENGL_VERSION}+", messages
        )
    return OpenGLStatus(
        False,
        f"{window_class} cannot create an OpenGL {REQUIRED_OPENGL_VERSION} context "
        "(no GPU driver, or only a software OpenGL 1.1 implementation)",
        messages,
    )
