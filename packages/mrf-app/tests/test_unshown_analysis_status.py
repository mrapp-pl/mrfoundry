"""The status bar after an analysis that ended with an error (issue #2830).

It says the same about the new analysis as the dialog did, and that the numbers after that sentence
belong to the earlier analysis, which is still on the screen.
"""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import pytest
import trimesh

from mrfoundry.app import analysis_worker, child_jobs, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.solver_process import JobCrashedError
from mrfoundry.project import LoadedProject, load_project, save_project
from mrfoundry.workflow import (
    STAGE_DISTANCE_FIELD,
    STAGE_RESULTS_FILE,
    AnalysisTooLargeToStoreError,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

Translate = Callable[[str, str, str], str]

_FIRST = AnalysisResolution(spacing_mm=5.0)
_NEXT = AnalysisResolution(spacing_mm=4.0)

_FAILED = "The analysis failed."
_NOT_STORED = "The analysis finished, but it was not stored."
_MAYBE_STORED = "The analysis finished, but it is not known whether it was stored."
_NOT_SHOWN = "The new analysis is stored in the project, but it is not shown."
_NO_NEW = "No new analysis: the project file now holds another casting model."

_READY = "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
_EARLIER = "The window shows the earlier analysis: voxel spacing {spacing} mm, warnings: {count}."
_EARLIER_STORED = (
    "The window shows the earlier stored analysis of {date}: voxel spacing {spacing} mm, "
    "warnings: {count}."
)
_NO_VIEW = "The 3D view is not available, so no slice is shown."  # the windows here have none
_OVERWRITTEN = "Not stored in the project."
_EARLIER_OVERWRITTEN = "The earlier analysis is not stored in the project."

# name -> (stage at which the calculation raises, the error); "read-back" raises after the save.
_CASES: dict[str, tuple[str, Exception, str, str]] = {
    "calculation": (
        STAGE_DISTANCE_FIELD,
        ValueError("no field"),
        "Analysis failed",
        _FAILED,
    ),
    "killed-calculation": (
        STAGE_DISTANCE_FIELD,
        JobCrashedError("the computation stopped unexpectedly", -9),
        "Analysis failed",
        _FAILED,
    ),
    "write": (
        STAGE_RESULTS_FILE,
        PermissionError(13, "denied"),
        "Analysis could not be stored",
        _NOT_STORED,
    ),
    "too-large": (
        STAGE_RESULTS_FILE,
        AnalysisTooLargeToStoreError(3_000_000_000, 2_000_000_000),
        "Analysis could not be stored",
        _NOT_STORED,
    ),
    "killed-save": (
        STAGE_RESULTS_FILE,
        JobCrashedError("the computation stopped unexpectedly", -9),
        "Analysis may not be stored",
        _MAYBE_STORED,
    ),
    "save-out-of-memory": (
        STAGE_RESULTS_FILE,
        MemoryError(),
        "Analysis may not be stored",
        _MAYBE_STORED,
    ),
    "read-back": (
        "read-back",
        PermissionError(13, "in use"),
        "Cannot show analysis",
        _NOT_SHOWN,
    ),
    "replaced-before": (
        STAGE_DISTANCE_FIELD,
        ProjectReplacedError("another model"),
        "Analysis not run",
        _NO_NEW,
    ),
    "replaced-after": (
        "read-back",
        ProjectReplacedError("another model"),
        "Analysis not run",
        _NO_NEW,
    ),
}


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
    window.set_language("en")  # the translator belongs to the application
    window._file_may_lack_analyses = False  # closing must not ask about earlier analyses
    dispose_window(qapp, window)


@pytest.fixture
def ui_translation() -> Translate:
    """Return the translation of a source text in a context (rule 0: no Polish in the tests)."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    def translate(language: str, context: str, source: str) -> str:
        translator = QTranslator()
        assert translator.load(str(translation_binary(language)))
        text = translator.translate(context, source)
        assert text, f"no {language} translation for {source!r}"
        assert text != source
        return text

    return translate


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The title of every message box, which closes at once."""
    from PySide6.QtWidgets import QMessageBox

    titles: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: titles.append(box.windowTitle()))
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, *_args: titles.append(title))
    return titles


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _analyze(window: "MainWindow", resolution: AnalysisResolution) -> None:
    assert window.start_analysis(resolution)
    _finish_job(window)


def _fail_next_analysis(window: "MainWindow", monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    stage, error, _title, _sentence = _CASES[case]

    def fail_calculation(
        *_args: object, report_stage: Callable[[str], None], **_kwargs: object
    ) -> NoReturn:
        report_stage(stage)
        raise error

    def fail_read_back(_path: Path) -> NoReturn:
        raise error

    with monkeypatch.context() as patch:
        if stage == "read-back":
            patch.setattr(analysis_worker, "load_project", fail_read_back)
        else:
            patch.setattr(child_jobs, "run_distance_analysis", fail_calculation)
        _analyze(window, _NEXT)


def _analyze_and_overwrite(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, project: Path
) -> None:
    """Analyze; another program, which read the project before, writes it right after the save."""
    other = load_project(project)

    def read_back(path: Path) -> LoadedProject:
        save_project(other.project, path, other.files, provenance=other.provenance)
        return load_project(path)

    with monkeypatch.context() as patch:
        patch.setattr(analysis_worker, "load_project", read_back)
        _analyze(window, _FIRST)


def _in(language: str, translate: Translate, source: str, **values: object) -> str:
    text = source if language == "en" else translate(language, "MainWindow", source)
    return text.format(**values)


def _message(window: "MainWindow") -> str:
    return window.statusBar().currentMessage()


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("case", _CASES)
def test_the_status_bar_says_what_happened_to_the_new_analysis_and_what_is_shown(
    window: "MainWindow",
    project: Path,
    dialogs: list[str],
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
    case: str,
    language: str,
) -> None:
    window.set_language(language)
    _analyze_and_overwrite(window, monkeypatch, project)
    dialogs.clear()
    numbers = {"spacing": 5, "count": 0}
    assert _message(window) == " ".join(
        (
            _in(language, ui_translation, _READY, **numbers),
            _in(language, ui_translation, _OVERWRITTEN),
            _in(language, ui_translation, _NO_VIEW),
        )
    )

    _fail_next_analysis(window, monkeypatch, case)

    _stage, _error, title, sentence = _CASES[case]
    assert dialogs == [_in(language, ui_translation, title)]
    assert _message(window) == " ".join(
        (
            _in(language, ui_translation, sentence),
            _in(language, ui_translation, _EARLIER, **numbers),
            _in(language, ui_translation, _EARLIER_OVERWRITTEN),
            _in(language, ui_translation, _NO_VIEW),
        )
    )
    in_file = [round(max(a.spacing_m) * 1000.0, 3) for a in load_project(project).project.analyses]
    assert in_file == ([4.0] if _CASES[case][0] == "read-back" else [])


@pytest.mark.parametrize("language", ["en", "pl"])
def test_an_earlier_analysis_opened_from_the_list_keeps_its_date(
    window: "MainWindow",
    dialogs: list[str],
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
    language: str,
) -> None:
    from mrfoundry.app.project_panel import DATE_TIME_FORMAT, format_analysis_time

    window.set_language(language)
    _analyze(window, _FIRST)
    assert window.show_stored_analysis(0)
    before = _message(window)

    _fail_next_analysis(window, monkeypatch, "read-back")

    shown = window.shown_analysis
    assert shown is not None
    assert shown.created_at is not None
    date = format_analysis_time(shown.created_at, DATE_TIME_FORMAT)
    assert _message(window) == " ".join(
        (
            _in(language, ui_translation, _NOT_SHOWN),
            _in(language, ui_translation, _EARLIER_STORED, date=date, spacing=5, count=0),
            _in(language, ui_translation, _NO_VIEW),
        )
    )

    assert window.show_stored_analysis(0)  # showing an analysis ends the message
    assert _message(window) == before


def test_without_an_earlier_analysis_the_status_bar_names_the_project(
    window: "MainWindow", dialogs: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_next_analysis(window, monkeypatch, "read-back")
    assert _message(window) == f"{_NOT_SHOWN} Project: box."


def test_the_open_message_follows_the_language(
    window: "MainWindow",
    dialogs: list[str],
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
) -> None:
    _fail_next_analysis(window, monkeypatch, "killed-save")
    assert _message(window).startswith(_MAYBE_STORED)
    window.set_language("pl")
    assert _message(window).startswith(ui_translation("pl", "MainWindow", _MAYBE_STORED))


def test_found_hot_spots_end_the_message_about_the_new_analysis(
    window: "MainWindow", dialogs: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _FIRST)
    before = _message(window)
    _fail_next_analysis(window, monkeypatch, "write")
    assert _message(window).startswith(_NOT_STORED)

    assert window.find_hot_spots()
    _finish_job(window)

    assert window.feeding_zone_panel.analysis is not None
    assert _message(window) == before


@pytest.mark.parametrize("save_as", [False, True], ids=["save", "save-as"])
@pytest.mark.parametrize("case", ["calculation", "write", "killed-save", "read-back", "replaced"])
def test_a_save_ends_a_message_about_what_the_file_holds(
    window: "MainWindow",
    tmp_path: Path,
    dialogs: list[str],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    save_as: bool,
) -> None:
    _analyze(window, _FIRST)
    before = _message(window)
    case = "replaced-before" if case == "replaced" else case
    _fail_next_analysis(window, monkeypatch, case)
    failed = _message(window)

    if save_as:
        assert window.save_project_as(tmp_path / "copy.mrcast")
    else:
        assert window.save_current_project()
    _finish_job(window)

    # A failed calculation and a lost result stay true; the other messages are about the old file.
    expected = failed if case in ("calculation", "write") else before
    assert window.status_text() == expected


def test_an_analysis_without_a_project_that_fails_says_so(
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[str],
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    def fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise MemoryError

    settings = QSettings(str(tmp_path / "demo.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        _analyze(window, _FIRST)
        monkeypatch.setattr(child_jobs, "analyze_casting_model", fail)
        _analyze(window, _NEXT)
        assert dialogs == ["Analysis failed"]
        assert _message(window) == (
            f"{_FAILED} {_EARLIER.format(spacing=5, count=0)} {_NO_VIEW} "
            "Without a project, analysis results are not saved."
        )
    finally:
        dispose_window(qapp, window)
