"""The child-process runner of long computations (``solver_process``), with dummy jobs.

The jobs live in ``solver_process_jobs.py``: the ``spawn`` child imports them by name.
"""

import gc
import importlib
import logging
import multiprocessing
import os
import pickle
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from multiprocessing import util
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np
import pytest

from mrfoundry.app import solver_process
from mrfoundry.app.solver_process import (
    PROCESS_NAME,
    JobCancelledError,
    JobCrashedError,
    JobFailedError,
    JobOutOfMemoryError,
    RemoteTraceback,
    SolverProcess,
    run_in_child_process,
)
from mrfoundry.core import current_folder

CANCEL_LIMIT_S = 10.0
"""The bound on how long a cancel may take to end the child (generous for a slow CI)."""


def _sigkill() -> signal.Signals:
    """``signal.SIGKILL``, which exists only on POSIX (its tests are skipped elsewhere)."""
    return signal.Signals["SIGKILL"]


# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("solver_process_jobs")


def _solver_children() -> list[multiprocessing.process.BaseProcess]:
    """The running children this module's runner started (not, say, STEP readers)."""
    return [child for child in multiprocessing.active_children() if child.name == PROCESS_NAME]


def _received_result(connection: Any) -> tuple[str, Any]:
    """The answer of a job whose result holds no arrays: its header, then one part."""
    kind, sizes = connection.recv()
    assert len(sizes) == 1
    return kind, pickle.loads(connection.recv_bytes())


def _start_thread(target: Callable[[], object]) -> threading.Event:
    """Run ``target`` in a thread; the event is set when it has ended.

    Not a timed ``Thread.join``: on Windows with Python 3.13 it can block until the thread ends
    (#2794), so a test of a thread that hangs would hang too.
    """
    ended = threading.Event()

    def run() -> None:
        try:
            target()
        finally:
            ended.set()

    threading.Thread(target=run, daemon=True).start()
    return ended


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    """Every test must leave no child process behind."""
    yield
    try:
        assert _solver_children() == []
        assert list(solver_process._live_processes) == []
    finally:
        # A failed test must not fail every later one with its leftover children.
        solver_process._end_live_processes()


def test_progress_is_delivered_in_order_and_the_result_returned() -> None:
    received: list[Any] = []

    result = run_in_child_process(jobs.count_to, (50,), on_progress=received.append)

    assert received == list(range(50))
    assert result == "counted to 50"


def test_the_child_runs_its_exit_functions_but_does_not_free_its_modules(tmp_path: Path) -> None:
    # Freeing them takes up to half a second, for which the parent would wait (#2793).
    exit_file, freed_file = tmp_path / "exit", tmp_path / "freed"
    run_in_child_process(jobs.note_how_the_process_ends, (str(exit_file), str(freed_file)))

    assert exit_file.exists()
    assert not freed_file.exists()


def test_the_child_has_the_current_folder_of_the_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert os.path.samefile(run_in_child_process(jobs.current_folder), tmp_path)
    assert os.path.samefile(os.getcwd(), tmp_path)


@pytest.fixture
def deleted_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current folder is one that was deleted (#2802)."""
    if sys.platform == "win32":
        pytest.skip("Windows does not delete the current folder of a program")
    folder = tmp_path / "started here"
    folder.mkdir()
    monkeypatch.chdir(folder)
    folder.rmdir()


def _assert_in_the_deleted_folder() -> None:
    """The program is still there, where a relative path names no file."""
    with pytest.raises(FileNotFoundError):
        os.getcwd()
    assert not current_folder._CURRENT_FOLDER_LOCK.locked()


@pytest.mark.usefixtures("deleted_folder")
def test_a_job_runs_when_the_current_folder_was_deleted() -> None:
    assert run_in_child_process(jobs.current_folder) == os.sep
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_the_program_is_back_in_the_deleted_folder_before_the_arguments_are_sent() -> None:
    # Sending large ones takes seconds, in which other threads could use a relative path.
    seen: list[bool] = []
    run_in_child_process(jobs.ignore_argument, (jobs.NotesTheFolderWhenPickled(seen),))

    assert seen == [False]


@pytest.mark.usefixtures("deleted_folder")
def test_a_failed_start_leaves_the_program_in_the_deleted_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises((AttributeError, pickle.PicklingError)):
        SolverProcess(lambda report: None)
    _assert_in_the_deleted_folder()

    def fail(*args: Any) -> None:
        raise OSError("no process")

    # Before anything is pickled.
    monkeypatch.setattr("multiprocessing.spawn.get_preparation_data", fail)
    with pytest.raises(OSError, match="no process"):
        SolverProcess(jobs.count_to, (1,))
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_no_child_is_started_when_the_program_cannot_go_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(descriptor: int) -> None:
        raise OSError("cannot go back")

    monkeypatch.setattr(os, "fchdir", fail)
    with pytest.raises(OSError, match="cannot go back"):
        SolverProcess(jobs.sleep_quietly)

    assert _solver_children() == []
    assert not current_folder._CURRENT_FOLDER_LOCK.locked()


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
        run_in_child_process(jobs.kill_self, (_sigkill(),))

    assert caught.value.exit_code == -_sigkill()


def test_cancel_ends_the_child_within_a_bounded_time() -> None:
    with SolverProcess(jobs.report_then_sleep) as process:
        started = threading.Event()
        outcome: list[BaseException] = []

        def wait_for_job() -> None:
            try:
                process.wait(lambda message: started.set())
            except BaseException as error:
                outcome.append(error)

        ended = _start_thread(wait_for_job)
        assert started.wait(CANCEL_LIMIT_S * 6)
        begin = time.monotonic()
        process.cancel()
        assert ended.wait(CANCEL_LIMIT_S)
        elapsed_s = time.monotonic() - begin

        assert elapsed_s < CANCEL_LIMIT_S
        assert not process.is_alive()
        assert len(outcome) == 1
        assert isinstance(outcome[0], JobCancelledError)


def test_cancel_from_the_progress_callback() -> None:
    def cancel(message: Any) -> None:
        process.cancel()

    with SolverProcess(jobs.report_then_sleep) as process, pytest.raises(JobCancelledError):
        process.wait(cancel)


def test_no_progress_is_delivered_after_a_cancel() -> None:
    received: list[Any] = []

    def cancel_on_first(message: Any) -> None:
        received.append(message)
        process.cancel()

    # Many messages, so some are still in the pipe when the cancel ends the child.
    with SolverProcess(jobs.count_to, (20000,)) as process, pytest.raises(JobCancelledError):
        process.wait(cancel_on_first)

    assert received == [0]


def test_no_progress_is_delivered_after_a_close_from_the_callback() -> None:
    received: list[Any] = []
    process = SolverProcess(jobs.count_to, (20000,))

    def close_on_first(message: Any) -> None:
        received.append(message)
        process.close()

    with pytest.raises(JobCancelledError):
        process.wait(close_on_first)

    assert received == [0]


@pytest.mark.parametrize("stop", ["cancel", "close"])
def test_no_progress_is_delivered_after_a_cancel_once_the_child_has_ended(stop: str) -> None:
    received: list[Any] = []
    process = SolverProcess(jobs.count_to, (200,))

    def stop_on_first(message: Any) -> None:
        received.append(message)
        deadline = time.monotonic() + CANCEL_LIMIT_S
        while process.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        getattr(process, stop)()

    # The child has sent everything and ended: the answer stays, the progress is dropped.
    assert process.wait(stop_on_first) == "counted to 200"
    process.close()

    assert received == [0]


def test_a_close_survives_a_child_reaped_by_another_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = SolverProcess(jobs.count_to, (1,))
    assert process.wait() == "counted to 1"

    def reaped_elsewhere() -> None:
        raise ValueError("Cannot close a process while it is still running")

    # What ``Process.close()`` does when another thread collected the child's exit status.
    monkeypatch.setattr(process._process, "close", reaped_elsewhere)
    process.close()

    assert list(solver_process._live_processes) == []
    monkeypatch.undo()


def test_a_runner_that_cannot_be_closed_does_not_stop_the_exit_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for _ in range(2):
        SolverProcess(jobs.sleep_quietly)
    close = SolverProcess.close
    closed: list[SolverProcess[Any]] = []

    def fail_the_first(process: SolverProcess[Any]) -> None:
        # The first, because the order of the set of runners is not known.
        closed.append(process)
        if len(closed) == 1:
            raise RuntimeError("cannot end it")
        close(process)

    monkeypatch.setattr(SolverProcess, "close", fail_the_first)
    solver_process._end_live_processes()

    assert len(closed) == 2
    broken = closed[0]
    assert _solver_children() == [broken._process]
    monkeypatch.undo()
    broken.close()


def test_cancel_after_the_job_ended_keeps_the_result() -> None:
    with SolverProcess(jobs.count_to, (2,)) as process:
        assert process.wait() == "counted to 2"
        process.cancel()
        assert not process.is_alive()


def test_a_second_wait_after_the_answer_is_refused() -> None:
    with SolverProcess(jobs.count_to, (2,)) as process:
        assert process.wait() == "counted to 2"
        with pytest.raises(RuntimeError, match="outcome was reported already"):
            process.wait()


def test_a_second_wait_after_a_crash_is_refused() -> None:
    with SolverProcess(jobs.exit_with, (3,)) as process:
        with pytest.raises(JobCrashedError):
            process.wait()
        with pytest.raises(RuntimeError, match="outcome was reported already"):
            process.wait()


def test_a_wait_may_resume_after_the_progress_callback_raised() -> None:
    def fail(message: Any) -> None:
        raise LookupError(message)

    with SolverProcess(jobs.count_to, (2,)) as process:
        with pytest.raises(LookupError):
            process.wait(fail)
        assert process.wait() == "counted to 2"


def test_a_runner_waited_on_but_not_closed_is_not_kept() -> None:
    process = SolverProcess(jobs.count_to, (1,))

    assert process.wait() == "counted to 1"

    assert list(solver_process._live_processes) == []
    process.close()


def test_a_runner_whose_child_crashed_is_not_kept() -> None:
    process = SolverProcess(jobs.exit_with, (3,))

    with pytest.raises(JobCrashedError):
        process.wait()

    assert list(solver_process._live_processes) == []
    process.close()


def _start_and_drop() -> int | None:
    process = SolverProcess(jobs.sleep_quietly)
    return process.pid


def test_a_dropped_runner_still_ends_its_child_at_exit() -> None:
    pid = _start_and_drop()
    gc.collect()

    (process,) = solver_process._live_processes
    assert process.pid == pid
    assert process.is_alive()
    solver_process._end_live_processes()
    assert not process.is_alive()
    assert list(solver_process._live_processes) == []


DROP_AN_UNCLOSED_RUNNER = """
import gc
import sys

sys.path.append(sys.argv[1])
import solver_process_jobs
from mrfoundry.app.solver_process import SolverProcess


def start_and_drop():
    SolverProcess(solver_process_jobs.sleep_quietly)


if __name__ == "__main__":
    start_and_drop()
    gc.collect()
"""


EXIT_DURING_A_JOB = """
import contextlib
import sys
import threading
import time
from pathlib import Path

sys.path.append(sys.argv[1])
import solver_process_jobs
from mrfoundry.app.solver_process import JobCancelledError, SolverProcess


def wait(process):
    # The child is ended at the exit, so wait() raises. A traceback that a daemon thread prints
    # while the interpreter shuts down can end the program with a fatal error.
    with contextlib.suppress(JobCancelledError):
        process.wait()


if __name__ == "__main__":
    process = SolverProcess(solver_process_jobs.make_temporary_files_and_sleep, (sys.argv[2],))
    threading.Thread(target=wait, args=(process,), daemon=True).start()
    while not (Path(sys.argv[2]) / "ready").exists():
        time.sleep(0.01)
"""


def test_the_interpreter_exits_with_a_dropped_unclosed_runner(tmp_path: Path) -> None:
    script = tmp_path / "drop_an_unclosed_runner.py"
    script.write_text(DROP_AN_UNCLOSED_RUNNER, encoding="utf-8")

    # Before the fix this hung until the timeout: the child of a dropped runner was joined
    # forever at exit.
    completed = subprocess.run(
        [sys.executable, str(script), _TESTS_DIRECTORY],
        timeout=60.0,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr


# The child imports this script as ``__mp_main__`` before it runs any code of mrFOUNDRY. It then
# sends itself the SIGINT that a Ctrl-C in a terminal sends to all processes of a program. The
# handler is set because a process started with SIGINT ignored (``pytest &``) hands that on.
INTERRUPT_THE_CHILD_DURING_ITS_START = """
import os
import signal
import sys
import threading

sys.path.append(sys.argv[1])
import solver_process_jobs
from mrfoundry.app.solver_process import run_in_child_process

if __name__ == "__mp_main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    os.kill(os.getpid(), signal.SIGINT)
    print("the child goes on", flush=True)


def run():
    print(run_in_child_process(solver_process_jobs.count_to, (3,)), flush=True)


if __name__ == "__main__":
    if sys.argv[2] == "main-thread":
        run()
    else:
        # Joined: Python forgets the path of a script that has ended, and the child needs it.
        thread = threading.Thread(target=run)
        thread.start()
        thread.join()
"""

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signal mask")


@posix_only
@pytest.mark.parametrize("started_in", ["main-thread", "worker-thread"])
def test_a_ctrl_c_during_its_start_does_not_reach_the_child(
    tmp_path: Path, started_in: str
) -> None:
    script = tmp_path / "interrupt_the_child.py"
    script.write_text(INTERRUPT_THE_CHILD_DURING_ITS_START, encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, str(script), _TESTS_DIRECTORY, started_in],
        timeout=60.0,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.stderr == ""
    assert completed.stdout == "the child goes on\ncounted to 3\n"
    assert completed.returncode == 0


# With the default action SIGINT ends the program at once, here by a signal to another thread right
# after the child was created, when the child still waits for the data it starts with.
END_THE_PROGRAM_DURING_A_START = """
import signal
import sys
import threading
from multiprocessing import util

sys.path.append(sys.argv[1])
import solver_process_jobs
from mrfoundry.app.solver_process import SolverProcess

spawn = util.spawnv_passfds


def spawn_then_interrupt(path, args, descriptors):
    pid = spawn(path, args, descriptors)
    if any("spawn_main" in str(arg) for arg in args):  # not the resource tracker
        signal.pthread_kill(thread.ident, signal.SIGINT)
    return pid


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    thread = threading.Thread(target=threading.Event().wait, daemon=True)
    thread.start()
    util.spawnv_passfds = spawn_then_interrupt
    SolverProcess(solver_process_jobs.sleep_quietly)
"""


@posix_only
def test_a_ctrl_c_that_ends_the_program_during_a_start_prints_nothing(tmp_path: Path) -> None:
    script = tmp_path / "end_the_program.py"
    script.write_text(END_THE_PROGRAM_DURING_A_START, encoding="utf-8")

    # Returns once the child has ended too, because it holds the output pipes open.
    completed = subprocess.run(
        [sys.executable, str(script), _TESTS_DIRECTORY],
        timeout=60.0,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.stderr == ""
    assert completed.returncode == -signal.SIGINT


# The signal arrives while the handler that notes it is replaced by the default action: too late for
# the note, too early for the default action. Calling the C function that Python had set for SIGINT
# right after the change is that moment, without the need to hit it.
INTERRUPT_AT_THE_END_OF_A_START = """
import ctypes
import signal
import sys

sys.path.append(sys.argv[1])
import solver_process_jobs
from mrfoundry.app.solver_process import SolverProcess

set_handler = signal.signal
get_action = ctypes.pythonapi.PyOS_getsig
get_action.restype = ctypes.c_void_p
get_action.argtypes = [ctypes.c_int]


def interrupt_during_the_change(signum, handler):
    action = get_action(signum)
    previous = set_handler(signum, handler)
    if handler is signal.SIG_DFL:
        ctypes.CFUNCTYPE(None, ctypes.c_int)(action)(signum)
    return previous


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal = interrupt_during_the_change
    SolverProcess(solver_process_jobs.sleep_quietly)
    print("the program goes on")
"""


@posix_only
def test_a_ctrl_c_at_the_very_end_of_a_start_is_not_lost(tmp_path: Path) -> None:
    script = tmp_path / "interrupt_at_the_end.py"
    script.write_text(INTERRUPT_AT_THE_END_OF_A_START, encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, str(script), _TESTS_DIRECTORY],
        timeout=60.0,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.stderr == ""
    assert completed.stdout == ""
    assert completed.returncode == -signal.SIGINT


@posix_only
def test_only_the_report_of_a_lost_ctrl_c_is_kept_back(monkeypatch: pytest.MonkeyPatch) -> None:
    reported: list[type[BaseException]] = []

    def report(unraisable: Any) -> None:
        reported.append(unraisable.exc_type)

    class FailsWhenDeleted:
        def __del__(self) -> None:
            raise ValueError

    set_handler = signal.signal

    def fail_during_the_change(signum: int, handler: Any) -> Any:
        FailsWhenDeleted()
        return set_handler(signum, handler)

    monkeypatch.setattr(sys, "unraisablehook", report)
    monkeypatch.setattr(signal, "signal", fail_during_the_change)

    previous = signal.getsignal(signal.SIGINT)
    try:
        assert not solver_process._restore_sigint_handler(signal.SIG_IGN)
    finally:
        set_handler(signal.SIGINT, previous)

    assert reported == [ValueError]
    assert sys.unraisablehook is report


@pytest.fixture
def default_sigint() -> Iterator[None]:
    """SIGINT raises ``KeyboardInterrupt``, also when the tests were started with it ignored."""
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, previous)


@pytest.fixture
def other_thread() -> Iterator[int]:
    """The id of a waiting thread, which does not block SIGINT."""
    end = threading.Event()
    thread = threading.Thread(target=end.wait)
    thread.start()
    assert thread.ident is not None
    yield thread.ident
    end.set()
    thread.join()


@posix_only
@pytest.mark.usefixtures("default_sigint")
@pytest.mark.parametrize("taken_by_another_thread", [False, True])
def test_a_ctrl_c_while_a_child_starts_interrupts_the_caller_and_leaves_no_child(
    monkeypatch: pytest.MonkeyPatch, other_thread: int, taken_by_another_thread: bool
) -> None:
    """The system gives the signal to any thread that does not block it."""
    if sys.platform == "win32":  # for mypy
        return
    pids: list[int] = []
    spawn = util.spawnv_passfds

    def interrupt_from_another_thread() -> None:
        noted, note = os.pipe()
        os.set_blocking(note, False)
        previous = signal.set_wakeup_fd(note)
        try:
            signal.pthread_kill(other_thread, signal.SIGINT)
            os.read(noted, 1)  # Python has the signal and runs its handler next, in this thread
        finally:
            signal.set_wakeup_fd(previous)
            os.close(noted)
            os.close(note)

    def spawn_then_interrupt(path: bytes, args: list[str], descriptors: list[int]) -> int:
        pid = spawn(path, args, descriptors)
        if any("spawn_main" in str(arg) for arg in args):  # not the resource tracker
            pids.append(pid)
            if taken_by_another_thread:
                interrupt_from_another_thread()
            else:
                signal.raise_signal(signal.SIGINT)
        return pid

    monkeypatch.setattr(util, "spawnv_passfds", spawn_then_interrupt)
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    with pytest.raises(KeyboardInterrupt):
        SolverProcess(jobs.sleep_quietly)

    assert signal.pthread_sigmask(signal.SIG_BLOCK, ()) == mask
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    assert list(solver_process._live_processes) == []
    (pid,) = pids
    with pytest.raises(ProcessLookupError):  # ended, and its exit code was fetched
        os.kill(pid, 0)


def test_close_ends_a_running_child() -> None:
    process = SolverProcess(jobs.sleep_quietly)
    assert process.is_alive()

    process.close()

    assert not process.is_alive()


def test_close_may_be_called_again() -> None:
    process = SolverProcess(jobs.count_to, (1,))
    pid = process.pid
    assert process.wait() == "counted to 1"

    process.close()
    process.close()
    process.cancel()

    assert not process.is_alive()
    assert process.pid == pid


def _open_file_descriptors() -> int:
    return len(os.listdir("/proc/self/fd"))


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc")
@pytest.mark.parametrize("wait_first", [True, False])
def test_closed_runners_release_their_file_descriptors(wait_first: bool) -> None:
    closed: list[SolverProcess[str]] = []
    # One runner first, so lazily opened descriptors (say, the resource tracker's) count in
    # the baseline.
    with SolverProcess(jobs.count_to, (1,)) as first:
        first.wait()
    before = _open_file_descriptors()

    for _ in range(10):
        process = SolverProcess(jobs.count_to, (1,))
        if wait_first:
            process.wait()
        process.close()
        closed.append(process)  # kept, so garbage collection cannot release anything

    assert _open_file_descriptors() == before


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc")
def test_a_close_while_waiting_releases_the_file_descriptors_when_the_wait_returns() -> None:
    with SolverProcess(jobs.count_to, (1,)) as first:
        first.wait()
    before = _open_file_descriptors()
    process = SolverProcess(jobs.report_then_sleep)

    with pytest.raises(JobCancelledError):
        process.wait(lambda message: process.close())

    assert _open_file_descriptors() == before


def test_close_from_another_thread_while_waiting_reports_a_cancel() -> None:
    process = SolverProcess(jobs.report_then_sleep)
    started = threading.Event()
    outcome: list[BaseException] = []

    def wait_for_job() -> None:
        try:
            process.wait(lambda message: started.set())
        except BaseException as error:
            outcome.append(error)

    ended = _start_thread(wait_for_job)
    assert started.wait(CANCEL_LIMIT_S * 6)
    process.close()

    assert ended.wait(CANCEL_LIMIT_S)
    assert len(outcome) == 1
    assert isinstance(outcome[0], JobCancelledError)
    with pytest.raises(RuntimeError, match="closed"):
        process.wait()


def test_close_from_the_progress_callback_reports_a_cancel() -> None:
    process = SolverProcess(jobs.report_then_sleep)

    with pytest.raises(JobCancelledError):
        process.wait(lambda message: process.close())

    assert not process.is_alive()


def test_a_job_may_start_a_child_process_of_its_own() -> None:
    assert run_in_child_process(jobs.run_a_nested_job) == "nested: counted to 2"


def test_cancel_tells_whether_the_job_was_cancelled() -> None:
    with SolverProcess(jobs.sleep_quietly) as process:
        assert process.cancel() is True
        with pytest.raises(JobCancelledError):
            process.wait()
        assert process.cancel() is False


def test_a_cancel_is_refused_from_the_go_ahead_on(tmp_path: Path) -> None:
    target = tmp_path / "saved.txt"
    cancelled: list[bool] = []
    received: list[Any] = []

    def cancel(message: Any) -> None:
        received.append(message)
        cancelled.append(process.cancel())

    with SolverProcess(jobs.save_slowly, (str(target), 0.2)) as process:
        assert process.wait(cancel) == "saved"

    assert cancelled == [False, False]
    assert received == ["saving", "still saving"]
    assert target.read_text(encoding="utf-8") == "complete"


def test_a_job_cancelled_before_it_gets_the_go_ahead_does_not_do_its_final_step(
    tmp_path: Path,
) -> None:
    target = tmp_path / "saved.txt"
    with SolverProcess(jobs.save_slowly, (str(target), 0.0)) as process:
        # Nobody has answered yet, so the child waits. A child that did not would be done here.
        assert process._connection.poll(CANCEL_LIMIT_S * 6)
        time.sleep(0.5)
        assert process.is_alive()
        assert process.cancel() is True
        with pytest.raises(JobCancelledError):
            process.wait()

    assert list(tmp_path.iterdir()) == []


def test_a_close_without_a_wait_does_not_let_the_job_do_its_final_step(tmp_path: Path) -> None:
    process = SolverProcess(jobs.save_slowly, (str(tmp_path / "saved.txt"), 0.0))
    assert process._connection.poll(CANCEL_LIMIT_S * 6)
    process.close()

    assert list(tmp_path.iterdir()) == []


def test_a_close_from_another_thread_lets_the_final_step_finish(tmp_path: Path) -> None:
    target = tmp_path / "saved.txt"
    process = SolverProcess(jobs.save_slowly, (str(target), 0.5))
    saving = threading.Event()
    outcome: list[str] = []
    ended = _start_thread(lambda: outcome.append(process.wait(lambda message: saving.set())))
    assert saving.wait(CANCEL_LIMIT_S * 6)
    process.close()

    assert ended.wait(CANCEL_LIMIT_S)
    assert outcome == ["saved"]
    assert target.read_text(encoding="utf-8") == "complete"


def test_an_error_in_the_callback_lets_the_final_step_finish(tmp_path: Path) -> None:
    # The result is larger than the pipe holds, so the child ends only if somebody reads it.
    target = tmp_path / "saved.txt"

    def fail(message: Any) -> None:
        raise LookupError(message)

    begin = time.monotonic()
    with (
        pytest.raises(LookupError),
        SolverProcess(jobs.save_slowly, (str(target), 0.5, 10_000_000)) as process,
    ):
        process.wait(fail)

    assert target.read_text(encoding="utf-8") == "complete"
    assert time.monotonic() - begin < solver_process._FINAL_STEP_WAIT_S


@pytest.mark.parametrize("ending", ["cancel", "close", "killed"])
def test_the_temporary_files_of_an_ended_child_are_removed(tmp_path: Path, ending: str) -> None:
    kept = tmp_path / "kept.tmp"
    kept.write_text("of another program", encoding="utf-8")
    process = SolverProcess(jobs.make_temporary_files_and_sleep, (str(tmp_path),))
    deadline = time.monotonic() + CANCEL_LIMIT_S * 6
    while not (tmp_path / "ready").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (tmp_path / "file.tmp").exists()
    assert (tmp_path / "folder" / "model.stl").exists()

    if ending == "cancel":
        process.cancel()
        with pytest.raises(JobCancelledError):
            process.wait()
    elif ending == "killed":
        assert process.pid is not None
        os.kill(process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        with pytest.raises(JobCrashedError):
            process.wait()
    else:
        process.close()

    assert sorted(path.name for path in tmp_path.iterdir()) == ["kept.tmp", "ready"]
    process.close()


def test_the_exit_of_the_program_removes_the_temporary_files_of_a_job(tmp_path: Path) -> None:
    script = tmp_path / "exit_during_a_job.py"
    script.write_text(EXIT_DURING_A_JOB, encoding="utf-8")
    folder = tmp_path / "work"
    folder.mkdir()

    completed = subprocess.run(
        [sys.executable, str(script), _TESTS_DIRECTORY, str(folder)],
        timeout=60.0,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert [path.name for path in folder.iterdir()] == ["ready"]


def test_no_go_ahead_is_given_to_a_job_that_is_being_closed() -> None:
    with SolverProcess(jobs.sleep_quietly) as process:
        process._closing = True
        process._allow_final_step()
        assert not process.final_step_allowed
        assert process.cancel() is True
        process._closing = False


def test_a_file_that_is_still_open_elsewhere_is_removed_a_little_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As on Windows, while the process that holds the file is ending.
    path = tmp_path / "file.tmp"
    path.touch()
    unlink = os.unlink
    refused: list[str] = []

    def refuse_twice(name: str) -> None:
        if len(refused) < 2:
            refused.append(name)
            raise PermissionError(13, "in use", name)
        unlink(name)

    monkeypatch.setattr(os, "unlink", refuse_twice)
    solver_process._remove_leftover(str(path))
    monkeypatch.undo()

    assert refused == [str(path)] * 2
    assert not path.exists()


def test_a_temporary_path_of_a_job_that_answered_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "result.txt"
    assert run_in_child_process(jobs.name_a_path_and_keep_it, (str(path),)) == "done"
    assert path.exists()


def test_a_large_result_keeps_its_arrays_and_their_read_only_flags() -> None:
    result = run_in_child_process(jobs.return_arrays, (3_000_000,))

    values = result["read-only"]
    # More than one chunk, so the chunks are put together in order.
    assert values.nbytes > solver_process._CHUNK_BYTES
    assert np.array_equal(values, np.arange(3_000_000, dtype=np.float64).reshape(3, 1000, 1000))
    assert not values.flags.writeable
    assert result["again"] is values
    assert result["writable"].flags.writeable
    assert result["empty"].shape == (0, 3)
    assert result["every-other"].tolist() == [0, 2, 4]


def test_a_read_only_mapping_can_be_returned() -> None:
    result = run_in_child_process(jobs.return_mapping_proxy)

    assert isinstance(result, MappingProxyType)
    assert result == {"stage": 1.5}


def test_an_exception_whose_init_takes_other_arguments_keeps_its_type_and_text() -> None:
    with pytest.raises(jobs.SizeError) as caught:
        run_in_child_process(jobs.raise_size_error, (7, 5))

    assert str(caught.value) == "7 is over the limit of 5"
    assert (caught.value.size, caught.value.limit) == (7, 5)


def test_an_exception_that_pickle_gives_another_text_keeps_its_text() -> None:
    with pytest.raises(jobs.PrefixError) as caught:
        run_in_child_process(jobs.raise_prefix_error, ("open mesh",))

    assert str(caught.value) == "cannot analyze: open mesh"


def test_an_out_of_memory_error_holds_the_error_of_the_job() -> None:
    with pytest.raises(JobOutOfMemoryError) as caught:
        run_in_child_process(jobs.run_out_of_memory, ("no room for the grid",))

    cause = caught.value.__cause__
    assert isinstance(cause, MemoryError)
    assert str(cause) == "no room for the grid"
    assert isinstance(cause.__cause__, RemoteTraceback)


def _has_ended(pid: int) -> bool:
    """Whether process ``pid`` is gone or a zombie (an orphan nobody reaps)."""
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    except (FileNotFoundError, ProcessLookupError):  # the second: it ended after the open
        return True
    return "\nState:\tZ" in status


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="needs /proc")
def test_a_child_ends_when_its_parent_dies() -> None:
    received: list[Any] = []

    with pytest.raises(JobCrashedError):
        run_in_child_process(jobs.orphan_a_child, on_progress=received.append)

    (orphan_pid,) = received
    deadline = time.monotonic() + CANCEL_LIMIT_S
    while not _has_ended(orphan_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    ended = _has_ended(orphan_pid)
    if not ended:
        os.kill(orphan_pid, _sigkill())
    assert ended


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


def test_system_exit_of_the_job_does_not_end_the_parent() -> None:
    with pytest.raises(JobFailedError, match="SystemExit: 4"):
        run_in_child_process(jobs.exit_the_process)


def test_a_message_the_parent_cannot_read_is_reported_and_the_child_ended() -> None:
    with (
        SolverProcess(jobs.report_unreadable) as process,
        pytest.raises(JobFailedError, match="this message cannot be loaded"),
    ):
        process.wait()

    assert not process.is_alive()


def test_a_memory_error_is_reported_as_out_of_memory() -> None:
    with pytest.raises(JobOutOfMemoryError):
        run_in_child_process(jobs.run_out_of_memory)


@pytest.mark.skipif(sys.platform == "win32", reason="os.nice is POSIX only")
@pytest.mark.parametrize("below_normal_priority", [True, False])
def test_the_priority_is_not_changed_outside_windows(below_normal_priority: bool) -> None:
    niceness = run_in_child_process(jobs.own_niceness, below_normal_priority=below_normal_priority)

    if sys.platform != "win32":  # narrows the platform for mypy; skipped on Windows
        assert niceness == os.nice(0)


@pytest.mark.parametrize("below_normal_priority", [True, False])
def test_the_priority_option_is_honored(
    monkeypatch: pytest.MonkeyPatch, below_normal_priority: bool
) -> None:
    lowered: list[bool] = []
    monkeypatch.setattr(solver_process, "_lower_priority", lambda: lowered.append(True))
    here, there = multiprocessing.Pipe(duplex=False)
    child_end: Any = there  # ``Any`` for mypy on Windows, as in the test of the closed parent end
    # In a thread: the job runner ignores SIGINT only in a main thread.
    ended = _start_thread(
        lambda: solver_process._run_job(
            child_end, jobs.count_to, (1,), below_normal_priority, child_end
        )
    )
    assert ended.wait(CANCEL_LIMIT_S)
    messages = [here.recv(), _received_result(here)]
    here.close()

    assert messages == [("progress", 0), ("result", "counted to 1")]
    assert lowered == ([True] if below_normal_priority else [])


def test_an_answer_for_a_parent_that_closed_its_end_is_dropped() -> None:
    here, there = multiprocessing.Pipe(duplex=False)
    here.close()
    # ``Any``: on Windows ``Pipe`` gives a ``PipeConnection``, which mypy does not accept as
    # the ``Connection`` that ``_run_job`` declares.
    child_end: Any = there
    errors: list[BaseException] = []

    def run() -> None:
        try:
            solver_process._run_job(child_end, jobs.return_unpicklable, (), False, child_end)
        except BaseException as error:
            errors.append(error)

    # In a thread: the job runner ignores SIGINT only in a main thread.
    ended = _start_thread(run)

    assert ended.wait(CANCEL_LIMIT_S)
    assert errors == []


def test_a_failed_priority_change_is_sent_to_the_parent_as_a_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> bool:
        raise OSError("SetPriorityClass failed (Windows error 5)")

    monkeypatch.setattr(solver_process, "_lower_priority", fail)
    here, there = multiprocessing.Pipe(duplex=False)
    child_end: Any = there  # ``Any`` for mypy on Windows, as in the test of the closed parent end
    # In a thread: the job runner ignores SIGINT only in a main thread.
    ended = _start_thread(
        lambda: solver_process._run_job(child_end, jobs.count_to, (0,), True, child_end)
    )
    assert ended.wait(CANCEL_LIMIT_S)
    messages = [here.recv(), _received_result(here)]
    here.close()

    assert messages == [
        (
            "warning",
            "could not lower the priority of the solver process: "
            "SetPriorityClass failed (Windows error 5)",
        ),
        ("result", "counted to 0"),
    ]


def test_a_warning_of_the_child_is_logged_by_the_parent(
    caplog: pytest.LogCaptureFixture,
) -> None:
    received: list[Any] = []

    with caplog.at_level(logging.WARNING, logger=solver_process.__name__):
        result = run_in_child_process(jobs.warn_then_count_to, (2,), on_progress=received.append)

    assert result == "counted to 2"
    assert received == [0, 1]
    assert "the test job's warning" in caplog.text


def test_windows_out_of_memory_exit_code_is_reported_as_out_of_memory() -> None:
    error = solver_process._error_for_exit(0xC0000017, cancelled=False, platform="win32")

    assert isinstance(error, JobOutOfMemoryError)


def test_windows_crash_codes_are_shown_in_hexadecimal() -> None:
    error = solver_process._error_for_exit(0xC0000005, cancelled=False, platform="win32")

    assert isinstance(error, JobCrashedError)
    assert error.exit_code == 0xC0000005
    assert "exit code 0xC0000005" in str(error)


def test_a_cancel_wins_over_the_exit_code() -> None:
    error = solver_process._error_for_exit(-9, cancelled=True, platform="linux")

    assert isinstance(error, JobCancelledError)


class FakeKernel32:
    def __init__(self) -> None:
        self.calls: list[tuple[object, int]] = []

    def GetCurrentProcess(self) -> object:
        return "this process"

    def SetPriorityClass(self, process: object, priority_class: int) -> int:
        self.calls.append((process, priority_class))
        return self.succeeds

    succeeds = 1


def test_windows_gets_below_normal_priority() -> None:
    kernel32 = FakeKernel32()

    assert solver_process._lower_priority("win32", kernel32)
    assert kernel32.calls == [("this process", 0x00004000)]


def test_other_platforms_keep_their_priority() -> None:
    kernel32 = FakeKernel32()

    assert not solver_process._lower_priority("linux", kernel32)
    assert kernel32.calls == []


def test_a_failed_priority_change_raises_with_the_windows_error() -> None:
    kernel32 = FakeKernel32()
    kernel32.succeeds = 0

    with pytest.raises(OSError, match="Windows error 5"):
        solver_process._lower_priority("win32", kernel32, lambda: 5)
