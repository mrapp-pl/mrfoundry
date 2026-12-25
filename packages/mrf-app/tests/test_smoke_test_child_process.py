"""The smoke test's check of the analysis in a child process, with real child processes."""

import faulthandler
import importlib
import io
import multiprocessing
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from multiprocessing import resource_tracker, spawn
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import analysis_worker, child_jobs, smoke_test, solver_process
from mrfoundry.app.smoke_test import _Log, run_smoke_test

# The child inherits ``sys.path`` and imports the jobs from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
jobs = importlib.import_module("smoke_test_jobs")

_WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "build-windows.yml"


@pytest.fixture(autouse=True)
def _nothing_left() -> Iterator[None]:
    """Every check must end its child processes and give back the folder for temporary files."""
    previous = tempfile.tempdir
    yield
    try:
        names = [child.name for child in multiprocessing.active_children()]
        assert solver_process.PROCESS_NAME not in names
        assert tempfile.tempdir == previous
    finally:
        solver_process._end_live_processes()


def _run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, limit_s: float | None = None
) -> tuple[int, str]:
    """The exit code and the log of a smoke test that runs only the check of the child process."""
    for name in dir(smoke_test):
        if name.startswith("_check_") and name != "_check_child_process":
            monkeypatch.setattr(smoke_test, name, lambda *_args: None)
    # No real watchdog in the pytest process, whose own fault handler stays as it is.
    for name in ("enable", "dump_traceback_later", "cancel_dump_traceback_later", "disable"):
        monkeypatch.setattr(faulthandler, name, lambda *_args, **_kwargs: None)
    if limit_s is not None:
        monkeypatch.setattr(smoke_test, "CHILD_PROCESS_LIMIT_S", limit_s)
    log_path = tmp_path / "smoke.log"
    code = run_smoke_test(["mrf-app"], log_path)
    return code, log_path.read_text(encoding="utf-8")


def _second_job_runs(monkeypatch: pytest.MonkeyPatch, job: Callable[..., Any]) -> None:
    """Let the analysis that the check cancels run ``job`` in the child instead."""
    real = analysis_worker.project_analysis_job
    made: list[object] = []

    def make(*args: Any, **kwargs: Any) -> Any:
        if made:
            monkeypatch.setattr(child_jobs, "_analyze_and_store_job", job)
        made.append(None)
        return real(*args, **kwargs)

    monkeypatch.setattr(analysis_worker, "project_analysis_job", make)


def test_the_check_logs_the_line_that_the_windows_build_expects() -> None:
    stream = io.StringIO()
    smoke_test._check_child_process(_Log(stream))

    patterns = re.findall(r"-Pattern '(child process: [^']+)'", _WORKFLOW.read_text("utf-8"))
    assert len(patterns) == 1
    assert re.search(patterns[0], stream.getvalue().rstrip("\n"))


def test_a_child_that_cannot_start_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    if sys.platform != "win32":
        # It is started with the same executable: a broken one would affect the tests after this.
        resource_tracker.ensure_running()
    real = analysis_worker.project_analysis_job
    missing = str(tmp_path / "missing-program")
    program = missing if sys.platform == "win32" else os.fsencode(missing)

    def without_program(*args: Any, **kwargs: Any) -> Any:
        # Only now: the check itself has read a STEP file before, in a child process as well.
        monkeypatch.setattr(spawn, "_python_exe", program)
        return real(*args, **kwargs)

    monkeypatch.setattr(analysis_worker, "project_analysis_job", without_program)

    code, log = _run(monkeypatch, tmp_path)

    assert code == 1
    assert "FAILED: RuntimeError: the analysis in the child process failed: " in log
    assert "PASSED" not in log


def test_a_child_that_hangs_fails_the_run_at_the_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(child_jobs, "_analyze_and_store_job", jobs.hang)
    start_s = time.perf_counter()

    code, log = _run(monkeypatch, tmp_path, limit_s=10.0)

    assert code == 1
    assert "FAILED: RuntimeError: the child process did not finish in time" in log
    assert "the last stage was 'model_import'" in log
    assert time.perf_counter() - start_s < 10.0 + smoke_test._CHILD_END_WAIT_S + 10.0


def test_the_limits_end_before_the_watchdog_and_the_workflow() -> None:
    limit_s = smoke_test.CHILD_PROCESS_LIMIT_S + smoke_test._CHILD_END_WAIT_S
    assert limit_s < smoke_test.SMOKE_TEST_TIMEOUT_S
    match = re.search(r'SMOKE_TIMEOUT_MS: "(\d+)"', _WORKFLOW.read_text("utf-8"))
    assert match is not None
    assert int(match.group(1)) / 1000 > smoke_test.SMOKE_TEST_TIMEOUT_S


def test_an_analysis_that_is_not_stored_fails_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke_test, "_run_child_job", lambda *_args: None)
    with pytest.raises(RuntimeError, match="is not in the project file"):
        smoke_test._check_child_process(_Log(io.StringIO()))


def test_a_refused_cancel_fails_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(child_jobs.ChildJob, "cancel", lambda _job: False)
    with pytest.raises(RuntimeError, match="was refused"):
        smoke_test._check_child_process(_Log(io.StringIO()))


@pytest.mark.parametrize(
    ("job", "message"),
    [
        (jobs.leave_a_file_next_to_the_project, r"temporary files are left .*: left\.tmp"),
        (jobs.change_the_project_first, "changed the project file"),
    ],
)
def test_a_trace_of_the_canceled_analysis_fails_the_check(
    monkeypatch: pytest.MonkeyPatch, job: Callable[..., Any], message: str
) -> None:
    _second_job_runs(monkeypatch, job)
    with pytest.raises(RuntimeError, match=message):
        smoke_test._check_child_process(_Log(io.StringIO()))
