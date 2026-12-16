"""Dummy jobs for ``test_solver_process.py``.

A separate module because the ``spawn`` child must import the jobs by name, and pytest's
importlib mode gives test modules names the child cannot import. The tests put this
directory on ``sys.path``, which the child inherits.
"""

import os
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
    return os.nice(0)
