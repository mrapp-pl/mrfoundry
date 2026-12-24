"""GUI paths that the other app tests do not reach.

* a stored analysis without a distance field file, and one whose file cannot be read or
  does not fit in memory,
* moving through the stored analyses with the arrow keys (only Enter or a click shows one),
* Analyze on a modified project when saving it first fails (the file now holds another
  casting model),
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
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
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
    # Deleting a window whose background job still runs aborts the process (a test that
    # failed mid-job): let the job end first.
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    for window in windows:
        while window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        window.set_language("en")
        dispose_window(qapp, window)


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


def _stl_project(window: "MainWindow", tmp_path: Path, wait_until: WaitUntil) -> Path:
    import trimesh

    stl = tmp_path / "block.stl"
    trimesh.creation.box(extents=list(_BOX_MM)).export(stl, file_type="stl")
    project = tmp_path / "block.mrcast"
    assert window.create_project(stl, "mm", project)
    assert wait_until(lambda: not window.is_busy), "the project was not created"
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
    _stl_project(window, tmp_path, wait_until)
    _analyze(window, wait_until)
    window.project_panel.analyses_list.clearSelection()
    return window


class _Messages:
    """The message boxes that the window opened (title, text), instead of showing them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QMessageBox

        self.warnings: list[tuple[str, str]] = []
        self.informations: list[tuple[str, str]] = []
        # Error dialogs are QMessageBox instances shown with exec (show_error_dialog).
        monkeypatch.setattr(
            QMessageBox,
            "exec",
            lambda box: self.warnings.append((box.windowTitle(), box.text())),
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


def test_click_on_an_analysis_with_a_damaged_file_goes_back_to_the_one_shown(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    _window_with_stored_analysis(window, tmp_path, wait_until)
    _analyze(window, wait_until)
    loaded = window._loaded_project
    assert loaded is not None
    name = loaded.project.analyses[0].results_file
    assert name is not None
    # Zeros in the compressed data of the first array; the directory of the archive is intact.
    data = bytearray(loaded.files[name])
    data[60:120] = bytes(60)
    _replace_loaded(window, files={**loaded.files, name: bytes(data)})
    shown = window.shown_analysis
    assert shown is not None
    assert window.project_panel.selected_index == 1
    messages = _Messages(monkeypatch)

    window.project_panel.select(0)  # as a click on the row

    assert len(messages.warnings) == 1
    title, text = messages.warnings[0]
    assert title == "Cannot show analysis"
    assert text.startswith("The stored distance field could not be read:\n")
    assert window.project_panel.selected_index == 1
    assert window.shown_analysis is shown
    assert not window.is_modified


def test_stored_distance_field_that_does_not_fit_in_memory_shows_a_warning(
    window: "MainWindow",
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from mrfoundry.app import main_window_analysis

    _window_with_stored_analysis(window, tmp_path, wait_until)
    window._shown = None

    def out_of_memory(*_args: object, **_kwargs: object) -> object:
        raise MemoryError

    monkeypatch.setattr(main_window_analysis, "load_distance_field", out_of_memory)
    messages = _Messages(monkeypatch)

    with caplog.at_level(logging.ERROR, logger=main_window_analysis.__name__):
        window.project_panel.select(0)  # as a click on the row
        assert not window.show_stored_analysis(0)

    assert messages.informations == []
    assert len(messages.warnings) == 2
    for title, text in messages.warnings:
        assert title == "Cannot show analysis"
        assert text == (
            "The stored distance field could not be read:\n"
            "Not enough memory. Try a coarser resolution or close other programs."
        )
    assert [record.exc_info[0] for record in caplog.records if record.exc_info] == [
        MemoryError,
        MemoryError,
    ]
    assert window.project_panel.selected_index is None  # not left on the row
    assert window.shown_analysis is None
    assert not window.is_modified


def test_analyze_starts_nothing_when_saving_the_modified_project_fails(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trimesh

    from mrfoundry.app import analysis_worker
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog
    from mrfoundry.workflow import create_project_from_import, import_casting_model

    project = _stl_project(window, tmp_path, wait_until)
    assert window.set_mold_top("-y")  # a modified project
    ours = project.read_bytes()
    # Another program writes a project of another casting model to the file, so the save
    # before the analysis cannot merge with it and fails.
    other_stl = tmp_path / "other.stl"
    trimesh.creation.box(extents=[2.0 * size for size in _BOX_MM]).export(
        other_stl, file_type="stl"
    )
    other = import_casting_model(other_stl, "mm", registry=window.reader_registry)
    create_project_from_import(other, project, overwrite=True)
    theirs = project.read_bytes()
    messages = _Messages(monkeypatch)
    started: list[object] = []

    def job_started(*args: object, **_kwargs: object) -> None:
        started.append(args)
        raise AssertionError("no analysis may start")

    monkeypatch.setattr("mrfoundry.app.main_window_analysis.analyze_project", job_started)
    monkeypatch.setattr(analysis_worker, "run_distance_analysis", job_started)
    monkeypatch.setattr(
        AnalysisResolutionDialog,
        "exec",
        lambda _self: AnalysisResolutionDialog.DialogCode.Accepted,
    )

    window.analyze_action.trigger()  # asks the resolution, then saves first
    assert wait_until(lambda: not window.is_busy), "the save did not finish"

    assert [title for title, _text in messages.warnings] == ["Cannot save project"]
    assert started == []
    assert not window.is_analysis_running
    assert window.progress_bar.isHidden()
    assert window.is_modified  # still unsaved
    assert project.read_bytes() == theirs  # the other program's file is untouched
    # Put the project's own file back and save, so that closing the window in the fixture
    # teardown asks nothing.
    project.write_bytes(ours)
    assert window.save_current_project()
    assert wait_until(lambda: not window.is_busy), "the save did not finish"
    assert not window.is_modified


def test_closing_during_an_analysis_is_refused_until_the_job_finishes(
    window: "MainWindow",
    tmp_path: Path,
    qapp: "QApplication",
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import analysis_worker
    from mrfoundry.app.analysis_worker import ProjectAnalysis

    project = _stl_project(window, tmp_path, wait_until)
    real_job = analysis_worker.analyze_project
    in_job = threading.Event()
    release = threading.Event()

    def gated(*args: Any, **kwargs: Any) -> ProjectAnalysis:
        in_job.set()
        assert release.wait(timeout=_WAIT_TIMEOUT_S)
        return real_job(*args, **kwargs)

    # ``start_analysis`` builds the job with ``partial(analyze_project, ...)``: gate it.
    monkeypatch.setattr("mrfoundry.app.main_window_analysis.analyze_project", gated)
    shown: list[bool] = []
    window.analysis_finished.connect(shown.append)
    assert window.start_analysis()
    assert in_job.wait(timeout=_WAIT_TIMEOUT_S)
    assert window.is_analysis_running

    try:
        assert not window.close()  # refused: a job cannot be interrupted
        assert window.statusBar().currentMessage() == window.close_refused_text()
        assert window.is_analysis_running  # the job goes on
        assert window.project_path == project
    finally:
        release.set()
    assert wait_until(lambda: bool(shown)), "the analysis did not finish"
    assert shown == [True]
    assert wait_until(lambda: not window.is_busy)

    assert window.close()  # nothing runs now
    qapp.processEvents()
    assert shown == [True]  # no result was delivered after the close


def test_closing_after_a_real_analysis_finishes_cleanly(
    window: "MainWindow", tmp_path: Path, qapp: "QApplication", wait_until: WaitUntil
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path, wait_until)
    assert window.start_analysis()
    worker = window._worker
    assert worker is not None

    assert not window.close()  # refused while the analysis runs
    assert window.is_analysis_running

    assert wait_until(lambda: not window.is_busy), "the analysis did not finish"
    assert worker.isFinished()
    assert len(load_project(project).project.analyses) == 1

    assert window.close()
    qapp.processEvents()
    assert not window.is_analysis_running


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
    dispose_window: Callable[["QApplication", "MainWindow"], None],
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
        dispose_window(qapp, window)


def test_missing_translation_file_on_language_change_keeps_the_language(
    window: "MainWindow",
    settings_path_of: Callable[[], Path],
    missing_qm: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda _parent, title, text: shown.append((title, text))),
    )
    with caplog.at_level(logging.WARNING):
        window.language_actions["pl"].trigger()  # as a click on the menu entry

    # The user is told, in the current language, which file could not be loaded.
    assert len(shown) == 1
    title, text = shown[0]
    assert title == "Language"
    assert text.startswith("The language Polski could not be loaded: ")
    assert str(missing_qm) in text
    assert window.file_menu.title() == "&File"
    assert window.language_actions["en"].isChecked()
    assert not window.language_actions["pl"].isChecked()
    assert any(str(missing_qm) in record.getMessage() for record in caplog.records)
    settings = QSettings(str(settings_path_of()), QSettings.Format.IniFormat)
    assert settings.value(LANGUAGE_SETTINGS_KEY) != "pl"


@pytest.fixture
def settings_path_of(tmp_path: Path) -> Callable[[], Path]:
    return lambda: tmp_path / "settings.ini"


def _window_with_three_analyses_middle_without_field(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil
) -> "MainWindow":
    """Three stored analyses; the middle one was stored without its distance field file."""
    from datetime import timedelta

    from mrfoundry.project import Project

    _window_with_stored_analysis(window, tmp_path, wait_until)
    loaded = window._loaded_project
    assert loaded is not None
    first = loaded.project.analyses[0]
    middle = first.model_copy(
        update={"created_at": first.created_at + timedelta(minutes=1), "results_file": None}
    )
    last = first.model_copy(update={"created_at": first.created_at + timedelta(minutes=2)})
    project: Project = loaded.project.model_copy(update={"analyses": [first, middle, last]})
    _replace_loaded(window, project=project)
    window.project_panel.set_project(project, window.project_path)
    window._shown = None
    return window


def _count_field_loads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Make every read of a stored distance field append to the returned list."""
    from mrfoundry.app import main_window_analysis
    from mrfoundry.workflow import load_distance_field as load

    loads: list[int] = []

    def counting_load(*args: Any, **kwargs: Any) -> Any:
        loads.append(1)
        return load(*args, **kwargs)

    monkeypatch.setattr(main_window_analysis, "load_distance_field", counting_load)
    return loads


def _row_click(tree: Any, row: int, *, double: bool = False) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    viewport = tree.viewport()
    center = tree.visualItemRect(tree.topLevelItem(row)).center()
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=center)
    if double:  # a real double click: QTest.mouseDClick sends only its double-click event
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=center)


def test_arrow_keys_in_the_stored_analyses_only_move_the_selection(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    _window_with_three_analyses_middle_without_field(window, tmp_path, wait_until)
    analyses = window.project_panel.analyses_list
    window.project_panel.select(0, notify=False)
    loads = _count_field_loads(monkeypatch)
    messages = _Messages(monkeypatch)

    analyses.setFocus()  # a new window has the focus in the 3D view, whose arrow keys turn it
    QTest.keyClick(analyses, Qt.Key.Key_Down)  # onto the analysis without a field
    QTest.keyClick(analyses, Qt.Key.Key_Down)  # past it

    assert window.project_panel.selected_index == 2
    assert loads == []
    assert messages.informations == []
    assert window.shown_analysis is None

    QTest.keyClick(analyses, Qt.Key.Key_Return)  # Enter shows the selected analysis

    assert loads == [1]
    shown = window.shown_analysis
    assert shown is not None
    assert window._loaded_project is not None
    assert shown.record == window._loaded_project.project.analyses[2]
    assert window.project_panel.selected_index == 2


def test_the_analysis_without_a_field_says_so_only_when_activated(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    _window_with_three_analyses_middle_without_field(window, tmp_path, wait_until)
    analyses = window.project_panel.analyses_list
    window.project_panel.select(0, notify=False)
    messages = _Messages(monkeypatch)

    analyses.setFocus()  # a new window has the focus in the 3D view, whose arrow keys turn it
    QTest.keyClick(analyses, Qt.Key.Key_Down)
    assert messages.informations == []
    assert window.project_panel.selected_index == 1

    QTest.keyClick(analyses, Qt.Key.Key_Enter)

    assert messages.informations == [
        ("No distance field", "This analysis was stored without its distance field.")
    ]
    assert window.shown_analysis is None
    assert window.project_panel.selected_index is None  # back to what the window shows


@pytest.mark.skipif(
    sys.platform == "win32", reason="mouse clicks need the shown window, which CI cannot show"
)
def test_one_click_on_a_stored_analysis_shows_it_once(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    _window_with_three_analyses_middle_without_field(window, tmp_path, wait_until)
    analyses = window.project_panel.analyses_list
    loads = _count_field_loads(monkeypatch)
    messages = _Messages(monkeypatch)
    assert window._loaded_project is not None
    records = window._loaded_project.project.analyses

    _row_click(analyses, 2)

    assert loads == [1]
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == records[2]

    _row_click(analyses, 0, double=True)  # the click shows it; the double click adds no load

    assert loads == [1, 1]
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == records[0]

    _row_click(analyses, 0)  # a click on the shown, selected row reads nothing again

    assert loads == [1, 1]

    QTest.keyClick(analyses, Qt.Key.Key_Down)
    QTest.keyClick(analyses, Qt.Key.Key_Down)
    _row_click(analyses, 2)  # selected by the arrow keys but not shown: one click shows it

    assert loads == [1, 1, 1]
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == records[2]

    QTest.keyClick(analyses, Qt.Key.Key_Up)
    QTest.keyClick(analyses, Qt.Key.Key_Up)
    _row_click(analyses, 0, double=True)  # the double click on such a row loads it once

    assert loads == [1, 1, 1, 1]
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == records[0]

    viewport = analyses.viewport()
    item = analyses.topLevelItem(2)
    assert item is not None
    center = analyses.visualItemRect(item).center()
    QTest.mouseClick(viewport, Qt.MouseButton.RightButton, pos=center)  # selects, shows nothing
    assert (loads, window.project_panel.selected_index) == ([1, 1, 1, 1], 2)
    _row_click(analyses, 2)  # the left click then shows it

    assert loads == [1, 1, 1, 1, 1]
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == records[2]

    _row_click(analyses, 1)

    assert messages.informations == [
        ("No distance field", "This analysis was stored without its distance field.")
    ]
    assert loads == [1, 1, 1, 1, 1]
    assert window.project_panel.selected_index == 2  # back to the shown analysis
