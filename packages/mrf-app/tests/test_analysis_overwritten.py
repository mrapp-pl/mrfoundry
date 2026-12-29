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

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_COARSE = AnalysisResolution(spacing_mm=5.0)
_FINE = AnalysisResolution(spacing_mm=2.0)

_TITLE = "Analysis not stored"
_TEXT = (
    "The analysis finished, but another program replaced the project file {name} while the "
    "result was being stored. The analysis shown is not stored in the project.\n"
    "Run the analysis again to store it."
)
_PANEL_LINE = "Not stored in the project: run the analysis again to store it."
_STATUS = "Not stored in the project."

_CANCEL = "Cancel"
_REPORT_QUESTION = (
    "Analysis not in the report",
    "The analysis shown in the window is not stored in the project {name}, so the report will not "
    "contain it. The report shows only the analyses stored in the project.\n"
    "To get this analysis into the report, cancel and run it again first.",
    "Export without this analysis",
)
_COPY_QUESTION = (
    "Analysis not in the new project",
    "The analysis shown in the window is not stored in the project {name}, so the new project will "
    "not contain it either. It stays in the window until you show another one or close the "
    "project.\n"
    "To store it, run the analysis again.",
    "Save without this analysis",
)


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


def _lose_the_fine_analysis(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Store the 5 mm analysis; show the 2 mm one, which another program overwrote."""
    _analyze(window, _COARSE)
    with monkeypatch.context() as patch:
        _before_reading_back(patch, _write(load_project(project)))
        _analyze(window, _FINE)


def _answer_questions(
    monkeypatch: pytest.MonkeyPatch, *answers: str | None
) -> list[tuple[str, str]]:
    """Click the button with each text in turn (``None``: the default one); return the questions."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    asked: list[tuple[str, str]] = []
    left = list(answers)

    def click(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText  # a file name may look like markup
        asked.append((box.windowTitle(), box.text()))
        answer = left.pop(0)
        if answer is None:
            default = box.defaultButton()
            assert default is not None
            default.click()
        else:
            [button] = [b for b in box.buttons() if b.text().replace("&", "") == answer]
            button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", click)
    return asked


def _choose_file(monkeypatch: pytest.MonkeyPatch, target: Path) -> list[str]:
    """Let the save dialogs return ``target``; return their titles."""
    from PySide6.QtWidgets import QFileDialog

    opened: list[str] = []

    def choose(_parent: object, title: str, *_args: object) -> tuple[str, str]:
        opened.append(title)
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    return opened


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_export_report_says_that_the_report_lacks_the_analysis_shown(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    polish: Callable[[str, str], str],
    language: str,
) -> None:
    _lose_the_fine_analysis(window, project, monkeypatch)
    window.language_actions[language].trigger()
    title, text, go_on = (
        polish("MainWindow", source) if language == "pl" else source for source in _REPORT_QUESTION
    )
    question = (title, text.format(name=project.name))
    report = project.with_name("report.html")
    opened = _choose_file(monkeypatch, report)

    asked = _answer_questions(monkeypatch, None)
    assert not window.export_report_dialog()
    assert asked == [question]
    assert opened == []  # asked before the file dialog, and Cancel is the default
    assert not window.is_busy

    asked = _answer_questions(monkeypatch, go_on)
    assert window.export_report_dialog()
    _finish_job(window)
    assert asked == [question]
    assert len(opened) == 1
    assert report.is_file()


@pytest.mark.usefixtures("dialogs")
def test_export_report_asks_about_unsaved_changes_after_the_lost_analysis(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lose_the_fine_analysis(window, project, monkeypatch)
    assert window.set_mold_top("+z")
    opened = _choose_file(monkeypatch, project.with_name("report.html"))
    asked = _answer_questions(monkeypatch, _REPORT_QUESTION[2], _CANCEL)

    assert not window.export_report_dialog()

    assert [title for title, _text in asked] == [_REPORT_QUESTION[0], "Unsaved changes"]
    assert opened == []
    assert window.save_current_project()  # no question about unsaved changes on closing
    _finish_job(window)


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_save_as_says_that_the_new_project_lacks_the_analysis_shown(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    polish: Callable[[str, str], str],
    language: str,
) -> None:
    def tr(context: str, source: str) -> str:
        return polish(context, source) if language == "pl" else source

    _lose_the_fine_analysis(window, project, monkeypatch)
    window.language_actions[language].trigger()
    title, text, go_on = (tr("MainWindow", source) for source in _COPY_QUESTION)
    question = (title, text.format(name=project.name))
    copy = project.with_name("copy.mrcast")
    opened = _choose_file(monkeypatch, copy)

    asked = _answer_questions(monkeypatch, None)
    assert not window.save_as_dialog()
    assert asked == [question]
    assert opened == []
    assert not copy.exists()
    assert window.project_path == project

    asked = _answer_questions(monkeypatch, go_on)
    assert window.save_as_dialog()
    _finish_job(window)
    assert asked == [question]
    assert len(opened) == 1
    assert window.project_path == copy
    assert _spacings_mm(copy) == [5.0]
    # The analysis stays, and its notes do not blame another program for the new file.
    shown = window.shown_analysis
    assert shown is not None
    assert shown.max_spacing_m == pytest.approx(0.002)
    assert window.field_panel.info_text().splitlines()[-1] == tr("FieldPanel", _PANEL_LINE)
    assert tr("MainWindow", _STATUS) in window.status_text()

    # The advice of the question works in the new project.
    _analyze(window, _FINE)
    assert _spacings_mm(copy) == [5.0, 2.0]
    assert _spacings_mm(project) == [5.0]


@pytest.mark.parametrize("shown", ["stored now", "an older stored one"])
def test_no_question_when_the_analysis_shown_is_stored(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    shown: str,
) -> None:
    if shown == "stored now":
        _analyze(window, _COARSE)
    else:
        _lose_the_fine_analysis(window, project, monkeypatch)
        assert window.show_stored_analysis(0)
        dialogs.clear()  # "Analysis not stored"

    _choose_file(monkeypatch, project.with_name("report.html"))
    assert window.export_report_dialog()
    _finish_job(window)
    copy = project.with_name("copy.mrcast")
    _choose_file(monkeypatch, copy)
    assert window.save_as_dialog()
    _finish_job(window)

    assert dialogs == []
    assert window.project_path == copy
    assert "Stored in the project." in window.field_panel.info_text()
