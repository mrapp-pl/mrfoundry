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
picklable too. Its arrays are sent in chunks, straight from the memory of the child into that of
the parent, so a result may hold large ones; read-only arrays stay read-only.

A job that changes a file calls :meth:`JobReport.wait_for_go_ahead` right before it does. The
parent answers unless the job was canceled, and refuses a cancel from then on, so a canceled
job has changed nothing. A job names the temporary files it makes with
:meth:`JobReport.temporary_path`; the parent removes those that a killed child left behind.

The child is started with ``spawn`` on every platform: it is the only start method on
Windows, and forking a process that runs threads (the Qt app) is unsafe. A script that
starts a job at module level must therefore guard its main code with
``if __name__ == "__main__":``, and a frozen program must call
:func:`multiprocessing.freeze_support` first (the PyInstaller entry scripts in
``installer/`` do).

:mod:`mrfoundry.app.child_jobs` holds the jobs of the window that run here.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import logging
import multiprocessing
import os
import pickle
import shutil
import signal
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Iterator
from multiprocessing import resource_tracker
from multiprocessing.connection import Connection, wait
from multiprocessing.reduction import ForkingPickler
from types import FrameType, MappingProxyType
from typing import Any, Final, Literal

from mrfoundry.core.current_folder import FolderForStart

__all__ = [
    "PROCESS_NAME",
    "JobCancelledError",
    "JobCrashedError",
    "JobFailedError",
    "JobOutOfMemoryError",
    "JobReport",
    "ProgressReport",
    "RemoteTraceback",
    "SolverProcess",
    "SolverProcessError",
    "run_in_child_process",
]

ProgressReport = Callable[[Any], None]
"""Takes one progress message: the ``report`` of a job (a :class:`JobReport`) in the child, the
``on_progress`` of :meth:`SolverProcess.wait` in the parent."""

_log = logging.getLogger(__name__)

_SPAWN_CONTEXT = multiprocessing.get_context("spawn")

PROCESS_NAME: Final = "mrfoundry-solver"
"""The :attr:`multiprocessing.Process.name` of every child this module starts."""

_ORPHAN_EXIT_CODE: Final = 1
"""The exit code of a child that ended because its parent process died."""

_LATE_SIGINT_S: Final = 0.001
"""How long :func:`_restore_sigint_handler` waits for other threads to mark a SIGINT."""

_EXIT_WAIT_S: Final = 5.0
"""How long the parent waits for the child to end on its own after it sent its answer."""

_FINAL_STEP_WAIT_S: Final = 30.0
"""How long :meth:`SolverProcess.close` lets a job finish that got the go-ahead (a save)."""

_REMOVE_WAIT_S: Final = 5.0
"""How long the removal of a temporary file is tried again: on Windows a process that is just
ending, such as the STEP reader of a killed job, can still hold it open."""

_REMOVE_RETRY_S: Final = 0.05
"""The pause between two tries of that removal."""

_CHUNK_BYTES: Final = 16 * 1024 * 1024
"""The largest single message of a result. ``Connection.send`` may fail above about 32 MiB,
depending on the system (Python documentation of :mod:`multiprocessing`)."""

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
_KIND_TEMPORARY: Final = "temporary"
_KIND_FINAL_STEP: Final = "final-step"

_Kind = Literal[
    "progress", "result", "error", "out-of-memory", "warning", "temporary", "final-step"
]

_ANSWERS: Final = frozenset({_KIND_RESULT, _KIND_ERROR, _KIND_OUT_OF_MEMORY})
"""The kinds that end the job; only one is sent, and nothing but its own data follows it."""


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

    The ``__cause__`` is the :class:`MemoryError` of the job, if there was one.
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


def _rebuild_error(
    error_type: type[BaseException], args: tuple[Any, ...], state: dict[str, Any]
) -> BaseException:
    """An exception with the given ``args`` and attributes, made without its ``__init__``."""
    error = error_type.__new__(error_type, *args)
    error.__dict__.update(state)
    return error


class _ErrorCopy:
    """Pickles an exception by its parts; unpickling gives the exception itself.

    An exception is pickled as a call of its class with ``args``, the arguments that reached
    ``BaseException``. That fails, or gives another text, for a class whose ``__init__`` takes
    other arguments, such as ``mrfoundry.workflow.AnalysisTooLargeToStoreError``.
    """

    def __init__(self, error: BaseException) -> None:
        self._parts = (type(error), error.args, dict(vars(error)))

    def __reduce__(self) -> tuple[Any, ...]:
        return _rebuild_error, self._parts


def _picklable(error: BaseException) -> BaseException | _ErrorCopy:
    """What to send for ``error``, so that the parent gets the same type and text.

    A :class:`JobFailedError` with the type and text if the exception does not survive pickling.
    """
    for candidate in (error, _ErrorCopy(error)):
        try:
            received = pickle.loads(pickle.dumps(candidate))
            if type(received) is type(error) and str(received) == str(error):
                return candidate
        except Exception:
            continue
    return JobFailedError(f"{type(error).__name__}: {error}")


def _reduce_mapping_proxy(mapping: MappingProxyType[Any, Any]) -> tuple[Any, ...]:
    """Pickle a read-only view of a dictionary, which Python refuses, as a view of a copy."""
    return _mapping_proxy, (dict(mapping),)


def _mapping_proxy(mapping: dict[Any, Any]) -> MappingProxyType[Any, Any]:
    return MappingProxyType(mapping)


class JobReport:
    """The ``report`` that a job gets in the child process: its line to the parent."""

    def __init__(self, messages: Connection, go_ahead: Connection) -> None:
        self._messages = messages
        self._go_ahead = go_ahead
        self._lock = threading.Lock()

    def _send(self, kind: _Kind, payload: Any) -> None:
        with self._lock:
            self._messages.send((kind, payload))

    def __call__(self, message: Any) -> None:
        """Send one picklable progress message."""
        self._send(_KIND_PROGRESS, message)

    def warning(self, text: str) -> None:
        """Have the parent log ``text``: this process has none of the app's logging set up."""
        self._send(_KIND_WARNING, text)

    def temporary_path(self, path: str) -> None:
        """Name a temporary file or folder of this job, before it is made.

        The parent removes it when the child ends without an answer (a cancel, a crash). The
        job itself removes it in every other case.
        """
        self._send(_KIND_TEMPORARY, path)

    def wait_for_go_ahead(self) -> None:
        """Ask the parent whether the job may do its final step; return once it may.

        For a job that was canceled this does not return: the parent ends the process. After
        it returned, a cancel is refused, so only a short step may follow.
        """
        self._send(_KIND_FINAL_STEP, None)
        self._go_ahead.recv()


def _result_parts(result: Any) -> deque[memoryview]:
    """The answer ``result`` as the parts to send.

    The first part is the pickled result without the data of its arrays, the others are that
    data (pickle protocol 5, "out-of-band"), which is not copied: each part keeps its array alive.
    """
    stream = io.BytesIO()
    buffers: list[pickle.PickleBuffer] = []
    pickler = ForkingPickler(stream, pickle.HIGHEST_PROTOCOL, True, buffers.append)
    pickler.dispatch_table = {
        **pickler.dispatch_table,
        MappingProxyType: _reduce_mapping_proxy,
    }
    pickler.dump(result)
    return deque([stream.getbuffer(), *(buffer.raw() for buffer in buffers)])


def _send_result(messages: Connection, parts: deque[memoryview]) -> None:
    """Send the answer of :func:`_result_parts`: the sizes of the parts, then the parts in chunks.

    ``parts`` is emptied, so an array that nothing else refers to is freed as soon as it is sent.
    The two processes together then hold the result once and one array more, not twice (#2891).
    """
    messages.send((_KIND_RESULT, [part.nbytes for part in parts]))
    while parts:
        part = parts.popleft()
        for start in range(0, part.nbytes, _CHUNK_BYTES):
            messages.send_bytes(part[start : start + _CHUNK_BYTES])


def _out_of_memory_answer(error: MemoryError) -> tuple[Any, str]:
    """The error and its traceback; an empty :class:`MemoryError` if even those do not fit."""
    try:
        return _picklable(error), traceback.format_exc()
    except MemoryError:
        return MemoryError(), ""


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
    go_ahead: Connection,
) -> None:
    """Main function of the child process: run ``job`` and send its answer to the parent.

    Every message is ``(kind, payload)``: any number of messages of the :class:`JobReport`, then
    one answer, the result (see :func:`_result_parts`) or the job's exception (picklable form, and
    its traceback text), where a :class:`MemoryError` has a kind of its own.
    ``go_ahead`` is the end of the pipe on which the parent allows the final step. A failed
    priority change comes first as a warning text, which the parent logs: this process has none
    of the app's logging set up. Ctrl+C is left to the parent, which ends this process if it is
    interrupted; before this function runs, :func:`_sigint_held_back_for_start` keeps it away (not
    on Windows). The priority is lowered only here, after ``spawn`` has imported the job's
    modules.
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

    answer: tuple[_Kind, Any] | None = None
    try:
        result = job(JobReport(connection, go_ahead), *args)
    except MemoryError as error:
        answer = (_KIND_OUT_OF_MEMORY, _out_of_memory_answer(error))
    except Exception as error:
        answer = (_KIND_ERROR, (_picklable(error), traceback.format_exc()))
    except BaseException as error:
        # SystemExit or KeyboardInterrupt of the job: raised as they are in the parent, they
        # would end the app or its worker thread.
        failure = JobFailedError(f"the job raised {type(error).__name__}: {error}")
        answer = (_KIND_ERROR, (failure, traceback.format_exc()))
    try:
        if answer is None:
            parts = _result_parts(result)
            del result  # the parts alone keep its arrays, until each is sent
            _send_result(connection, parts)
        else:
            connection.send(answer)
    except MemoryError as error:
        with contextlib.suppress(OSError):
            connection.send((_KIND_OUT_OF_MEMORY, _out_of_memory_answer(error)))
    except Exception as error:  # the result does not pickle, or the parent end is closed
        failure = JobFailedError(
            f"the job's answer could not be sent to the parent: {type(error).__name__}: {error}"
        )
        with contextlib.suppress(OSError):
            connection.send((_KIND_ERROR, (failure, traceback.format_exc())))
    connection.close()


def _child_main(
    _folder: None,
    connection: Connection,
    job: Callable[..., Any],
    args: tuple[Any, ...],
    below_normal_priority: bool,
    go_ahead: Connection,
) -> None:
    """Run :func:`_run_job` in the child process, then end the process at once.

    The parent waits for the end of the child, and an ordinary end first frees every module: 0.15 s
    after a job that loaded SciPy, 0.45 s after one that loaded OCP (#2793). The exit functions
    still run: the one of :mod:`multiprocessing` ends the STEP reader, others remove temporary
    files. Nothing else is cleaned up, so a job must end its threads and close its files before it
    returns: a thread still running is stopped, and its work is lost. ``_folder`` is what arrives
    of the :class:`~mrfoundry.core.current_folder.FolderForStart`.
    """
    _run_job(connection, job, args, below_normal_priority, go_ahead)
    atexit._run_exitfuncs()
    for stream in (sys.stdout, sys.stderr):
        # ``None`` in a program without a console.
        with contextlib.suppress(AttributeError, OSError, ValueError):
            stream.flush()
    os._exit(0)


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


def _remove_leftover(path: str) -> None:
    """Remove the temporary file or folder ``path`` of a child that has ended, if it exists."""
    deadline = time.monotonic() + _REMOVE_WAIT_S
    while True:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        except FileNotFoundError:
            if not os.path.lexists(path):  # ``rmtree`` also raises it for a file inside
                return
        except OSError as error:
            if time.monotonic() >= deadline:
                _log.warning("a temporary file of a stopped job is left: %s", error)
                return
        else:
            return
        time.sleep(_REMOVE_RETRY_S)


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


def _restore_sigint_handler(handler: Callable[[int, FrameType | None], Any] | int) -> bool:
    """Set ``handler`` for SIGINT in place of a Python function; whether a SIGINT was lost.

    Python only marks a signal that arrives and looks up its handler a moment later. When that is
    no Python function by then, but the default action, Python drops the signal and reports
    "Signal 2 ignored due to race condition" to :func:`sys.unraisablehook`, which prints a
    traceback (#2983). That report is the only trace of the signal, so it is caught here. Other
    reports go on to the hook that was set before.
    """
    if callable(handler):
        signal.signal(signal.SIGINT, handler)
        return False
    lost = False
    report = sys.unraisablehook

    def note_lost_sigint(unraisable: sys.UnraisableHookArgs) -> None:
        nonlocal lost
        if (
            unraisable.exc_type is OSError
            and unraisable.object is None
            and str(unraisable.exc_value).startswith(f"Signal {int(signal.SIGINT)} ignored")
        ):
            lost = True
        else:
            report(unraisable)

    sys.unraisablehook = note_lost_sigint
    try:
        signal.signal(signal.SIGINT, handler)
        # Another thread can still be marking a signal that it took before the change. Python
        # gives no way to wait for it: held up for longer than this, it still loses the signal.
        time.sleep(_LATE_SIGINT_S)
    finally:
        if sys.unraisablehook is note_lost_sigint:
            sys.unraisablehook = report
    return lost


@contextlib.contextmanager
def _sigint_held_back_for_start() -> Iterator[None]:
    """Hold SIGINT back while the block starts a child process.

    A Ctrl-C in a terminal goes to that process too, and while it still imports its modules, it
    would end with a traceback (#2944). It inherits the signal mask of this thread, so SIGINT is
    blocked here.

    The system can then give the signal to another thread of this program, and Python runs the
    handler in the main thread. A ``KeyboardInterrupt`` in the middle of the start would leave a
    child nobody knows. So in the main thread the handler only notes the signal, and the signal is
    sent again at the end of the block.

    Nothing to do on Windows, which has no signal mask. The STEP reader has the same problem
    (#2929), but this module must not import :mod:`mrfoundry.cad`, which loads OCP.
    """
    if sys.platform == "win32":
        yield
        return
    came = False

    def note(signum: int, frame: FrameType | None) -> None:
        nonlocal came
        came = True

    handler = signal.getsignal(signal.SIGINT)
    in_main_thread = threading.current_thread() is threading.main_thread()
    # ``None``: not set from Python, so it could not be restored.
    replaced = in_main_thread and handler not in (None, signal.SIG_IGN)
    if replaced:
        signal.signal(signal.SIGINT, note)
    try:
        # ``spawn`` starts this helper process when it is missing, and in Python 3.13.0
        # and 3.13.1 that start unblocks SIGINT. So it must run before.
        resource_tracker.ensure_running()
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    finally:
        if replaced and handler is not None:
            lost = _restore_sigint_handler(handler)
            if came or lost:
                signal.raise_signal(signal.SIGINT)


class SolverProcess[R]:
    """One job running in a child process.

    The child starts in the constructor. Call :meth:`wait` (in a worker thread of the app)
    to receive the progress messages and the result; :meth:`cancel` and :meth:`close` may be
    called from any thread, also while :meth:`wait` runs. Use it as a context manager, or
    call :meth:`close`, to end the child when its owner is done with it. The child also
    ends when the program exits, and by itself when the parent process dies.

    The child has the current folder of this program, or another one if that was deleted. A path
    in ``args`` must therefore be absolute (:func:`mrfoundry.core.current_folder.absolute_path`).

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
        self._waiter: int | None = None  # the id of the thread in :meth:`wait`
        self._no_waiter = threading.Event()  # set while ``_waiter`` is ``None``
        self._no_waiter.set()
        self._closing = False
        self._closed = False
        self._finished = False
        self._final_step = False  # the child got the go-ahead: no cancel any more
        self._answered = False  # the child began its answer, so only raw data can follow
        self._temporary_paths: list[str] = []
        self._unread: deque[tuple[_Kind, Any]] = deque()  # what :meth:`_drain` read
        here, there = _SPAWN_CONTEXT.Pipe(duplex=False)
        go_ahead_there, go_ahead_here = _SPAWN_CONTEXT.Pipe(duplex=False)
        self._connection = here
        self._go_ahead = go_ahead_here
        folder = FolderForStart()
        self._process = _SPAWN_CONTEXT.Process(
            target=_child_main,
            args=(folder, there, job, args, below_normal_priority, go_ahead_there),
            name=PROCESS_NAME,
        )
        try:
            with folder, _sigint_held_back_for_start():
                self._process.start()
                self._pid = self._process.pid
                with _LIVE_PROCESSES_LOCK:
                    _live_processes.add(self)
        except BaseException:
            # The child's ends first: with them open here, a read would not see the child's end.
            there.close()
            go_ahead_there.close()
            if self._process.pid is None:
                here.close()
                go_ahead_here.close()
            else:  # a Ctrl-C, held back until the child ran: the caller cannot stop it
                self.close()
            raise
        finally:
            there.close()
            go_ahead_there.close()

    def __enter__(self) -> SolverProcess[R]:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def pid(self) -> int | None:
        """The process id of the child."""
        return self._pid

    @property
    def final_step_allowed(self) -> bool:
        """Whether the job got the go-ahead for its final step; before that it changed no file."""
        with self._lock:
            return self._final_step

    def is_alive(self) -> bool:
        """Whether the child process still runs."""
        with self._lock:
            return not self._closed and self._process.is_alive()

    def cancel(self) -> bool:
        """End the child process; return whether the job was canceled.

        A :meth:`wait` running meanwhile raises :class:`JobCancelledError`, unless the child
        had already sent its answer: then :meth:`wait` returns that answer. A job that got the
        go-ahead for its final step is not ended (``False``): it runs to its end, and its
        progress messages are still delivered. ``False`` as well once the child has ended.

        Progress messages the child sent before it was ended are dropped, not passed to the
        ``on_progress`` of :meth:`wait`.
        """
        with self._lock:
            if self._final_step:
                return False
            return self._kill()

    def _kill(self) -> bool:
        """End the child, whatever it does; whether it still ran. ``self._lock`` is held."""
        self._progress_stopped = True
        if self._closed or self._process.exitcode is not None:
            return False
        self._cancelled = not self._final_step
        self._process.kill()
        return True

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
            if self._waiter is not None:
                raise RuntimeError("another thread waits for this job already")
            if self._closing:
                raise RuntimeError("the job runner was closed")
            if self._finished:
                raise RuntimeError("the job has ended and its outcome was reported already")
            self._waiter = threading.get_ident()
            self._no_waiter.clear()
        try:
            return self._receive(on_progress)
        finally:
            with self._lock:
                self._waiter = None
                if self._closed:
                    self._release()
                self._no_waiter.set()

    def close(self) -> None:
        """End the child if it still runs and release the pipe and the process handle.

        A :meth:`wait` running in another thread meanwhile raises
        :class:`JobCancelledError` (or returns the answer the child had sent already, as
        after :meth:`cancel`) and releases them when it returns. Calling it again does
        nothing.

        A job that got the go-ahead for its final step may finish it first, for at most
        :data:`_FINAL_STEP_WAIT_S`; its result is lost unless another thread waits for it.
        """
        with self._close_lock:
            with self._lock:
                if self._closed:
                    return
                self._closing = True
                finishing = self._final_step and not self._finished
                read_here = self._waiter in (None, threading.get_ident())
            try:
                if finishing and read_here:
                    self._drain(_FINAL_STEP_WAIT_S)
                elif finishing:
                    self._process.join(_FINAL_STEP_WAIT_S)
                with self._lock:
                    self._kill()
                self._process.join()
                # The thread that waits sees the end now. It is given time to read what is left,
                # because at the exit of the program it does not run on after this.
                if read_here or self._no_waiter.wait(_EXIT_WAIT_S):
                    self._drain(0.0)
                self._remove_leftovers()
                with self._lock:
                    self._closed = True
                    if self._waiter is None:
                        self._release()
            finally:
                with _LIVE_PROCESSES_LOCK:
                    _live_processes.discard(self)

    def _release(self) -> None:
        """Close the pipe and the process handle (its sentinel); the child has ended.

        Called with ``self._lock`` held, once the runner is closed and no :meth:`wait` runs.
        """
        self._connection.close()
        self._go_ahead.close()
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
                self._remove_leftovers()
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
            if kind == _KIND_TEMPORARY:
                continue  # noted when it was received
            if kind == _KIND_FINAL_STEP:
                self._allow_final_step()
                continue
            self._join_after_answer()
            self._finish()
            if kind == _KIND_RESULT:
                result: R = payload
                return result
            error, traceback_text = payload
            error.__cause__ = RemoteTraceback(traceback_text)
            if kind == _KIND_OUT_OF_MEMORY:
                raise JobOutOfMemoryError("the computation ran out of memory") from error
            raise error

    def _allow_final_step(self) -> None:
        """Give the child the go-ahead it asked for, unless the job is being ended."""
        with self._lock:
            if self._cancelled or self._closing:
                return
            self._final_step = True
            with contextlib.suppress(OSError):  # the child has ended meanwhile
                self._go_ahead.send(None)

    def _drain(self, timeout_s: float) -> None:
        """Read messages while nobody receives them, until the answer, the end or the timeout.

        So a child in its final step does not wait for a reader, and the temporary paths a
        killed child named are known. The messages are kept for :meth:`_next_message`, because
        :meth:`close` may be called from the ``on_progress`` of a :meth:`wait` that goes on.
        """
        deadline = time.monotonic() + timeout_s
        while not self._answered:
            remaining_s = max(deadline - time.monotonic(), 0.0)
            if not self._readable(remaining_s):
                return
            try:
                message = self._receive_message()
            except (EOFError, OSError):
                return
            except Exception:  # a progress message that cannot be unpickled here
                continue
            self._unread.append(message)

    def _receive_message(self) -> tuple[_Kind, Any]:
        """The next message in the pipe; notes what the end of the child has to know."""
        message: tuple[_Kind, Any] = self._connection.recv()
        kind, payload = message
        if kind in _ANSWERS:
            self._answered = True
        elif kind == _KIND_TEMPORARY:
            self._temporary_paths.append(payload)
        return message

    def _remove_leftovers(self) -> None:
        """Remove the temporary files of a child that ended without an answer."""
        if self._answered:
            return  # the job removed them itself
        with self._lock:
            paths, self._temporary_paths = self._temporary_paths, []
        for path in paths:
            _remove_leftover(path)

    def _readable(self, timeout_s: float | None = None) -> bool:
        """Wait for data of the child; ``False`` if it ended and left none, or at the timeout."""
        # The process sentinel too: on Windows the pipe does not report a dead child.
        ready = wait([self._connection, self._process.sentinel], timeout_s)
        return self._connection in ready or (bool(ready) and self._connection.poll())

    def _receive_result(self, sizes: list[int]) -> Any:
        """The result whose parts :func:`_send_result` sends after their ``sizes``."""
        parts = []
        for size in sizes:
            part = bytearray(size)
            received = 0
            while received < size:
                if not self._readable():
                    raise EOFError
                received += self._connection.recv_bytes_into(part, received)
            parts.append(part)
        return pickle.loads(parts[0], buffers=parts[1:])

    def _next_message(self) -> tuple[_Kind, Any] | None:
        """The next message of the child, or ``None`` if it ended and left no more.

        The payload of a result is the result itself.

        Raises:
            JobFailedError: a message could not be unpickled here (for example its class
                cannot be imported in the parent); the child is ended.
            JobOutOfMemoryError: the message does not fit in the memory of this process; the
                child is ended.
        """
        failure: SolverProcessError
        try:
            if self._unread:
                kind, payload = self._unread.popleft()
            elif self._readable():
                kind, payload = self._receive_message()
            else:
                return None
            if kind == _KIND_RESULT:
                payload = self._receive_result(payload)
        except (EOFError, OSError):
            return None
        except MemoryError:
            failure = JobOutOfMemoryError("the result of the computation does not fit in memory")
        except Exception as error:
            unreadable = f"{type(error).__name__}: {error}"
            failure = JobFailedError(f"a message from the job could not be read: {unreadable}")
        else:
            return kind, payload
        # Raised outside the handler, so the error does not keep the unpickler's frames.
        with self._lock:
            self._kill()
        self._process.join()
        self._remove_leftovers()
        self._finish()
        raise failure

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
