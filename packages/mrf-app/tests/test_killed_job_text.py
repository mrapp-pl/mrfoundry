"""The text of the window when the child process of a job is killed or crashes (#2777).

The jobs run in their real child process, which the tests kill from outside, as the system does
when the memory runs out.
"""

import os
import signal
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import child_jobs
from mrfoundry.app.solver_process import JobCrashedError, SolverProcess
from mrfoundry.workflow import STAGE_RESULTS_FILE

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SPACING_MM = 5.0
_REASON = {
    "en": "The computation process stopped unexpectedly. A lack of memory is a possible cause. "
    "If so, a coarser resolution or closing other programs can help.",
    "pl": "Proces obliczeń zakończył się nieoczekiwanie. Możliwą przyczyną jest brak pamięci. "
    "W takim przypadku może pomóc mniejsza rozdzielczość lub zamknięcie innych programów.",
}
_INTRODUCTION = {
    ("analysis", "en"): "The distance field could not be computed:",
    ("analysis", "pl"): "Nie udało się obliczyć pola odległości:",
    ("hot_spots", "en"): "The hot spots could not be found:",
    ("hot_spots", "pl"): "Nie udało się znaleźć gorących węzłów:",
    ("convergence", "en"): "The convergence of the hot spots could not be checked:",
    ("convergence", "pl"): "Nie udało się sprawdzić zbieżności gorących węzłów:",
}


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


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The text and the details of every message box; none of them waits for a click."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.text(), box.detailedText()))
    )
    return shown


def _wait_until(condition: Callable[[], bool]) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while not condition():
        assert time.monotonic() < deadline, "the background job did not get there in time"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _finish_job(window: "MainWindow") -> None:
    _wait_until(lambda: not window.is_busy)


def _analyze(window: "MainWindow") -> bool:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    return window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))


def _kill_next_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the next child process be killed right after its start, long before it can answer.

    The thread that started the child kills it, so a slow main thread cannot make the kill late.
    """
    original = SolverProcess.wait

    def kill_and_wait(process: SolverProcess[Any], *args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(SolverProcess, "wait", original)
        assert process.pid is not None
        os.kill(process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        return original(process, *args, **kwargs)

    monkeypatch.setattr(SolverProcess, "wait", kill_and_wait)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_box_of_a_killed_job_names_a_lack_of_memory_as_a_possible_cause(
    window: "MainWindow",
    boxes: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    window.set_language(language)
    steps: dict[str, Callable[[], bool]] = {
        "analysis": lambda: _analyze(window),
        "hot_spots": window.find_hot_spots,
        "convergence": window.check_hot_spot_convergence,
    }
    for name, start in steps.items():
        boxes.clear()
        _kill_next_child(monkeypatch)
        assert start()
        _finish_job(window)

        [(text, details)] = boxes
        assert text == f"{_INTRODUCTION[name, language]}\n{_REASON[language]}"
        assert details.startswith("JobCrashedError: the computation stopped unexpectedly")
        if sys.platform != "win32":
            assert "SIGKILL" in details

        assert start()  # the same step works right after it; the next one needs its result
        _finish_job(window)
        assert len(boxes) == 1


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "en",
            "The analysis finished, but the program failed while it stored the result in the "
            "project box.mrcast:\n{reason}\n"
            "Open the project again to see whether the result was stored.",
        ),
        (
            "pl",
            "Analiza się zakończyła, ale podczas zapisywania wyniku w projekcie box.mrcast "
            "wystąpił błąd programu:\n{reason}\n"
            "Otwórz projekt ponownie, aby sprawdzić, czy wynik został zapisany.",
        ),
    ],
)
def test_the_box_of_a_crash_during_the_save_gives_the_same_reason(
    window: "MainWindow",
    boxes: list[tuple[str, str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    expected: str,
) -> None:
    model = tmp_path / "box.stl"
    trimesh.creation.box(extents=(60.0, 40.0, 30.0)).export(model, file_type="stl")
    assert window.create_project(model, "mm", tmp_path / "box.mrcast")
    _finish_job(window)
    window.set_language(language)

    def crash(*_args: object, report_stage: Callable[[str], None], **_kwargs: object) -> None:
        report_stage(STAGE_RESULTS_FILE)
        raise JobCrashedError("the computation stopped unexpectedly (exit code -11)", -11)

    monkeypatch.setattr(child_jobs, "run_distance_analysis", crash)
    assert _analyze(window)
    _finish_job(window)

    assert [text for text, _details in boxes] == [expected.format(reason=_REASON[language])]
