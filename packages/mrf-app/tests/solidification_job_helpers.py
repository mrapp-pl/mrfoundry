"""Jobs for ``test_solidification_job.py`` that hold the real ones at a chosen point.

A separate module for the reason given in ``solver_process_jobs.py``: the child process imports
the jobs by name. What a job patches here is patched in the child process only.
"""

import errno
import multiprocessing
import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mrfoundry.app import solidification_input_file, solidification_job, solidification_sheet
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solver_process import JobReport
from mrfoundry.solid.results_file import ResultsFileTooLargeError
from mrfoundry.workflow import RunProgress, import_casting_model, save_solidification_run

HELD = "held"
"""The stage that a held job reports."""

READING_BODY, UNPACKED = "reading body", "unpacked"
PROGRESS, SIMULATED, WRITTEN = "progress", "simulated", "written"
"""Points besides the stages: a model of a body is about to be read, the folder for the casting
model is made, the first progress, before the go-ahead, before the file is moved."""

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

    def hold_and_read_model(*args: Any, **kwargs: Any) -> Any:
        holding.at(READING_BODY)
        return import_casting_model(*args, **kwargs)

    make_folder = tempfile.mkdtemp

    def make_folder_and_hold(*args: Any, **kwargs: Any) -> str:
        folder: str = make_folder(*args, **kwargs)
        holding.at(UNPACKED)
        return folder

    setattr(solidification_job, "save_solidification_run", save_and_hold)  # noqa: B010
    setattr(solidification_input_file, "import_casting_model", hold_and_read_model)  # noqa: B010
    setattr(tempfile, "mkdtemp", make_folder_and_hold)  # noqa: B010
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


def fail_in_the_save(report: JobReport, job: Callable[..., Any], kind: str, *args: Any) -> Any:
    def fail(run: Any, path: Any) -> None:
        Path(path).write_bytes(b"a part of the file")
        if kind == "too large":  # does not pickle by itself
            raise ResultsFileTooLargeError("too large", size_bytes=2, limit_bytes=1)
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    setattr(solidification_job, "save_solidification_run", fail)  # noqa: B010
    return job(report, *args)


def fail_in_the_sheet(
    report: JobReport, job: Callable[..., Any], also_in_the_save: bool, *args: Any
) -> Any:
    """Fail while the page of the run is made, and if asked for in the save after it, too."""

    def fail(*_args: object, **_kwargs: object) -> str:
        raise ValueError("no page today")

    setattr(solidification_sheet, "render_solidification_page", fail)  # noqa: B010
    if also_in_the_save:
        return fail_in_the_save(report, job, "disk", *args)
    return job(report, *args)


def refuse_new_folders(error_number: int, *, after: str | None = None) -> Callable[..., None]:
    """A ``Path.mkdir`` for which no folder of a save can be made.

    So a folder looks whose permission is missing or whose disk is read-only, also for root and on
    Windows. With ``after`` it is so only once that file exists.
    """
    mkdir = Path.mkdir

    def refuse(path: Path, *args: Any, **kwargs: Any) -> None:
        if path.name.startswith(".mrf-") and (after is None or os.path.exists(after)):
            raise OSError(error_number, os.strerror(error_number), str(path))
        mkdir(path, *args, **kwargs)

    return refuse


def with_refused_folders(
    report: JobReport, job: Callable[..., Any], error_number: int, after: str | None, *args: Any
) -> Any:
    setattr(Path, "mkdir", refuse_new_folders(error_number, after=after))  # noqa: B010
    return job(report, *args)


def refuse_the_save(
    report: JobReport, job: Callable[..., Any], error_number: int, folder_too: bool, *args: Any
) -> Any:
    """Fail an overwriting save, and if asked for refuse the folder from then on, too."""

    def fail(run: Any, path: Any) -> None:
        if folder_too:
            setattr(Path, "mkdir", refuse_new_folders(error_number))  # noqa: B010
        raise OSError(error_number, os.strerror(error_number), str(path))

    setattr(solidification_job, "save_solidification_run", fail)  # noqa: B010
    return job(report, *args)


def lose_the_network_in_the_save(report: JobReport, job: Callable[..., Any], *args: Any) -> Any:
    """Fail the save, after which no path can be resolved, as on Windows without the network."""

    def lost(*_args: object, **_kwargs: object) -> Any:
        raise OSError(errno.EINVAL, "The specified network name is no longer available")

    def save(*_args: object) -> None:
        setattr(os.path, "realpath", lost)  # noqa: B010 - mypy refuses the assignment
        lost()

    setattr(solidification_job, "save_solidification_run", save)  # noqa: B010
    return job(report, *args)


def with_value(
    report: JobReport, job: Callable[..., Any], name: str, value: object, *args: Any
) -> Any:
    """Run ``job`` with another ``value`` of a constant of its module."""
    setattr(solidification_job, name, value)
    return job(report, *args)


def modules_after(report: JobReport, job: Callable[..., Any], *args: Any) -> list[str]:
    job(report, *args)
    return sorted(sys.modules)


def _process_ids() -> list[int | None]:
    return [process.pid for process in multiprocessing.active_children()]


class _ProcessesReport:
    """The report of a job that notes the processes of the child when a stage starts."""

    def __init__(self, report: JobReport) -> None:
        self._report = report
        self.at_stage: dict[str, list[int | None]] = {}

    def __call__(self, message: Any) -> None:
        if isinstance(message, str):
            self.at_stage[message] = _process_ids()
        self._report(message)

    def temporary_path(self, path: str) -> None:
        self._report.temporary_path(path)

    def wait_for_go_ahead(self) -> None:
        self._report.wait_for_go_ahead()


def processes_at_the_stages(
    report: JobReport, job: Callable[..., Any], model: Path, *args: Any
) -> tuple[dict[str, list[int | None]], list[int | None]]:
    """The processes that the child of ``job`` has at each stage, and after it reads ``model``."""
    noting = _ProcessesReport(report)
    job(noting, *args)
    import_casting_model(model, None, registry=build_reader_registry())
    return noting.at_stage, _process_ids()
