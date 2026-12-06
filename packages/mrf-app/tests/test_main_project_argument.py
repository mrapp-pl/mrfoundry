"""A ``.mrcast`` path on the command line is opened at start-up (the file association)."""

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.main import split_project_argument

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


def test_split_project_argument_finds_the_path_by_suffix() -> None:
    path, rest = split_project_argument(["-platform", "offscreen", "C:/x/Part.MRCAST", "-style"])
    assert path == Path("C:/x/Part.MRCAST")
    assert rest == ["-platform", "offscreen", "-style"]


def test_split_project_argument_without_project() -> None:
    path, rest = split_project_argument(["-platform", "offscreen", "model.stl"])
    assert path is None
    assert rest == ["-platform", "offscreen", "model.stl"]


@pytest.mark.gui
def test_main_opens_the_project_given_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app import main as main_module
    from mrfoundry.app.main_window import MainWindow

    qapp = QApplication.instance() or QApplication([])
    assert isinstance(qapp, QApplication)
    opened: list[Path] = []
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

    monkeypatch.setattr(
        main_module, "probe_opengl", lambda: SimpleNamespace(available=False, reason="test")
    )
    monkeypatch.setattr(main_module, "QApplication", _App)
    monkeypatch.setattr(main_module, "create_main_window", create)
    monkeypatch.setattr(MainWindow, "open_project", record_open)
    project = tmp_path / "part.mrcast"

    try:
        assert main_module.main(["mrfoundry", str(project), "-platform", "offscreen"]) == 0
    finally:
        for window in windows:
            window.set_language("en")
            window.close()
        qapp.processEvents()

    assert opened == [project.resolve()]
    assert qt_argv == [["mrfoundry", "-platform", "offscreen"]]
