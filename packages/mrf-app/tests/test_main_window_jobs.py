"""The background job handling of the window (:mod:`mrfoundry.app.main_window_jobs`).

The elapsed time, the progress bar and the taskbar alert are tested in detail in
``test_job_elapsed_time.py``, ``test_job_progress.py``, ``test_job_progress_bar_texts.py`` and
``test_job_end_alert.py``. These tests check that the ``MainWindow`` members delegate to the
module, and the life of a job from its start to its end: one that succeeds, one that fails, one
whose handler fails, and signals that arrive when the job has already ended.
"""

import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.background_jobs import ProgressJob, ProgressReporter
from mrfoundry.workflow import STAGE_HOT_SPOTS, StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 30.0
_POLL_INTERVAL_S = 0.001
_JOB_KIND = "hot_spots"
_ERROR = OSError("disk full")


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
    dispose_window(qapp, created)


@pytest.fixture
def uncaught(monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    """The exceptions that left a slot: PySide6 reports them through ``sys.excepthook``."""
    errors: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, value, _tb: errors.append(value))
    return errors


@pytest.fixture
def ended(window: "MainWindow") -> list[tuple[object, ...]]:
    """What the window emits at the end of its jobs, in order, and whether it was busy then."""
    signals: list[tuple[object, ...]] = []
    window.analysis_finished.connect(
        lambda succeeded: signals.append(("analysis_finished", succeeded, window.is_busy))
    )
    window.job_finished.connect(
        lambda kind, succeeded: signals.append(("job_finished", kind, succeeded, window.is_busy))
    )
    return signals


def _wait_until(condition: Callable[[], bool]) -> bool:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    return True


def _job(result: object) -> Callable[[StageReporter], object]:
    """Return a job that returns ``result``, or raises it when it is an exception."""

    def run(_report_stage: StageReporter) -> object:
        if isinstance(result, BaseException):
            raise result
        return result

    return run


def _ignore(_result: object) -> None:
    """A handler that does nothing."""


def _state(window: "MainWindow") -> tuple[object, ...]:
    """The job state of the window, and what the user sees of it."""
    bar = window.progress_bar
    return (
        window._worker,
        window._worker_kind,
        window._job_status_kind,
        window._job_stage,
        window._job_started_s,
        window._job_success_handler,
        window._job_failure_handler,
        window._job_done_message,
        window._in_job_handler,
        window._finish_pending,
        window._elapsed_timer.isActive(),
        bar.isVisible(),
        (bar.minimum(), bar.maximum()),
        bar.toolTip(),
        bar.accessibleDescription(),
        window.open_project_action.isEnabled(),
        window.statusBar().currentMessage(),
    )


@pytest.mark.parametrize(
    ("method", "args", "kwargs"),
    [
        (
            "_start_job",
            (_JOB_KIND, _job(None)),
            {"on_success": _ignore, "on_failure": print, "first_stage": STAGE_HOT_SPOTS},
        ),
        ("_job_is_current", (), {}),
        ("_on_job_stage", (STAGE_HOT_SPOTS,), {}),
        ("_on_elapsed_tick", (), {}),
        ("_drop_elapsed_time", (), {}),
        ("_on_job_progress", (3, 10), {}),
        ("_update_progress_bar_texts", (), {}),
        ("_show_busy_progress", (), {}),
        ("_on_job_succeeded", ("a result",), {}),
        ("_on_job_failed", (_ERROR,), {}),
        ("_on_job_canceled", (), {}),
        ("cancel_job", (), {}),
        ("_after_job_handler", (), {}),
        ("_on_worker_finished", (), {}),
        ("_finish_job", (), {}),
        ("_alert_if_inactive", (), {}),
    ],
)
def test_every_job_method_delegates_to_the_module(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> None:
    from mrfoundry.app import main_window_jobs

    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def record(*received: object, **named: object) -> bool:
        calls.append((received, named))
        return True

    with monkeypatch.context() as patch:
        patch.setattr(main_window_jobs, method.removeprefix("_"), record)
        result = getattr(window, method)(*args, **kwargs)
    assert calls == [((window, *args), kwargs)]
    assert result is (True if method in ("_start_job", "_job_is_current", "cancel_job") else None)


def test_a_started_job_is_shown_and_a_second_one_is_refused(window: "MainWindow") -> None:
    release = threading.Event()
    refused: list[object] = []

    def job(_report_stage: StageReporter) -> object:
        assert release.wait(_WAIT_TIMEOUT_S)
        return None

    # Left over from an earlier job; a new one starts without them.
    window._job_succeeded = True
    window._job_handler_failed = True
    window._job_done_message = "Saved."
    window._finish_pending = True
    assert window.open_project_action.isEnabled()
    assert window._start_job(
        _JOB_KIND, job, on_success=_ignore, on_failure=_ignore, first_stage=STAGE_HOT_SPOTS
    )
    try:
        worker = window._worker
        assert window.is_busy
        assert window._worker_kind == window._job_status_kind == _JOB_KIND
        assert window._job_stage == STAGE_HOT_SPOTS
        assert window._job_done_message is None
        assert not window._job_succeeded
        assert not window._job_handler_failed
        assert not window._finish_pending
        assert window._elapsed_timer.isActive()
        assert window.progress_bar.isVisible()
        assert window.progress_bar.toolTip() == window._job_message()
        assert window.statusBar().currentMessage() == window.status_text()
        assert not window.open_project_action.isEnabled()

        assert not window._start_job(
            "other", _job(None), on_success=refused.append, on_failure=refused.append
        )
        assert window._worker is worker
        assert window._worker_kind == _JOB_KIND
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert refused == []


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_a_job_hands_its_outcome_to_one_handler_on_the_gui_thread_and_then_ends(
    window: "MainWindow", ended: list[tuple[object, ...]], fails: bool
) -> None:
    outcome: list[tuple[object, ...]] = []
    job_threads: list[int] = []
    before = _state(window)
    result: object = _ERROR if fails else "a result"

    def job(report_stage: StageReporter) -> object:
        job_threads.append(threading.get_ident())
        return _job(result)(report_stage)

    def handler(name: str) -> Callable[[object], None]:
        def run(value: object) -> None:
            # The result is there, but the job has not ended: no job_finished yet.
            state = (window.is_busy, window._in_job_handler, window._job_status_kind, len(ended))
            outcome.append((name, value, threading.get_ident(), *state))

        return run

    assert window._start_job(
        _JOB_KIND, job, on_success=handler("success"), on_failure=handler("failure")
    )
    assert _wait_until(lambda: not window.is_busy)
    gui_thread = threading.get_ident()
    assert job_threads != [gui_thread]
    name = "failure" if fails else "success"
    assert outcome == [(name, result, gui_thread, True, True, None, 0)]
    assert ended == [("job_finished", _JOB_KIND, not fails, False)]
    assert _state(window) == before


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_the_signals_of_the_worker_reach_the_methods_of_the_window_on_the_gui_thread(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    from mrfoundry.app.main_window import MainWindow

    slots: list[tuple[str, bool]] = []
    gui_thread = threading.get_ident()

    def spy_on(name: str) -> None:
        method = getattr(MainWindow, name)

        def spy(self: MainWindow, *args: object) -> None:
            slots.append((name, threading.get_ident() == gui_thread))
            method(self, *args)

        monkeypatch.setattr(MainWindow, name, spy)

    for name in (
        "_on_job_stage",
        "_on_job_progress",
        "_on_job_succeeded",
        "_on_job_failed",
        "_on_worker_finished",
    ):
        spy_on(name)

    def job(report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_stage(STAGE_HOT_SPOTS)
        report_progress(3, 10)
        return _job(_ERROR if fails else None)(report_stage)

    assert window._start_job(_JOB_KIND, ProgressJob(job), on_success=_ignore, on_failure=_ignore)
    assert _wait_until(lambda: not window.is_busy)
    assert slots == [
        ("_on_job_stage", True),
        ("_on_job_progress", True),
        ("_on_job_failed" if fails else "_on_job_succeeded", True),
        ("_on_worker_finished", True),
    ]


def test_the_window_shows_the_message_the_success_handler_left(window: "MainWindow") -> None:
    def on_success(_result: object) -> None:
        window._job_done_message = "Saved."

    assert window._start_job(_JOB_KIND, _job(None), on_success=on_success, on_failure=_ignore)
    assert _wait_until(lambda: not window.is_busy)
    assert window.statusBar().currentMessage() == "Saved."
    assert window._job_done_message is None


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_a_job_whose_handler_raises_still_ends_as_failed(
    window: "MainWindow",
    ended: list[tuple[object, ...]],
    uncaught: list[BaseException],
    fails: bool,
) -> None:
    before = _state(window)
    broken = RuntimeError("the handler is broken")

    def handler(_value: object) -> None:
        raise broken

    assert window._start_job(
        _JOB_KIND, _job(_ERROR if fails else None), on_success=handler, on_failure=handler
    )
    assert _wait_until(lambda: not window.is_busy)
    assert uncaught == [broken]
    assert ended == [("job_finished", _JOB_KIND, False, False)]
    assert _state(window) == before


def test_a_job_whose_success_handler_reports_a_failure_ends_as_failed(
    window: "MainWindow", ended: list[tuple[object, ...]]
) -> None:
    def on_success(_result: object) -> None:
        window._job_handler_failed = True  # as the report export does

    assert window._start_job(_JOB_KIND, _job(None), on_success=on_success, on_failure=_ignore)
    assert _wait_until(lambda: not window.is_busy)
    assert ended == [("job_finished", _JOB_KIND, False, False)]


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_a_thread_that_ends_while_the_handler_runs_is_handled_after_it(
    window: "MainWindow", ended: list[tuple[object, ...]], fails: bool
) -> None:
    in_handler: list[tuple[object, ...]] = []

    def handler(_value: object) -> None:
        # As a modal dialog does: run the event loop until the end of the thread arrived.
        arrived = _wait_until(lambda: window._finish_pending)
        in_handler.append((arrived, window.is_busy, list(ended)))

    assert window._start_job(
        _JOB_KIND, _job(_ERROR if fails else None), on_success=handler, on_failure=handler
    )
    assert _wait_until(lambda: not window.is_busy)
    assert in_handler == [(True, True, [])]
    assert ended == [("job_finished", _JOB_KIND, not fails, False)]
    assert not window._finish_pending


def test_late_signals_of_a_job_that_has_ended_change_nothing(
    window: "MainWindow", ended: list[tuple[object, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication
    from shiboken6 import isValid

    handled: list[object] = []
    states: list[tuple[object, ...]] = []
    alerts: list[tuple[object, ...]] = []
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    monkeypatch.setattr(QApplication, "alert", lambda *args: alerts.append(args))

    def on_success(result: object) -> None:
        handled.append(result)
        window._job_done_message = "Saved."  # a second end of the job would replace it

    assert window._start_job(
        _JOB_KIND, _job("a result"), on_success=on_success, on_failure=handled.append
    )
    worker = window._worker
    assert worker is not None

    def send_late_signals(_kind: str, _succeeded: bool) -> None:
        # The job has ended for the window, and its worker is not deleted yet.
        states.append(_state(window))
        worker.stage_changed.emit(STAGE_HOT_SPOTS)
        worker.progress_changed.emit(3, 10)
        worker.succeeded.emit("late")
        worker.failed.emit(_ERROR)
        worker.finished.emit()
        window._elapsed_timer.timeout.emit()
        states.append(_state(window))

    window.job_finished.connect(send_late_signals)
    assert _wait_until(lambda: len(states) == 2)
    assert states[0] == states[1]
    assert window.statusBar().currentMessage() == "Saved."
    assert handled == ["a result"]
    assert alerts == [(window, 0)]  # the one of the result
    assert _wait_until(lambda: not isValid(worker)), "the worker of the job was not deleted"
    assert ended == [("job_finished", _JOB_KIND, True, False)]


def test_signals_of_a_job_are_ignored_once_the_window_has_closed(
    window: "MainWindow", ended: list[tuple[object, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    handled: list[object] = []

    def job(_report_stage: StageReporter) -> object:
        assert release.wait(_WAIT_TIMEOUT_S)
        return None

    assert window._start_job(_JOB_KIND, job, on_success=handled.append, on_failure=handled.append)
    try:
        before = _state(window)
        with monkeypatch.context() as patch:
            patch.setattr(window, "_closed", True)
            window._on_job_stage(STAGE_HOT_SPOTS)
            window._on_job_progress(3, 10)
            window._on_job_succeeded("late")
            window._on_job_failed(_ERROR)
            window._on_worker_finished()
            assert _state(window) == before
        assert handled == []
        assert ended == []
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_an_analysis_also_emits_its_own_signal_first(
    window: "MainWindow", ended: list[tuple[object, ...]], fails: bool
) -> None:
    from mrfoundry.app.main_window import JOB_ANALYSIS

    assert window._start_job(
        JOB_ANALYSIS, _job(_ERROR if fails else None), on_success=_ignore, on_failure=_ignore
    )
    assert _wait_until(lambda: not window.is_busy)
    assert ended == [
        ("analysis_finished", not fails, False),
        ("job_finished", JOB_ANALYSIS, not fails, False),
    ]


@pytest.mark.parametrize(
    ("kind", "fails", "goes_on"),
    [("save_project", False, True), ("save_project", True, False), (_JOB_KIND, False, False)],
    ids=["saved", "save-failed", "other-job"],
)
def test_the_work_after_a_save_runs_only_when_the_save_succeeded(
    window: "MainWindow",
    ended: list[tuple[object, ...]],
    kind: str,
    fails: bool,
    goes_on: bool,
) -> None:
    assert window._start_job(
        kind, _job(_ERROR if fails else None), on_success=_ignore, on_failure=_ignore
    )
    window._after_save = lambda: ended.append(("then", window.is_busy))
    assert _wait_until(lambda: not window.is_busy)
    job_finished = ("job_finished", kind, not fails, False)
    assert ended == ([job_finished, ("then", False)] if goes_on else [job_finished])
    assert window._after_save is None
