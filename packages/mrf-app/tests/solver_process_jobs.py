"""Dummy jobs for ``test_solver_process.py``.

A separate module because the ``spawn`` child must import the jobs by name, and pytest's
importlib mode gives test modules names the child cannot import. The tests put this
directory on ``sys.path``, which the child inherits.
"""

import multiprocessing.connection as connection_module
import os
import sys
import threading
import time
from typing import Any

from mrfoundry.app.solver_process import ProgressReport


def count_to(report: ProgressReport, n: int) -> str:
    for i in range(n):
        report(i)
    return f"counted to {n}"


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


class UnpicklableError(Exception):
    def __init__(self, text: str, handle: Any) -> None:
        super().__init__(text)
        self.handle = handle

    def __reduce__(self) -> Any:
        raise TypeError("cannot pickle this error")


def raise_unpicklable_error(report: ProgressReport) -> None:
    raise UnpicklableError("bad mesh", threading.Lock())


def run_out_of_memory(report: ProgressReport) -> None:
    raise MemoryError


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


def warn_then_count_to(report: ProgressReport, n: int) -> str:
    """Send a warning as the child does after a failed priority change, then count.

    The job reaches the pipe through the closure of ``report``: test-only, so the parent's
    handling of a warning is tested end to end on every platform.
    """
    (connection,) = (
        cell.cell_contents
        for cell in getattr(report, "__closure__", None) or ()
        # The common base of ``Connection`` and the ``PipeConnection`` of Windows.
        if isinstance(cell.cell_contents, connection_module._ConnectionBase)
    )
    connection.send(("warning", "the test job's warning"))
    return count_to(report, n)
