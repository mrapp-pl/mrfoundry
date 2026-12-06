"""Errors are shown in the UI language: no English technical reason in the Polish UI."""

import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_ENGLISH_REASON = "the grid would have 2000000000 cells, more than max_cells=100000000"


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def window(qapp: "QApplication", tmp_path: Path) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="pl")
    # The Windows CI runners cannot create the VTK OpenGL context.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    main_window.close()
    qapp.processEvents()


@pytest.mark.parametrize(
    ("bad", "english"),
    [("abc", "not a number"), ("-3", "must be positive"), ("inf", "must be positive")],
)
def test_invalid_length_is_explained_in_polish(
    window: "MainWindow", qapp: "QApplication", bad: str, english: str
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    dialog.wall_check.setChecked(True)
    dialog.wall_edit.setText(bad)
    dialog.accept()

    text = dialog.error_label.text()
    assert text.startswith("Nieprawidłowa długość")
    assert english not in text
    assert "positive" not in text
    assert bad not in text


@pytest.mark.parametrize(
    ("spacing_mm", "polish"),
    [
        (2.0, "Siatka wokselowa przekroczyłaby limit liczby komórek"),
        (None, "Model jest zbyt cienki lub zbyt duży dla limitu liczby komórek"),
    ],
)
def test_failing_analysis_shows_polish_text_and_logs_the_reason(
    window: "MainWindow",
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    spacing_mm: float | None,
    polish: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import analysis_worker
    from mrfoundry.app.analysis_resolution import AnalysisResolution
    from mrfoundry.mesh import CellLimitError

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise CellLimitError(_ENGLISH_REASON)

    monkeypatch.setattr(analysis_worker, "analyze_casting_model", failing_analysis)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    with caplog.at_level("ERROR", logger="mrfoundry.app.main_window"):
        assert window.start_analysis(AnalysisResolution(spacing_mm=spacing_mm))
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not finished and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.001)

    assert finished == [False]
    ((title, text),) = shown
    assert title == "Analiza nie powiodła się"
    assert polish in text
    # The advice to enter a larger spacing only fits when the user entered one.
    assert ("Podaj większy rozmiar woksela" in text) == (spacing_mm is not None)
    assert _ENGLISH_REASON not in text
    assert "could not be computed" not in text
    assert _ENGLISH_REASON in caplog.text


def test_describe_error_is_polish_without_the_english_message(window: "MainWindow") -> None:
    import zipfile

    from mrfoundry.app.error_texts import describe_error
    from mrfoundry.app.report_export import OutputIsProjectFileError, ProjectReplacedError
    from mrfoundry.geometry.model_readers import ModelImportError
    from mrfoundry.mesh import CellLimitError, OpenSurfaceError
    from mrfoundry.project import (
        CorruptedProjectError,
        NewerSchemaVersionError,
        UnsupportedSchemaVersionError,
    )
    from mrfoundry.workflow import ProjectMismatchError

    # The subclasses come first in describe_error: each gets its own text, not its base's.
    expected = [
        (MemoryError("English detail"), "Za mało pamięci."),
        (NewerSchemaVersionError("English detail"), "Projekt został utworzony w nowszej"),
        (UnsupportedSchemaVersionError("English detail"), "Projekt został utworzony w "),
        (ProjectMismatchError("English detail"), "Plik na dysku zawiera teraz inny model"),
        (ProjectReplacedError("English detail"), "Plik projektu został podmieniony"),
        (OpenSurfaceError("English detail"), "Model nie jest zamkniętą bryłą"),
        (CellLimitError("English detail"), "Siatka wokselowa przekroczyłaby limit"),
        (OutputIsProjectFileError("English detail"), "Plik wynikowy musi być inny"),
        (zipfile.BadZipFile("English detail"), "Plik jest uszkodzony lub niekompletny."),
        (EOFError("English detail"), "Plik jest uszkodzony lub niekompletny."),
        (FileExistsError(17, "English detail"), "Plik już istnieje."),
        (PermissionError(13, "English detail"), "Odmowa dostępu do pliku."),
        (FileNotFoundError("English detail"), "Nie znaleziono pliku."),
        (OSError("English detail"), "Operacja na pliku nie powiodła się"),
        (CorruptedProjectError("English detail"), "Plik jest uszkodzony"),
        (ModelImportError("English detail"), "Plik jest uszkodzony"),
        (KeyError("English detail"), "Zapisane dane są niekompletne."),
        (ValueError("English detail"), "Dane są nieprawidłowe"),
        (RuntimeError("English detail"), "Wystąpił błąd wewnętrzny."),
    ]
    for error, polish in expected:
        text = describe_error(error)
        assert text.startswith(polish), (error, text)
        assert "English" not in text


def _finish_job(window: "MainWindow", qapp: "QApplication") -> None:
    """Process events until the window's background job has ended."""
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(0.001)


def test_unreadable_project_and_model_show_polish_text(
    window: "MainWindow", qapp: "QApplication", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )
    broken = tmp_path / "broken.mrcast"
    broken.write_bytes(b"not a zip archive")
    corrupt = tmp_path / "corrupt.stl"
    corrupt.write_bytes(b"this is not an STL file\x00\x01")

    # Both run as background jobs: wait for each to end before starting the next.
    assert window.open_project(broken)
    _finish_job(window, qapp)
    assert window.load_model(corrupt, "mm")
    _finish_job(window, qapp)

    assert [title for title, _text in shown] == [
        "Nie można otworzyć projektu",
        "Nie można otworzyć modelu",
    ]
    for _title, text in shown:
        assert "Plik jest uszkodzony" in text
        assert "could not be" not in text
        assert "not a zip" not in text
