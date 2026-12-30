"""The status bar shows how long a background job has been running.

The window takes its clock as an argument; a fake clock moves only when the test says so.
While a job runs the status bar shows the job's message and the elapsed time as ``mm:ss``
(``h:mm:ss`` from one hour on), refreshed by a one-second ``QTimer`` that starts with the job
and stops when it ends. Nothing about elapsed time is shown afterwards, and a tick that comes
when no job is current changes nothing.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.workflow import StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_TIMEOUT_S = 30.0
_JOB_KIND = "test_job"
_STAGE = "test_stage"
_START_S = 1000.0
"""The fake clock's reading when the job starts (any value; only differences count)."""
_ELAPSED_LABEL = "Elapsed time:"
_TICK_MS = 1000


@pytest.mark.parametrize(
    ("elapsed_s", "text"),
    [
        (0.0, "00:00"),
        (0.999, "00:00"),
        (59.0, "00:59"),
        (65.0, "01:05"),
        (3599.9, "59:59"),
        (3600.0, "1:00:00"),
        (3725.0, "1:02:05"),
        (36000.0, "10:00:00"),
        (-5.0, "00:00"),
    ],
)
def test_format_elapsed(elapsed_s: float, text: str) -> None:
    from mrfoundry.app.main_window import format_elapsed

    assert format_elapsed(elapsed_s) == text


class _FakeClock:
    """A ``time.monotonic``-like clock that moves only when told to."""

    def __init__(self, now_s: float) -> None:
        self.now_s = now_s

    def __call__(self) -> float:
        return self.now_s


@pytest.fixture
def clock() -> _FakeClock:
    return _FakeClock(_START_S)


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    clock: _FakeClock,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.languages import LanguageSwitcher
    from mrfoundry.app.main_window import MainWindow

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = MainWindow(LanguageSwitcher(qapp), settings, view_3d=False, clock=clock)
    created.show()
    qapp.processEvents()
    yield created
    dispose_window(qapp, created)


def _wait_until(condition: Callable[[], bool]) -> bool:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    return True


def _message(window: "MainWindow") -> str:
    return window.statusBar().currentMessage()


def _tick(window: "MainWindow") -> None:
    """Deliver one tick of the elapsed-time timer now, as the event loop would."""
    window._elapsed_timer.timeout.emit()


@pytest.mark.gui
def test_the_status_bar_shows_the_elapsed_time_of_a_running_job(
    window: "MainWindow", clock: _FakeClock
) -> None:
    release = threading.Event()
    started = threading.Event()
    outcome: list[str] = []
    in_handler: list[bool] = []

    def job(report_stage: StageReporter) -> object:
        report_stage(_STAGE)
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    def on_success(_result: object) -> None:
        # The result has arrived: the time is gone (a handler may keep a dialog open), and
        # a tick leaves the status bar to the handler.
        before = _message(window)
        in_handler.append(before == window.job_text(_JOB_KIND))
        clock.now_s += 1.0
        _tick(window)
        in_handler.append(before == _message(window))
        outcome.append("succeeded")

    assert not window._elapsed_timer.isActive()
    assert window._start_job(_JOB_KIND, job, on_success=on_success, on_failure=lambda _error: None)
    try:
        assert window._elapsed_timer.isActive()
        assert window._elapsed_timer.interval() == _TICK_MS
        assert started.wait(_BLOCK_TIMEOUT_S)
        assert _wait_until(lambda: window._job_stage == _STAGE)
        working = window.job_text(_JOB_KIND)
        assert _message(window) == f"{working} Elapsed time: 00:00"

        clock.now_s = _START_S + 65.0
        _tick(window)
        assert _message(window) == f"{working} Elapsed time: 01:05"

        clock.now_s = _START_S + 3725.0
        _tick(window)
        assert _message(window) == f"{working} Elapsed time: 1:02:05"
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert outcome == ["succeeded"]
    assert in_handler == [True, True]

    # After the job: no elapsed time, the timer is stopped, and a late tick changes nothing.
    assert not window._elapsed_timer.isActive()
    after = _message(window)
    assert _ELAPSED_LABEL not in after
    assert _ELAPSED_LABEL not in window.status_text()
    clock.now_s += 10.0
    _tick(window)
    assert _message(window) == after


@pytest.mark.gui
def test_an_analysis_stage_shows_the_elapsed_time(window: "MainWindow", clock: _FakeClock) -> None:
    from mrfoundry.app.main_window import JOB_ANALYSIS
    from mrfoundry.workflow import STAGE_DISTANCE_FIELD

    release = threading.Event()

    def job(report_stage: StageReporter) -> object:
        report_stage(STAGE_DISTANCE_FIELD)
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        JOB_ANALYSIS, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert _wait_until(lambda: window._job_stage == STAGE_DISTANCE_FIELD)
        clock.now_s = _START_S + 65.0
        _tick(window)
        stage = window.stage_text(STAGE_DISTANCE_FIELD)
        assert _message(window) == f"{stage} Elapsed time: 01:05"
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert not window._elapsed_timer.isActive()
    assert _ELAPSED_LABEL not in _message(window)


@pytest.mark.gui
def test_a_tick_for_a_job_that_is_not_current_changes_nothing(
    window: "MainWindow", clock: _FakeClock
) -> None:
    release = threading.Event()
    started = threading.Event()

    def job(_report_stage: StageReporter) -> object:
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        _JOB_KIND, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        before = _message(window)
        # The window has closed (the guard of _job_is_current): the tick is ignored.
        window._closed = True
        clock.now_s = _START_S + 65.0
        _tick(window)
        assert _message(window) == before
    finally:
        window._closed = False
        release.set()
    assert _wait_until(lambda: not window.is_busy)


@pytest.mark.gui
def test_a_tick_keeps_another_message_shown_during_the_job(
    window: "MainWindow", clock: _FakeClock
) -> None:
    release = threading.Event()
    started = threading.Event()

    def job(_report_stage: StageReporter) -> object:
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        _JOB_KIND, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        # For example the refusal of a close while the job runs: a tick must not hide it.
        refusal = window.close_refused_text()
        window.statusBar().showMessage(refusal)
        clock.now_s = _START_S + 65.0
        _tick(window)
        assert _message(window) == refusal
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)


@pytest.mark.gui
def test_the_job_message_comes_back_after_a_status_tip_is_cleared(
    window: "MainWindow", clock: _FakeClock
) -> None:
    from PySide6.QtGui import QStatusTipEvent
    from PySide6.QtWidgets import QApplication

    release = threading.Event()
    started = threading.Event()

    def job(_report_stage: StageReporter) -> object:
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        _JOB_KIND, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        # Hovering an action shows its tip; leaving it clears the bar.
        QApplication.sendEvent(window, QStatusTipEvent("Save the open project"))
        QApplication.sendEvent(window, QStatusTipEvent(""))
        assert _message(window) == ""
        clock.now_s = _START_S + 65.0
        _tick(window)
        assert _message(window) == f"{window.job_text(_JOB_KIND)} Elapsed time: 01:05"
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)


@pytest.mark.gui
def test_a_failed_job_shows_no_elapsed_time_in_its_handler(window: "MainWindow") -> None:
    in_handler: list[str] = []

    def job(_report_stage: StageReporter) -> object:
        raise OSError("disk full")

    assert window._start_job(
        _JOB_KIND,
        job,
        on_success=lambda _result: None,
        on_failure=lambda _error: in_handler.append(_message(window)),
    )
    assert _wait_until(lambda: not window.is_busy)
    assert in_handler == [window.job_text(_JOB_KIND)]
    assert _ELAPSED_LABEL not in _message(window)
