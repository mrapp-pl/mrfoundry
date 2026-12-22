"""Start the desktop app, wait for the 3D view to render and save a PNG screenshot.

Lets people and agents without a desktop see the app. Not run in CI.

Usage (from the repository root)::

    uv run python tools/screenshot_app.py OUTPUT.png [--language en|pl] [--wait-ms 2000] \\
        [--model PATH [--unit mm|cm|m|in]] [--project PATH.mrcast] [--analyze]

With ``--model`` the app opens a local STL or STEP file first, through the same workflow
import as File > Open model (ADR 0008); ``--unit`` is the length unit of an STL file
(default ``mm``). With ``--project`` the app works with a ``.mrcast`` project: together
with ``--model`` it creates the project from the model (File > New project from model,
replacing an existing file), otherwise it opens the project (File > Open project). With
``--analyze`` the distance-field analysis of the shown model (the demo solid without
``--model`` or ``--project``) runs first, is stored in the project if one is open, and the
screenshot shows its slice, legend and side panels; ``--wait-ms`` then counts from the end
of the analysis.

A ``--model`` file, or a ``--project`` file to open, that does not exist is refused before
the app starts. The tool never waits for a click: a dialog the app shows (for example
"Cannot open model") is printed to stderr and closed, and a model or project that cannot be
opened ends the run with ``error: cannot open ...`` and exit code 1. An analysis that
fails, or that the app does not start, ends the run with ``error: ...`` and exit code 1.

On Linux without a display the script restarts itself under ``xvfb-run`` (install the
``xvfb`` package). The language is applied for this run only; the user's stored
language choice is not changed.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from mrfoundry.app.languages import SOURCE_LANGUAGE, SUPPORTED_LANGUAGES
from mrfoundry.core.units import LENGTH_UNITS

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_IN_XVFB_ENV = "MRF_SCREENSHOT_IN_XVFB"
_XVFB_SCREEN = "1280x1024x24"
# How often the tool looks for a modal dialog to close (a dialog would wait for a click).
_DIALOG_POLL_MS = 50


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path, help="PNG file to write")
    parser.add_argument(
        "--language",
        default=SOURCE_LANGUAGE,
        choices=SUPPORTED_LANGUAGES,
        help=f"UI language code (default: {SOURCE_LANGUAGE})",
    )
    parser.add_argument(
        "--wait-ms", type=int, default=2000, help="time to wait for rendering (default: 2000)"
    )
    parser.add_argument("--model", type=Path, help="local STL or STEP file to open first")
    parser.add_argument(
        "--unit",
        default="mm",
        choices=LENGTH_UNITS,
        help="length unit of an STL file given with --model (default: mm)",
    )
    parser.add_argument(
        "--project",
        type=Path,
        help="project to open, or to create from --model (replaces an existing file)",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="run the distance-field analysis before taking the screenshot",
    )
    return parser.parse_args(argv)


def _missing_input_error(args: argparse.Namespace) -> str | None:
    """Return the error for an input file that does not exist, or ``None`` when all exist.

    ``--model`` must name a file. ``--project`` must name one only when it is opened (no
    ``--model``); with ``--model`` the project is created there.
    """
    if args.model is not None and not args.model.is_file():
        return f"--model file not found: {args.model}"
    if args.project is not None and args.model is None and not args.project.is_file():
        return f"--project file not found: {args.project}"
    return None


def _needs_virtual_display() -> bool:
    return (
        sys.platform.startswith("linux")
        and not os.environ.get("DISPLAY")
        and not os.environ.get(_IN_XVFB_ENV)
    )


def _rerun_under_xvfb(argv: list[str]) -> int:
    xvfb_run = shutil.which("xvfb-run")
    if xvfb_run is None:
        print("error: no display and xvfb-run is not installed", file=sys.stderr)
        return 2
    command = [xvfb_run, "-a", "-s", f"-screen 0 {_XVFB_SCREEN}"]
    command += [sys.executable, str(Path(__file__).resolve()), *argv]
    env = {**os.environ, _IN_XVFB_ENV: "1"}
    env.pop("QT_QPA_PLATFORM", None)  # use the X server, not the offscreen platform
    return subprocess.run(command, env=env, check=False).returncode


def _start_analysis(window: "MainWindow", stop: Callable[[int], None]) -> None:
    """Start the analysis of the shown model, or end the run when it does not start.

    ``MainWindow.start_analysis`` returns ``False`` without emitting ``analysis_finished``
    when it starts nothing (for example while a background job is still running), so
    waiting for that signal would never end: print an error and call ``stop(1)`` instead.
    A defensive guard: the tool's own flow does not reach that case today.
    """
    if not window.start_analysis():
        print("error: the analysis did not start", file=sys.stderr)
        stop(1)


def _take_screenshot(args: argparse.Namespace) -> int:
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.main_window import JOB_ANALYSIS

    app = QApplication([sys.argv[0]])
    with tempfile.TemporaryDirectory() as settings_dir:
        # A throwaway settings store, so the user's stored language stays as it is.
        settings = QSettings(str(Path(settings_dir) / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(app, settings, language=args.language)
        window.show()
        result: list[int] = []

        def close_modal_dialog() -> None:
            # A dialog (an error box such as "Cannot open model") runs its own event loop
            # and waits for a click that never comes here: print its text and close it, so
            # the job that showed it can end and report through job_finished.
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                return
            shown = [dialog.windowTitle()]
            if isinstance(dialog, QMessageBox):
                shown.append(dialog.text())
            print("dialog: " + ": ".join(part for part in shown if part), file=sys.stderr)
            if isinstance(dialog, QDialog):
                dialog.reject()
            else:
                dialog.close()

        dialog_watch = QTimer(window)
        dialog_watch.setInterval(_DIALOG_POLL_MS)
        dialog_watch.timeout.connect(close_modal_dialog)
        dialog_watch.start()
        # STEP files declare their own unit; --unit applies to STL only.
        unit = None if args.model is not None and args.model.suffix.lower() != ".stl" else args.unit
        if args.project is not None and args.model is not None:
            opened = window.create_project(args.model, unit, args.project)
        elif args.project is not None:
            opened = window.open_project(args.project)
        elif args.model is not None:
            opened = window.load_model(args.model, unit)
        else:
            opened = True
        if not opened:
            print(f"error: cannot open {args.project or args.model}", file=sys.stderr)
            window.close()
            return 1

        def stop(code: int) -> None:
            result.append(code)
            window.close()
            app.quit()

        def grab() -> None:
            if window.plotter is not None:
                window.plotter.render()
            app.processEvents()
            screen = window.screen()
            pixmap = screen.grabWindow(window.winId()) if screen is not None else None
            if pixmap is None or pixmap.isNull():
                pixmap = window.grab()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            saved = pixmap.save(str(args.output), "PNG")
            print(f"{'saved' if saved else 'FAILED to save'} {args.output}")
            stop(0 if saved else 1)

        def opened_and_shown() -> None:
            if args.analyze:

                def analysis_finished(succeeded: bool) -> None:
                    if not succeeded:
                        print("error: the analysis failed", file=sys.stderr)
                        stop(1)
                        return
                    QTimer.singleShot(args.wait_ms, grab)

                window.analysis_finished.connect(analysis_finished)
                QTimer.singleShot(0, lambda: _start_analysis(window, stop))
            else:
                QTimer.singleShot(args.wait_ms, grab)

        if window.is_busy:
            # The model import or project open runs as a background job: go on when it ends.
            def open_finished(kind: str, succeeded: bool) -> None:
                if kind == JOB_ANALYSIS:
                    return  # the analysis started below reports through analysis_finished
                # Only the open job counts: a later job (such as a save before the
                # analysis) must not start a second analysis.
                window.job_finished.disconnect(open_finished)
                if not succeeded:
                    print(f"error: cannot open {args.project or args.model}", file=sys.stderr)
                    stop(1)
                    return
                opened_and_shown()

            window.job_finished.connect(open_finished)
        else:
            opened_and_shown()
        app.exec()
    return result[0] if result else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parse_args(argv)
    missing = _missing_input_error(args)
    if missing is not None:
        print(f"error: {missing}", file=sys.stderr)
        return 1
    if _needs_virtual_display():
        return _rerun_under_xvfb(argv)
    return _take_screenshot(args)


if __name__ == "__main__":
    raise SystemExit(main())
