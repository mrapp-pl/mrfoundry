"""Errors are shown in the UI language: no English technical reason in the Polish UI."""

import logging
import sys
import time
from collections.abc import Callable, Iterator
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
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="pl")
    # The Windows CI runners cannot create the VTK OpenGL context.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Deleting a window whose background job still runs aborts the process (a test that
    # failed mid-job): let the job end first.
    _finish_job(main_window, qapp)
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    dispose_window(qapp, main_window)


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
        (
            2.0,
            "Siatka wokselowa przekroczyłaby limit liczby komórek przy tej rozdzielczości. "
            "Podaj większy rozmiar woksela.",
        ),
        (
            None,
            "Model jest zbyt cienki lub zbyt duży dla limitu liczby komórek siatki wokselowej, "
            "więc automatyczny dobór rozmiaru woksela nie znalazł użytecznej rozdzielczości. "
            "Spróbuj podać jawnie rozmiar woksela.",
        ),
    ],
)
@pytest.mark.usefixtures("child_jobs_in_thread")
def test_failing_analysis_shows_polish_text_and_logs_the_reason(
    window: "MainWindow",
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    spacing_mm: float | None,
    polish: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import child_jobs
    from mrfoundry.app.analysis_resolution import AnalysisResolution
    from mrfoundry.mesh import CellLimitError

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise CellLimitError(_ENGLISH_REASON)

    monkeypatch.setattr(child_jobs, "analyze_casting_model", failing_analysis)
    shown: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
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
    ((title, text, details),) = shown
    assert title == "Analiza nie powiodła się"
    assert text == f"Nie udało się obliczyć pola odległości:\n{polish}"
    # The technical detail is only under "Show Details...", never in the main text.
    assert details == f"CellLimitError: {_ENGLISH_REASON}"
    # The advice to enter a larger spacing only fits when the user entered one.
    assert ("Podaj większy rozmiar woksela" in text) == (spacing_mm is not None)
    assert _ENGLISH_REASON not in text
    assert "could not be computed" not in text
    assert _ENGLISH_REASON in caplog.text


def test_describe_error_is_polish_without_the_english_message(window: "MainWindow") -> None:
    import zipfile

    from mrfoundry.app import step_export  # noqa: F401  # describe_error looks it up in sys.modules
    from mrfoundry.app.error_texts import describe_error
    from mrfoundry.app.report_export import (
        OutputIsProjectFileError,
        PdfFontsMissingError,
        ProjectReplacedError,
    )
    from mrfoundry.app.solver_process import JobCrashedError
    from mrfoundry.cad import StepVerificationError
    from mrfoundry.geometry.model_readers import ModelImportError
    from mrfoundry.mesh import CellLimitError, NegativeMaterialError, OpenSurfaceError
    from mrfoundry.project import (
        CorruptedProjectError,
        NewerSchemaVersionError,
        UnsupportedSchemaVersionError,
    )
    from mrfoundry.workflow import ProjectMismatchError

    # The subclasses come first in describe_error: each gets its own text, not its base's.
    # Full texts from the .ts file: a prefix would match several texts.
    expected = [
        (
            MemoryError("English detail"),
            "Za mało pamięci. Spróbuj użyć mniejszej rozdzielczości lub zamknij inne programy.",
        ),
        (
            JobCrashedError("English detail", -9),
            "Proces obliczeń zakończył się nieoczekiwanie. Możliwą przyczyną jest brak pamięci. "
            "W takim przypadku może pomóc mniejsza rozdzielczość lub zamknięcie innych programów.",
        ),
        (
            NewerSchemaVersionError("English detail"),
            "Projekt został utworzony w nowszej wersji mrFOUNDRY. "
            "Zaktualizuj mrFOUNDRY, aby go otworzyć.",
        ),
        (
            UnsupportedSchemaVersionError("English detail"),
            "Projekt został utworzony w nieobsługiwanej wersji mrFOUNDRY.",
        ),
        (
            ProjectMismatchError("English detail"),
            "Plik na dysku zawiera teraz inny model odlewu, więc nie został nadpisany.",
        ),
        (
            ProjectReplacedError("English detail"),
            "Plik projektu został podmieniony przez inny program. "
            "Otwórz go ponownie, a potem wyeksportuj jeszcze raz.",
        ),
        (
            PdfFontsMissingError("English detail"),
            "Raport PDF wymaga czcionek, "
            "a ta platforma Qt nie ma żadnych zainstalowanych czcionek.",
        ),
        (
            OpenSurfaceError("English detail"),
            "Model nie jest zamkniętą bryłą, więc nie można go przeanalizować. "
            "Najpierw napraw go w programie CAD.",
        ),
        (
            NegativeMaterialError("English detail"),
            "Obliczenia zostały przerwane, ponieważ części modelu odejmują więcej materiału, "
            "niż go jest: pustki nachodzą na siebie, pustka wystaje poza swoją bryłę, część "
            "przechodzi przez samą siebie albo bryła jest wywrócona na drugą stronę i liczy się "
            "jak pustka. W programie CAD połącz nachodzące na siebie pustki w jedną, zadbaj, by "
            "każda pustka leżała wewnątrz swojej bryły, napraw części, które przechodzą przez "
            "same siebie, i odwróć bryły wywrócone na drugą stronę. Potem zaimportuj model "
            "ponownie.",
        ),
        (
            CellLimitError("English detail"),
            "Siatka wokselowa przekroczyłaby limit liczby komórek przy tej rozdzielczości. "
            "Podaj większy rozmiar woksela.",
        ),
        (
            OutputIsProjectFileError("English detail"),
            "Plik wynikowy musi być inny niż plik projektu.",
        ),
        (
            StepVerificationError("English detail"),
            "Wyeksportowany plik STEP nie przeszedł kontroli ponownego odczytu, "
            "więc został odrzucony, a istniejący plik pozostał bez zmian.",
        ),
        (zipfile.BadZipFile("English detail"), "Plik jest uszkodzony lub niekompletny."),
        (EOFError("English detail"), "Plik jest uszkodzony lub niekompletny."),
        (FileExistsError(17, "English detail"), "Plik już istnieje."),
        (PermissionError(13, "English detail"), "Odmowa dostępu do pliku."),
        (FileNotFoundError("English detail"), "Nie znaleziono pliku."),
        (
            OSError("English detail"),
            "Operacja na pliku nie powiodła się (dysk, uprawnienia lub plik jest używany).",
        ),
        (
            CorruptedProjectError("English detail"),
            "Plik jest uszkodzony lub nie jest poprawnym projektem mrFOUNDRY.",
        ),
        (
            ModelImportError("English detail"),
            "Nie udało się zaimportować modelu odlewu. Zobacz szczegóły.",
        ),
        (KeyError("English detail"), "Zapisane dane są niekompletne."),
        (ValueError("English detail"), "Dane są nieprawidłowe dla tej operacji."),
        (RuntimeError("English detail"), "Wystąpił błąd wewnętrzny."),
    ]
    for error, polish in expected:
        assert describe_error(error) == polish, error


def test_error_dialog_has_english_details_and_the_traceback_is_released(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.error_texts import log_error, show_error_dialog, technical_detail

    try:
        raise KeyError("missing_field")
    except KeyError as caught:
        error = caught
    assert error.__traceback__ is not None
    log_error(logging.getLogger("test"), "something", error)
    assert error.__traceback__ is None
    assert technical_detail(error) == "KeyError: 'missing_field'"

    boxes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: boxes.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    show_error_dialog(window, "Title", "Główny tekst", error)
    assert boxes == [("Title", "Główny tekst", "KeyError: 'missing_field'")]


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
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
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
    assert [text for _title, text in shown] == [
        "Nie udało się otworzyć projektu broken.mrcast:\n"
        "Plik jest uszkodzony lub nie jest poprawnym projektem mrFOUNDRY.",
        "Nie udało się otworzyć pliku corrupt.stl jako modelu odlewu:\n"
        "Nie udało się zaimportować modelu odlewu. Zobacz szczegóły.",
    ]
