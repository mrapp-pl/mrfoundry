"""Jobs that hold the real ones of ``child_jobs.py`` at a chosen point or make them fail.

For ``test_child_jobs.py`` and ``test_main_window_cancel.py``. A separate module for the reason
given in ``solver_process_jobs.py``: the child process imports the jobs by name. What a job
patches here is patched in the child process only.
"""

import os
import sys
import tempfile
import time
from collections.abc import Callable
from typing import Any

from mrfoundry.app import child_jobs
from mrfoundry.app.solver_process import JobReport
from mrfoundry.workflow import (
    STAGE_DISTANCE_FIELD,
    AnalysisTooLargeToStoreError,
    run_distance_analysis,
)


def process_id(report: JobReport) -> int:
    return os.getpid()


def report_a_stage(report: JobReport) -> int:
    report(STAGE_DISTANCE_FIELD)
    return os.getpid()


def other_temporary_folder(report: JobReport, folder: str) -> str:
    tempfile.tempdir = folder
    return folder


def loaded_modules(report: JobReport) -> list[str]:
    return sorted(sys.modules)


def analyze_and_pause_in_the_save(report: JobReport, seconds: float, *args: Any) -> Any:
    """The analysis of a project; it pauses when the new file is written but not yet in place."""
    replace: Callable[..., None] = os.replace

    def replace_later(source: str, target: str) -> None:
        report("ready to replace")
        time.sleep(seconds)
        replace(source, target)

    setattr(os, "replace", replace_later)  # noqa: B010 - mypy refuses the assignment
    return child_jobs._analyze_and_store_job(report, *args)


def analyze_and_hold_at_the_distance_field(report: JobReport, *args: Any) -> Any:
    """The analysis of a project; it reports the stage "distance field" and waits to be ended."""

    def analyze_and_hold(*args: Any, report_stage: Callable[[str], None], **kwargs: Any) -> Any:
        def report_and_hold(stage: str) -> None:
            report_stage(stage)
            if stage == STAGE_DISTANCE_FIELD:
                time.sleep(600.0)

        return run_distance_analysis(*args, report_stage=report_and_hold, **kwargs)

    setattr(child_jobs, "run_distance_analysis", analyze_and_hold)  # noqa: B010 - as above
    return child_jobs._analyze_and_store_job(report, *args)


def analyze_with_a_failing_save(report: JobReport, error: str, *args: Any) -> Any:
    """The analysis of a project whose result does not fit in the file or in memory."""

    def fail(*args: Any, **kwargs: Any) -> None:
        if error == "too large":
            raise AnalysisTooLargeToStoreError(3_000_000_000, 2_000_000_000)
        raise MemoryError("Unable to allocate 3.00 GiB")

    setattr(child_jobs, "run_distance_analysis", fail)  # noqa: B010 - as above
    return child_jobs._analyze_and_store_job(report, *args)


def analyze_and_report_new_files(report: JobReport, folder: str, *args: Any) -> bool:
    """The analysis of a project; it reports every file it opens for writing under ``folder``."""

    def hook(event: str, arguments: tuple[Any, ...]) -> None:
        if event == "open" and arguments[2] & os.O_CREAT and str(arguments[0]).startswith(folder):
            report(f"new:{arguments[0]}")

    sys.addaudithook(hook)
    child_jobs._analyze_and_store_job(report, *args)
    return True


def analyze_and_fail_at_the_flat_walls(report: JobReport, *args: Any) -> Any:
    """The analysis of a model; the comparison of its flat walls runs out of memory."""

    def fail(*args: Any) -> None:
        raise MemoryError("no room for the walls")

    setattr(child_jobs, "flat_walls_text", fail)  # noqa: B010 - as above
    return child_jobs._analyze_model_job(report, *args)
