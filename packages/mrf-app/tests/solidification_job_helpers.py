"""Jobs for ``test_solidification_job.py`` that hold the real ones at a chosen point.

A separate module for the reason given in ``solver_process_jobs.py``: the child process imports
the jobs by name. What a job patches here is patched in the child process only.
"""

import errno
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mrfoundry.app import solidification_job
from mrfoundry.app.solver_process import JobReport
from mrfoundry.workflow import RunProgress, save_solidification_run

HELD = "held"
"""The stage that a held job reports."""

PROGRESS, SIMULATED, WRITTEN = "progress", "simulated", "written"
"""Points besides the stages: the first progress, before the go-ahead, before the file is moved."""

_HOLD_LIMIT_S = 600.0


class _HoldingReport:
    """The report of a job that holds it once at ``point``, until the file ``release`` exists."""

    def __init__(self, report: JobReport, point: str, release: str) -> None:
        self._report = report
        self._point: str | None = point
        self._release = release

    def at(self, point: str) -> None:
        if point != self._point:
            return
        self._point = None
        self._report(HELD)
        deadline = time.monotonic() + _HOLD_LIMIT_S
        while not os.path.exists(self._release) and time.monotonic() < deadline:
            time.sleep(0.005)

    def __call__(self, message: Any) -> None:
        self._report(message)
        self.at(PROGRESS if isinstance(message, RunProgress) else message)

    def temporary_path(self, path: str) -> None:
        self._report.temporary_path(path)

    def wait_for_go_ahead(self) -> None:
        self.at(SIMULATED)
        self._report.wait_for_go_ahead()


def hold(report: JobReport, job: Callable[..., Any], point: str, release: str, *args: Any) -> Any:
    holding = _HoldingReport(report, point, release)

    def save_and_hold(run: Any, path: Any) -> None:
        save_solidification_run(run, path)
        holding.at(WRITTEN)

    setattr(solidification_job, "save_solidification_run", save_and_hold)  # noqa: B010
    return job(holding, *args)


def hold_an_overwriting_save(
    report: JobReport, job: Callable[..., Any], release: str, *args: Any
) -> Any:
    """Hold the save when the new file is written but has not replaced the old one yet."""
    holding = _HoldingReport(report, WRITTEN, release)
    replace: Callable[..., None] = os.replace

    def replace_later(source: Any, target: Any) -> None:
        holding.at(WRITTEN)
        replace(source, target)

    setattr(os, "replace", replace_later)  # noqa: B010 - mypy refuses the assignment
    return job(holding, *args)


def fail_in_the_save(report: JobReport, job: Callable[..., Any], *args: Any) -> Any:
    def fail(run: Any, path: Any) -> None:
        Path(path).write_bytes(b"a part of the file")
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    setattr(solidification_job, "save_solidification_run", fail)  # noqa: B010
    return job(report, *args)


def modules_after(report: JobReport, job: Callable[..., Any], *args: Any) -> list[str]:
    job(report, *args)
    return sorted(sys.modules)
