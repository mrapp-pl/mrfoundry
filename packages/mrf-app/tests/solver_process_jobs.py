"""Dummy jobs for ``test_solver_process.py`` and ``test_job_worker_log.py``.

A separate module because the ``spawn`` child must import the jobs by name, and pytest's
importlib mode gives test modules names the child cannot import. The tests put this
directory on ``sys.path``, which the child inherits.
"""

import atexit
import os
import sys
import threading
import time
from pathlib import Path
from types import MappingProxyType, ModuleType
from typing import Any

import numpy as np

from mrfoundry.app.solver_process import JobReport, ProgressReport


def count_to(report: ProgressReport, n: int) -> str:
    for i in range(n):
        report(i)
    return f"counted to {n}"


class _WritesWhenFreed:
    def __init__(self, path: str) -> None:
        self._path = path

    # A default, because the names of a module can be gone when it is freed.
    def __del__(self, open: Any = open) -> None:
        open(self._path, "x").close()


def note_how_the_process_ends(report: ProgressReport, exit_file: str, freed_file: str) -> None:
    """``exit_file`` is made by an exit function, ``freed_file`` when Python frees the modules."""
    # In a module of its own: this one is not freed in the child, not even at an ordinary end.
    holder = ModuleType("held_until_the_end")
    vars(holder)["held"] = _WritesWhenFreed(freed_file)
    sys.modules[holder.__name__] = holder

    def make_exit_file() -> None:
        time.sleep(0.5)  # so a parent that does not wait for the exit functions ends them first
        open(exit_file, "x").close()

    atexit.register(make_exit_file)


def current_folder(report: ProgressReport) -> str:
    return os.getcwd()


class NotesTheFolderWhenPickled:
    """An argument that notes in ``seen`` whether the parent has a current folder at that time."""

    def __init__(self, seen: list[bool]) -> None:
        self._seen = seen

    def __reduce__(self) -> tuple[Any, ...]:
        try:
            os.getcwd()
            self._seen.append(True)
        except FileNotFoundError:
            self._seen.append(False)
        return str, ()


def ignore_argument(report: ProgressReport, argument: Any) -> None:
    pass


def report_then_sleep(report: ProgressReport) -> None:
    report("started")
    time.sleep(600.0)


def exit_with(report: ProgressReport, code: int) -> None:
    report("about to exit")
    os._exit(code)


def kill_self(report: ProgressReport, signal_number: int) -> None:
    os.kill(os.getpid(), signal_number)
    time.sleep(600.0)


def raise_value_error(report: ProgressReport, text: str) -> None:
    raise ValueError(text)


def raise_type_error(report: ProgressReport, text: str) -> None:
    raise TypeError(text)


def read_solidification_inputs(report: ProgressReport, path: str) -> Any:
    from mrfoundry.app.solidification_input_file import read_solidification_input_file

    return read_solidification_input_file(Path(path))


class UnpicklableError(Exception):
    def __init__(self, text: str, handle: Any) -> None:
        super().__init__(text)
        self.handle = handle

    def __reduce__(self) -> Any:
        raise TypeError("cannot pickle this error")


def raise_unpicklable_error(report: ProgressReport) -> None:
    raise UnpicklableError("bad mesh", threading.Lock())


def run_out_of_memory(report: ProgressReport, *args: str) -> None:
    raise MemoryError(*args)


class SizeError(Exception):
    """An error like ``AnalysisTooLargeToStoreError``: its text is not its argument."""

    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"{size} is over the limit of {limit}")
        self.size = size
        self.limit = limit


def raise_size_error(report: ProgressReport, size: int, limit: int) -> None:
    raise SizeError(size, limit)


class PrefixError(Exception):
    """An error that pickle makes again with its prefix twice."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"cannot analyze: {reason}")


def raise_prefix_error(report: ProgressReport, reason: str) -> None:
    raise PrefixError(reason)


def return_arrays(report: ProgressReport, count: int) -> dict[str, Any]:
    values = np.arange(count, dtype=np.float64).reshape(3, 1000, -1)
    values.flags.writeable = False
    return {
        "read-only": values,
        "again": values,
        "writable": np.zeros(3),
        "empty": np.zeros((0, 3)),
        "every-other": np.arange(6)[::2],
    }


def return_mapping_proxy(report: ProgressReport) -> Any:
    return MappingProxyType({"stage": 1.5})


def save_slowly(report: JobReport, target: str, seconds: float, result_bytes: int = 0) -> Any:
    """Write ``target`` as a save does, after the go-ahead; ``seconds`` pass in between."""
    report.wait_for_go_ahead()
    report("saving")
    time.sleep(seconds)
    with open(target, "w", encoding="utf-8") as file:
        file.write("complete")
    report("still saving")
    return bytes(result_bytes) or "saved"


def make_temporary_files_and_sleep(report: JobReport, folder: str) -> None:
    file = os.path.join(folder, "file.tmp")
    model_folder = os.path.join(folder, "folder")
    report.temporary_path(file)
    report.temporary_path(model_folder)
    report.temporary_path(os.path.join(folder, "never made"))
    os.mkdir(model_folder)
    for path in (file, os.path.join(model_folder, "model.stl"), os.path.join(folder, "ready")):
        with open(path, "x", encoding="utf-8"):
            pass
    time.sleep(600.0)


def name_a_path_and_keep_it(report: JobReport, path: str) -> str:
    report.temporary_path(path)
    with open(path, "x", encoding="utf-8"):
        pass
    return "done"


def return_unpicklable(report: ProgressReport) -> Any:
    return threading.Lock()


def own_niceness(report: ProgressReport) -> int:
    if sys.platform == "win32":
        raise NotImplementedError("os.nice is POSIX only")
    else:
        return os.nice(0)


def sleep_quietly(report: ProgressReport) -> None:
    time.sleep(600.0)


def exit_the_process(report: ProgressReport) -> None:
    raise SystemExit(4)


def _refuse_to_load() -> None:
    raise ValueError("this message cannot be loaded")


class Unreadable:
    """Pickles in the child, but unpickling it raises."""

    def __reduce__(self) -> Any:
        return (_refuse_to_load, ())


def report_unreadable(report: ProgressReport) -> None:
    report(Unreadable())
    time.sleep(600.0)


def run_a_nested_job(report: ProgressReport) -> str:
    from mrfoundry.app.solver_process import run_in_child_process

    nested: str = run_in_child_process(count_to, (2,))
    return f"nested: {nested}"


def orphan_a_child(report: ProgressReport) -> None:
    """Start a sleeping job, report its process id, then end this process abruptly."""
    from mrfoundry.app.solver_process import SolverProcess

    process = SolverProcess(sleep_quietly)
    report(process.pid)
    os._exit(0)


def warn_then_count_to(report: JobReport, n: int) -> str:
    """Send a warning as the child does after a failed priority change, then count.

    The job sends it as :class:`JobReport` sends its own messages: test-only, so the parent's
    handling of a warning is tested end to end on every platform.
    """
    report._send("warning", "the test job's warning")
    return count_to(report, n)
