"""Check whether the 3D view can render here, before it is created.

The 3D view (pyvistaqt) is a ``QOpenGLWidget``: VTK renders into an OpenGL context that Qt
creates, and it needs desktop OpenGL 3.2 or later with the core profile. A computer without a
GPU driver (for example a fresh Windows install, a virtual machine or a CI runner) may offer
only Windows' built-in OpenGL 1.1, and creating the 3D view there crashes the process. The
app checks first, with a context of the same format, and when OpenGL is not good enough shows
the rest of the window without the 3D view.
"""

import os
from dataclasses import dataclass

from PySide6.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext, QSurfaceFormat

DISABLE_3D_VIEW_ENV = "MRF_APP_DISABLE_3D_VIEW"
"""Environment variable that, set to ``1``, makes the app start without the 3D view.

A workaround for a graphics driver that crashes, and a way to test the app without OpenGL.
"""

REQUIRED_OPENGL_VERSION = "3.2"
"""Lowest OpenGL version VTK's OpenGL2 backend renders with (a VTK requirement)."""

_REQUIRED_VERSION = (3, 2)

# OpenGL enum values of the glGetString names (OpenGL API constants).
_GL_VENDOR = 0x1F00
_GL_RENDERER = 0x1F01
_GL_VERSION = 0x1F02


@dataclass(frozen=True)
class OpenGLStatus:
    """Result of :func:`probe_opengl`."""

    available: bool
    """``True`` when Qt can create an OpenGL context the 3D view can render with."""

    reason: str
    """Why it is not available, or which OpenGL implementation was found (for the log)."""


def required_surface_format() -> QSurfaceFormat:
    """Return the context format the 3D view asks Qt for: desktop OpenGL 3.2, core profile."""
    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setVersion(*_REQUIRED_VERSION)
    return fmt


def probe_opengl() -> OpenGLStatus:
    """Return whether Qt can create an OpenGL context the 3D view can render with.

    Creates a context with :func:`required_surface_format`, makes it current on a hidden
    surface and checks the version and profile Qt actually got. Needs a running
    ``QGuiApplication`` (or ``QApplication``). Skipped, with the result "not available",
    when the environment variable :data:`DISABLE_3D_VIEW_ENV` is ``1``.

    Raises:
        RuntimeError: no ``QGuiApplication`` exists yet.
    """
    if os.environ.get(DISABLE_3D_VIEW_ENV) == "1":
        return OpenGLStatus(False, f"the 3D view is disabled by {DISABLE_3D_VIEW_ENV}=1")
    if QGuiApplication.instance() is None:
        raise RuntimeError("probe_opengl() needs a QGuiApplication")

    context = QOpenGLContext()
    context.setFormat(required_surface_format())
    if not context.create():
        return OpenGLStatus(False, "Qt cannot create an OpenGL context")
    actual = context.format()
    surface = QOffscreenSurface()
    surface.setFormat(actual)
    surface.create()
    try:
        if not surface.isValid() or not context.makeCurrent(surface):
            return OpenGLStatus(False, "Qt cannot make an OpenGL context current")
        functions = context.functions()
        details = ", ".join(
            str(functions.glGetString(name) or "?")
            for name in (_GL_VERSION, _GL_RENDERER, _GL_VENDOR)
        )
        context.doneCurrent()
    finally:
        surface.destroy()

    version = (actual.majorVersion(), actual.minorVersion())
    found = f"OpenGL {version[0]}.{version[1]} ({details})"
    if context.isOpenGLES():
        return OpenGLStatus(False, f"only OpenGL ES is available: {found}")
    if version < _REQUIRED_VERSION:
        return OpenGLStatus(
            False,
            f"OpenGL {REQUIRED_OPENGL_VERSION} or later is needed, found {found} "
            "(no GPU driver: only Windows' OpenGL 1.1 or an old software renderer)",
        )
    if actual.profile() != QSurfaceFormat.OpenGLContextProfile.CoreProfile:
        return OpenGLStatus(False, f"no OpenGL core profile: {found}")
    return OpenGLStatus(True, found)
