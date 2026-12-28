"""``JobWorker`` cancels a job in a child process and reports the cancel with its own signal.

The jobs are the small ones of ``solver_process_jobs.py``; ``test_child_jobs.py`` cancels the real
ones. The signals are received in the worker thread, so no event loop is needed.
"""

import importlib
import multiprocessing
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import child_jobs, solver_process
from mrfoundry.app.background_jobs import Job, JobWorker, ProgressJob
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.solver_process import PROCESS_NAME, JobCancelledError

# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("solver_process_jobs")

WAIT_LIMIT_S = 60.0
"""The bound on a wait for a worker or its child process (generous for a slow CI)."""
RACES = 300
"""How often the race of a cancel with the end of a job is run (a test size)."""


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    """Every test must leave no child process behind."""
    yield
    try:
        assert [c for c in multiprocessing.active_children() if c.name == PROCESS_NAME] == []
    finally:
        solver_process._end_live_processes()


def _unchanged(result: Any) -> Any:
    return result


def _child_job(
    job: Callable[..., Any], *args: Any, finish: Callable[[Any], Any] = _unchanged
) -> ChildJob[Any]:
    return ChildJob(job, args, finish)


class _Watched:
    """A worker and the signals it sends."""

    def __init__(
        self, job: Job | ProgressJob, on_stage: Callable[[JobWorker, Any], object] | None = None
    ) -> None:
        from PySide6.QtCore import Qt

        self.worker = JobWorker(job)
        self.outcomes: list[Any] = []
        self.stage_seen = threading.Event()
        direct = Qt.ConnectionType.DirectConnection  # received in the worker thread

        def stage_changed(stage: str) -> None:
            if on_stage is not None:
                on_stage(self.worker, stage)
            self.stage_seen.set()

        self.worker.stage_changed.connect(stage_changed, direct)
        self.worker.succeeded.connect(lambda r: self.outcomes.append(("succeeded", r)), direct)
        self.worker.failed.connect(lambda e: self.outcomes.append(("failed", type(e))), direct)
        self.worker.canceled.connect(lambda: self.outcomes.append("canceled"), direct)

    def finish(self) -> list[Any]:
        assert self.worker.wait(int(WAIT_LIMIT_S * 1000))
        return self.outcomes


def test_a_running_child_job_is_canceled_and_says_so_once() -> None:
    watched = _Watched(_child_job(jobs.report_then_sleep))
    watched.worker.start()
    assert watched.stage_seen.wait(WAIT_LIMIT_S)

    assert watched.worker.cancel() is True
    assert watched.worker.cancel() is True
    assert watched.finish() == ["canceled"]
    assert watched.worker.cancel() is True  # it stays canceled
    assert watched.outcomes == ["canceled"]


def test_a_cancel_right_after_the_start_is_not_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    entered, go_on = threading.Event(), threading.Event()
    run = JobWorker.run

    def run_later(self: JobWorker) -> None:
        entered.set()
        assert go_on.wait(WAIT_LIMIT_S)
        run(self)

    monkeypatch.setattr(JobWorker, "run", run_later)
    watched = _Watched(_child_job(jobs.sleep_quietly))
    watched.worker.start()
    try:
        assert entered.wait(WAIT_LIMIT_S)
        assert watched.worker.cancel() is True
    finally:
        go_on.set()
    assert watched.finish() == ["canceled"]


def test_a_cancel_before_the_start_and_after_the_end_is_refused() -> None:
    watched = _Watched(_child_job(jobs.count_to, 0))

    assert watched.worker.cancel() is False
    watched.worker.start()
    assert watched.finish() == [("succeeded", "counted to 0")]
    assert watched.worker.cancel() is False
    assert watched.outcomes == [("succeeded", "counted to 0")]


def test_a_cancel_after_a_failure_is_refused() -> None:
    watched = _Watched(_child_job(jobs.raise_value_error, "bad mesh"))
    watched.worker.start()

    assert watched.finish() == [("failed", ValueError)]
    assert watched.worker.cancel() is False


@pytest.mark.parametrize("with_progress", [False, True])
def test_a_job_in_the_thread_cannot_be_canceled(with_progress: bool) -> None:
    canceled: list[bool] = []

    def job(report_stage: Callable[[str], None], *_report_progress: Any) -> str:
        report_stage("running")
        return "done"

    watched = _Watched(
        ProgressJob(job) if with_progress else job,
        lambda worker, _stage: canceled.append(worker.cancel()),
    )
    watched.worker.start()

    assert watched.finish() == [("succeeded", "done")]
    assert canceled == [False]
    assert watched.worker.stored is None


def test_a_cancel_while_the_job_stores_its_result_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "result"
    canceled: list[bool] = []
    watched = _Watched(
        _child_job(jobs.save_slowly, str(target), 0.2),
        lambda worker, _stage: canceled.append(worker.cancel()),
    )
    watched.worker.start()

    assert watched.finish() == [("succeeded", "saved")]
    assert canceled == [False, False]
    assert target.read_text(encoding="utf-8") == "complete"
    assert watched.worker.stored is True


def _fail_to_read_back(_result: Any) -> None:
    raise OSError("cannot read the project back")


@pytest.mark.parametrize("after_the_save", [True, False])
def test_the_worker_tells_after_an_error_whether_the_result_was_stored(
    tmp_path: Path, after_the_save: bool
) -> None:
    target = tmp_path / "result" if after_the_save else tmp_path / "no folder" / "result"
    watched = _Watched(_child_job(jobs.save_slowly, str(target), 0.0, finish=_fail_to_read_back))
    stored: list[bool | None] = []
    watched.worker.failed.connect(lambda _error: stored.append(watched.worker.stored))
    watched.worker.run()  # in this thread

    assert [name for name, _ in watched.outcomes] == ["failed"]
    assert stored == [after_the_save]
    assert target.exists() is after_the_save


def test_a_cancel_while_the_result_is_made_is_refused() -> None:
    canceled: list[bool] = []

    def finish(result: Any) -> Any:
        canceled.append(watched.worker.cancel())
        return result

    watched = _Watched(_child_job(jobs.count_to, 0, finish=finish))
    watched.worker.start()

    assert watched.finish() == [("succeeded", "counted to 0")]
    assert canceled == [False]


class _EndingProcess:
    """Stands for a child whose answer arrives at the moment of a cancel.

    As with a real one, a cancel can end it just before the answer or come too late for it.
    """

    final_step_allowed = False

    def __init__(self, job: Callable[[], Any], _args: tuple[Any, ...]) -> None:
        self._answer = job
        self._lock = threading.Lock()
        self._ended = False
        self._canceled = False

    def __enter__(self) -> "_EndingProcess":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        pass

    def cancel(self) -> bool:
        with self._lock:
            if self._ended:
                return False
            self._canceled = True
            return True

    def wait(self, report_stage: Callable[[str], None]) -> Any:
        report_stage("ending")
        with self._lock:
            self._ended = True
            if self._canceled:
                raise JobCancelledError("the computation was cancelled")
        return self._answer()


@pytest.mark.parametrize("fails", [False, True])
def test_a_cancel_at_the_end_of_the_job_gives_one_outcome(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    monkeypatch.setattr(child_jobs, "SolverProcess", _EndingProcess)

    def answer() -> str:
        if fails:
            raise ValueError("bad mesh")
        return "done"

    together = threading.Barrier(2, timeout=WAIT_LIMIT_S)
    for _ in range(RACES):
        watched = _Watched(_child_job(answer), lambda _worker, _stage: together.wait())
        watched.worker.start()
        together.wait()
        canceled = watched.worker.cancel()

        other = ("failed", ValueError) if fails else ("succeeded", "done")
        assert watched.finish() == ["canceled" if canceled else other]


@pytest.mark.parametrize("answer", ["a result", "an error"])
def test_a_cancel_just_after_the_answer_wins(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    """The child ended with an answer, but the cancel ended the job before it was passed on."""

    class AnsweredProcess(_EndingProcess):
        def wait(self, report_stage: Callable[[str], None]) -> Any:
            assert watched.worker.cancel() is True
            if answer == "an error":
                raise ValueError(answer)
            return answer

    monkeypatch.setattr(child_jobs, "SolverProcess", AnsweredProcess)
    watched = _Watched(_child_job(jobs.count_to))
    watched.worker.start()

    assert watched.finish() == ["canceled"]
