"""Application entry point: ``mrf-app`` or ``python -m mrfoundry.app``.

A ``.mrcast`` file given on the command line is opened at start-up (this is how the
Windows file association starts the app). Options (other arguments go to Qt):

* ``--smoke-test``: build the main window, render one frame and exit (see
  :mod:`mrfoundry.app.smoke_test`),
* ``--smoke-test-log PATH``: write the smoke test log to ``PATH`` instead of stderr.
"""

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSettings, QStandardPaths
from PySide6.QtWidgets import QApplication

from mrfoundry.app.app_icon import app_icon
from mrfoundry.app.languages import LanguageSwitcher, load_language
from mrfoundry.app.logging_setup import configure_file_logging, install_excepthooks
from mrfoundry.app.main_window import APP_NAME, PROJECT_SUFFIX, MainWindow, app_version
from mrfoundry.app.opengl import probe_opengl
from mrfoundry.app.smoke_test import run_smoke_test

ORGANIZATION_NAME = "mrapp"
"""Organization name used by QSettings to locate the settings store."""

_log = logging.getLogger(__name__)


def configure_application() -> None:
    """Set the organization, application name and version used by Qt (and QSettings)."""
    QCoreApplication.setOrganizationName(ORGANIZATION_NAME)
    QCoreApplication.setApplicationName(APP_NAME)
    QCoreApplication.setApplicationVersion(app_version())


def default_log_folder() -> Path:
    """Return the per-user folder of the log file (call :func:`configure_application` first)."""
    location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(location)


def setup_logging(folder: Path) -> Path | None:
    """Log to a file in ``folder`` and log uncaught exceptions; return the log file path.

    A folder that cannot be written (read-only profile, no space) must not stop the app from
    starting: the app then runs without file logging and ``None`` is returned. The
    exception hooks are installed either way.
    """
    log_file: Path | None
    try:
        log_file = configure_file_logging(folder)
    except OSError as error:
        log_file = None
        print(f"warning: file logging is off, cannot write to {folder}: {error}", file=sys.stderr)
    install_excepthooks()
    return log_file


def create_main_window(
    app: QApplication,
    settings: QSettings | None = None,
    language: str | None = None,
    *,
    view_3d: bool = True,
) -> MainWindow:
    """Create the main window with the stored (or the given) UI language.

    Also sets the application icon (:func:`mrfoundry.app.app_icon.app_icon`) on ``app``.

    Args:
        app: The running application; translators are installed on it.
        settings: Settings store; the default per-user store when ``None``.
        language: Language to start with; the stored choice when ``None``. Passing it
            does not change the stored choice.
        view_3d: Create the 3D view; ``False`` when OpenGL is not usable here
            (see :func:`mrfoundry.app.opengl.probe_opengl`).
    """
    if settings is None:
        settings = QSettings()
    app.setWindowIcon(app_icon())
    switcher = LanguageSwitcher(app)
    wanted = language if language is not None else load_language(settings)
    try:
        switcher.set_language(wanted)
    except FileNotFoundError as error:
        # A missing compiled translation must not stop the app: stay in English.
        _log.warning("cannot use the language %r, staying in English: %s", wanted, error)
    return MainWindow(switcher, settings, view_3d=view_3d)


def split_project_argument(args: Sequence[str]) -> tuple[Path | None, list[str]]:
    """Take the first ``.mrcast`` path out of ``args``; return it and the remaining arguments.

    The path is found by its suffix rather than by position, so that values of Qt options
    (``-platform offscreen``) are never taken for a project.
    """
    for index, arg in enumerate(args):
        if not arg.startswith("-") and arg.lower().endswith(PROJECT_SUFFIX):
            return Path(arg), [*args[:index], *args[index + 1 :]]
    return None, list(args)


def _parse_args(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    """Split ``argv`` into the app's options and the arguments left for Qt.

    The project to open (``args.project``) is taken from the arguments left over.
    """
    parser = argparse.ArgumentParser(prog=Path(argv[0]).name if argv else "mrf-app")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="build the main window, render one frame and exit (0 on success)",
    )
    parser.add_argument(
        "--smoke-test-log", type=Path, default=None, help="write the smoke test log to this file"
    )
    args, rest = parser.parse_known_args(list(argv[1:]))
    args.project, rest = split_project_argument(rest)
    return args, [argv[0] if argv else "mrf-app", *rest]


def main(argv: Sequence[str] | None = None) -> int:
    """Start the GUI (or the smoke test) and return its exit code."""
    args, qt_argv = _parse_args(list(argv) if argv is not None else sys.argv)
    if args.smoke_test:
        return run_smoke_test(qt_argv, args.smoke_test_log)
    configure_application()
    setup_logging(default_log_folder())
    app = QApplication(qt_argv)
    status = probe_opengl()
    if not status.available:
        _log.warning("3D view disabled: %s", status.reason)
    window = create_main_window(app, view_3d=status.available)
    window.show()
    if args.project is not None:
        window.open_project(args.project.resolve())
    return app.exec()
