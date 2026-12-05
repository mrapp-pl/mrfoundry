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
_ENGLISH_REASON = "voxelization needs a non-empty watertight surface mesh"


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


def test_failing_analysis_shows_polish_text_and_logs_the_reason(
    window: "MainWindow",
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import analysis_worker

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise ValueError(_ENGLISH_REASON)

    monkeypatch.setattr(analysis_worker, "analyze_casting_model", failing_analysis)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    with caplog.at_level("ERROR", logger="mrfoundry.app.main_window"):
        assert window.start_analysis()
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not finished and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.001)

    assert finished == [False]
    ((title, text),) = shown
    assert title == "Analiza nie powiodła się"
    assert "Dane są nieprawidłowe dla tej operacji." in text
    assert _ENGLISH_REASON not in text
    assert "could not be computed" not in text
    assert _ENGLISH_REASON in caplog.text


def test_describe_error_is_polish_without_the_english_message(window: "MainWindow") -> None:
    from mrfoundry.app.error_texts import describe_error
    from mrfoundry.geometry.model_readers import ModelImportError
    from mrfoundry.project import CorruptedProjectError

    expected = [
        (MemoryError("English detail"), "Za mało pamięci."),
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


def test_unreadable_project_and_model_show_polish_text(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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

    assert not window.open_project(broken)
    assert not window.load_model(corrupt, "mm")

    assert [title for title, _text in shown] == [
        "Nie można otworzyć projektu",
        "Nie można otworzyć modelu",
    ]
    for _title, text in shown:
        assert "Plik jest uszkodzony" in text
        assert "could not be" not in text
        assert "not a zip" not in text
