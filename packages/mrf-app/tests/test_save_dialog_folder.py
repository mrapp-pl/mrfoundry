"""The save dialog does not offer to replace a folder (issue #895).

The window adds the suffix after the file dialog returned. When the final path is an
existing folder, it must not ask "... already exists. Do you want to replace it?": the
write would fail with ``IsADirectoryError``. It tells the user that a folder has that name,
and the save does not start. ``describe_error`` has its own text for ``IsADirectoryError``.
"""

import errno
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_FOLDER_TEXT_EN = "proj.mrcast is an existing folder. Choose another name."
_FOLDER_TEXT_PL = "proj.mrcast jest istniejącym folderem. Wybierz inną nazwę."
_IS_A_DIRECTORY_EN = "The path is a folder, not a file. Choose a file name."
_IS_A_DIRECTORY_PL = "Ścieżka wskazuje folder, a nie plik. Wybierz nazwę pliku."


def _make_window(qapp: "QApplication", tmp_path: Path, language: str) -> "MainWindow":
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language=language)
    # The Windows CI runners cannot create the VTK OpenGL context.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    return main_window


_Dispose = Callable[["QApplication", "QWidget"], None]


@pytest.fixture
def window(
    qapp: "QApplication", tmp_path: Path, dispose_window: _Dispose
) -> Iterator["MainWindow"]:
    main_window = _make_window(qapp, tmp_path, "en")
    yield main_window
    dispose_window(qapp, main_window)


@pytest.fixture
def polish_window(
    qapp: "QApplication", tmp_path: Path, dispose_window: _Dispose
) -> Iterator["MainWindow"]:
    main_window = _make_window(qapp, tmp_path, "pl")
    yield main_window
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    dispose_window(qapp, main_window)


def _record_message_boxes(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Record the texts of ``QMessageBox.question`` and ``QMessageBox.warning``.

    ``question`` answers Yes, so a wrongly offered replacement would go on.
    """
    from PySide6.QtWidgets import QMessageBox

    shown: dict[str, list[str]] = {"question": [], "warning": []}

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        shown["question"].append(text)
        return QMessageBox.StandardButton.Yes

    def warning(_parent: object, _title: str, text: str, *_args: object) -> object:
        shown["warning"].append(text)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    return shown


def _answer_save_dialog(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    from PySide6.QtWidgets import QFileDialog

    def fake_save(*_args: object) -> tuple[str, str]:
        return answer, ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fake_save)


def test_a_folder_reached_by_the_added_suffix_is_not_offered_for_replacement(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "proj.mrcast").mkdir()
    shown = _record_message_boxes(monkeypatch)
    _answer_save_dialog(monkeypatch, str(tmp_path / "proj"))

    assert window.ask_project_target(tmp_path / "block.stl") is None
    assert shown == {"question": [], "warning": [_FOLDER_TEXT_EN]}


def test_a_folder_named_in_the_dialog_does_not_start_the_save(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "proj.mrcast"
    folder.mkdir()
    shown = _record_message_boxes(monkeypatch)

    assert window._confirm_added_suffix_overwrite(folder, folder) is False
    assert shown == {"question": [], "warning": [_FOLDER_TEXT_EN]}


def test_an_existing_file_reached_by_the_added_suffix_is_still_offered(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "proj.mrcast").write_bytes(b"old")
    shown = _record_message_boxes(monkeypatch)
    _answer_save_dialog(monkeypatch, str(tmp_path / "proj"))

    assert window.ask_project_target(tmp_path / "block.stl") == tmp_path / "proj.mrcast"
    assert shown == {
        "question": ["proj.mrcast already exists. Do you want to replace it?"],
        "warning": [],
    }


def test_the_folder_message_is_translated(
    polish_window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "proj.mrcast").mkdir()
    shown = _record_message_boxes(monkeypatch)
    _answer_save_dialog(monkeypatch, str(tmp_path / "proj"))

    assert polish_window.ask_project_target(tmp_path / "block.stl") is None
    assert shown == {"question": [], "warning": [_FOLDER_TEXT_PL]}


def _is_a_directory_error(path: Path) -> IsADirectoryError:
    return IsADirectoryError(errno.EISDIR, "project path is a directory, not a file", str(path))


def test_describe_error_says_the_path_is_a_folder(tmp_path: Path, qapp: "QApplication") -> None:
    from mrfoundry.app.error_texts import describe_error

    assert describe_error(_is_a_directory_error(tmp_path)) == _IS_A_DIRECTORY_EN


def test_describe_error_of_a_folder_is_translated(
    polish_window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.app.error_texts import describe_error

    assert describe_error(_is_a_directory_error(tmp_path)) == _IS_A_DIRECTORY_PL
