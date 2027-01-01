"""The status bar progress bar tells a screen reader what it is and which job runs.

Its accessible name is translated and follows a language switch. While a background job runs,
its tool tip and accessible description are the job's message (the status bar text without
the elapsed time): they follow a new stage and are empty again once the job has ended.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.workflow import STAGE_HOT_SPOTS, STAGE_ZONE_MODULI, StageReporter

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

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
    created.set_language("en")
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


def _texts(window: "MainWindow") -> tuple[str, str]:
    """The progress bar's ``(tool tip, accessible description)``."""
    bar = window.progress_bar
    return bar.toolTip(), bar.accessibleDescription()


def test_the_accessible_name_follows_the_language(window: "MainWindow") -> None:
    assert window.progress_bar.accessibleName() == "Job progress"
    window.set_language("pl")
    assert window.progress_bar.accessibleName() == "Postęp zadania"
    window.set_language("en")
    assert window.progress_bar.accessibleName() == "Job progress"


def test_no_job_means_no_tool_tip(window: "MainWindow") -> None:
    assert _texts(window) == ("", "")


@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_the_tool_tip_is_the_job_message_while_it_runs(window: "MainWindow", fails: bool) -> None:
    from mrfoundry.app.main_window import JOB_HOT_SPOTS

    gates = [threading.Event() for _ in range(2)]
    reached = [threading.Event() for _ in range(2)]
    outcome: list[str] = []

    def job(report_stage: StageReporter) -> object:
        reached[0].set()
        assert gates[0].wait(_BLOCK_TIMEOUT_S)
        report_stage(STAGE_ZONE_MODULI)
        reached[1].set()
        assert gates[1].wait(_BLOCK_TIMEOUT_S)
        if fails:
            raise OSError("disk full")
        return None

    first = window.stage_text(STAGE_HOT_SPOTS)
    second = window.stage_text(STAGE_ZONE_MODULI)
    assert first != second
    assert window._start_job(
        JOB_HOT_SPOTS,
        job,
        on_success=lambda _result: outcome.append("succeeded"),
        on_failure=lambda _error: outcome.append("failed"),
        first_stage=STAGE_HOT_SPOTS,
    )
    try:
        assert reached[0].wait(_BLOCK_TIMEOUT_S)
        assert _texts(window) == (first, first)
        # The status bar shows the same message, followed by the elapsed time.
        assert window.statusBar().currentMessage().startswith(first)

        # A language switch while the job runs translates the message as well.
        window.set_language("pl")
        polish = window.stage_text(STAGE_HOT_SPOTS)
        assert polish != first
        assert _texts(window) == (polish, polish)
        window.set_language("en")
        assert _texts(window) == (first, first)

        gates[0].set()
        assert _wait_until(lambda: window._job_stage == STAGE_ZONE_MODULI)
        assert _texts(window) == (second, second)
    finally:
        for gate in gates:
            gate.set()
    assert _wait_until(lambda: not window.is_busy)
    assert outcome == ["failed" if fails else "succeeded"]
    assert _texts(window) == ("", "")


def test_a_job_without_stages_shows_its_kind_message(window: "MainWindow") -> None:
    from mrfoundry.app.main_window import JOB_SAVE_PROJECT

    release = threading.Event()
    started = threading.Event()

    def job(_report_stage: StageReporter) -> object:
        started.set()
        assert release.wait(_BLOCK_TIMEOUT_S)
        return None

    message = window.job_text(JOB_SAVE_PROJECT)
    assert window._start_job(
        JOB_SAVE_PROJECT, job, on_success=lambda _result: None, on_failure=lambda _error: None
    )
    try:
        assert started.wait(_BLOCK_TIMEOUT_S)
        assert _texts(window) == (message, message)
    finally:
        release.set()
    assert _wait_until(lambda: not window.is_busy)
    assert _texts(window) == ("", "")
