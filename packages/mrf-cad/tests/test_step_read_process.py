"""``read_step`` runs OCCT in a separate process with a time limit (#830).

The shape comes back from that process without loss, its errors keep their types and
messages, a read past the time limit is stopped, and a crash of the process is reported.
"""

from __future__ import annotations

import gc
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from multiprocessing import util
from multiprocessing.connection import Connection, wait
from multiprocessing.context import SpawnProcess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeTorus
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.Standard import Standard_ConstructionError, Standard_Failure, Standard_OutOfMemory
from OCP.StdFail import StdFail_NotDone
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    STEP_READ_TIMEOUT_S,
    StepError,
    StepReadCrashError,
    StepReader,
    StepReadTimeoutError,
    close_idle_step_readers,
    read_step,
    read_step_with_unit,
    shape_signature,
    step_read_process,
    write_step,
)
from mrfoundry.cad.step_read import _read_step_in_process
from mrfoundry.cad.step_read_process import _picklable, _shape_from_brep, _StepReader
from mrfoundry.geometry.model_readers import ModelImportError

# The context of the box's shape representation as write_step writes it, and the same
# context without a length unit (see test_step_unit_contexts.py).
_CONTEXT_RE = re.compile(
    r"#345 = \( GEOMETRIC_REPRESENTATION_CONTEXT\(3\) *\n"
    r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#349\)\) GLOBAL_UNIT_ASSIGNED_CONTEXT\n"
    r"\(\(#346,#347,#348\)\) REPRESENTATION_CONTEXT\('Context #1',\n"
    r"  '3D Context with UNIT and UNCERTAINTY'\) \);\n"
)
_CONTEXT_WITHOUT_UNIT = (
    "#345 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) "
    "REPRESENTATION_CONTEXT('Context #1','3D Context') );\n"
)

# A time limit no read can keep: the poll for the answer returns before the reader process
# has even received the request.
_IMPOSSIBLE_TIMEOUT_S = 1e-6

# How long to wait for a new reader process to say that it is ready; it takes about a second.
_READER_START_WAIT_S = 60.0

# How long to wait for the end of a process that was killed; it takes a few milliseconds. Only a
# test that fails waits this long.
_KILLED_PROCESS_WAIT_S = 20.0


def _box_with_hole() -> TopoDS_Shape:
    box = BRepPrimAPI_MakeBox(0.1, 0.08, 0.05).Shape()
    hole = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(0.05, 0.04, -0.01), gp_Dir(0.0, 0.0, 1.0)), 0.015, 0.07
    ).Shape()
    return BRepAlgoAPI_Cut(box, hole).Shape()


SHAPES = {
    "box": lambda: BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape(),
    "cylinder": lambda: BRepPrimAPI_MakeCylinder(0.02, 0.1).Shape(),
    "box-with-hole": _box_with_hole,
}


def _written(tmp_path: Path, shape: TopoDS_Shape, name: str = "part.step") -> Path:
    path = tmp_path / name
    write_step(shape, path)
    return path


@pytest.mark.parametrize("make", SHAPES.values(), ids=SHAPES.keys())
def test_the_shape_from_the_reader_process_equals_an_in_process_read(
    tmp_path: Path, make: object
) -> None:
    assert callable(make)
    path = _written(tmp_path, make())
    shape, unit = read_step_with_unit(path)
    local_shape, local_unit, _ = _read_step_in_process(path, None)
    got, want = shape_signature(shape), shape_signature(local_shape)
    # The BRep transfer is lossless: the numbers are identical, not just close.
    assert got.volume_m3 == want.volume_m3
    assert got.area_m2 == want.area_m2
    assert (got.solids, got.shells, got.faces) == (want.solids, want.shells, want.faces)
    assert unit == local_unit


def test_the_assumed_unit_reaches_the_reader_process(tmp_path: Path) -> None:
    path = _unitless_box(tmp_path)
    shape, unit = read_step_with_unit(path, assumed_unit="cm")
    local_shape, local_unit, _ = _read_step_in_process(path, "cm")
    assert unit == local_unit
    assert unit.name == "cm"
    assert not unit.declared
    assert shape_signature(shape).volume_m3 == shape_signature(local_shape).volume_m3


def _unitless_box(tmp_path: Path) -> Path:
    source = _written(tmp_path, BRepPrimAPI_MakeBox(0.12, 0.08, 0.04).Shape(), "source.step")
    text, count = _CONTEXT_RE.subn(_CONTEXT_WITHOUT_UNIT, source.read_text(encoding="latin-1"))
    assert count == 1
    path = tmp_path / "no_unit.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _error_of(call: object) -> Exception:
    assert callable(call)
    try:
        call()
    except Exception as error:
        return error
    raise AssertionError("no error was raised")


def test_a_step_error_keeps_its_type_and_message(tmp_path: Path) -> None:
    path = tmp_path / "broken.step"
    path.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1 = BOGUS(;\nENDSEC;\n")
    remote = _error_of(lambda: read_step(path))
    local = _error_of(lambda: _read_step_in_process(path, None))
    assert type(remote) is type(local)
    assert isinstance(remote, StepError)
    assert str(remote) == str(local)


def test_a_value_error_for_an_unknown_assumed_unit_keeps_its_type_and_message(
    tmp_path: Path,
) -> None:
    path = _unitless_box(tmp_path)
    remote = _error_of(lambda: read_step_with_unit(path, assumed_unit="foot"))
    local = _error_of(lambda: _read_step_in_process(path, "foot"))
    assert type(remote) is ValueError
    assert type(local) is ValueError
    assert str(remote) == str(local)


def test_a_relative_path_is_read_from_the_current_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The reader process may have started in another working directory.
    assert not read_step(_written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())).IsNull()
    other = tmp_path / "other"
    other.mkdir()
    _written(other, BRepPrimAPI_MakeBox(0.01, 0.02, 0.03).Shape(), "small.step")
    monkeypatch.chdir(other)
    shape = read_step(Path("small.step"))
    assert shape_signature(shape).volume_m3 == pytest.approx(0.01 * 0.02 * 0.03)
    Path("broken.step").write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1 = X(;\n")
    with pytest.raises(StepError, match=r": broken\.step$"):
        read_step(Path("broken.step"))


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows cannot delete a directory that is the working directory of a process",
)
def test_an_absolute_path_is_read_when_the_working_directory_was_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    assert not read_step(path).IsNull()  # leaves an idle reader
    _go_to_a_deleted_folder(tmp_path, monkeypatch)
    assert not read_step(path).IsNull()


def _go_to_a_deleted_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()


@pytest.fixture
def no_idle_reader(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The next read starts a reader process, as the first one of a program does."""
    idle: list[_StepReader] = []
    monkeypatch.setattr(step_read_process, "_idle_step_readers", idle)
    yield
    for reader in idle:
        reader.close()


@pytest.fixture
def deleted_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current folder is one that was deleted (#2813)."""
    if sys.platform == "win32":
        pytest.skip("Windows does not delete the current folder of a program")
    _go_to_a_deleted_folder(tmp_path, monkeypatch)


def _assert_in_the_deleted_folder() -> None:
    """The program is still there, where a relative path names no file by accident."""
    with pytest.raises(FileNotFoundError):
        os.getcwd()
    assert not step_read_process._CURRENT_FOLDER_LOCK.locked()


@pytest.mark.usefixtures("no_idle_reader", "deleted_folder")
def test_the_first_read_of_an_absolute_path_works_in_a_deleted_folder(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    shape = read_step(path)
    assert shape_signature(shape).volume_m3 == pytest.approx(0.1 * 0.2 * 0.3)
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("no_idle_reader", "deleted_folder")
@pytest.mark.parametrize("first_read", [True, False], ids=["first-read", "running-reader"])
def test_a_relative_path_in_a_deleted_folder_does_not_name_another_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_read: bool
) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    if not first_read:
        assert not read_step(path).IsNull()  # leaves an idle reader
    # On Linux ".." of a deleted folder still names its parent, so the caller finds the file. The
    # reader is in another folder and would open another file.
    relative = Path("..") / path.name
    monkeypatch.setattr("mrfoundry.cad.step_io._existing_step_file", Path)
    message = f"STEP file not found: {relative} (the path is relative"
    with pytest.raises(FileNotFoundError, match=f"^{re.escape(message)}"):
        read_step(relative)
    # The reader was not asked, so it is kept.
    assert len(step_read_process._idle_step_readers) == 1


@pytest.mark.usefixtures("deleted_folder")
def test_a_failed_start_leaves_the_program_in_the_deleted_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(name: str) -> None:
        assert os.getcwd() == os.sep
        raise OSError("no process")

    monkeypatch.setattr("multiprocessing.spawn.get_preparation_data", fail)
    with pytest.raises(OSError, match="no process"):
        _StepReader()
    _assert_in_the_deleted_folder()


@pytest.mark.usefixtures("deleted_folder")
def test_a_start_closes_its_descriptor_of_the_deleted_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":  # the fixture has skipped the test; this is for mypy
        return
    used: list[int] = []
    go_to = os.fchdir

    def recording_fchdir(descriptor: int) -> None:
        used.append(descriptor)
        go_to(descriptor)

    monkeypatch.setattr(os, "fchdir", recording_fchdir)
    with step_read_process._current_folder_for_start():
        pass
    assert len(used) == 1
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(used[0])


@pytest.mark.usefixtures("deleted_folder")
def test_a_read_does_not_take_the_folder_of_a_start_for_the_current_one() -> None:
    folders: list[str | None] = []
    thread = threading.Thread(target=lambda: folders.append(step_read_process._current_folder()))
    with step_read_process._current_folder_for_start():
        assert os.getcwd() == os.sep
        thread.start()
        thread.join(0.2)
        assert folders == []  # it waits
    thread.join()
    assert folders == [None]


@pytest.mark.parametrize(
    ("ready", "message"),
    [(True, r"stopped unexpectedly"), (False, r"could not start")],
    ids=["while-reading", "at-start"],
)
def test_a_crash_report_prints_nothing_later(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], ready: bool, message: str
) -> None:
    # The error is kept and collected later, as a caller would do with it.
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    reader = _StepReader()
    try:
        if ready:
            assert reader._connection.poll(_READER_START_WAIT_S)
        _crash(reader)
        with pytest.raises(StepReadCrashError, match=message) as caught:
            reader.read(path, None, STEP_READ_TIMEOUT_S)
        assert caught.value.__context__ is None
        if sys.platform != "win32":  # a signal ended the process, not a missing guard
            assert "__main__" not in str(caught.value)
    finally:
        reader.close()
    del caught
    gc.collect()
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_an_idle_reader_does_not_keep_the_callers_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows refuses to delete a directory that is a process's working directory, so the
    # idle reader must not stay in the caller's.
    work = tmp_path / "work"
    work.mkdir()
    _written(work, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    monkeypatch.chdir(work)
    assert not read_step(Path("part.step")).IsNull()  # leaves an idle reader
    monkeypatch.chdir(tmp_path)
    (work / "part.step").unlink()
    work.rmdir()
    assert not work.exists()


def test_a_missing_file_is_reported_as_before(tmp_path: Path) -> None:
    path = tmp_path / "missing.step"
    with pytest.raises(FileNotFoundError, match=r"^STEP file not found: "):
        read_step(path)


def test_a_read_past_the_time_limit_is_stopped_and_names_the_file(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(StepReadTimeoutError, match=r"could not be read within .* s") as caught:
        read_step(path, timeout_s=_IMPOSSIBLE_TIMEOUT_S)
    assert str(path) in str(caught.value)
    # The app and mrf cannot set a longer limit (#952), so the message names a remedy the
    # user can act on instead.
    assert "export the file again from CAD" in str(caught.value)
    assert "longer time limit" not in str(caught.value)
    assert isinstance(caught.value, StepError)
    # The stopped reader is not reused: the next read starts a new one and succeeds.
    assert not read_step(path).IsNull()


def test_a_crashed_reader_process_is_reported_and_names_the_file(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    reader = _StepReader()
    try:
        # The process has said that it is ready, and the message is still in the pipe.
        assert reader._connection.poll(_READER_START_WAIT_S)
        _assert_a_crash_blames_the_file(reader, path)
    finally:
        reader.close()


def test_a_crash_after_an_earlier_read_is_reported_as_a_crash(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    reader = _StepReader()
    try:
        assert isinstance(reader.read(path, None, STEP_READ_TIMEOUT_S), tuple)
        _assert_a_crash_blames_the_file(reader, path)
    finally:
        reader.close()


def _crash(reader: _StepReader) -> None:
    """End the process of ``reader`` as a crash of OCCT does."""
    if sys.platform == "win32":
        reader._process.kill()  # the exit code is not that of a lack of memory
    else:
        assert reader._process.pid is not None
        os.kill(reader._process.pid, signal.SIGSEGV)
    reader._process.join()


def _assert_a_crash_blames_the_file(reader: _StepReader, path: Path) -> None:
    _crash(reader)
    with pytest.raises(StepReadCrashError) as caught:
        reader.read(path, None, STEP_READ_TIMEOUT_S)
    assert str(caught.value) == (
        f"the STEP reader stopped unexpectedly (exit code {reader._process.exitcode}); "
        f"OCCT cannot read the file: {path}"
    )
    assert isinstance(caught.value, StepError)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGKILL")
def test_a_reader_killed_during_a_read_names_memory_and_not_the_file(tmp_path: Path) -> None:
    # The system ends a process this way when memory runs out (#3297). OCCT does not come to an
    # end on this file, so the kill always comes in the middle of the read.
    path = _damaged_torus(tmp_path)
    reader = _StepReader()
    killer = threading.Timer(1.0, reader._process.kill)
    try:
        assert reader._connection.poll(_READER_START_WAIT_S)
        killer.start()
        with pytest.raises(StepReadCrashError) as caught:
            reader.read(path, None, STEP_READ_TIMEOUT_S)
    finally:
        killer.cancel()
        reader.close()
    assert str(caught.value) == (
        "the STEP reader process was ended before it finished (exit code -9); a lack of memory "
        f"is a possible cause, and the file need not be damaged: {path}"
    )


@pytest.mark.parametrize(
    ("exit_code", "platform", "expected"),
    [
        (-9, "linux", True),  # SIGKILL
        (-11, "linux", False),  # SIGSEGV
        (-6, "linux", False),  # SIGABRT
        (1, "linux", False),
        (None, "linux", False),
        (0xC0000017, "win32", True),  # STATUS_NO_MEMORY
        (0xC0000017 - 2**32, "win32", True),  # the same, shown as a signed number
        (0xC0000005, "win32", False),  # STATUS_ACCESS_VIOLATION
        (-9, "win32", False),
        (1, "win32", False),
        (None, "win32", False),
    ],
)
def test_only_some_exit_codes_point_to_a_lack_of_memory(
    monkeypatch: pytest.MonkeyPatch, exit_code: int | None, platform: str, expected: bool
) -> None:
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)  # Windows does not have it
    found = step_read_process._may_have_lacked_memory(exit_code, platform=platform)
    assert found is expected


# A script of a user, without and with the guard that ``spawn`` needs (#2513).
_SCRIPT_START = "import sys\nfrom mrfoundry.cad import read_step, shape_signature\n"
_READ_AND_PRINT = "print(shape_signature(read_step(sys.argv[1])).faces)\n"
_SCRIPT_WITHOUT_GUARD = _SCRIPT_START + _READ_AND_PRINT
_SCRIPT_WITH_GUARD = f'{_SCRIPT_START}if __name__ == "__main__":\n    {_READ_AND_PRINT}'


def _run_script(tmp_path: Path, script: str) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """The STEP file (a box) that ``script`` was told to read, and its finished process."""
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    script_path = tmp_path / "script.py"
    script_path.write_text(script, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script_path), str(path)],
        capture_output=True,
        text=True,
        timeout=STEP_READ_TIMEOUT_S,
        check=False,
    )
    return path, done


def test_a_script_without_a_main_guard_is_told_about_the_guard(tmp_path: Path) -> None:
    path, done = _run_script(tmp_path, _SCRIPT_WITHOUT_GUARD)
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr.splitlines()[-1] == (
        "mrfoundry.cad.step_errors.StepReadCrashError: the STEP reader process could not start "
        f"(exit code 1), so the file was not read: {path}. In a Python script the usual cause is "
        'a missing `if __name__ == "__main__":` around the main code'
    )
    assert "OCCT cannot read" not in done.stderr


def test_a_script_with_a_main_guard_reads_the_file(tmp_path: Path) -> None:
    _, done = _run_script(tmp_path, _SCRIPT_WITH_GUARD)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "6"


# The reader process imports this script as ``__mp_main__`` before it runs any code of mrFOUNDRY. It
# then sends itself the SIGINT that a Ctrl-C in a terminal sends to all processes of a program. The
# handler is set because a process started with SIGINT ignored (``pytest &``) hands that on.
_SCRIPT_INTERRUPTED_READER = f"""{_SCRIPT_START}
import os, signal, threading

if __name__ == "__mp_main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    os.kill(os.getpid(), signal.SIGINT)
    print("the reader goes on", flush=True)

def read():
    {_READ_AND_PRINT}
if __name__ == "__main__":
    # Joined: Python forgets the path of a script that has ended, and the reader needs it.
    START
"""

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signal mask")


@posix_only
@pytest.mark.parametrize(
    "start",
    ["read()", "thread = threading.Thread(target=read); thread.start(); thread.join()"],
    ids=["main-thread", "worker-thread"],
)
def test_a_ctrl_c_during_its_start_does_not_reach_the_reader(tmp_path: Path, start: str) -> None:
    _, done = _run_script(tmp_path, _SCRIPT_INTERRUPTED_READER.replace("START", start))
    assert done.stderr == ""
    assert done.stdout == "the reader goes on\n6\n"
    assert done.returncode == 0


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
def test_a_ctrl_c_while_a_reader_starts_interrupts_the_caller_and_leaves_no_reader(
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
        _StepReader()
    assert signal.pthread_sigmask(signal.SIG_BLOCK, ()) == mask
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    (pid,) = pids
    with pytest.raises(ProcessLookupError):  # ended, and its exit code was fetched
        os.kill(pid, 0)


def test_a_reader_that_hangs_when_its_start_fails_is_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reader that works ends on its own when the pipe is closed, so this one only sleeps."""
    started: list[SpawnProcess] = []
    start, join = SpawnProcess.start, SpawnProcess.join

    def sleeping_process(**options: Any) -> SpawnProcess:
        return SpawnProcess(**{**options, "target": time.sleep, "args": (3600.0,)})

    def start_then_fail(process: SpawnProcess) -> None:
        start(process)
        started.append(process)
        raise OSError("failed after the start")

    def join_with_a_limit(process: SpawnProcess, timeout: float | None = None) -> None:
        join(process, _KILLED_PROCESS_WAIT_S)  # without a limit the test could hang

    monkeypatch.setattr(step_read_process._STEP_READ_CONTEXT, "Process", sleeping_process)
    monkeypatch.setattr(SpawnProcess, "start", start_then_fail)
    monkeypatch.setattr(SpawnProcess, "join", join_with_a_limit)
    try:
        with pytest.raises(OSError, match="failed after the start"):
            _StepReader()
        (process,) = started
        assert not process.is_alive()
    finally:
        for process in started:
            process.kill()
            join(process)


def test_a_dead_idle_reader_is_replaced(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    assert not read_step(path).IsNull()  # leaves an idle reader
    with step_read_process._IDLE_STEP_READERS_LOCK:
        idle = list(step_read_process._idle_step_readers)
    assert idle
    for reader in idle:
        reader._process.kill()
        reader._process.join()
    assert not read_step(path).IsNull()


def test_a_reader_beyond_the_idle_ones_that_are_kept_is_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idle: list[_StepReader] = []
    monkeypatch.setattr(step_read_process, "_idle_step_readers", idle)
    kept = [_StepReader() for _ in range(step_read_process._MAX_IDLE_STEP_READERS)]
    extra = _StepReader()
    try:
        for reader in (*kept, extra):
            step_read_process._return_step_reader(reader)

        assert idle == kept
        assert all(reader.is_alive() for reader in kept)
        assert not extra.is_alive()
        assert extra._connection.closed
    finally:
        for reader in (*kept, extra):
            reader.close()


def test_the_idle_reader_is_ended_and_a_later_read_starts_a_new_one(
    tmp_path: Path, no_idle_reader: None
) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    close_idle_step_readers()  # nothing to end
    assert not read_step(path).IsNull()
    (first,) = step_read_process._idle_step_readers

    close_idle_step_readers()

    assert not first.is_alive()
    assert first._connection.closed
    assert step_read_process._idle_step_readers == []
    assert not read_step(path).IsNull()
    (second,) = step_read_process._idle_step_readers
    assert second is not first
    assert second.is_alive()


def test_a_reader_that_another_thread_reads_with_is_not_ended(
    tmp_path: Path, no_idle_reader: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    assert not read_step(path).IsNull()
    (idle,) = step_read_process._idle_step_readers
    reading, go_on = threading.Event(), threading.Event()
    wait_for_message = _StepReader._wait_for_message

    def wait_later(self: _StepReader, deadline: float) -> list[object]:
        reading.set()  # the request is sent
        assert go_on.wait(_READER_START_WAIT_S)
        return wait_for_message(self, deadline)

    monkeypatch.setattr(_StepReader, "_wait_for_message", wait_later)
    shapes: list[TopoDS_Shape] = []
    thread = threading.Thread(target=lambda: shapes.append(read_step(path)))
    thread.start()
    try:
        assert reading.wait(_READER_START_WAIT_S)
        close_idle_step_readers()
        assert idle.is_alive()
    finally:
        go_on.set()
        thread.join()

    assert len(shapes) == 1
    assert step_read_process._idle_step_readers == [idle]


@pytest.mark.parametrize("timeout_s", [0.0, -1.0, float("nan"), float("inf"), True])
def test_an_invalid_time_limit_is_rejected(tmp_path: Path, timeout_s: float) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(ValueError, match=r"timeout_s must be a positive finite number"):
        read_step(path, timeout_s=timeout_s)


def test_an_int_time_limit_beyond_the_float_range_is_rejected(tmp_path: Path) -> None:
    # math.isfinite raised OverflowError for it (#1199).
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(ValueError, match=r"timeout_s must be a positive finite number"):
        read_step(path, timeout_s=10**400)
    with pytest.raises(ValueError, match=r"timeout_s must be a positive finite number"):
        read_step_with_unit(path, timeout_s=10**400)


@pytest.mark.parametrize(
    "timeout_s", [10**400, -(10**400), 10**5000], ids=["1e400", "-1e400", "1e5000"]
)
def test_the_message_for_a_number_beyond_the_float_range_is_short(
    tmp_path: Path, timeout_s: int
) -> None:
    # Its repr has hundreds of digits, and above 4300 digits Python refuses to build it.
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(ValueError, match=r"beyond the float range") as caught:
        read_step(path, timeout_s=timeout_s)
    assert str(caught.value) == (
        "timeout_s must be a positive finite number, got a number beyond the float range"
    )


def test_a_time_limit_that_is_not_a_number_is_a_type_error(tmp_path: Path) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(TypeError, match=r"timeout_s must be a real number, got str"):
        read_step(path, timeout_s="5")  # type: ignore[arg-type]


@pytest.mark.parametrize("timeout_s", [3e6, 1e10, 1e300, 10**20])
def test_a_time_limit_longer_than_one_wait_is_honored(tmp_path: Path, timeout_s: float) -> None:
    # Above about 24.8 days the wait for the answer raised OverflowError (#1199).
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    reference = shape_signature(read_step(path))
    assert shape_signature(read_step(path, timeout_s=timeout_s)) == reference
    shape, _unit = read_step_with_unit(path, timeout_s=timeout_s)
    assert shape_signature(shape) == reference


def test_each_single_wait_fits_the_platform_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    waits_s: list[float | None] = []

    def recording_wait(
        object_list: list[Connection | int], timeout: float | None = None
    ) -> list[object]:
        waits_s.append(timeout)
        return list(wait(object_list, timeout))

    monkeypatch.setattr(step_read_process, "wait", recording_wait)
    assert not read_step(path, timeout_s=1e300).IsNull()
    assert waits_s
    assert all(w is not None and 0.0 < w <= step_read_process._MAX_SINGLE_WAIT_S for w in waits_s)
    # The bound is the largest whole number of seconds whose milliseconds fit a C int.
    assert step_read_process._MAX_SINGLE_WAIT_S * 1000 <= 2**31 - 1


def test_a_time_limit_is_kept_over_several_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Single waits shorter than the limit: the read stops when the whole limit has passed, not
    # after the first wait. A fake clock that each wait moves on keeps the count exact.
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    now_s = 1000.0
    waits_s: list[float | None] = []

    def never_ready(
        object_list: list[Connection | int], timeout: float | None = None
    ) -> list[object]:
        nonlocal now_s
        waits_s.append(timeout)
        assert timeout is not None
        now_s += timeout
        return []

    monkeypatch.setattr(step_read_process, "_MAX_SINGLE_WAIT_S", 0.25, raising=False)
    monkeypatch.setattr(step_read_process, "wait", never_ready)
    monkeypatch.setattr(
        step_read_process, "time", SimpleNamespace(monotonic=lambda: now_s), raising=False
    )
    with pytest.raises(StepReadTimeoutError, match=r"could not be read within 1 s"):
        read_step(path, timeout_s=1.0)
    assert waits_s == [0.25, 0.25, 0.25, 0.25]


def test_a_stopped_read_prints_nothing(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    with pytest.raises(StepReadTimeoutError):
        read_step(path, timeout_s=_IMPOSSIBLE_TIMEOUT_S)
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


# A torus, one number of which is damaged: OCCT does not come to an end on it (#2652).
_TORUS_VECTOR = "#68 = VECTOR('',#69,1.);"
_ENDLESS_VECTOR = "#68 = VECTOR('',#69,1.E300);"

# Starts a read of the file in ``sys.argv[1]`` and prints the process ids of itself and of the
# reader once the read has run for a while without an answer.
_ENDLESS_READ_SCRIPT = """
import os, sys, time
from mrfoundry.cad.step_read_process import _StepReader
if __name__ == "__main__":
    reader = _StepReader()
    assert reader._connection.recv() == "ready"
    reader._connection.send((sys.argv[1], None, None))
    if reader._connection.poll(2.0):
        sys.exit(f"the read came to an end: {reader._connection.recv()!r}")
    print(os.getpid(), reader._process.pid, flush=True)
    time.sleep(600.0)
"""

# How long the reader may go on after its parent was killed.
_ORPHAN_END_WAIT_S = 10.0


def _damaged_torus(tmp_path: Path) -> Path:
    path = _written(tmp_path, BRepPrimAPI_MakeTorus(0.05, 0.01).Shape(), "torus.step")
    text = path.read_text(encoding="latin-1")
    assert text.count(_TORUS_VECTOR) == 1
    text = text.replace(_TORUS_VECTOR, _ENDLESS_VECTOR)
    path.write_text(text, encoding="latin-1", newline="")
    return path


@contextmanager
def _watched_process(pid: int) -> Iterator[int]:
    """What :func:`multiprocessing.connection.wait` takes to wait for the end of process ``pid``,
    which need not be a child. The process is killed at the end of the block.

    A process id alone does not tell the end: an orphan can stay as a zombie in a container.
    """
    if sys.platform == "win32":
        import _winapi

        handle = _winapi.OpenProcess(_winapi.PROCESS_ALL_ACCESS, False, pid)
        try:
            yield handle
        finally:
            with suppress(OSError):  # it has ended
                _winapi.TerminateProcess(handle, 1)
            _winapi.CloseHandle(handle)
    else:
        descriptor = os.pidfd_open(pid)
        try:
            yield descriptor
        finally:
            with suppress(ProcessLookupError):
                signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            os.close(descriptor)


@pytest.mark.skipif(sys.platform not in ("linux", "win32"), reason="needs a pidfd or a handle")
def test_the_reader_ends_when_its_parent_is_killed_during_a_read(tmp_path: Path) -> None:
    path = _damaged_torus(tmp_path)
    script = tmp_path / "endless.py"
    script.write_text(_ENDLESS_READ_SCRIPT, encoding="utf-8")
    with subprocess.Popen(
        [sys.executable, str(script), str(path)], stdout=subprocess.PIPE, text=True
    ) as parent:
        try:
            assert parent.stdout is not None
            # Not ``parent.pid``: in a virtual environment on Windows that is only a launcher.
            parent_pid, reader_pid = map(int, parent.stdout.readline().split())
            with _watched_process(reader_pid) as reader:
                assert not wait([reader], 0.0)
                os.kill(parent_pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                parent.wait()
                assert wait([reader], _ORPHAN_END_WAIT_S), "the reader outlived its parent"
        finally:
            parent.kill()


def test_a_reader_outlives_the_thread_that_started_it(tmp_path: Path) -> None:
    # The app reads in worker threads and keeps the reader for the next one; only the end of the
    # whole program may end it.
    path = _written(tmp_path, BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape())
    readers: list[_StepReader] = []

    def start() -> None:
        reader = _StepReader()
        readers.append(reader)
        assert reader._connection.poll(_READER_START_WAIT_S)

    thread = threading.Thread(target=start)
    thread.start()
    thread.join()
    (reader,) = readers
    try:
        assert not wait([reader._process.sentinel], 1.0)
        assert isinstance(reader.read(path, None, STEP_READ_TIMEOUT_S), tuple)
    finally:
        reader.close()


def test_a_shape_that_cannot_be_restored_is_an_import_error_that_names_the_file(
    tmp_path: Path,
) -> None:
    # The reader process builds a shape of this file and writes it, but OCCT cannot read it
    # back in the program (#2653).
    path = _damaged_torus(tmp_path)
    text = path.read_text(encoding="latin-1")
    assert text.count("LENGTH_MEASURE(1.E-04)") == 1
    text = text.replace("LENGTH_MEASURE(1.E-04)", "LENGTH_MEASURE(1.E20)")
    path.write_text(text, encoding="latin-1", newline="")
    with pytest.raises(ModelImportError, match=r"could not be restored \(Standard_") as caught:
        StepReader().read(path, None)
    assert isinstance(caught.value.__cause__, StepError)
    assert str(caught.value).endswith(f": {path}")
    assert "\n" not in str(caught.value)


# The classes have no common base class of OCCT and come from several modules of OCP.
@pytest.mark.parametrize(
    "error_type",
    [Standard_Failure, Standard_ConstructionError, Standard_OutOfMemory, StdFail_NotDone],
)
def test_an_occt_error_of_the_reader_process_becomes_a_step_error(
    error_type: type[Exception],
) -> None:
    error = _picklable(error_type("first line\nsecond line\n"), "part.step")
    assert type(error) is StepError
    assert str(error) == (
        f"OCCT cannot read the file ({error_type.__name__}: first line second line): part.step"
    )


def test_an_occt_error_without_a_text_is_named_by_its_type() -> None:
    error = _picklable(StdFail_NotDone(""), "part.step")
    assert str(error) == "OCCT cannot read the file (StdFail_NotDone): part.step"


@pytest.mark.parametrize("error", [MemoryError("full"), ValueError("bad"), StepError("broken")])
def test_other_errors_of_the_reader_process_stay_as_they_are(error: Exception) -> None:
    assert _picklable(error, "part.step") is error


@pytest.mark.parametrize(
    ("raised", "expected"),
    [(Standard_ConstructionError("zero norm"), StepError), (MemoryError(), MemoryError)],
    ids=["occt", "memory"],
)
def test_only_an_occt_error_while_restoring_becomes_a_step_error(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, expected: type[Exception]
) -> None:
    def fail(shape: object, stream: object) -> None:
        raise raised

    monkeypatch.setattr(step_read_process, "BinTools", SimpleNamespace(Read_s=fail))
    with pytest.raises(expected) as caught:
        _shape_from_brep(b"", Path("part.step"))
    assert type(caught.value) is expected
