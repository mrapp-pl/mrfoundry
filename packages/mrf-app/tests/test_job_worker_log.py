"""What ``JobWorker`` writes to the log when a job fails.

A mistake in a file of the user gives one line without a traceback. A programming error keeps its
traceback, also that of the child process.
"""

import importlib
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import background_jobs
from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.gating_input_file import GatingInputFileError
from mrfoundry.app.solidification_input_file import SolidificationInputFileError
from mrfoundry.core.materials import MaterialLoadError
from mrfoundry.core.profile import ProfileLoadError, ProfileResolutionError
from mrfoundry.solid.results_file import CorruptedResultsFileError, ResultsFileTooLargeError
from mrfoundry.workflow import StageReporter

# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("solver_process_jobs")

_FILE = Path("in.toml")


def _error_of(job: Callable[..., Any], *args: object, in_child: bool) -> BaseException:
    """The error with which ``job(report, *args)`` ends in a worker that runs in this thread."""

    def in_thread(report_stage: StageReporter) -> object:
        return job(report_stage, *args)

    worker = JobWorker(ChildJob(job, args, lambda received: received) if in_child else in_thread)
    failed: list[BaseException] = []
    worker.failed.connect(failed.append)
    worker.run()
    (error,) = failed
    return error


def _log_lines(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str, bool]]:
    """Level, text and "has a traceback" of what the worker logged."""
    return [
        (record.levelno, record.getMessage(), record.exc_info is not None)
        for record in caplog.records
        if record.name == background_jobs.__name__
    ]


@pytest.mark.parametrize("in_child", [False, True], ids=["thread", "child"])
def test_a_mistake_in_an_input_file_is_logged_without_a_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, in_child: bool
) -> None:
    path = tmp_path / "in.toml"
    path.write_text("end_time_s = 'x'", "utf-8")
    error = _error_of(jobs.read_solidification_inputs, str(path), in_child=in_child)
    assert type(error) is SolidificationInputFileError
    problem = f"{path}: end_time_s: must be a number, not a string"
    assert str(error) == problem
    text = f"background job failed: SolidificationInputFileError: {problem}"
    assert _log_lines(caplog) == [(logging.WARNING, text, False)]


@pytest.mark.parametrize(
    "error",
    [
        GatingInputFileError(_FILE, "wrong"),
        MaterialLoadError(_FILE, "wrong"),
        ProfileLoadError(_FILE, "wrong"),
        ProfileResolutionError("wrong"),
        CorruptedResultsFileError("wrong"),
        ResultsFileTooLargeError("wrong", size_bytes=2, limit_bytes=1),
    ],
    ids=lambda error: type(error).__name__,
)
def test_the_other_errors_about_a_file_are_logged_without_a_traceback(
    caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    def fail(report_stage: StageReporter) -> object:
        raise error

    assert _error_of(fail, in_child=False) is error
    text = f"background job failed: {type(error).__name__}: {error}"
    assert _log_lines(caplog) == [(logging.WARNING, text, False)]


@pytest.mark.parametrize("in_child", [False, True], ids=["thread", "child"])
def test_a_programming_error_is_logged_with_its_traceback(
    caplog: pytest.LogCaptureFixture, in_child: bool
) -> None:
    error = _error_of(jobs.raise_type_error, "bad operand", in_child=in_child)
    assert type(error) is TypeError
    assert _log_lines(caplog) == [(logging.ERROR, "background job failed unexpectedly", True)]
    # The line of the job itself, which for a child process only its own traceback has.
    assert "in raise_type_error" in caplog.text
    assert "TypeError: bad operand" in caplog.text


def test_every_error_known_by_name_exists() -> None:
    """A renamed or moved class would be logged as unexpected again."""
    for name in background_jobs._INPUT_ERRORS:
        module, _, class_name = name.rpartition(".")
        error_type = getattr(importlib.import_module(module), class_name)
        assert issubclass(error_type, Exception)
        assert f"{error_type.__module__}.{error_type.__qualname__}" == name
