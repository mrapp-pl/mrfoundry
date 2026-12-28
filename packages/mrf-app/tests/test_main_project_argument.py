"""A file path on the command line is opened at start-up as a drop of that file would be.

A ``.mrcast`` project is opened (the file association); a casting model (STL, STEP) starts a
new project from that model.
"""

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.main import split_file_argument
from mrfoundry.app.main_window_drop import DropKind, DroppedFile

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

    DisposeWindow = Callable[[QApplication, MainWindow], None]


def test_split_file_argument_finds_a_project_by_suffix() -> None:
    found, rest = split_file_argument(["-platform", "offscreen", "C:/x/Part.MRCAST", "-style"])
    assert found == DroppedFile(Path("C:/x/Part.MRCAST"), DropKind.PROJECT)
    assert rest == ["-platform", "offscreen", "-style"]


@pytest.mark.parametrize("name", ["model.stl", "Model.STL", "part.step", "part.STP"])
def test_split_file_argument_finds_a_casting_model_by_suffix(name: str) -> None:
    found, rest = split_file_argument(["-platform", "offscreen", name])
    assert found == DroppedFile(Path(name), DropKind.MODEL)
    assert rest == ["-platform", "offscreen"]


def test_split_file_argument_takes_only_the_first_file() -> None:
    found, rest = split_file_argument(["part.stl", "other.mrcast", "more.step"])
    assert found == DroppedFile(Path("part.stl"), DropKind.MODEL)
    assert rest == ["other.mrcast", "more.step"]


def test_split_file_argument_leaves_unknown_suffixes_and_options() -> None:
    args = ["-platform", "offscreen", "notes.txt", "-stl", "-x.mrcast"]
    found, rest = split_file_argument(args)
    assert found is None
    assert rest == args


def _run_main(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
    argv: list[str],
) -> tuple[list[Path], list[Path], list[list[str]]]:
    """Run ``main(argv)`` offscreen; return the projects opened, models imported, Qt argv.

    ``main()`` must not touch the user profile or leak process-wide state into later tests:
    the log setup is recorded instead of run (it would create the real per-user log folder,
    add a file handler and replace the exception hooks), and the application names set by
    ``configure_application()`` are restored afterwards.
    """
    from PySide6.QtCore import QCoreApplication, QSettings

    from mrfoundry.app import main as main_module
    from mrfoundry.app.main_window import MainWindow

    opened: list[Path] = []
    imported: list[Path] = []
    qt_argv: list[list[str]] = []

    class _App:
        """Stands in for the QApplication class: the test process already has one."""

        def __init__(self, argv: list[str]) -> None:
            qt_argv.append(argv)

        def exec(self) -> int:
            return 0

    real_create = main_module.create_main_window

    windows: list[MainWindow] = []

    def create(app: "QApplication", *_: object, **__: object) -> MainWindow:
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = real_create(qapp, settings, "en", view_3d=False)
        windows.append(window)
        return window

    def record_open(self: MainWindow, path: Path) -> bool:
        opened.append(path)
        return True

    def record_import(self: MainWindow, model: Path) -> bool:
        imported.append(model)
        return True

    monkeypatch.setattr(
        main_module, "probe_opengl", lambda: SimpleNamespace(available=False, reason="test")
    )
    monkeypatch.setattr(main_module, "QApplication", _App)
    log_folders: list[Path] = []
    monkeypatch.setattr(main_module, "setup_logging", lambda folder: log_folders.append(folder))
    monkeypatch.setattr(main_module, "create_main_window", create)
    monkeypatch.setattr(MainWindow, "open_project", record_open)
    monkeypatch.setattr(MainWindow, "new_project_from_model", record_import)

    names = (
        QCoreApplication.organizationName(),
        QCoreApplication.applicationName(),
        QCoreApplication.applicationVersion(),
    )
    handlers = list(logging.getLogger("mrfoundry").handlers)
    excepthook = sys.excepthook
    thread_excepthook = threading.excepthook
    try:
        assert main_module.main(argv) == 0
        assert log_folders == [main_module.default_log_folder()]
    finally:
        try:
            for window in windows:
                dispose_window(qapp, window)
        finally:
            for window in windows:
                window._switcher.set_language("en")
            QCoreApplication.setOrganizationName(names[0])
            QCoreApplication.setApplicationName(names[1])
            QCoreApplication.setApplicationVersion(names[2])
    assert logging.getLogger("mrfoundry").handlers == handlers
    assert sys.excepthook is excepthook
    assert threading.excepthook is thread_excepthook
    assert (
        QCoreApplication.organizationName(),
        QCoreApplication.applicationName(),
        QCoreApplication.applicationVersion(),
    ) == names
    return opened, imported, qt_argv


@pytest.mark.gui
def test_main_opens_the_project_given_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
) -> None:
    project = tmp_path / "part.mrcast"

    opened, imported, qt_argv = _run_main(
        monkeypatch,
        tmp_path,
        qapp,
        dispose_window,
        ["mrfoundry", str(project), "-platform", "offscreen"],
    )

    assert opened == [project.resolve()]
    assert imported == []
    assert qt_argv == [["mrfoundry", "-platform", "offscreen"]]


@pytest.mark.gui
def test_main_starts_a_new_project_from_the_model_given_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
) -> None:
    model = tmp_path / "part.stl"
    model.write_bytes(b"")  # never read: the import is recorded, not run

    opened, imported, qt_argv = _run_main(
        monkeypatch,
        tmp_path,
        qapp,
        dispose_window,
        ["mrfoundry", "-platform", "offscreen", str(model)],
    )

    assert imported == [model.resolve()]
    assert opened == []
    assert qt_argv == [["mrfoundry", "-platform", "offscreen"]]


@pytest.mark.gui
def test_main_makes_a_relative_model_path_absolute(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Part.STEP").write_bytes(b"")  # never read: the import is recorded, not run

    _, imported, _ = _run_main(
        monkeypatch, tmp_path, qapp, dispose_window, ["mrfoundry", "Part.STEP"]
    )

    assert imported == [(tmp_path / "Part.STEP").resolve()]


def _record_status_messages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every status bar message of every main window instead of showing it."""
    from PySide6.QtWidgets import QStatusBar

    messages: list[str] = []
    # On the class: undoing a patch of the window's own bar would write to a deleted object.
    monkeypatch.setattr(QStatusBar, "showMessage", lambda _bar, text, *_: messages.append(text))
    return messages


@pytest.mark.gui
@pytest.mark.parametrize("folder", [False, True])
def test_main_refuses_a_model_path_that_is_not_a_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
    folder: bool,
) -> None:
    model = tmp_path / "missing.stl"
    if folder:
        model.mkdir()
    messages = _record_status_messages(monkeypatch)

    opened, imported, _ = _run_main(
        monkeypatch, tmp_path, qapp, dispose_window, ["mrfoundry", str(model)]
    )

    assert imported == []
    assert opened == []
    assert "missing.stl is not a file." in messages


@pytest.mark.gui
def test_main_refuses_a_model_path_that_cannot_be_checked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
) -> None:
    # Too long for one path component: Path.is_file raises OSError (ENAMETOOLONG).
    name = f"{'x' * 300}.stl"
    messages = _record_status_messages(monkeypatch)

    opened, imported, _ = _run_main(
        monkeypatch, tmp_path, qapp, dispose_window, ["mrfoundry", str(tmp_path / name)]
    )

    assert imported == []
    assert opened == []
    assert f"{name} is not a file." in messages


@pytest.mark.gui
@pytest.mark.parametrize("name", ["part.stl", "part.mrcast"])
def test_main_refuses_a_path_that_cannot_be_made_absolute(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: "DisposeWindow",
    name: str,
) -> None:
    # Path.resolve does not raise for an over-long name on Linux, but it can raise OSError
    # elsewhere (for example on Windows); a project is then refused as well as a model.
    given = tmp_path / name
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        if self == given:
            raise OSError("cannot resolve")
        return real_resolve(self, strict)

    messages = _record_status_messages(monkeypatch)
    monkeypatch.setattr(Path, "resolve", resolve)

    opened, imported, _ = _run_main(
        monkeypatch, tmp_path, qapp, dispose_window, ["mrfoundry", str(given)]
    )

    assert imported == []
    assert opened == []
    assert f"{name} is not a file." in messages
