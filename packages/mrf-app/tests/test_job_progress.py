"""A background job can report a fraction, and the status bar progress bar shows it.

A fake :class:`~mrfoundry.app.background_jobs.ProgressJob` steps through its reports while the
GUI thread releases it. The bar shows a reported fraction, goes back to the busy indicator
(range ``0..0``) when a new stage starts and when the job succeeds or fails, and ignores a
report that is not a fraction. The jobs the window runs today report no fraction, so they keep
the busy indicator.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.background_jobs import (
    PROGRESS_BAR_STEPS,
    JobWorker,
    ProgressJob,
    ProgressReporter,
    is_progress_fraction,
)
from mrfoundry.workflow import StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_TIMEOUT_S = 30.0
_JOB_KIND = "test_job"
_QT_INT_MAX = 2**31 - 1
_STAGE = "test_stage"
_EXTRA_EVENT_ROUNDS = 10
"""Event loop rounds after the last expected change (a test limit, not a physical value)."""
_EVERY_UNIT_TOTAL = 200_000
"""Units of a job that reports each one (a test size, far above ``PROGRESS_BAR_STEPS``)."""
_UNITS_PER_STEP = 100
"""Units in one step of the bar in the coalescing test (a test size, above 2)."""


# -- the fraction check and the worker ---------------------------------------------------


@pytest.mark.parametrize(("done", "total"), [(0, 1), (1, 1), (3, 10), (0, _QT_INT_MAX)])
def test_a_fraction_is_accepted(done: int, total: int) -> None:
    assert is_progress_fraction(done, total)


@pytest.mark.parametrize(
    ("done", "total"),
    [(0, 0), (0, -1), (-1, 5), (6, 5), (1, -1), (0, _QT_INT_MAX + 1)],
)
def test_a_report_that_is_no_fraction_is_rejected(done: int, total: int) -> None:
    assert not is_progress_fraction(done, total)


def _run(job: Callable[[StageReporter, ProgressReporter], object]) -> list[object]:
    """Run the worker's ``run`` in this thread; return its signals in order."""
    events: list[object] = []
    worker = JobWorker(ProgressJob(job))
    worker.stage_changed.connect(lambda stage: events.append(("stage", stage)))
    worker.progress_changed.connect(lambda done, total: events.append(("progress", done, total)))
    worker.succeeded.connect(lambda result: events.append(("succeeded", result)))
    worker.failed.connect(lambda error: events.append(("failed", type(error))))
    worker.run()
    return events


def test_the_worker_emits_fractions_and_drops_other_reports() -> None:
    def job(report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_stage("one")
        report_progress(1, 4)
        report_progress(0, 0)
        report_progress(5, 4)
        report_progress(-1, 4)
        report_progress(4, 4)
        return "done"

    assert _run(job) == [
        ("stage", "one"),
        ("progress", 1, 4),
        ("progress", 4, 4),
        ("succeeded", "done"),
    ]


def test_a_job_reporting_every_unit_emits_at_most_one_report_per_bar_step() -> None:
    def job(_report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        for done in range(_EVERY_UNIT_TOTAL + 1):
            report_progress(done, _EVERY_UNIT_TOTAL)
        return "done"

    events = _run(job)
    assert events[-1] == ("succeeded", "done")
    emitted = [event for event in events[:-1] if isinstance(event, tuple)]
    assert all(event[0] == "progress" for event in emitted)
    assert 0 < len(emitted) <= PROGRESS_BAR_STEPS + 1
    assert emitted[0] == ("progress", 0, _EVERY_UNIT_TOTAL)
    assert emitted[-1] == ("progress", _EVERY_UNIT_TOTAL, _EVERY_UNIT_TOTAL)
    steps = [done * PROGRESS_BAR_STEPS // total for _, done, total in emitted]
    assert steps == sorted(set(steps))


def test_reports_within_one_bar_step_are_coalesced_but_not_a_new_total() -> None:
    total = _UNITS_PER_STEP * PROGRESS_BAR_STEPS

    def job(_report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(1, total)
        report_progress(2, total)  # the same step: dropped
        report_progress(2, 2 * total)  # the same step, another total: emitted
        report_progress(total, total)  # final: emitted
        report_progress(total, total)  # final again: emitted
        return None

    assert _run(job) == [
        ("progress", 1, total),
        ("progress", 2, 2 * total),
        ("progress", total, total),
        ("progress", total, total),
        ("succeeded", None),
    ]


def test_a_new_stage_lets_the_next_report_through() -> None:
    def job(report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(3, 10)
        report_stage("two")
        report_progress(3, 10)
        report_progress(3, 10)
        return None

    assert _run(job) == [
        ("progress", 3, 10),
        ("stage", "two"),
        ("progress", 3, 10),
        ("succeeded", None),
    ]


def test_a_progress_job_that_fails_is_reported_as_a_failure() -> None:
    def job(_report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(1, 2)
        raise OSError("disk full")

    assert _run(job) == [("progress", 1, 2), ("failed", OSError)]


def test_a_plain_job_reports_no_progress() -> None:
    events: list[object] = []
    worker = JobWorker(lambda report_stage: report_stage("one"))
    worker.progress_changed.connect(lambda done, total: events.append((done, total)))
    worker.run()
    assert events == []


# -- the window's progress bar --------------------------------------------------------------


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


def _wait_until(condition: Callable[[], bool]) -> bool:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    return True


def _bar(window: "MainWindow") -> tuple[int, int, int]:
    bar = window.progress_bar
    return bar.minimum(), bar.maximum(), bar.value()


def _is_busy_indicator(window: "MainWindow") -> bool:
    return window.progress_bar.minimum() == 0 and window.progress_bar.maximum() == 0


class _Steps:
    """Gates the fake job waits on, released one by one from the GUI thread."""

    def __init__(self, count: int) -> None:
        self.gates = [threading.Event() for _ in range(count)]
        self.reached = [threading.Event() for _ in range(count)]

    def wait(self, index: int) -> None:
        """In the job: say that step ``index`` is reached, then wait for its release."""
        self.reached[index].set()
        assert self.gates[index].wait(_BLOCK_TIMEOUT_S)

    def release(self, index: int) -> None:
        self.gates[index].set()

    def release_all(self) -> None:
        for gate in self.gates:
            gate.set()


def _start(
    window: "MainWindow",
    job: Callable[[StageReporter, ProgressReporter], object],
    outcome: list[str],
) -> None:
    assert window._start_job(
        _JOB_KIND,
        ProgressJob(job),
        on_success=lambda _result: outcome.append("succeeded"),
        on_failure=lambda _error: outcome.append("failed"),
    )


@pytest.mark.gui
def test_the_bar_shows_a_fraction_and_is_busy_again_on_a_new_stage(
    window: "MainWindow",
) -> None:
    steps = _Steps(3)
    outcome: list[str] = []

    def job(report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(3, 10)
        steps.wait(0)
        report_stage(_STAGE)
        steps.wait(1)
        report_progress(7, 10)
        steps.wait(2)
        return None

    _start(window, job, outcome)
    try:
        assert _wait_until(lambda: _bar(window) == (0, 10, 3)), _bar(window)
        assert window.progress_bar.isVisible()

        steps.release(0)
        assert _wait_until(lambda: window._job_stage == _STAGE)
        assert _is_busy_indicator(window), _bar(window)

        steps.release(1)
        assert _wait_until(lambda: _bar(window) == (0, 10, 7)), _bar(window)
    finally:
        steps.release_all()
    assert _wait_until(lambda: not window.is_busy)
    assert outcome == ["succeeded"]
    assert _is_busy_indicator(window)
    assert not window.progress_bar.isVisible()


@pytest.mark.gui
@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_the_bar_is_busy_again_when_the_job_ends(window: "MainWindow", fails: bool) -> None:
    steps = _Steps(1)
    outcome: list[str] = []
    busy_in_handler: list[bool] = []

    def job(_report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(1, 2)
        steps.wait(0)
        if fails:
            raise OSError("disk full")
        return None

    def record(name: str) -> None:
        # The handler of the result runs before the thread's end is handled.
        busy_in_handler.append(_is_busy_indicator(window))
        outcome.append(name)

    assert window._start_job(
        _JOB_KIND,
        ProgressJob(job),
        on_success=lambda _result: record("succeeded"),
        on_failure=lambda _error: record("failed"),
    )
    try:
        assert _wait_until(lambda: _bar(window) == (0, 2, 1)), _bar(window)
    finally:
        steps.release_all()
    assert _wait_until(lambda: not window.is_busy)
    assert outcome == ["failed" if fails else "succeeded"]
    assert busy_in_handler == [True]
    assert _is_busy_indicator(window)


@pytest.mark.gui
def test_reports_that_are_no_fraction_leave_the_bar_as_it_is(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    steps = _Steps(1)
    outcome: list[str] = []

    def job(_report_stage: StageReporter, report_progress: ProgressReporter) -> object:
        report_progress(0, 0)
        report_progress(5, -1)
        report_progress(2, 5)
        report_progress(6, 5)
        report_progress(-1, 5)
        report_progress(0, _QT_INT_MAX + 1)
        steps.wait(0)
        return None

    _start(window, job, outcome)
    try:
        assert steps.reached[0].wait(_BLOCK_TIMEOUT_S)
        # Every report was emitted before the step was reached: deliver them all.
        assert _wait_until(lambda: _bar(window) == (0, 5, 2)), _bar(window)
        for _ in range(_EXTRA_EVENT_ROUNDS):
            QApplication.processEvents()
        assert _bar(window) == (0, 5, 2)

        # The window checks a report itself as well, whoever sends it.
        window._on_job_progress(9, 5)
        window._on_job_progress(1, 0)
        assert _bar(window) == (0, 5, 2)
    finally:
        steps.release_all()
    assert _wait_until(lambda: not window.is_busy)
    assert outcome == ["succeeded"]


@pytest.mark.gui
def test_a_job_without_progress_keeps_the_busy_indicator(window: "MainWindow") -> None:
    release = threading.Event()
    started = threading.Event()

    def job(report_stage: StageReporter) -> object:
        report_stage(_STAGE)
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        _JOB_KIND, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        assert _wait_until(lambda: window._job_stage == _STAGE)
        assert window.progress_bar.isVisible()
        assert _is_busy_indicator(window)
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert _is_busy_indicator(window)
