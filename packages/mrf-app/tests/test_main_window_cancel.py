"""Canceling the analysis, the hot spot step and the convergence check in the main window.

The jobs run in their real child process. The control is the action ``cancel_job_action`` in the
Analysis menu and the button ``cancel_job_button`` in the status bar.
"""

import importlib
import multiprocessing
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import child_jobs, solver_process
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.solver_process import PROCESS_NAME, JobCrashedError
from mrfoundry.workflow import STAGE_DISTANCE_FIELD, STAGE_RESULTS_FILE

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("solver_process_jobs")
helpers = importlib.import_module("child_job_helpers")

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BOX_MM = (60.0, 40.0, 30.0)
_SPACING_MM = 5.0
_TOO_LATE = "Too late to cancel: the result is being saved or is ready."
_CANCELED = {
    "analysis": "The analysis was canceled.",
    "hot_spots": "Finding the hot spots was canceled.",
    "hot_spot_convergence": "The convergence check was canceled.",
}


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    """Every test must leave no child process behind."""
    yield
    try:
        assert [c for c in multiprocessing.active_children() if c.name == PROCESS_NAME] == []
    finally:
        solver_process._end_live_processes()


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
    created.show()
    qapp.processEvents()
    yield created
    created.set_language("en")
    dispose_window(qapp, created)


def _wait_until(condition: Callable[[], bool]) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        assert time.monotonic() < deadline, "the background job did not get there in time"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _finish_job(window: "MainWindow") -> None:
    _wait_until(lambda: not window.is_busy)


def _analyze(window: "MainWindow", spacing_mm: float = _SPACING_MM) -> bool:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    return window.start_analysis(AnalysisResolution(spacing_mm=spacing_mm))


@pytest.fixture
def project(window: "MainWindow", tmp_path: Path) -> Path:
    """The project of a box that is open in the window, in a folder of its own."""
    model = tmp_path / "box.stl"
    trimesh.creation.box(extents=_BOX_MM).export(model, file_type="stl")
    path = tmp_path / "project" / "box.mrcast"
    path.parent.mkdir()
    assert window.create_project(model, "mm", path)
    _finish_job(window)
    return path


def _offers_cancel(window: "MainWindow") -> bool:
    """Whether the control is there; the button and the menu entry must agree."""
    action = window.cancel_job_action
    shown = {window.cancel_job_button.isVisible(), action.isVisible(), action.isEnabled()}
    assert len(shown) == 1
    return shown.pop()


def _click_button(window: "MainWindow") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mouseClick(window.cancel_job_button, Qt.MouseButton.LeftButton)


def _press_space_on_button(window: "MainWindow") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    assert window.cancel_job_button.focusPolicy() & Qt.FocusPolicy.TabFocus
    window.cancel_job_button.setFocus()
    QTest.keyClick(window.cancel_job_button, Qt.Key.Key_Space)


def _choose_menu_entry(window: "MainWindow") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    menu = window.analysis_menu
    menu.popup(window.mapToGlobal(window.rect().center()))
    QTest.keyClick(menu, Qt.Key.Key_R)  # its mnemonic
    menu.close()


@pytest.mark.parametrize("cancel", [_click_button, _press_space_on_button, _choose_menu_entry])
def test_a_canceled_analysis_leaves_the_project_file_and_the_shown_result(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    cancel: Callable[["MainWindow"], None],
) -> None:
    assert _analyze(window)
    _finish_job(window)
    shown = window.shown_analysis
    assert shown is not None
    before = project.read_bytes()
    ended: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: ended.append((kind, succeeded)))

    assert not _offers_cancel(window)
    with monkeypatch.context() as patch:
        # Only for this analysis: the one at the end of the test runs to its end.
        held = helpers.analyze_and_hold_at_the_distance_field
        patch.setattr(child_jobs, "_analyze_and_store_job", held)
        assert _analyze(window)
    assert _offers_cancel(window)
    _wait_until(lambda: window._job_stage == STAGE_DISTANCE_FIELD)
    cancel(window)
    assert window.statusBar().currentMessage().startswith("Canceling...")
    assert window.progress_bar.toolTip() == "Canceling..."
    assert not window.cancel_job_action.isEnabled()  # a second press does nothing
    _finish_job(window)

    assert ended == [("analysis", False)]
    assert window.statusBar().currentMessage() == _CANCELED["analysis"]
    assert not _offers_cancel(window)
    assert window.progress_bar.isHidden()
    assert window.shown_analysis is shown
    assert project.read_bytes() == before
    assert list(project.parent.iterdir()) == [project]

    assert _analyze(window)  # ready for the next job
    _finish_job(window)
    assert ended[-1] == ("analysis", True)
    assert window.project_panel.analyses_list.topLevelItemCount() == 2
    assert project.read_bytes() != before


def _start(window: "MainWindow", kind: str) -> bool:
    if kind == "analysis":
        return _analyze(window)
    return window.find_hot_spots() if kind == "hot_spots" else window.check_hot_spot_convergence()


@pytest.mark.parametrize("kind", list(_CANCELED))
def test_a_job_without_a_project_can_be_canceled_right_after_its_start(
    window: "MainWindow", kind: str
) -> None:
    assert _analyze(window, 10.0)  # of the demo solid
    _finish_job(window)
    assert window.find_hot_spots()
    _finish_job(window)
    shown, zones = window.shown_analysis, window.feeding_zone_panel.analysis
    assert shown is not None
    assert zones is not None

    assert _start(window, kind)
    assert _offers_cancel(window)
    assert window.cancel_job()
    _finish_job(window)

    assert window.statusBar().currentMessage() == _CANCELED[kind]
    assert window.shown_analysis is shown
    assert window.feeding_zone_panel.analysis is zones
    assert window.feeding_zone_panel.convergence is None
    assert _start(window, kind)
    _finish_job(window)
    assert window.statusBar().currentMessage().startswith("Distance field ready.")


def _ignore(_outcome: object) -> None:
    pass


def _child_job(job: Callable[..., Any], *args: Any) -> ChildJob[Any]:
    return ChildJob(job, args, lambda result: result)


def test_a_cancel_during_the_save_is_refused_and_the_window_says_so(
    window: "MainWindow", tmp_path: Path
) -> None:
    target = tmp_path / "result"
    results: list[object] = []
    job = _child_job(jobs.save_slowly, str(target), 1.0)
    assert window._start_job("analysis", job, on_success=results.append, on_failure=_ignore)
    first_stage = window._job_stage
    _wait_until(lambda: window._job_stage != first_stage)  # it has the go-ahead for the save

    window.cancel_job_action.trigger()
    assert window.statusBar().currentMessage().startswith(_TOO_LATE)
    assert _offers_cancel(window)
    window.statusBar().clearMessage()  # as Qt does when the mouse leaves the button
    window._on_elapsed_tick()
    assert window.statusBar().currentMessage().startswith(_TOO_LATE)
    window._on_job_stage(STAGE_RESULTS_FILE)  # it can arrive after the refusal
    assert window.statusBar().currentMessage().startswith(_TOO_LATE)
    _finish_job(window)
    assert _TOO_LATE not in window.statusBar().currentMessage()
    assert results == ["saved"]
    assert target.read_text(encoding="utf-8") == "complete"


def test_a_job_in_the_thread_offers_no_cancel(window: "MainWindow") -> None:
    results: list[object] = []

    def job(_report_stage: Callable[[str], None]) -> str:
        time.sleep(0.05)
        return "done"

    assert not window.cancel_job()
    assert window._start_job("save_project", job, on_success=results.append, on_failure=_ignore)
    assert not _offers_cancel(window)
    message = window.statusBar().currentMessage()
    assert not window.cancel_job()
    assert window.statusBar().currentMessage() == message
    _finish_job(window)
    assert results == ["done"]


def test_closing_the_window_does_not_cancel_the_job(window: "MainWindow") -> None:
    assert window._start_job(
        "analysis", _child_job(jobs.report_then_sleep), on_success=_ignore, on_failure=_ignore
    )
    assert not window.close()
    assert window.is_busy
    assert window.statusBar().currentMessage() == window.close_refused_text()
    assert window.cancel_job()
    _finish_job(window)


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows CI runners show no windows")
@pytest.mark.parametrize("user_is_away", [False, True])
def test_the_focus_goes_to_the_view_when_the_button_is_disabled(
    window: "MainWindow", qapp: "QApplication", user_is_away: bool
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget

    view = window.centralWidget()
    assert view is not None
    view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # as the 3D view, which this window lacks
    assert window._start_job(
        "analysis", _child_job(jobs.report_then_sleep), on_success=_ignore, on_failure=_ignore
    )
    # Qt gives the focus of a disabled widget to the next one in the tab order: not the view here.
    other = QPushButton("other", window)
    other.show()
    QWidget.setTabOrder(window.cancel_job_button, other)
    qapp.processEvents()
    another = QWidget()
    another.show()
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(another if user_is_away else window)
    _press_space_on_button(window)
    assert window.focusWidget() is view
    _finish_job(window)
    assert window.focusWidget() is view


def test_the_texts_are_in_polish(window: "MainWindow") -> None:
    window.set_language("pl")
    assert window.cancel_job_button.text() == "Anuluj"
    assert window.cancel_job_action.text() == "Anuluj &trwającą operację"
    assert window._start_job(
        "hot_spots", _child_job(jobs.report_then_sleep), on_success=_ignore, on_failure=_ignore
    )
    assert window.cancel_job()
    assert window.statusBar().currentMessage().startswith("Anulowanie...")
    _finish_job(window)
    assert window.statusBar().currentMessage() == "Szukanie gorących węzłów zostało anulowane."


def test_the_visible_button_is_in_the_status_bar(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    from PySide6.QtCore import QPoint, QRect

    assert window._start_job(
        "analysis", _child_job(jobs.report_then_sleep), on_success=_ignore, on_failure=_ignore
    )
    for _ in range(10):
        qapp.processEvents()
    bar, button = window.statusBar(), window.cancel_job_button
    assert button.isVisible()
    assert bar.isAncestorOf(button)
    assert bar.rect().contains(QRect(button.mapTo(bar, QPoint(0, 0)), button.size()))
    assert window.cancel_job()
    _finish_job(window)


@pytest.mark.parametrize("family", [None, "DejaVu Sans"])
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_button_takes_no_room_from_the_view(
    window: "MainWindow", project: Path, qapp: "QApplication", language: str, family: str | None
) -> None:
    from PySide6.QtGui import QFont

    font_before = qapp.font()
    try:
        if family is not None:
            qapp.setFont(QFont(family, font_before.pointSize()))
        window.set_language(language)
        window.resize(1, 1)  # as small as the panels allow
        view = window.centralWidget()
        assert view is not None
        for _ in range(10):
            qapp.processEvents()
        before = window.size(), view.size()
        assert window._start_job(
            "analysis", _child_job(jobs.report_then_sleep), on_success=_ignore, on_failure=_ignore
        )
        for _ in range(10):
            qapp.processEvents()
        assert window.cancel_job_button.isVisible()
        assert window.cancel_job_button.width() >= window.cancel_job_button.sizeHint().width()
        assert (window.size(), view.size()) == before
        assert window.cancel_job()
        _finish_job(window)
    finally:
        qapp.setFont(font_before)


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize(
    "error", [JobCrashedError("the computation stopped unexpectedly", -9), MemoryError()]
)
def test_a_crash_during_the_save_does_not_say_that_the_result_is_lost(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    from PySide6.QtWidgets import QMessageBox

    def crash(*_args: object, report_stage: Callable[[str], None], **_kwargs: object) -> None:
        report_stage(STAGE_RESULTS_FILE)
        raise error

    monkeypatch.setattr(child_jobs, "run_distance_analysis", crash)
    shown: list[tuple[str, str]] = []
    offered: list[bool] = []

    def show(box: QMessageBox) -> None:
        shown.append((box.windowTitle(), box.text()))
        offered.append(_offers_cancel(window))

    monkeypatch.setattr(QMessageBox, "exec", show)
    assert _analyze(window)
    _finish_job(window)

    [(title, text)] = shown
    assert offered == [False]  # the job has ended, the dialog is open
    assert title == "Analysis may not be stored"
    assert f"while it stored the result in the project {project.name}:" in text
    assert text.endswith("Open the project again to see whether the result was stored.")
