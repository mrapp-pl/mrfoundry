"""Application entry point: ``mrf-app`` or ``python -m mrfoundry.app``.

A file given on the command line is opened at start-up the same way as dropping that file on
the window (:mod:`mrfoundry.app.main_window_drop`): a ``.mrcast`` project is opened (this is how
the Windows file association starts the app; a file named just ``.mrcast``, in any case, is a
project too, by the rule that names new project files), and a casting model whose suffix the reader
registry knows (STL, STEP) starts File > New project from model with that file. Only the first
such file is used. Options (other arguments go to Qt):

* ``--smoke-test``: build the main window, render one frame and exit (see
  :mod:`mrfoundry.app.smoke_test`),
* ``--smoke-test-log PATH``: write the smoke test log to ``PATH`` instead of stderr.

:mod:`mrfoundry.app.main_window` is imported inside functions, not at the top of this module: it
imports PyVista and with it Matplotlib, whose import fails when no folder is writable for its
cache. :func:`main` reports that failure in words instead of a traceback.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QMimeData, QSettings, QStandardPaths, QUrl
from PySide6.QtWidgets import QApplication, QMessageBox

from mrfoundry.app.app_icon import app_icon
from mrfoundry.app.languages import LanguageSwitcher, load_language
from mrfoundry.app.logging_setup import configure_file_logging, install_excepthooks
from mrfoundry.app.main_window_drop import (
    DropKind,
    DroppedFile,
    Refusal,
    is_existing_file,
    is_project_path,
    open_dropped_file,
    refusal_text,
)
from mrfoundry.app.model_readers import model_format_for
from mrfoundry.app.opengl import probe_opengl
from mrfoundry.app.smoke_test import _WINDOWLESS_QT_PLATFORMS, run_smoke_test
from mrfoundry.app.version import app_version
from mrfoundry.geometry.model_readers import UnsupportedFormatError

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

ORGANIZATION_NAME = "mrapp"
"""Organization name used by QSettings to locate the settings store."""

_log = logging.getLogger(__name__)


def configure_application() -> None:
    """Set the organization, application name and version used by Qt (and QSettings)."""
    from mrfoundry.app.main_window import APP_NAME

    QCoreApplication.setOrganizationName(ORGANIZATION_NAME)
    QCoreApplication.setApplicationName(APP_NAME)
    QCoreApplication.setApplicationVersion(app_version())


def default_log_folder() -> Path:
    """Return the per-user folder of the log file (call :func:`configure_application` first)."""
    location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(location)


_file_logging_off: tuple[Path, str] | None = None
"""Folder and error of the last failed :func:`setup_logging`; ``None`` after a successful one."""


def file_logging_off() -> tuple[Path, str] | None:
    """Return the folder and the error of a failed :func:`setup_logging`, or ``None``.

    Help > About shows it: the windowed installer build has no stderr, so the About text is
    the only place that says no log file is written.
    """
    return _file_logging_off


def setup_logging(folder: Path) -> Path | None:
    """Log to a file in ``folder`` and log uncaught exceptions; return the log file path.

    A folder that cannot be written (read-only profile, no space) must not stop the app from
    starting: the app then runs without file logging and ``None`` is returned. The failure
    is printed to stderr (a console start) and recorded for Help > About, which is the only
    place it shows in the windowed build: that build has no stderr. The exception hooks are
    installed either way.
    """
    global _file_logging_off
    log_file: Path | None
    try:
        log_file = configure_file_logging(folder)
    except OSError as error:
        log_file = None
        _file_logging_off = (folder, str(error))
        if sys.stderr is not None:
            print(
                f"warning: file logging is off, cannot write to {folder}: {error}",
                file=sys.stderr,
            )
    else:
        _file_logging_off = None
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
    from mrfoundry.app.main_window import MainWindow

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


def _file_kind(arg: str) -> DropKind | None:
    """Return how a drop would open a file named ``arg``, or ``None`` when it would not.

    The rules are those of the drop path: a project by
    :func:`mrfoundry.app.main_window_drop.is_project_path` (so ``.mrcast`` alone is one), a
    casting model by the reader registry's suffixes (case-insensitive). Options (``-style``)
    never count.
    """
    if arg.startswith("-"):
        return None
    if is_project_path(Path(arg)):
        return DropKind.PROJECT
    try:
        model_format_for(arg)
    except UnsupportedFormatError:
        return None
    return DropKind.MODEL


def split_file_argument(args: Sequence[str]) -> tuple[DroppedFile | None, list[str]]:
    """Take the first project or casting model path out of ``args``; return it and the rest.

    The path is found by its suffix rather than by position, so that values of Qt options
    (``-platform offscreen``) are never taken for a file. Only the first such path is taken;
    later ones stay in the remaining arguments (and go to Qt, which ignores them).
    """
    for index, arg in enumerate(args):
        kind = _file_kind(arg)
        if kind is not None:
            return DroppedFile(Path(arg), kind), [*args[:index], *args[index + 1 :]]
    return None, list(args)


def open_file_argument(window: MainWindow, file: DroppedFile) -> None:
    """Open the file given on the command line in ``window``.

    A project is opened with :meth:`MainWindow.open_project`; a casting model starts a new
    project from it exactly as a drop of that file on the window does
    (:func:`mrfoundry.app.main_window_drop.open_dropped_file`). A model path that is not a
    file (missing, or a folder) is refused as a drop refuses it: the status bar says why and
    nothing is asked. The path is made absolute first, against the folder the app was
    started in. A model path that cannot be checked (an ``OSError`` from ``is_file``, for
    example a file name that is too long) is refused in the same way. A path that cannot be
    made absolute (an ``OSError`` from ``resolve``) is refused too, a project as well as a
    model; any other project path goes to :meth:`MainWindow.open_project`, which reports a
    project it cannot read.
    """
    try:
        path = file.path.resolve()
    except OSError:
        path = file.path
        is_file = False
    else:
        is_file = file.kind is DropKind.PROJECT or is_existing_file(path)
    if not is_file:
        mime_data = QMimeData()
        mime_data.setUrls([QUrl.fromLocalFile(str(path))])
        _log.warning("the file given on the command line is not a file: %s", path)
        window.statusBar().showMessage(refusal_text(Refusal.NOT_A_FILE, mime_data))
    elif file.kind is DropKind.PROJECT:
        window.open_project(path)
    else:
        open_dropped_file(window, DroppedFile(path, DropKind.MODEL))


def _parse_args(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    """Split ``argv`` into the app's options and the arguments left for Qt.

    The file to open (``args.file``, see :func:`split_file_argument`) is taken from the
    arguments left over.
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
    args.file, rest = split_file_argument(rest)
    return args, [argv[0] if argv else "mrf-app", *rest]


def _is_no_writable_folder(error: OSError) -> bool:
    """Return whether ``error`` is Matplotlib's "no writable cache directory" error.

    Matplotlib raises a plain ``OSError`` without an ``errno``; its text names the environment
    variable that sets the folder.
    """
    return "MPLCONFIGDIR" in str(error)


def _can_show_message_box() -> bool:
    """Return whether creating a ``QApplication`` is safe: without a display Qt aborts."""
    return sys.platform in ("win32", "darwin") or any(
        os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY")
    )


def _report_no_writable_folder(
    error: OSError, qt_argv: list[str], *, message_box: bool, log_path: Path | None = None
) -> None:
    """Say that the app cannot start without a writable folder, and which folder that is.

    The text goes to stderr (if there is one) as one line and, with ``message_box``, to a
    message box where Qt can show one: the windowed installer build has no stderr. It also goes
    to ``log_path``, the smoke test log, when given. It is in English: the translations are not
    loaded yet.
    """
    text = (
        "mrFOUNDRY Cast Design cannot start because it has no folder it can write to. Make the "
        "folder named here, or the folder for temporary files, writable for your user, then "
        f"start the app again: {error}"
    )
    if sys.stderr is not None:
        print(f"error: {text}", file=sys.stderr)
    if log_path is not None:
        # The log may be in a folder that is not writable either; stderr is all there is then.
        with contextlib.suppress(OSError):
            log_path.write_text(f"error: {text}\n", encoding="utf-8")
    if not message_box or not _can_show_message_box():
        return
    app = QApplication.instance() or QApplication(qt_argv)
    # Without native windows nobody could close the box, and the process would never end.
    if QApplication.platformName() not in _WINDOWLESS_QT_PLATFORMS:
        # Imported only here, because it loads the analysis packages. It must not import
        # Matplotlib, whose failed import is what this box reports.
        from mrfoundry.app.error_texts import plain_box_text

        QMessageBox.critical(None, "mrFOUNDRY Cast Design", plain_box_text(text))
    del app


def main(argv: Sequence[str] | None = None) -> int:
    """Start the GUI (or the smoke test) and return its exit code."""
    args, qt_argv = _parse_args(list(argv) if argv is not None else sys.argv)
    try:
        import mrfoundry.app.main_window  # noqa: F401 - only to report a failed import
    except OSError as error:
        if not _is_no_writable_folder(error):
            raise
        _report_no_writable_folder(
            error,
            qt_argv,
            message_box=not args.smoke_test,
            log_path=args.smoke_test_log if args.smoke_test else None,
        )
        return 1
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
    if args.file is not None:
        open_file_argument(window, args.file)
    return app.exec()
