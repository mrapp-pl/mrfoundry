"""The ``dispose_window`` teardown does not delete a window whose background job still runs.

``MainWindow`` refuses to close while a job runs, and the job's ``JobWorker`` thread has no
parent, so deleting the window under it would leave a live thread whose signals are
connected to a deleted window (#1623). ``dispose_window`` waits for the job instead; when
the job still runs after the wait limit, it fails the test with a message naming the job and
leaves the window alive. The jobs here block on an event that the test releases.
"""

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.workflow import StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_BLOCK_TIMEOUT_S = 30.0
_SHORT_JOB_WAIT_S = 0.2
"""The wait limit of ``dispose_window`` in the test whose job never ends in time."""
_RELEASE_DELAY_MS = 50
"""When the job is released after ``dispose_window`` has started waiting (a test value)."""

DisposeWindow = Callable[["QApplication", "MainWindow"], None]


@pytest.fixture
def window(
    qapp: "QApplication", tmp_path: Path, dispose_window: DisposeWindow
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
def release() -> Iterator[threading.Event]:
    """The event the blocking job waits for; set at teardown so no thread outlives the test."""
    event = threading.Event()
    yield event
    event.set()


def _start_blocking_job(
    window: "MainWindow", release: threading.Event, outcome: list[str]
) -> object:
    """Start an analysis job that blocks until ``release`` is set; return its worker thread."""
    from mrfoundry.app.main_window import JOB_ANALYSIS

    def job(_report_stage: StageReporter) -> object:
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    assert window._start_job(
        JOB_ANALYSIS,
        job,
        on_success=lambda _result: outcome.append("succeeded"),
        on_failure=lambda error: outcome.append(f"failed: {error}"),
    )
    assert window.is_busy
    return window._worker


def test_a_window_whose_job_still_runs_is_not_deleted(
    qapp: "QApplication",
    window: "MainWindow",
    release: threading.Event,
    dispose_window: DisposeWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QThread
    from shiboken6 import isValid

    outcome: list[str] = []
    worker = _start_blocking_job(window, release, outcome)
    assert isinstance(worker, QThread)
    # Shorten the wait limit of the fixture function (it lives in the root conftest.py).
    monkeypatch.setitem(dispose_window.__globals__, "_DISPOSE_JOB_WAIT_S", _SHORT_JOB_WAIT_S)

    try:
        with pytest.raises(pytest.fail.Exception, match=r"background job 'analysis' still runs"):
            dispose_window(qapp, window)

        assert isValid(window), "the window was deleted while its job runs"
        assert window.is_busy
        assert worker.isRunning()
    finally:
        release.set()
        assert worker.wait(int(_BLOCK_TIMEOUT_S * 1000))

    monkeypatch.undo()
    dispose_window(qapp, window)
    assert not isValid(window), "the window was not deleted after its job ended"
    assert outcome == ["succeeded"]


def test_a_job_that_ends_during_the_wait_is_waited_for(
    qapp: "QApplication",
    window: "MainWindow",
    release: threading.Event,
    dispose_window: DisposeWindow,
) -> None:
    from PySide6.QtCore import QTimer
    from shiboken6 import isValid

    outcome: list[str] = []
    _start_blocking_job(window, release, outcome)
    # Fires from the event loop that dispose_window runs while it waits.
    QTimer.singleShot(_RELEASE_DELAY_MS, release.set)

    dispose_window(qapp, window)

    assert not isValid(window), "the window was not deleted after its job ended"
    # The window finished the job (its handler ran) before it was deleted.
    assert outcome == ["succeeded"]


def test_a_job_started_by_closing_is_waited_for(
    qapp: "QApplication",
    window: "MainWindow",
    release: threading.Event,
    dispose_window: DisposeWindow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Closing with unsaved changes saves them in a job and refuses the close meanwhile."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox
    from shiboken6 import isValid

    outcome: list[str] = []

    def save(**_kwargs: object) -> None:
        _start_blocking_job(window, release, outcome)
        window._modified = False
        QTimer.singleShot(_RELEASE_DELAY_MS, release.set)

    monkeypatch.setattr(window, "_modified", True)
    monkeypatch.setattr(window, "_project_path", tmp_path / "project.mrf")
    monkeypatch.setattr(window, "_ask_save_changes", lambda _path: QMessageBox.StandardButton.Save)
    monkeypatch.setattr(window, "save_current_project", save)

    dispose_window(qapp, window)

    assert outcome == ["succeeded"], "the window was deleted while its save job ran"
    assert not isValid(window)
