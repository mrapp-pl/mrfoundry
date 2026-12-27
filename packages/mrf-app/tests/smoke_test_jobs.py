"""Jobs for ``test_smoke_test_child_process.py`` that replace the analysis in the child process.

A separate module for the reason given in ``solver_process_jobs.py``: the child process imports
the jobs by name.
"""

import os
import time
from pathlib import Path
from typing import Any

from mrfoundry.app import child_jobs
from mrfoundry.app.solver_process import JobReport


def hang(report: JobReport, *args: Any) -> None:
    """Report one stage and then nothing, for longer than any test waits."""
    report("model_import")
    time.sleep(600.0)


def crash(report: JobReport, *args: Any) -> None:
    """End the process without an answer, before it made its temporary model file."""
    report("model_import")
    os._exit(3)


def leave_a_file_next_to_the_project(report: JobReport, project: Path, *args: Any) -> Any:
    """The analysis of a project, with a file that the child does not name to its parent."""
    (project.parent / "left.tmp").write_bytes(b"left")
    return child_jobs._analyze_and_store_job(report, project, *args)


def change_the_project_first(report: JobReport, project: Path, *args: Any) -> Any:
    """The analysis of a project that changes the project file before it asks."""
    with project.open("ab") as file:
        file.write(b"changed")
    return child_jobs._analyze_and_store_job(report, project, *args)
