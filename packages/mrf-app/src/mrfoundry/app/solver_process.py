"""Run a long computation in a child process with progress messages and cancel.

A computation that runs in a thread of the app (``background_jobs.JobWorker``) takes the
whole window down when it crashes, runs out of memory or loses its GPU, and it cannot be
stopped. :class:`SolverProcess` runs a job function in a separate process instead, the way
:mod:`mrfoundry.cad.step_read_process` reads STEP files: the child is started with
:mod:`multiprocessing` (``spawn``), sends its progress messages and its answer over a pipe,
and the parent waits on both the pipe and the process sentinel, so a crash is seen at once
on every platform. Cancelling ends the child process.

A job is a picklable function, defined at module level, with the signature
``job(report, *args) -> result``. ``report(message)`` sends one picklable progress
message to the parent; the messages arrive in the order they were sent. The result must be
picklable too; for a large result, write a file and return its path.

The child is started with ``spawn`` on every platform: it is the only start method on
Windows, and forking a process that runs threads (the Qt app) is unsafe. A script that
starts a job at module level must therefore guard its main code with
``if __name__ == "__main__":``, and a frozen program must call
:func:`multiprocessing.freeze_support` first (the PyInstaller entry scripts in
``installer/`` do).

Not wired into the window yet.
"""

from __future__ import annotations

import atexit
import contextlib
import logging
import multiprocessing
import os
import pickle
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from multiprocessing.connection import Connection, wait
from typing import Any, Final, Literal

__all__ = [
    "PROCESS_NAME",
    "JobCancelledError",
    "JobCrashedError",
    "JobFailedError",
    "JobOutOfMemoryError",
    "ProgressReport",
    "RemoteTraceback",
    "SolverProcess",
    "SolverProcessError",
    "run_in_child_process",
]

ProgressReport = Callable[[Any], None]
"""The ``report`` callable a job gets: sends one progress message to the parent."""

_log = logging.getLogger(__name__)

_SPAWN_CONTEXT = multiprocessing.get_context("spawn")

PROCESS_NAME: Final = "mrfoundry-solver"
"""The :attr:`multiprocessing.Process.name` of every child this module starts."""

_ORPHAN_EXIT_CODE: Final = 1
"""The exit code of a child that ended because its parent process died."""

_EXIT_WAIT_S: Final = 5.0
"""How long the parent waits for the child to end on its own after it sent its answer."""

_WINDOWS_BELOW_NORMAL_PRIORITY_CLASS: Final = 0x00004000
"""``BELOW_NORMAL_PRIORITY_CLASS`` of the Win32 ``SetPriorityClass`` function."""

_WINDOWS_STATUS_NO_MEMORY: Final = 0xC0000017
"""``STATUS_NO_MEMORY`` (``ntstatus.h``): the exit code of a process that ran out of memory."""

_WINDOWS_EXIT_CODE_MASK: Final = 0xFFFFFFFF
"""Windows exit codes are unsigned 32-bit values; Python may show them as negative."""

_WINDOWS_LARGEST_PLAIN_EXIT_CODE: Final = 0xFFFF
"""Exit codes above this are NTSTATUS values of a crash, not a program's own exit code."""

_KIND_PROGRESS: Final = "progress"
_KIND_RESULT: Final = "result"
_KIND_ERROR: Final = "error"
_KIND_OUT_OF_MEMORY: Final = "out-of-memory"
_KIND_WARNING: Final = "warning"

_Kind = Literal["progress", "result", "error", "out-of-memory", "warning"]


class SolverProcessError(Exception):
    """The job in the child process gave no result: the base of this module's errors."""


class JobCrashedError(SolverProcessError):
    """The child process ended without an answer (a crash, or killed from outside).

    Attributes:
        exit_code: the exit code of the child; on POSIX a negative number is the signal
            that ended it. ``None`` if it is unknown.
    """

    def __init__(self, message: str, exit_code: int | None) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class JobCancelledError(SolverProcessError):
    """The job was cancelled: :meth:`SolverProcess.cancel` ended the child process."""


class JobOutOfMemoryError(SolverProcessError):
    """The child process ran out of memory.

    Detected when the job raised :class:`MemoryError` or, on Windows, when the child ended
    with ``STATUS_NO_MEMORY``. A process the Linux out-of-memory killer ends is reported as a
    :class:`JobCrashedError` (signal 9): it cannot be told apart from another ``SIGKILL``.
    """


class JobFailedError(SolverProcessError):
    """Stands for an exception of the job that could not be sent to the parent as it was.

    The message holds the type name and text of the original exception.
    """


class RemoteTraceback(Exception):
    """The traceback of a job's exception in the child, set as that exception's ``__cause__``."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text

    def __str__(self) -> str:
        return self.text


def _picklable(error: BaseException) -> BaseException:
    """``error`` if it survives pickling, else a :class:`JobFailedError` with its type and text.

    The same fallback as in :func:`mrfoundry.cad.step_read_process._picklable`, with an error of
    this module.
    """
    try:
        pickle.loads(pickle.dumps(error))
    except Exception:
        return JobFailedError(f"{type(error).__name__}: {error}")
    return error


def _lower_priority(
    platform: str = sys.platform,
    kernel32: Any = None,
    get_last_error: Callable[[], int] | None = None,
) -> bool:
    """Run this process at below-normal priority on Windows; return whether it was changed.

    Elsewhere nothing is changed. ``platform``, ``kernel32`` and ``get_last_error`` are for
    tests.

    Raises:
        OSError: the Windows call failed; the message holds the Windows error code.
    """
    if platform != "win32":
        return False
    if kernel32 is None:
        if sys.platform != "win32":  # a test passed ``platform`` without ``kernel32``
            return False
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # Declared, so the pseudo-handle (-1) is not cut down to a C ``int``.
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        get_last_error = ctypes.get_last_error
    process = kernel32.GetCurrentProcess()
    if kernel32.SetPriorityClass(process, _WINDOWS_BELOW_NORMAL_PRIORITY_CLASS):
        return True
    code = get_last_error() if get_last_error is not None else None
    raise OSError(f"SetPriorityClass failed (Windows error {code})")


def _end_with_parent() -> None:
    """End this process as soon as its parent process has ended.

    A watcher thread waits on the parent's sentinel, so a job does not keep running (and
    using the CPU or GPU) after the app crashed or was killed. Does nothing in a process
    that :mod:`multiprocessing` did not start.
    """
    parent = multiprocessing.parent_process()
    if parent is None:
        return
    sentinel = parent.sentinel

    def watch() -> None:
        wait([sentinel])
        os._exit(_ORPHAN_EXIT_CODE)

    threading.Thread(target=watch, name="mrfoundry-solver-parent-watch", daemon=True).start()


def _run_job(
    connection: Connection,
    job: Callable[..., Any],
    args: tuple[Any, ...],
    below_normal_priority: bool,
) -> None:
    """Main function of the child process: run ``job`` and send its answer to the parent.

    Every message is ``(kind, payload)``: any number of progress messages, then one answer,
    the result, the job's exception (picklable form, and its traceback text) or an
    out-of-memory note. A failed priority change comes first as a warning text, which the
    parent logs: this process has none of the app's logging set up. Ctrl+C is left to the
    parent, which ends this process if it is interrupted. The priority is lowered only here,
    after ``spawn`` has imported the job's modules.
    """
    with contextlib.suppress(ValueError, OSError):  # no SIGINT outside the main thread
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    _end_with_parent()
    if below_normal_priority:
        try:
            _lower_priority()
        except (OSError, AttributeError) as error:
            warning = f"could not lower the priority of the solver process: {error}"
            with contextlib.suppress(OSError):
                connection.send((_KIND_WARNING, warning))

    def report(message: Any) -> None:
        connection.send((_KIND_PROGRESS, message))

    answer: tuple[_Kind, Any]
    try:
        result = job(report, *args)
    except MemoryError:
        answer = (_KIND_OUT_OF_MEMORY, None)
    except Exception as error:
        answer = (_KIND_ERROR, (_picklable(error), traceback.format_exc()))
    except BaseException as error:
        # SystemExit or KeyboardInterrupt of the job: raised as they are in the parent, they
        # would end the app or its worker thread.
        failure = JobFailedError(f"the job raised {type(error).__name__}: {error}")
        answer = (_KIND_ERROR, (failure, traceback.format_exc()))
    else:
        answer = (_KIND_RESULT, result)
    try:
        connection.send(answer)
    except Exception as error:  # the result does not pickle, or the parent end is closed
        failure = JobFailedError(
            f"the job's answer could not be sent to the parent: {type(error).__name__}: {error}"
        )
        with contextlib.suppress(OSError):
            connection.send((_KIND_ERROR, (failure, traceback.format_exc())))
    connection.close()


def _error_for_exit(
    exit_code: int | None, *, cancelled: bool, platform: str = sys.platform
) -> SolverProcessError:
    """The error for a child that ended (or was ended) with ``exit_code`` and no answer.

    ``platform`` is for tests.
    """
    if cancelled:
        return JobCancelledError("the computation was cancelled")
    if platform == "win32" and exit_code is not None:
        unsigned = exit_code & _WINDOWS_EXIT_CODE_MASK
        if unsigned == _WINDOWS_STATUS_NO_MEMORY:
            return JobOutOfMemoryError("the computation ran out of memory")
        # Windows exit codes of a crash are NTSTATUS values, read in hexadecimal.
        if unsigned > _WINDOWS_LARGEST_PLAIN_EXIT_CODE:
            shown = f"0x{unsigned:08X}"
            return JobCrashedError(
                f"the computation stopped unexpectedly (exit code {shown})", exit_code
            )
    detail = ""
    if platform != "win32" and exit_code is not None and exit_code < 0:
        with contextlib.suppress(ValueError):
            detail = f", signal {signal.Signals(-exit_code).name}"
            if -exit_code == getattr(signal, "SIGKILL", None):
                detail += ", possibly the system's out-of-memory killer"
    return JobCrashedError(
        f"the computation stopped unexpectedly (exit code {exit_code}{detail})", exit_code
    )


# Strong references: a runner its owner dropped without closing must still end its child at
# exit, or multiprocessing's exit handler would wait for that child forever.
_live_processes: set[SolverProcess[Any]] = set()
_LIVE_PROCESSES_LOCK = threading.Lock()


@atexit.register
def _end_live_processes() -> None:
    """End every child still running when the program exits.

    The children are not daemonic (a daemonic process may not start processes of its own,
    which a job reading a STEP file does), so :mod:`multiprocessing` would otherwise wait
    for them at exit. Registered after :mod:`multiprocessing`'s own exit handler, so it runs
    before it.
    """
    with _LIVE_PROCESSES_LOCK:
        processes = list(_live_processes)
    for process in processes:
        try:
            process.close()
        except Exception:
            # One runner that cannot be closed must not keep the others' children running.
            _log.exception("a child process could not be ended at exit")


class SolverProcess[R]:
    """One job running in a child process.

    The child starts in the constructor. Call :meth:`wait` (in a worker thread of the app)
    to receive the progress messages and the result; :meth:`cancel` and :meth:`close` may be
    called from any thread, also while :meth:`wait` runs. Use it as a context manager, or
    call :meth:`close`, to end the child when its owner is done with it. The child also
    ends when the program exits, and by itself when the parent process dies.

    Args:
        job: a picklable function defined at module level, ``job(report, *args) -> R``.
        args: the further, picklable, arguments of ``job``.
        below_normal_priority: on Windows the child runs at below-normal priority, so the
            window stays responsive; ``False`` keeps the normal priority. Elsewhere the
            priority is not changed.
    """

    def __init__(
        self,
        job: Callable[..., R],
        args: tuple[Any, ...] = (),
        *,
        below_normal_priority: bool = True,
    ) -> None:
        self._lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._cancelled = False
        self._progress_stopped = False
        self._waiting = False
        self._closed = False
        self._finished = False
        here, there = _SPAWN_CONTEXT.Pipe(duplex=False)
        self._connection = here
        self._process = _SPAWN_CONTEXT.Process(
            target=_run_job,
            args=(there, job, args, below_normal_priority),
            name=PROCESS_NAME,
        )
        try:
            self._process.start()
        except BaseException:
            here.close()
            raise
        finally:
            there.close()
        self._pid = self._process.pid
        with _LIVE_PROCESSES_LOCK:
            _live_processes.add(self)

    def __enter__(self) -> SolverProcess[R]:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def pid(self) -> int | None:
        """The process id of the child."""
        return self._pid

    def is_alive(self) -> bool:
        """Whether the child process still runs."""
        with self._lock:
            return not self._closed and self._process.is_alive()

    def cancel(self) -> None:
        """End the child process; a :meth:`wait` running meanwhile raises
        :class:`JobCancelledError`, unless the child had already sent its answer: then
        :meth:`wait` returns that answer. Does nothing once the child has ended.

        Progress messages the child sent before it was ended are dropped, not passed to the
        ``on_progress`` of :meth:`wait`.
        """
        with self._lock:
            self._progress_stopped = True
            if self._closed or self._process.exitcode is not None:
                return
            self._cancelled = True
            self._process.kill()

    def wait(self, on_progress: ProgressReport | None = None) -> R:
        """Wait for the job; pass each progress message to ``on_progress`` in order.

        ``on_progress`` runs in the thread that calls this method. Only one thread may wait.
        Once :meth:`cancel` or :meth:`close` was called, ``on_progress`` is not called any
        more: the progress messages still in the pipe are dropped.

        Returns:
            the job's result.

        Raises:
            JobCancelledError: :meth:`cancel` or :meth:`close` ended the child.
            JobOutOfMemoryError: the child ran out of memory (where detectable).
            JobCrashedError: the child ended without an answer; holds its exit code.
            JobFailedError: the job raised an exception that does not pickle, or
                ``SystemExit`` or ``KeyboardInterrupt``, or a message from the child could
                not be read.
            Exception: the exception the job raised, with the child's traceback as a
                :class:`RemoteTraceback` in its ``__cause__``.
            RuntimeError: another thread waits already, an earlier call received the job's
                answer already, or the runner was closed.
        """
        with self._lock:
            if self._waiting:
                raise RuntimeError("another thread waits for this job already")
            if self._closed:
                raise RuntimeError("the job runner was closed")
            if self._finished:
                raise RuntimeError("the job has ended and its outcome was reported already")
            self._waiting = True
        try:
            return self._receive(on_progress)
        finally:
            with self._lock:
                self._waiting = False
                if self._closed:
                    self._release()

    def close(self) -> None:
        """End the child if it still runs and release the pipe and the process handle.

        A :meth:`wait` running in another thread meanwhile raises
        :class:`JobCancelledError` (or returns the answer the child had sent already, as
        after :meth:`cancel`) and releases them when it returns. Calling it again does
        nothing.
        """
        with self._close_lock:
            with self._lock:
                if self._closed:
                    return
            try:
                self.cancel()
                self._process.join()
                with self._lock:
                    self._closed = True
                    if not self._waiting:
                        self._release()
            finally:
                with _LIVE_PROCESSES_LOCK:
                    _live_processes.discard(self)

    def _release(self) -> None:
        """Close the pipe and the process handle (its sentinel); the child has ended.

        Called with ``self._lock`` held, once the runner is closed and no :meth:`wait` runs.
        """
        self._connection.close()
        try:
            self._process.close()
        except ValueError:
            # Another thread reaped the child first (``multiprocessing.active_children()`` or
            # a ``Process.start()`` elsewhere does), so its exit code was never recorded and
            # ``Process.close()`` takes it for running. The child has ended: garbage
            # collection releases the handle instead.
            _log.debug("the handle of child process %s is left to garbage collection", self._pid)

    def _receive(self, on_progress: ProgressReport | None) -> R:
        """The body of :meth:`wait`."""
        while True:
            message = self._next_message()
            if message is None:
                self._process.join()
                self._finish()
                raise _error_for_exit(self._process.exitcode, cancelled=self._cancelled)
            kind, payload = message
            if kind == _KIND_PROGRESS:
                # After a cancel the progress still in the pipe is stale: drop it.
                if on_progress is not None and not self._progress_stopped:
                    on_progress(payload)
                continue
            if kind == _KIND_WARNING:
                _log.warning("%s", payload)
                continue
            self._join_after_answer()
            self._finish()
            if kind == _KIND_RESULT:
                result: R = payload
                return result
            if kind == _KIND_OUT_OF_MEMORY:
                raise JobOutOfMemoryError("the computation ran out of memory")
            error, traceback_text = payload
            error.__cause__ = RemoteTraceback(traceback_text)
            raise error

    def _next_message(self) -> tuple[_Kind, Any] | None:
        """The next message of the child, or ``None`` if it ended and left no more.

        Raises:
            JobFailedError: a message could not be unpickled here (for example its class
                cannot be imported in the parent); the child is ended.
        """
        try:
            # The process sentinel too: on Windows the pipe does not report a dead child.
            ready = wait([self._connection, self._process.sentinel])
            if self._connection not in ready and not self._connection.poll():
                return None
            message: tuple[_Kind, Any] = self._connection.recv()
        except (EOFError, OSError):
            return None
        except Exception as error:
            unreadable = f"{type(error).__name__}: {error}"
        else:
            return message
        # Raised outside the handler, so the error does not keep the unpickler's frames.
        self.cancel()
        self._process.join()
        self._finish()
        raise JobFailedError(f"a message from the job could not be read: {unreadable}")

    def _finish(self) -> None:
        """Note that the child has ended and its outcome was reported.

        The runner leaves the live set here already, so one that is waited on but never
        closed is not kept for the rest of the program: it has no child left to end at exit.
        """
        self._finished = True
        with _LIVE_PROCESSES_LOCK:
            _live_processes.discard(self)

    def _join_after_answer(self) -> None:
        """Let the child end after its answer; end it if it does not within a short time."""
        self._process.join(_EXIT_WAIT_S)
        if self._process.is_alive():
            self._process.kill()
            self._process.join()


def run_in_child_process[R](
    job: Callable[..., R],
    args: tuple[Any, ...] = (),
    *,
    on_progress: ProgressReport | None = None,
    below_normal_priority: bool = True,
) -> R:
    """Run ``job`` in a child process and wait for its result; see :class:`SolverProcess`."""
    with SolverProcess(job, args, below_normal_priority=below_normal_priority) as process:
        return process.wait(on_progress)
