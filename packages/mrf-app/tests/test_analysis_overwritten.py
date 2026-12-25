"""Another program replaces the project file while the window stores an analysis (issue #2801).

There is no file lock, so a program that read the file before the save of the window and writes it
afterwards drops the new analysis. The tests do not wait for that race: they let the other program
write right before the window reads the project back.
"""

import logging
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import trimesh

from mrfoundry.app import analysis_worker, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.project import LoadedProject, load_project, save_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_COARSE = AnalysisResolution(spacing_mm=5.0)
_FINE = AnalysisResolution(spacing_mm=2.0)

_TITLE = "Analysis not stored"
_TEXT = (
    "The analysis finished, but another program replaced the project file {name} while the "
    "result was being stored. The analysis shown is not stored in the project.\n"
    "Run the analysis again to store it."
)
_PANEL_LINE = "Not stored: another program replaced the project file."
_STATUS = "Not stored in the project: another program replaced the file."


@pytest.fixture
def project(tmp_path: Path) -> Path:
    stl = tmp_path / "box.stl"
    trimesh.creation.box(extents=(60.0, 40.0, 30.0)).export(stl, file_type="stl")
    path = tmp_path / "box.mrcast"
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(path)]) == cli.EXIT_OK
    return path


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    project: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    assert window.open_project(project)
    _finish_job(window)
    yield window
    window.language_actions["en"].trigger()  # the translator belongs to the application
    dispose_window(qapp, window)


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The title and text of every message box, which closes at once."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    return shown


@pytest.fixture
def polish(qapp: "QApplication") -> Callable[[str, str], str]:
    """Return the Polish text of a context and a source text (rule 0: no Polish in the tests)."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))

    def translate(context: str, source: str) -> str:
        text = translator.translate(context, source)
        assert text, f"no Polish translation for {source!r}"
        assert text != source
        return text

    return translate


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _analyze(window: "MainWindow", resolution: AnalysisResolution) -> None:
    results: list[bool] = []
    window.analysis_finished.connect(results.append)
    assert window.start_analysis(resolution)
    _finish_job(window)
    window.analysis_finished.disconnect(results.append)
    assert results == [True]


def _before_reading_back(
    monkeypatch: pytest.MonkeyPatch, other_program: Callable[[Path], object]
) -> None:
    """Let ``other_program`` run after the window's save and before it reads the file back."""

    def read_back(path: Path) -> LoadedProject:
        other_program(path)
        return load_project(path)

    monkeypatch.setattr(analysis_worker, "load_project", read_back)


def _write(other: LoadedProject) -> Callable[[Path], object]:
    """A program that read the project earlier as ``other`` and writes it now."""
    return lambda path: save_project(other.project, path, other.files, provenance=other.provenance)


def _spacings_mm(path: Path) -> list[float]:
    return [round(max(a.spacing_m) * 1000.0, 3) for a in load_project(path).project.analyses]


def test_the_window_says_that_another_program_overwrote_the_analysis(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    polish: Callable[[str, str], str],
) -> None:
    _analyze(window, _COARSE)
    assert dialogs == []
    with monkeypatch.context() as patch, caplog.at_level(logging.WARNING):
        _before_reading_back(patch, _write(load_project(project)))
        _analyze(window, _FINE)

    assert dialogs == [(_TITLE, _TEXT.format(name=project.name))]
    assert "another program replaced box.mrcast" in caplog.text
    assert _spacings_mm(project) == [5.0]
    # The result stays on the screen, and nothing there says that it is stored.
    shown = window.shown_analysis
    assert shown is not None
    assert shown.max_spacing_m == pytest.approx(0.002)
    assert window.project_panel.analyses_list.topLevelItemCount() == 1
    assert window.project_panel.selected_index is None
    info = window.field_panel.info_text()
    assert _PANEL_LINE in info
    assert "Stored in the project." not in info
    status = window.statusBar().currentMessage()
    assert status.startswith("Distance field ready. Voxel spacing 2 mm")
    assert _STATUS in status

    window.language_actions["pl"].trigger()
    assert polish("FieldPanel", _PANEL_LINE) in window.field_panel.info_text()
    assert polish("MainWindow", _STATUS) in window.statusBar().currentMessage()
    window.language_actions["en"].trigger()

    # The advice of the message works, and the notes are gone.
    _analyze(window, _FINE)
    assert len(dialogs) == 1
    assert _spacings_mm(project) == [5.0, 2.0]
    assert window.project_panel.selected_index == 1
    assert "Stored in the project." in window.field_panel.info_text()
    assert _STATUS not in window.statusBar().currentMessage()


def test_the_message_is_translated(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    polish: Callable[[str, str], str],
) -> None:
    window.language_actions["pl"].trigger()
    _before_reading_back(monkeypatch, _write(load_project(project)))

    _analyze(window, _COARSE)

    title = polish("MainWindow", _TITLE)
    text = polish("MainWindow", _TEXT)
    assert dialogs == [(title, text.format(name=project.name))]


def test_save_keeps_the_note_until_the_file_holds_the_analysis(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _analyze(window, _COARSE)
    other = load_project(project)
    with_the_analysis: list[LoadedProject] = []

    def overwrite(path: Path) -> None:
        with_the_analysis.append(load_project(path))
        _write(other)(path)

    with monkeypatch.context() as patch:
        _before_reading_back(patch, overwrite)
        _analyze(window, _FINE)
    slider = window.field_panel.slider
    slider.setValue(slider.minimum())

    assert window.save_current_project()
    _finish_job(window)
    assert _spacings_mm(project) == [5.0]
    assert _PANEL_LINE in window.field_panel.info_text()
    assert _STATUS in window.status_text()

    # A third program, or a restored copy, brings the analysis back.
    _write(with_the_analysis[0])(project)
    assert window.save_current_project()
    _finish_job(window)
    assert _spacings_mm(project) == [5.0, 2.0]
    assert window.project_panel.selected_index == 1
    assert "Stored in the project." in window.field_panel.info_label.text()
    assert _STATUS not in window.status_text()
    assert slider.value() == slider.minimum()  # the slice stays where it was
    assert len(dialogs) == 1


@pytest.mark.parametrize("when", ["before", "after"])
def test_an_analysis_added_by_another_program_gives_no_message(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    def add_analysis(path: Path) -> None:
        assert cli.main(["analyze", str(path), "--spacing-mm", "4"]) == cli.EXIT_OK

    if when == "before":
        add_analysis(project)  # after the window opened the project
    else:
        _before_reading_back(monkeypatch, add_analysis)

    _analyze(window, _COARSE)

    assert dialogs == []
    assert _spacings_mm(project) == ([4.0, 5.0] if when == "before" else [5.0, 4.0])
    assert window.project_panel.analyses_list.topLevelItemCount() == 2
    assert window.project_panel.selected_index == (1 if when == "before" else 0)
    assert "Stored in the project." in window.field_panel.info_text()
    assert _STATUS not in window.statusBar().currentMessage()
