"""The separate process that reads STEP files, and the pipe to it (#830).

OCCT hangs or crashes on some damaged files, so :func:`_serve_step_reads` runs in a process of its
own, which :class:`_StepReader` starts, asks and stops. The process is started with ``spawn``: it
imports this module by its name, so :func:`_serve_step_reads` must stay at module level here.

The operating system ends the process when the program is gone, also in the middle of a read
(#2652): see :func:`_end_with_parent_linux` and :func:`_end_with_this_program_windows`. Python code
in the process cannot do it, because OCCT holds the GIL while it builds the shape.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import io
import logging
import multiprocessing
import os
import pickle
import signal
import sys
import threading
import time
from collections.abc import Iterator
from ctypes import wintypes
from multiprocessing import resource_tracker
from multiprocessing.connection import Connection, wait
from pathlib import Path
from types import FrameType

from OCP.BinTools import BinTools
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.step_errors import StepError, StepReadCrashError, StepReadTimeoutError
from mrfoundry.cad.step_read import StepFindings, _read_step_in_process
from mrfoundry.cad.step_units import StepLengthUnit
from mrfoundry.core.units import format_significant

_log = logging.getLogger(__name__)

# Readers kept running between reads. Starting one costs seconds (a new Python process that
# imports OCP), so one stays ready; concurrent reads start more, which stop after their read.
_MAX_IDLE_STEP_READERS = 1

# Seconds to wait for a reader that closed its end of the pipe to exit, so its exit code can
# be reported; a process that closed the pipe is already exiting.
_STEP_READER_EXIT_WAIT_S = 5.0

# The longest single wait for a reader's answer, in seconds. A platform limit, not a physical
# constant: ``multiprocessing.connection.wait`` passes its timeout in whole milliseconds to
# ``poll`` (a C ``int``) on POSIX and to ``WaitForMultipleObjects`` (a 32-bit ``DWORD``) on
# Windows, and raises ``OverflowError`` beyond that (#1199). This is the largest whole number of
# seconds whose milliseconds fit a signed 32-bit integer (about 24.8 days); a longer time limit
# is waited for in several waits of at most this length.
_MAX_SINGLE_WAIT_S = float((2**31 - 1) // 1000)


# ``STATUS_NO_MEMORY`` of the Windows API (ntstatus.h): the exit code of a process that ran out of
# memory. Exit codes are unsigned 32-bit values there; the mask undoes a negative one.
_WINDOWS_STATUS_NO_MEMORY = 0xC0000017
_WINDOWS_EXIT_CODE_MASK = 0xFFFFFFFF


# What a reader process sends once, before it waits for its first request. An answer to a request
# is never a string.
_READY = "ready"


def _brep_bytes(shape: TopoDS_Shape) -> bytes:
    """``shape`` in OCCT's binary BRep format (``BinTools::Write``), triangulations included."""
    stream = io.BytesIO()
    BinTools.Write_s(shape, stream)
    return stream.getvalue()


def _is_occt_error(error: BaseException) -> bool:
    """Whether ``error`` is an exception of OCCT.

    Many modules of OCP define some (``Standard_Failure``, ``StdFail_NotDone``), and they have no
    common base class but ``Exception``.
    """
    return type(error).__module__.startswith("OCP.")


def _error_text(error: BaseException) -> str:
    """The type and text of ``error`` on one line; OCCT's texts have several, or are empty."""
    name, text = type(error).__name__, " ".join(str(error).split())
    return f"{name}: {text}" if text else name


def _shape_from_brep(data: bytes, file_path: Path) -> TopoDS_Shape:
    """The shape written by :func:`_brep_bytes`; ``file_path`` names the STEP file in errors."""
    shape = TopoDS_Shape()
    try:
        BinTools.Read_s(shape, io.BytesIO(data))
    except Exception as error:
        if not _is_occt_error(error):  # for example a MemoryError
            raise
        raise StepError(
            f"the shape read from the STEP file could not be restored ({_error_text(error)}); "
            f"export the file again from CAD: {file_path}"
        ) from error
    if shape.IsNull():
        raise StepError(f"the shape read from the STEP file could not be restored: {file_path}")
    return shape


def _picklable(error: BaseException, file_path: str) -> BaseException:
    """``error`` if the caller can use it, else a :class:`StepError` with its type and text.

    An exception of OCCT survives pickling, but callers do not expect it: it becomes a
    :class:`StepError` that names the STEP file ``file_path`` (#2653).
    """
    if _is_occt_error(error):
        return StepError(f"OCCT cannot read the file ({_error_text(error)}): {file_path}")
    try:
        pickle.loads(pickle.dumps(error))
    except Exception:
        return StepError(f"{type(error).__name__}: {error}")
    return error


# The lowest descriptor on POSIX that is not stdin, stdout or stderr.
_FIRST_FREE_DESCRIPTOR = 3


def _duplicate_above_standard_streams(descriptor: int) -> int:
    """A duplicate of ``descriptor`` from 3 up (POSIX only), whatever other threads open."""
    if sys.platform == "win32":
        raise NotImplementedError("descriptors are not inherited on Windows")
    import fcntl

    return fcntl.fcntl(descriptor, fcntl.F_DUPFD_CLOEXEC, _FIRST_FREE_DESCRIPTOR)


def _silence_standard_streams(closed_at_start: tuple[int, ...] = ()) -> None:
    """Send this process's stdout and stderr (file descriptors 1 and 2) to the null device.

    Used in the reader process: OCCT may print there in spite of
    :func:`~mrfoundry.cad.step_occt._occt_messages_silenced`, and so does a crash. The caller's
    output must stay clean.

    ``closed_at_start`` holds those of the two that were closed when the caller started. Such
    a descriptor can be a pipe of ``multiprocessing`` here: the caller sees the end of the one
    this process holds open as the end of this process, and would then wait for it without
    end (#1873). A duplicate, never closed, keeps the pipe open.
    """
    if sys.platform != "win32":
        for descriptor in closed_at_start:
            with contextlib.suppress(OSError):  # still closed
                _duplicate_above_standard_streams(descriptor)
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        for descriptor in (1, 2):
            with contextlib.suppress(OSError):
                os.dup2(null, descriptor)
    finally:
        if null not in (1, 2):  # with closed streams the null device itself can be 1 or 2
            os.close(null)


def _end_with_parent_linux() -> None:
    """Let the kernel end this process as soon as its parent process is gone (Linux only).

    ``multiprocessing`` gives a child the read end of a pipe whose write end only the parent holds.
    With ``O_ASYNC`` the kernel sends ``SIGIO`` when that end closes, however the parent ended, and
    the default action of ``SIGIO`` ends the process without running any Python code. That default
    is one of Linux: macOS ignores the signal.

    ``prctl(PR_SET_PDEATHSIG)`` is no choice: it reports the end of the *thread* that started the
    process, and a reader outlives the worker thread of the app that started it.

    Does nothing in a process that :mod:`multiprocessing` did not start.
    """
    if sys.platform != "linux":
        raise NotImplementedError("SIGIO ends a process by default only on Linux")
    import fcntl

    parent = multiprocessing.parent_process()
    if parent is None:
        return
    with contextlib.suppress(ValueError):  # no signal handlers outside the main thread
        signal.signal(signal.SIGIO, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGIO})
    fcntl.fcntl(parent.sentinel, fcntl.F_SETOWN, os.getpid())
    flags = fcntl.fcntl(parent.sentinel, fcntl.F_GETFL)
    fcntl.fcntl(parent.sentinel, fcntl.F_SETFL, flags | os.O_ASYNC)
    # A parent that ended before this point causes no signal. Sending ``_READY``, which must come
    # after this, then fails and ends the process, even if a request is already in the pipe.


class _JobBasicLimits(ctypes.Structure):
    """``JOBOBJECT_BASIC_LIMIT_INFORMATION`` of the Windows API."""

    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    )


class _JobExtendedLimits(ctypes.Structure):
    """``JOBOBJECT_EXTENDED_LIMIT_INFORMATION`` of the Windows API."""

    _fields_ = (
        ("BasicLimitInformation", _JobBasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),  # IO_COUNTERS
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


# Values of the Windows API (winnt.h): the information class of ``_JobExtendedLimits``, and the
# limit flag that ends the processes of a job when its last handle is closed.
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


@functools.cache
def _windows_job() -> int:
    """The handle of a job object whose processes Windows ends together with this program.

    This program holds the only handle and never closes it, so Windows closes it when the program
    ends, however that happens. Raises :class:`OSError` if Windows refuses.
    """
    if sys.platform != "win32":
        raise NotImplementedError("job objects exist only on Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    job: int | None = kernel32.CreateJobObjectW(None, None)
    if job is None:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = _JobExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
    ):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel32.CloseHandle(job)
        raise error
    return job


def _end_with_this_program_windows(process_handle: int) -> None:
    """Let Windows end the process of ``process_handle`` when this program ends (Windows only).

    Raises :class:`OSError` if Windows refuses.
    """
    if sys.platform != "win32":
        raise NotImplementedError("job objects exist only on Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    if not kernel32.AssignProcessToJobObject(_windows_job(), process_handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _serve_step_reads(connection: Connection, closed_at_start: tuple[int, ...]) -> None:
    """Main loop of a reader process: read the STEP files the parent sends, one at a time.

    The process first sends :data:`_READY`, so the parent can tell a process that could not start
    from one that crashed in a read (#2513).

    Each request is ``(path, assumed_unit, working directory)``: the process changes to the
    caller's working directory first (``None``: the caller's no longer exists), so a relative
    path names the same file as in the caller and the messages name it the same way. The
    answer is ``(BRep bytes, unit, findings)`` or the
    exception :func:`_read_step_in_process` raised (see :func:`_picklable`). The loop
    ends when the parent closes the pipe; during a read the operating system ends the process
    then (#2652). Ctrl+C is left to the parent, which stops this process if it is interrupted;
    before this function runs, :func:`_sigint_held_back_for_start` keeps it away (not on Windows).
    ``closed_at_start``: see :func:`_silence_standard_streams`.
    """
    with contextlib.suppress(ValueError, OSError):  # no SIGINT outside the main thread
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    if sys.platform == "linux":  # on Windows the parent has put this process into its job
        with contextlib.suppress(OSError):  # the reader works, but could outlive the program
            _end_with_parent_linux()
    _silence_standard_streams(closed_at_start)
    try:
        connection.send(_READY)
    except OSError:  # the parent has already stopped waiting and closed the pipe
        return
    while True:
        try:
            path, assumed_unit, working_directory = connection.recv()
        except (EOFError, ConnectionResetError):  # reset: the parent left _READY unread
            return
        reply: tuple[bytes, StepLengthUnit, StepFindings] | BaseException
        try:
            if working_directory is not None:
                os.chdir(working_directory)
            shape, unit, findings = _read_step_in_process(path, assumed_unit)
            reply = (_brep_bytes(shape), unit, findings)
        except Exception as error:
            reply = _picklable(error, path)
        finally:
            # Leave the caller's directory while idle: Windows cannot delete a directory that
            # is a process's working directory. The interpreter's directory stays while the
            # program runs.
            with contextlib.suppress(OSError):
                os.chdir(os.path.dirname(sys.executable))
        connection.send(reply)


_STEP_READ_CONTEXT = multiprocessing.get_context("spawn")


def _above_standard_streams(connection: Connection) -> Connection:
    """``connection``, moved to another descriptor if it has that of a standard stream.

    A program started with closed standard streams (``>&- 2>&-``) has the descriptors 0 to 2
    free, and the system gives the lowest free one to the next pipe. The reader process
    inherits its end of the pipe under the same number, and :func:`_silence_standard_streams`
    would replace it with the null device (#1873). POSIX only.
    """
    if connection.fileno() >= _FIRST_FREE_DESCRIPTOR:
        return connection
    try:
        moved = _duplicate_above_standard_streams(connection.fileno())
    finally:
        connection.close()
    return Connection(moved)


def _output_descriptors_closed_at_start() -> tuple[int, ...]:
    """Which of the descriptors 1 and 2 were closed when this program started.

    Python then sets ``sys.__stdout__`` or ``sys.__stderr__`` to ``None``. The descriptors
    themselves do not tell it: a file or pipe opened later can have the number.
    """
    streams = ((1, sys.__stdout__), (2, sys.__stderr__))
    return tuple(descriptor for descriptor, stream in streams if stream is None)


# One thread at a time fills the closed standard descriptors: a second one would see them open
# and lose them when the first one closes them again.
_STANDARD_DESCRIPTORS_LOCK = threading.Lock()


@contextlib.contextmanager
def _standard_descriptors_filled() -> Iterator[None]:
    """Keep closed standard descriptors on the null device while the block runs.

    So the pipes ``multiprocessing`` opens for a reader process do not stay on the closed
    standard streams of the program (#1873). It cannot be relied on alone: another thread can
    hold one of the descriptors while they are filled and close it right after. The reader
    works then too, see :func:`_above_standard_streams` and :func:`_silence_standard_streams`.

    Nothing to do on Windows, where ``multiprocessing`` passes handles, not descriptors.
    """
    if sys.platform == "win32":
        yield
        return
    with _STANDARD_DESCRIPTORS_LOCK:
        filled: list[int] = []
        try:
            while True:
                descriptor = os.open(os.devnull, os.O_RDWR)
                if descriptor >= _FIRST_FREE_DESCRIPTOR:
                    os.close(descriptor)
                    break
                filled.append(descriptor)
                os.set_inheritable(descriptor, True)
            yield
        finally:
            for descriptor in filled:
                os.close(descriptor)


# Where a reader starts when the current folder of the program was deleted (POSIX only). It always
# exists, and only an administrator can put a file there that the reader would import.
_FALLBACK_FOLDER = os.sep

# Held while a start may have moved the program to that folder.
_CURRENT_FOLDER_LOCK = threading.Lock()


@contextlib.contextmanager
def _current_folder_for_start() -> Iterator[None]:
    """Give this program a current folder while the block starts a reader process.

    ``spawn`` asks for the current folder to pass it to the process, and fails when that was
    deleted (#2813). :data:`_FALLBACK_FOLDER` then takes its place, for all threads of the program,
    so the block must be short. Afterwards the program is back in the deleted folder: in any other
    one a relative path could name a wrong file. An ``os.chdir`` of another thread during the block
    is undone with it.

    Nothing to do on Windows, which does not delete the current folder of a program.
    """
    if sys.platform == "win32":
        yield
        return
    with _CURRENT_FOLDER_LOCK:
        try:
            os.getcwd()
        except FileNotFoundError:
            # ``O_PATH`` (Linux) needs no permission to read the folder.
            deleted = os.open(".", getattr(os, "O_PATH", os.O_RDONLY))
        else:
            yield
            return
        try:
            os.chdir(_FALLBACK_FOLDER)
            try:
                yield
            finally:
                os.fchdir(deleted)
        finally:
            os.close(deleted)


def _current_folder() -> str | None:
    """The current folder, never the one a start uses for a moment.

    ``None`` if the system cannot name it, as a rule because it was deleted.
    """
    with _CURRENT_FOLDER_LOCK:
        try:
            return os.getcwd()
        except OSError:
            return None


@contextlib.contextmanager
def _sigint_held_back_for_start() -> Iterator[None]:
    """Hold SIGINT back while the block starts a reader process.

    A Ctrl-C in a terminal goes to that process too, and while it still imports its modules, it
    would end with a traceback (#2929). It inherits the signal mask of this thread, so SIGINT is
    blocked here.

    That alone does not keep the signal from this program: the system gives it to another thread,
    and Python runs the handler in the main thread. A ``KeyboardInterrupt`` in the middle of the
    start would leave a process nobody knows. So in the main thread the handler only notes the
    signal, and the signal is sent again at the end of the block.

    Nothing to do on Windows, which has no signal mask.
    """
    if sys.platform == "win32":
        yield
        return
    came = False

    def note(signum: int, frame: FrameType | None) -> None:
        nonlocal came
        came = True

    handler = signal.getsignal(signal.SIGINT)
    # Not callable: the signal is ignored, or it ends the program at once.
    in_main_thread = threading.current_thread() is threading.main_thread()
    replaced = in_main_thread and callable(handler)
    if replaced:
        signal.signal(signal.SIGINT, note)
    try:
        # ``spawn`` starts this helper process when it is missing, and in Python 3.13.0 that
        # start unblocks SIGINT. So it must run before.
        resource_tracker.ensure_running()
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    finally:
        if replaced:
            signal.signal(signal.SIGINT, handler)
            if came:
                signal.raise_signal(signal.SIGINT)


def _may_have_lacked_memory(exit_code: int | None, *, platform: str = sys.platform) -> bool:
    """Whether ``exit_code`` points to a lack of memory rather than to a crash.

    On POSIX that is ``SIGKILL``, which the out-of-memory killer of Linux sends; it does not tell
    who sent it. OCCT cannot cause it: a crash ends with another signal, such as ``SIGSEGV`` or
    ``SIGABRT``. A lack of memory can cause a crash too, which the exit code does not show.
    ``platform`` is for tests.
    """
    if exit_code is None:
        return False
    if platform == "win32":
        return exit_code & _WINDOWS_EXIT_CODE_MASK == _WINDOWS_STATUS_NO_MEMORY
    return -exit_code == getattr(signal, "SIGKILL", None)


class _StepReader:
    """A reader process (:func:`_serve_step_reads`) and the parent's end of its pipe.

    ``spawn`` is used on every platform: it is the only start method on Windows, and forking
    a process that runs threads (the Qt app) is unsafe.
    """

    def __init__(self) -> None:
        with _standard_descriptors_filled():
            here, there = _STEP_READ_CONTEXT.Pipe()
            if sys.platform != "win32":  # Windows passes handles to the process, not descriptors
                here, there = _above_standard_streams(here), _above_standard_streams(there)
            self._process = _STEP_READ_CONTEXT.Process(
                target=_serve_step_reads,
                args=(there, _output_descriptors_closed_at_start()),
                name="mrfoundry-step-reader",
                daemon=True,
            )
            try:
                with _current_folder_for_start(), _sigint_held_back_for_start():
                    self._process.start()
            except BaseException:
                # For example a Ctrl-C, held back until the process ran: nobody else can stop it.
                here.close()
                there.close()
                if self._process.pid is not None:
                    self._process.kill()
                    self._process.join()
                raise
        if sys.platform == "win32":
            # Before the first request, so no read runs outside the job.
            try:
                _end_with_this_program_windows(self._process.sentinel)
            except OSError as error:  # the reader works, but could outlive a killed program
                _log.debug("the STEP reader is not in a job object: %s", error)
        there.close()
        self._connection = here
        self._started = False  # whether the process has sent _READY

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def read(
        self, file_path: Path, assumed_unit: str | None, timeout_s: float
    ) -> tuple[bytes, StepLengthUnit, StepFindings] | BaseException:
        """Send one read and wait for its answer; raise if there is none within ``timeout_s``.

        A relative path is not sent when :func:`_current_folder` is ``None``; the answer is then a
        :class:`FileNotFoundError`. The reader is in another folder, where the path could name
        another file: ``../part.step`` still names one in the caller on Linux.

        Raises:
            StepReadTimeoutError: no answer within ``timeout_s``.
            StepReadCrashError: the process ended without answering; the message tells a
                process that could not start from one that stopped while reading, and of the
                latter one that may have lacked memory from one that crashed.
        """
        deadline = time.monotonic() + timeout_s
        working_directory = _current_folder()
        if working_directory is None and not file_path.is_absolute():
            return FileNotFoundError(
                f"STEP file not found: {file_path} (the path is relative, and the current folder "
                f"was deleted or cannot be read)"
            )
        try:
            self._connection.send((str(file_path), assumed_unit, working_directory))
            while True:
                ready = self._wait_for_message(deadline)
                if not ready:
                    raise StepReadTimeoutError(
                        f"STEP file could not be read within {format_significant(timeout_s)} s; "
                        f"the reader was stopped (export the file again from CAD): "
                        f"{file_path}"
                    )
                if self._connection not in ready and not self._connection.poll():
                    raise EOFError  # the process ended and left no answer
                message: str | tuple[bytes, StepLengthUnit, StepFindings] | BaseException = (
                    self._connection.recv()
                )
                if not isinstance(message, str):
                    break
                self._started = True  # _READY; the answer comes next
        except (EOFError, OSError):
            crashed = True
        else:
            return message
        # Raised outside the handler, without the pipe error as its context: that traceback
        # holds a buffer of the pickler, and freeing it later printed "Exception ignored ...
        # BufferError" on stderr.
        assert crashed
        self._process.join(_STEP_READER_EXIT_WAIT_S)
        if not self._has_started():
            exit_code = self._process.exitcode
            message_text = (
                f"the STEP reader process could not start (exit code {exit_code}), "
                f"so the file was not read: {file_path}"
            )
            # Negative: a signal ended the process (POSIX), for example for lack of memory. A
            # missing guard ends it with an error of Python.
            if exit_code is None or exit_code >= 0:
                message_text += (
                    ". In a Python script the usual cause is a missing "
                    '`if __name__ == "__main__":` around the main code'
                )
            raise StepReadCrashError(message_text)
        if _may_have_lacked_memory(self._process.exitcode):
            raise StepReadCrashError(
                f"the STEP reader process was ended before it finished "
                f"(exit code {self._process.exitcode}); a lack of memory is a possible cause, "
                f"and the file need not be damaged: {file_path}"
            )
        raise StepReadCrashError(
            f"the STEP reader stopped unexpectedly (exit code {self._process.exitcode}); "
            f"OCCT cannot read the file: {file_path}"
        )

    def _has_started(self) -> bool:
        """Whether the process, which has ended, had sent :data:`_READY`.

        The message can still be in the pipe: sending the request to a process that has just
        ended fails before anything is received.
        """
        if not self._started:
            with contextlib.suppress(EOFError, OSError):
                self._started = self._connection.poll() and self._connection.recv() == _READY
        return self._started

    def _wait_for_message(self, deadline: float) -> list[object]:
        """Wait until ``deadline`` for a message or the end of the process; what is ready.

        ``deadline`` is a time of :func:`time.monotonic`. A wait longer than
        :data:`_MAX_SINGLE_WAIT_S` is split into several, so any finite limit works (#1199).
        An empty list means the deadline has passed.
        """
        while True:
            remaining_s = deadline - time.monotonic()
            if remaining_s <= 0.0:
                return []
            # The process sentinel too: on Windows the pipe does not report a dead reader, so
            # a crash would otherwise wait out the whole time limit.
            ready: list[object] = list(
                wait(
                    [self._connection, self._process.sentinel],
                    min(remaining_s, _MAX_SINGLE_WAIT_S),
                )
            )
            if ready:
                return ready

    def close(self) -> None:
        """Close the pipe and stop the process if it still runs."""
        self._connection.close()
        if self._process.is_alive():
            self._process.kill()
        self._process.join()


_idle_step_readers: list[_StepReader] = []
_IDLE_STEP_READERS_LOCK = threading.Lock()


def _take_step_reader() -> _StepReader:
    """An idle reader process that still runs, or a new one."""
    with _IDLE_STEP_READERS_LOCK:
        while _idle_step_readers:
            reader = _idle_step_readers.pop()
            if reader.is_alive():
                return reader
            reader.close()
    return _StepReader()


def _return_step_reader(reader: _StepReader) -> None:
    """Keep ``reader`` for the next read, or stop it if enough readers are idle."""
    with _IDLE_STEP_READERS_LOCK:
        if len(_idle_step_readers) < _MAX_IDLE_STEP_READERS:
            _idle_step_readers.append(reader)
            return
    reader.close()


def close_idle_step_readers() -> None:
    """End the reader processes that wait for a next read, to free their memory.

    An idle reader holds a few hundred MiB. For a program that has read its last STEP file but
    goes on for a while; without this the reader ends with the program. Call it from any thread:
    a reader that another thread reads with is not idle and goes on. A later read starts a new
    reader.
    """
    with _IDLE_STEP_READERS_LOCK:
        readers = _idle_step_readers.copy()
        _idle_step_readers.clear()
    for reader in readers:
        reader.close()
