"""A save whose file cannot be checked shows an error and writes nothing (issue #1909).

After the file dialog the window checks whether the final path is a folder or an existing
file. When the system refuses the check (for example no access to the folder), it is not known
whether a file would be replaced. ``Path.is_dir`` and ``Path.exists`` raise then on Python
3.13, which left the menu action without any message, and return ``False`` from Python 3.14
on, which started the write without the question (a write job that then fails too shows the
same text, so the tests also check that no job starts). Each test runs with the methods of the
running Python and with the behavior of Python 3.14.
"""

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

pytestmark = [
    pytest.mark.gui,
    pytest.mark.parametrize("hide_errors", [False, True], ids=["running-python", "python-3.14"]),
]

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_DENIED = "Access to the file was denied."


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    # The Windows CI runners cannot create the VTK OpenGL context.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    dispose_window(qapp, main_window)


@pytest.fixture
def uncaught(monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    """The exceptions that left a slot: PySide6 reports them through ``sys.excepthook``."""
    errors: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: errors.append(value))
    return errors


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _stl_model(tmp_path: Path) -> Path:
    import trimesh

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(model, file_type="stl")
    return model


def _step_model(tmp_path: Path) -> Path:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "block.step"
    write_step(make_box_with_cylinder(), model)
    return model


def _open_project(window: "MainWindow", model: Path, unit: str | None) -> Path:
    project = model.with_name("open.mrcast")
    assert window.create_project(model, unit, project)
    _finish_job(window)
    assert window.project_path == project
    return project


def _refuse_checks(
    monkeypatch: pytest.MonkeyPatch, target: Path, *, hide_errors: bool, allowed: int = 0
) -> None:
    """Refuse the status of ``target``; with ``hide_errors`` as ``pathlib`` of Python 3.14 does.

    The first ``allowed`` checks still succeed, as when the access is lost in between. The
    error is raised by a patch: the superuser and Windows do not follow chmod.
    """
    path_stat, path_exists, path_is_dir = Path.stat, Path.exists, Path.is_dir
    left = allowed

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        nonlocal left
        if path == target:
            if left > 0:
                left -= 1
                return path_stat(path, follow_symlinks=follow_symlinks)
            raise PermissionError(13, "Permission denied", str(target))
        return path_stat(path, follow_symlinks=follow_symlinks)

    def exists(path: Path, *, follow_symlinks: bool = True) -> bool:
        return path != target and path_exists(path, follow_symlinks=follow_symlinks)

    def is_dir(path: Path, *, follow_symlinks: bool = True) -> bool:
        return path != target and path_is_dir(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    if hide_errors:
        monkeypatch.setattr(Path, "exists", exists)
        monkeypatch.setattr(Path, "is_dir", is_dir)


def _record_dialogs(monkeypatch: pytest.MonkeyPatch, chosen: Path) -> list[tuple[str, str]]:
    """Let the save dialog return ``chosen``; return the message boxes shown after it."""
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    shown: list[tuple[str, str]] = []

    def static_box(_parent: object, title: str, text: str, *_args: object) -> object:
        shown.append((title, text))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(chosen), ""))
    monkeypatch.setattr(QMessageBox, "question", static_box)
    monkeypatch.setattr(QMessageBox, "warning", static_box)
    # Error dialogs are QMessageBox instances shown with exec (show_error_dialog).
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    return shown


@pytest.mark.parametrize(
    ("chosen_name", "allowed"),
    # With one allowed check the target is no folder, and whether it exists cannot be told.
    [("copy", 0), ("copy.mrcast", 0), ("copy", 1)],
)
def test_save_as(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uncaught: list[BaseException],
    chosen_name: str,
    allowed: int,
    hide_errors: bool,
) -> None:
    project = _open_project(window, _stl_model(tmp_path), "mm")
    target = tmp_path / "copy.mrcast"
    target.write_bytes(b"old")
    shown = _record_dialogs(monkeypatch, tmp_path / chosen_name)
    _refuse_checks(monkeypatch, target, hide_errors=hide_errors, allowed=allowed)

    window.save_project_as_action.trigger()
    job_started = window.is_busy
    _finish_job(window)

    assert not job_started
    assert uncaught == []
    assert shown == [
        ("Cannot save project", f"The project copy.mrcast could not be saved:\n{_DENIED}")
    ]
    assert target.read_bytes() == b"old"
    assert window.project_path == project


def test_new_project(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hide_errors: bool
) -> None:
    model = _step_model(tmp_path)  # declares its unit, so there is no unit question
    target = tmp_path / "new.mrcast"
    target.write_bytes(b"old")
    shown = _record_dialogs(monkeypatch, tmp_path / "new")
    _refuse_checks(monkeypatch, target, hide_errors=hide_errors)

    started = window.new_project_from_model(model)
    _finish_job(window)

    assert not started
    assert shown == [
        ("Cannot save project", f"The project new.mrcast could not be saved:\n{_DENIED}")
    ]
    assert target.read_bytes() == b"old"
    assert window.project_path is None


def test_export_report(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uncaught: list[BaseException],
    hide_errors: bool,
) -> None:
    _open_project(window, _stl_model(tmp_path), "mm")
    target = tmp_path / "out.html"
    target.write_bytes(b"old")
    shown = _record_dialogs(monkeypatch, tmp_path / "out")
    _refuse_checks(monkeypatch, target, hide_errors=hide_errors)

    window.export_report_action.trigger()
    job_started = window.is_busy
    _finish_job(window)

    assert not job_started
    assert uncaught == []
    assert shown == [
        ("Cannot export report", f"The report out.html could not be written:\n{_DENIED}")
    ]
    assert target.read_bytes() == b"old"


def test_export_step(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uncaught: list[BaseException],
    hide_errors: bool,
) -> None:
    _open_project(window, _step_model(tmp_path), None)
    target = tmp_path / "out.step"
    target.write_bytes(b"old")
    shown = _record_dialogs(monkeypatch, tmp_path / "out")
    _refuse_checks(monkeypatch, target, hide_errors=hide_errors)

    window.export_step_action.trigger()
    job_started = window.is_busy
    _finish_job(window)

    assert not job_started
    assert uncaught == []
    assert shown == [
        ("Cannot export STEP", f"The STEP file out.step could not be written:\n{_DENIED}")
    ]
    assert target.read_bytes() == b"old"
