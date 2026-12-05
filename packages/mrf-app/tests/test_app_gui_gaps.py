"""GUI paths that the other app tests do not reach.

* a stored analysis without a distance field file, and one whose file cannot be read,
* Analyze on a modified project when the user cancels the "changed on disk" question,
* closing the window while an analysis runs,
* a missing compiled translation (``.qm``) at startup and when the language changes.
"""

import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

WaitUntil = Callable[[Callable[[], bool]], bool]

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (100.0, 80.0, 50.0)
_RELEASE_AFTER_S = 0.3


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def make_window(qapp: "QApplication", tmp_path: Path) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en")
        # The Windows CI runners cannot create the VTK OpenGL context: check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.set_language("en")
        window.close()
    qapp.processEvents()


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


@pytest.fixture
def wait_until(qapp: "QApplication") -> WaitUntil:
    def wait(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        return True

    return wait


def _stl_project(window: "MainWindow", tmp_path: Path) -> Path:
    import trimesh

    stl = tmp_path / "block.stl"
    trimesh.creation.box(extents=list(_BOX_MM)).export(stl, file_type="stl")
    project = tmp_path / "block.mrcast"
    assert window.create_project(stl, "mm", project)
    return project


def _analyze(window: "MainWindow", wait_until: WaitUntil) -> None:
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [True]


def _window_with_stored_analysis(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil
) -> "MainWindow":
    """Analyze a new project, so that its stored analysis 0 can be selected."""
    _stl_project(window, tmp_path)
    _analyze(window, wait_until)
    window.project_panel.analyses_list.clearSelection()
    return window


class _Messages:
    """The message boxes that the window opened (title, text), instead of showing them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QMessageBox

        self.warnings: list[tuple[str, str]] = []
        self.informations: list[tuple[str, str]] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            lambda _parent, title, text, *_a: self.warnings.append((title, text)),
        )
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda _parent, title, text, *_a: self.informations.append((title, text)),
        )


def _replace_loaded(window: "MainWindow", **changes: object) -> None:
    """Replace parts of the project that the window holds in memory (not the file)."""
    from dataclasses import replace

    loaded = window._loaded_project
    assert loaded is not None
    window._loaded_project = replace(loaded, **changes)  # type: ignore[arg-type]


def test_stored_analysis_without_a_distance_field_file_says_so(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import Project

    _window_with_stored_analysis(window, tmp_path, wait_until)
    loaded = window._loaded_project
    assert loaded is not None
    record = loaded.project.analyses[0].model_copy(update={"results_file": None})
    project: Project = loaded.project.model_copy(update={"analyses": [record]})
    _replace_loaded(window, project=project)
    window.project_panel.set_project(project, window.project_path)
    window._shown = None
    messages = _Messages(monkeypatch)

    window.project_panel.select(0)  # as a click on the row

    assert messages.informations == [
        ("No distance field", "This analysis was stored without its distance field.")
    ]
    assert messages.warnings == []
    assert window.shown_analysis is None
    assert not window.show_stored_analysis(0)
    assert not window.is_modified


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param("missing", id="file-not-in-the-project"),
        pytest.param("garbage", id="bytes-are-not-an-array-file"),
        pytest.param("truncated", id="array-file-cut-short"),
    ],
)
def test_stored_distance_field_that_cannot_be_read_shows_a_warning(
    window: "MainWindow",
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    damage: str,
) -> None:
    _window_with_stored_analysis(window, tmp_path, wait_until)
    loaded = window._loaded_project
    assert loaded is not None
    name = loaded.project.analyses[0].results_file
    assert name is not None
    files = dict(loaded.files)
    if damage == "missing":
        del files[name]
    elif damage == "garbage":
        files[name] = b"not an npz file"
    else:
        files[name] = files[name][: len(files[name]) // 2]
    _replace_loaded(window, files=files)
    window._shown = None
    messages = _Messages(monkeypatch)

    assert not window.show_stored_analysis(0)

    assert messages.informations == []
    assert len(messages.warnings) == 1
    title, text = messages.warnings[0]
    assert title == "Cannot show analysis"
    assert text.startswith("The stored distance field could not be read:\n")
    assert window.shown_analysis is None
    assert not window.is_modified


def test_analyze_asks_about_a_changed_file_and_cancel_starts_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    from contextlib import redirect_stdout

    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import analysis_worker
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog
    from mrfoundry.app.cli import main as mrf
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("-y")  # a modified project
    with redirect_stdout(io.StringIO()):
        assert mrf(["analyze", str(project)]) == 0  # another program changes the file
    asked: list[str] = []

    def cancel(box: QMessageBox) -> int:
        asked.append(box.windowTitle())
        box.button(QMessageBox.StandardButton.Cancel).click()
        return 0

    started: list[object] = []

    def job_started(*args: object, **_kwargs: object) -> None:
        started.append(args)
        raise AssertionError("no analysis may start")

    monkeypatch.setattr(QMessageBox, "exec", cancel)
    monkeypatch.setattr("mrfoundry.app.main_window.analyze_project", job_started)
    monkeypatch.setattr(analysis_worker, "run_distance_analysis", job_started)
    monkeypatch.setattr(
        AnalysisResolutionDialog,
        "exec",
        lambda _self: AnalysisResolutionDialog.DialogCode.Accepted,
    )
    status_before = window.statusBar().currentMessage()

    window.analyze_action.trigger()  # asks the resolution, then saves first

    assert asked == ["Project changed on disk"]
    assert started == []
    assert not window.is_analysis_running
    assert window.progress_bar.isHidden()
    assert window.is_modified  # still unsaved
    assert window.statusBar().currentMessage() == status_before
    assert len(load_project(project).project.analyses) == 1  # the file is untouched
    # Save, so that closing the window in the fixture teardown asks nothing.
    monkeypatch.undo()
    monkeypatch.setattr(QMessageBox, "exec", lambda box: _overwrite(box))
    assert window.save_current_project()
    assert not window.is_modified


def _overwrite(box: object) -> int:
    from PySide6.QtWidgets import QMessageBox

    assert isinstance(box, QMessageBox)
    next(b for b in box.buttons() if b.text() == "Overwrite").click()
    return 0


def test_closing_during_an_analysis_waits_for_the_worker_and_drops_its_result(
    window: "MainWindow", tmp_path: Path, qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import analysis_worker
    from mrfoundry.app.analysis_worker import ProjectAnalysis

    project = _stl_project(window, tmp_path)
    real_job = analysis_worker.analyze_project
    in_job = threading.Event()
    release = threading.Event()
    result: list[ProjectAnalysis] = []

    def gated(*args: Any) -> ProjectAnalysis:
        in_job.set()
        assert release.wait(timeout=_WAIT_TIMEOUT_S)
        result.append(real_job(*args))
        return result[0]

    # ``start_analysis`` builds the job with ``partial(analyze_project, ...)``: gate it.
    monkeypatch.setattr("mrfoundry.app.main_window.analyze_project", gated)
    shown: list[object] = []
    window.analysis_finished.connect(shown.append)
    assert window.start_analysis()
    assert in_job.wait(timeout=_WAIT_TIMEOUT_S)
    worker = window._worker
    assert worker is not None
    assert window.is_analysis_running
    threading.Timer(_RELEASE_AFTER_S, release.set).start()

    started = time.monotonic()
    assert window.close()  # blocks until the worker is done

    assert time.monotonic() - started >= _RELEASE_AFTER_S * 0.5
    assert worker.isFinished()
    assert result, "the worker ran to the end"
    assert not window.is_analysis_running
    qapp.processEvents()
    assert shown == []  # the result was dropped: no slot ran after the close
    assert window.shown_analysis is None
    assert window.project_path == project


def test_closing_during_a_real_analysis_finishes_cleanly(
    window: "MainWindow", tmp_path: Path, qapp: "QApplication"
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    assert window.start_analysis()
    worker = window._worker
    assert worker is not None

    assert window.close()
    qapp.processEvents()

    assert worker.isFinished()
    assert not window.is_analysis_running
    # The job ran to its end and stored its analysis; the window did not show it.
    assert len(load_project(project).project.analyses) == 1
    assert window.shown_analysis is None


@pytest.fixture
def missing_qm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make the compiled Polish translation unavailable."""
    from mrfoundry.app import languages

    path = tmp_path / "no_such_file.qm"
    monkeypatch.setattr(languages, "translation_binary", lambda _language: path)
    return path


def test_missing_translation_file_at_startup_falls_back_to_english(
    qapp: "QApplication",
    tmp_path: Path,
    missing_qm: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY
    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(LANGUAGE_SETTINGS_KEY, "pl")
    with caplog.at_level(logging.WARNING):
        window = create_main_window(qapp, settings)
    try:
        assert window.file_menu.title() == "&File"
        assert window.language_actions["en"].isChecked()
        assert any(str(missing_qm) in record.getMessage() for record in caplog.records)
        assert settings.value(LANGUAGE_SETTINGS_KEY) == "pl"  # the choice is not overwritten
    finally:
        window.close()


def test_missing_translation_file_on_language_change_keeps_the_language(
    window: "MainWindow",
    settings_path_of: Callable[[], Path],
    missing_qm: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY

    with caplog.at_level(logging.WARNING):
        window.language_actions["pl"].trigger()  # as a click on the menu entry

    assert window.file_menu.title() == "&File"
    assert window.language_actions["en"].isChecked()
    assert not window.language_actions["pl"].isChecked()
    assert any(str(missing_qm) in record.getMessage() for record in caplog.records)
    settings = QSettings(str(settings_path_of()), QSettings.Format.IniFormat)
    assert settings.value(LANGUAGE_SETTINGS_KEY) != "pl"


@pytest.fixture
def settings_path_of(tmp_path: Path) -> Callable[[], Path]:
    return lambda: tmp_path / "settings.ini"
