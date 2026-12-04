"""Start-up smoke test of the app: ``mrf-app --smoke-test``.

Builds the main window, renders one frame of the 3D view and exits. Used by the Windows
installer build in CI to check that the bundled app starts (all modules, Qt plugins,
translations and VTK libraries are in the bundle) and how long that takes.

* When VTK cannot get an OpenGL 3.2 context (a computer or CI runner without a GPU driver),
  the main window is built without the 3D view, the log says why, and the test still
  passes: that is the app's normal behavior on such a computer.
* With a Qt platform without native windows (``QT_QPA_PLATFORM=offscreen``) the 3D view is
  built but not rendered, and the log says so.
* A watchdog ends the process when the test takes longer than :data:`SMOKE_TEST_TIMEOUT_S`;
  it runs outside the Python interpreter (``faulthandler``), so it also fires when the
  process is stuck in a graphics driver. The process then exits with code 1 and the log
  holds the Python stack.
* The log goes to the file given with ``--smoke-test-log`` (needed for the Windows GUI
  executable, which has no console), otherwise to stderr.

Exit codes: 0 success, 1 failure.
"""

import faulthandler
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import TextIO

SMOKE_TEST_TIMEOUT_S = 120.0
"""Watchdog limit for the whole smoke test (software limit, not a physical value)."""

_LOG_START_S = time.perf_counter()
"""Reference time of the log: when this module was imported.

That is after Python, Qt and VTK are loaded; the CI job times the whole process from outside.
"""

_SMOKE_TEST_LANGUAGE = "pl"
"""A translated language: switching to it checks that the bundle holds the ``.qm`` files."""

_WINDOWLESS_QT_PLATFORMS = ("offscreen", "minimal")
"""Qt platforms without native windows: VTK cannot render into the 3D view there."""

_RENDER_WAIT_MS = 50
"""Event processing time after showing the window, before rendering (software value)."""


class _Log:
    """Timestamped lines written (and flushed) to a text stream."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream

    def __call__(self, message: str) -> None:
        elapsed_s = time.perf_counter() - _LOG_START_S
        self.stream.write(f"[smoke-test {elapsed_s:8.3f} s] {message}\n")
        self.stream.flush()


def run_smoke_test(qt_argv: list[str], log_path: Path | None = None) -> int:
    """Run the smoke test and return the process exit code (0 success, 1 failure)."""
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8") as stream:
            return _run_logged(qt_argv, _Log(stream))
    if sys.stderr is None:  # GUI executable without a console and without a log file
        return 1
    return _run_logged(qt_argv, _Log(sys.stderr))


def _run_logged(qt_argv: list[str], log: _Log) -> int:
    faulthandler.enable(file=log.stream)
    faulthandler.dump_traceback_later(SMOKE_TEST_TIMEOUT_S, exit=True, file=log.stream)
    try:
        log(f"start: Python {platform.python_version()}, {platform.platform()}")
        log(f"frozen bundle: {bool(getattr(sys, 'frozen', False))}")
        _check_app(qt_argv, log)
    except Exception as error:
        log(f"FAILED: {type(error).__name__}: {error}")
        return 1
    finally:
        faulthandler.cancel_dump_traceback_later()
        faulthandler.disable()
    log("PASSED")
    return 0


def _check_app(qt_argv: list[str], log: _Log) -> None:
    """Build the window, render one frame, switch the language; raise on any failure."""
    from PySide6.QtCore import QEventLoop, QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main import configure_application, create_main_window
    from mrfoundry.app.opengl import probe_opengl

    log("modules imported")
    configure_application()
    app = QApplication(qt_argv)
    log(f"Qt platform: {app.platformName()}")

    status = probe_opengl()
    log(f"OpenGL: {status.reason}")
    if not status.available:
        log("3D view SKIPPED: the window is built without it, as on such a computer")

    with tempfile.TemporaryDirectory() as settings_dir:
        # A throwaway settings store: the smoke test never changes the user's settings.
        settings = QSettings(str(Path(settings_dir) / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(app, settings, language="en", view_3d=status.available)
        window.show()
        # A local event loop: quitting the application's loop would close the 3D view.
        loop = QEventLoop()
        QTimer.singleShot(_RENDER_WAIT_MS, loop.quit)
        loop.exec()
        log("main window shown")

        # Builds the STL and STEP readers: checks that mrfoundry.cad and OCP are bundled.
        suffixes = window.reader_registry.suffixes
        if not {".stl", ".step", ".stp"} <= suffixes:
            raise RuntimeError(f"model readers missing; found only {sorted(suffixes)}")
        log(f"model readers: {', '.join(sorted(suffixes))}")

        if window.plotter is not None and app.platformName() in _WINDOWLESS_QT_PLATFORMS:
            log(f"render SKIPPED: the Qt platform {app.platformName()!r} has no native windows")
        elif window.plotter is not None:
            window.plotter.render()
            frame = window.plotter.screenshot(return_img=True)
            if frame is None or frame.size == 0 or int(frame.max()) == int(frame.min()):
                raise RuntimeError("the rendered frame is empty (a single color)")
            height, width = frame.shape[:2]
            log(f"first frame rendered: {width} x {height} px")
            render_window = window.plotter.render_window
            if render_window is not None:
                for line in _opengl_details(render_window.ReportCapabilities()):
                    log(f"  {line}")

        source = "&File"
        window.set_language(_SMOKE_TEST_LANGUAGE)
        translated = window.file_menu.title()
        if translated == source:
            raise RuntimeError(f"no translation loaded for language {_SMOKE_TEST_LANGUAGE!r}")
        log(f"language {_SMOKE_TEST_LANGUAGE!r} loaded: {source!r} -> {translated!r}")
        window.close()
    log("main window closed")


def _opengl_details(capabilities: str) -> list[str]:
    """Return the vendor, renderer and version lines of a VTK capabilities report."""
    keys = ("OpenGL vendor", "OpenGL renderer", "OpenGL version")
    return [line.strip() for line in capabilities.splitlines() if line.strip().startswith(keys)]
