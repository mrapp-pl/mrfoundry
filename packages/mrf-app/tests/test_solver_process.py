"""The child-process runner of long computations (``solver_process``), with dummy jobs.

The jobs live in ``solver_process_jobs.py``: the ``spawn`` child imports them by name.
"""

import importlib
import multiprocessing
import os
import signal
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import solver_process
from mrfoundry.app.solver_process import (
    JobCancelledError,
    JobCrashedError,
    JobFailedError,
    JobOutOfMemoryError,
    RemoteTraceback,
    SolverProcess,
    run_in_child_process,
)

CANCEL_LIMIT_S = 10.0
"""The bound on how long a cancel may take to end the child (generous for a slow CI)."""


# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("solver_process_jobs")


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    """Every test must leave no child process behind."""
    yield
    assert multiprocessing.active_children() == []


def test_progress_is_delivered_in_order_and_the_result_returned() -> None:
    received: list[Any] = []

    result = run_in_child_process(jobs.count_to, (50,), on_progress=received.append)

    assert received == list(range(50))
    assert result == "counted to 50"


def test_progress_may_be_ignored() -> None:
    assert run_in_child_process(jobs.count_to, (3,)) == "counted to 3"


def test_a_crash_is_reported_with_the_exit_code() -> None:
    received: list[Any] = []

    with pytest.raises(JobCrashedError, match=r"exit code 3\b") as caught:
        run_in_child_process(jobs.exit_with, (3,), on_progress=received.append)

    assert caught.value.exit_code == 3
    assert received == ["about to exit"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_segmentation_fault_is_reported_as_a_crash() -> None:
    with pytest.raises(JobCrashedError, match="SIGSEGV") as caught:
        run_in_child_process(jobs.kill_self, (signal.SIGSEGV,))

    assert caught.value.exit_code == -signal.SIGSEGV


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_kill_from_outside_is_a_crash_that_mentions_the_out_of_memory_killer() -> None:
    with pytest.raises(JobCrashedError, match="out-of-memory killer") as caught:
        run_in_child_process(jobs.kill_self, (signal.SIGKILL,))

    assert caught.value.exit_code == -signal.SIGKILL


def test_cancel_ends_the_child_within_a_bounded_time() -> None:
    with SolverProcess(jobs.report_then_sleep) as process:
        started = threading.Event()
        outcome: list[BaseException] = []

        def wait_for_job() -> None:
            try:
                process.wait(lambda message: started.set())
            except BaseException as error:
                outcome.append(error)

        waiter = threading.Thread(target=wait_for_job)
        waiter.start()
        assert started.wait(CANCEL_LIMIT_S * 6)
        begin = time.monotonic()
        process.cancel()
        waiter.join(CANCEL_LIMIT_S)
        elapsed_s = time.monotonic() - begin

        assert not waiter.is_alive()
        assert elapsed_s < CANCEL_LIMIT_S
        assert not process.is_alive()
        assert len(outcome) == 1
        assert isinstance(outcome[0], JobCancelledError)


def test_cancel_from_the_progress_callback() -> None:
    with SolverProcess(jobs.report_then_sleep) as process, pytest.raises(JobCancelledError):
        process.wait(lambda message: process.cancel())


def test_cancel_after_the_job_ended_keeps_the_result() -> None:
    with SolverProcess(jobs.count_to, (2,)) as process:
        assert process.wait() == "counted to 2"
        process.cancel()
        assert not process.is_alive()


def test_close_ends_a_running_child() -> None:
    process = SolverProcess(jobs.report_then_sleep)
    process.close()

    assert not process.is_alive()


def test_an_exception_in_the_job_is_raised_with_its_message_and_traceback() -> None:
    with pytest.raises(ValueError, match="the gate is too small") as caught:
        run_in_child_process(jobs.raise_value_error, ("the gate is too small",))

    cause = caught.value.__cause__
    assert isinstance(cause, RemoteTraceback)
    assert "raise_value_error" in str(cause)
    assert "ValueError: the gate is too small" in str(cause)


def test_an_unpicklable_exception_is_reported_by_type_and_message() -> None:
    with pytest.raises(JobFailedError, match="UnpicklableError: bad mesh"):
        run_in_child_process(jobs.raise_unpicklable_error)


def test_an_unpicklable_result_is_reported() -> None:
    with pytest.raises(JobFailedError, match="could not be sent"):
        run_in_child_process(jobs.return_unpicklable)


def test_a_memory_error_is_reported_as_out_of_memory() -> None:
    with pytest.raises(JobOutOfMemoryError):
        run_in_child_process(jobs.run_out_of_memory)


@pytest.mark.skipif(sys.platform == "win32", reason="os.nice is POSIX only")
@pytest.mark.parametrize("below_normal_priority", [True, False])
def test_the_priority_is_not_changed_outside_windows(below_normal_priority: bool) -> None:
    niceness = run_in_child_process(jobs.own_niceness, below_normal_priority=below_normal_priority)

    assert niceness == os.nice(0)


class FakeKernel32:
    def __init__(self) -> None:
        self.calls: list[tuple[object, int]] = []

    def GetCurrentProcess(self) -> object:
        return "this process"

    def SetPriorityClass(self, process: object, priority_class: int) -> int:
        self.calls.append((process, priority_class))
        return 1


def test_windows_gets_below_normal_priority() -> None:
    kernel32 = FakeKernel32()

    assert solver_process._lower_priority("win32", kernel32)
    assert kernel32.calls == [("this process", 0x00004000)]


def test_other_platforms_keep_their_priority() -> None:
    kernel32 = FakeKernel32()

    assert not solver_process._lower_priority("linux", kernel32)
    assert kernel32.calls == []
