"""A file that cannot be written because its folder is gone: the dialog names the folder.

The file itself need not exist, so "The file was not found." would point at the wrong thing.
The gating page has its test in ``test_main_window_gating_page.py``.
"""

import errno
import os
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app.error_texts import describe_error, describe_write_error

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001

_FILE_TEXT = "The file was not found."
_FOLDER_TEXT = "The folder gone was not found. Create the folder or choose another file."
_FOLDER_TEXT_PL = "Nie znaleziono folderu gone. Utwórz ten folder albo wybierz inny plik."


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    yield created
    created.set_language("en")
    created._set_modified(False)  # closing must not ask about unsaved changes
    dispose_window(qapp, created)


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The title and the text of every message box."""
    from PySide6.QtWidgets import QMessageBox

    boxes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: boxes.append((box.windowTitle(), box.text()))
    )
    return boxes


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _step_project(window: "MainWindow", folder: Path) -> Path:
    """Open a new project with a STEP solid."""
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = folder / "part.step"
    write_step(make_box_with_cylinder(), model)
    project = folder / "part.mrcast"
    assert window.create_project(model, None, project)
    _finish_job(window)
    assert window.project_path == project
    return project


def _choose_in_a_folder_that_goes(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    """Let the file dialog return ``target``, whose folder is removed right after that."""
    from PySide6.QtWidgets import QFileDialog

    def choose(_parent: object, _title: str, _start: str, filters: str) -> tuple[str, str]:
        target.parent.mkdir()
        chosen = (str(target), filters.split(";;")[0])
        target.parent.rmdir()
        return chosen

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)


@pytest.mark.parametrize(
    ("ask", "name", "title", "text"),
    [
        (
            "export_report_dialog",
            "r.html",
            "Cannot export report",
            "The report r.html could not be written:\n",
        ),
        (
            "export_step_dialog",
            "s.step",
            "Cannot export STEP",
            "The STEP file s.step could not be written:\n",
        ),
        (
            "save_as_dialog",
            "p.mrcast",
            "Cannot save project",
            "The project p.mrcast could not be saved:\n",
        ),
    ],
)
def test_a_folder_gone_after_the_file_dialog_is_named(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shown: list[tuple[str, str]],
    ask: str,
    name: str,
    title: str,
    text: str,
) -> None:
    _step_project(window, tmp_path)
    target = tmp_path / "gone" / name
    _choose_in_a_folder_that_goes(monkeypatch, target)

    assert getattr(window, ask)()
    _finish_job(window)

    assert shown == [(title, text + _FOLDER_TEXT)]
    assert not target.parent.exists()


def test_save_names_the_folder_of_the_project_when_it_is_gone(
    window: "MainWindow", tmp_path: Path, shown: list[tuple[str, str]]
) -> None:
    folder = tmp_path / "gone"
    folder.mkdir()
    _step_project(window, folder)
    shutil.rmtree(folder)

    assert window.save_current_project()
    _finish_job(window)

    text = "The project part.mrcast could not be saved:\n" + _FOLDER_TEXT
    assert shown == [("Cannot save project", text)]


@pytest.mark.parametrize(
    ("export", "name", "title"),
    [
        ("export_report", "r.html", "Cannot export report"),
        ("export_step", "s.step", "Cannot export STEP"),
    ],
)
def test_a_missing_project_file_is_still_named_as_such(
    window: "MainWindow",
    tmp_path: Path,
    shown: list[tuple[str, str]],
    export: str,
    name: str,
    title: str,
) -> None:
    _step_project(window, tmp_path).unlink()

    assert getattr(window, export)(tmp_path / "gone" / name)  # this folder is missing too
    _finish_job(window)

    assert shown == [(title, "The project part.mrcast could not be opened:\n" + _FILE_TEXT)]


def _missing(path: Path) -> FileNotFoundError:
    return FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))


def test_the_text_is_translated(window: "MainWindow", tmp_path: Path) -> None:
    window.set_language("pl")
    output = tmp_path / "gone" / "r.html"
    assert describe_write_error(_missing(output), output) == _FOLDER_TEXT_PL


@pytest.mark.usefixtures("qapp")
def test_any_other_error_keeps_the_text_of_describe_error(tmp_path: Path) -> None:
    output = tmp_path / "gone" / "r.html"
    in_a_folder = tmp_path / "r.html"
    others: list[tuple[BaseException, Path]] = [
        (_missing(tmp_path / "other.stl"), output),  # another file is missing
        (FileNotFoundError("project file not found"), output),
        (PermissionError(errno.EACCES, "Permission denied", str(output)), output),
        (_missing(in_a_folder), in_a_folder),  # the folder is there again
    ]
    for error, path in others:
        assert describe_write_error(error, path) == describe_error(error)


@pytest.mark.usefixtures("qapp")
def test_a_folder_that_cannot_be_checked_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> os.stat_result:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    output = tmp_path / "gone" / "r.html"
    error = _missing(output)
    monkeypatch.setattr("mrfoundry.app.path_checks.Path.stat", fail)
    text = describe_write_error(error, output)
    monkeypatch.undo()
    assert text == _FILE_TEXT


@pytest.mark.usefixtures("qapp")
def test_a_link_into_a_missing_folder_names_that_folder(tmp_path: Path) -> None:
    link = tmp_path / "r.html"
    try:
        link.symlink_to(tmp_path / "gone" / "r.html")
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")
    assert describe_write_error(_missing(link), link) == _FOLDER_TEXT


def test_the_analyses_note_is_kept(window: "MainWindow", tmp_path: Path) -> None:
    from mrfoundry.app.report_export import ProjectReplacedError

    error = ProjectReplacedError("replaced")
    text = describe_write_error(error, tmp_path / "r.html", window_holds_analyses=True)
    assert text == describe_error(error, window_holds_analyses=True)
    assert text != describe_error(error)
