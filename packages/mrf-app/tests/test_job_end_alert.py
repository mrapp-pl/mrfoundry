"""The taskbar entry flashes when a background job ends while the window is not active.

``QApplication.alert`` is called once, with duration 0 (until the user activates the window),
when a job ends with success or failure and the main window is not the active window. It is
called before the job's result handler runs, since a failure handler shows a modal error
dialog. While the window is active, nothing is called. The offscreen platform has no active
window, so the tests patch ``isActiveWindow`` to drive both cases. Jobs cannot be cancelled
(see :mod:`mrfoundry.app.background_jobs`), so there is no cancel case.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.workflow import STAGE_HOT_SPOTS, StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_BLOCK_TIMEOUT_S = 30.0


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
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple["QWidget", int]]:
    """Record the calls of ``QApplication.alert`` instead of flashing anything."""
    from PySide6.QtWidgets import QApplication

    calls: list[tuple[QWidget, int]] = []

    def record(widget: "QWidget", duration: int) -> None:
        calls.append((widget, duration))

    monkeypatch.setattr(QApplication, "alert", record)
    return calls


def _wait_until(condition: Callable[[], bool]) -> bool:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            return False
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    return True


def _run_job(
    window: "MainWindow", alerts: list[tuple["QWidget", int]], *, fails: bool
) -> list[str]:
    """Run a hot-spot job that succeeds or fails.

    Return the handler that ran and the number of alerts recorded when it started, e.g.
    ``["failed", "alerts=1"]``.
    """
    from mrfoundry.app.main_window import JOB_HOT_SPOTS

    release = threading.Event()
    outcome: list[str] = []

    def job(_report_stage: StageReporter) -> object:
        assert release.wait(_BLOCK_TIMEOUT_S)
        if fails:
            raise OSError("disk full")
        return None

    assert window._start_job(
        JOB_HOT_SPOTS,
        job,
        on_success=lambda _result: outcome.extend(["succeeded", f"alerts={len(alerts)}"]),
        on_failure=lambda _error: outcome.extend(["failed", f"alerts={len(alerts)}"]),
        first_stage=STAGE_HOT_SPOTS,
    )
    release.set()
    assert _wait_until(lambda: not window.is_busy)
    return outcome


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_an_inactive_window_is_alerted_once_when_a_job_ends(
    window: "MainWindow",
    alerts: list[tuple["QWidget", int]],
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    outcome = _run_job(window, alerts, fails=fails)
    # The alert comes before the handler, which may show a modal error dialog.
    assert outcome == ["failed" if fails else "succeeded", "alerts=1"]
    assert alerts == [(window, 0)]


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_an_active_window_is_not_alerted(
    window: "MainWindow",
    alerts: list[tuple["QWidget", int]],
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    outcome = _run_job(window, alerts, fails=fails)
    assert outcome == ["failed" if fails else "succeeded", "alerts=0"]
    assert alerts == []


def test_no_alert_while_the_job_runs(
    window: "MainWindow",
    alerts: list[tuple["QWidget", int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.main_window import JOB_HOT_SPOTS

    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    release = threading.Event()
    started = threading.Event()

    def job(_report_stage: StageReporter) -> object:
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        JOB_HOT_SPOTS, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        assert _wait_until(lambda: window.is_busy)
        assert alerts == []
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert alerts == [(window, 0)]
