"""Unexpected exceptions are reported by the analysis worker and the CLI, not swallowed."""

import logging
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.app.analysis_worker import AnalysisWorker
from mrfoundry.workflow import StageReporter


def _run_worker(job: object) -> tuple[list[BaseException], list[object]]:
    """Run the worker's ``run`` in this thread (no event loop, no window) and collect signals."""
    worker = AnalysisWorker(job)  # type: ignore[arg-type]
    failed: list[BaseException] = []
    succeeded: list[object] = []
    worker.failed.connect(failed.append)
    worker.succeeded.connect(succeeded.append)
    worker.run()
    return failed, succeeded


def test_worker_emits_failed_for_an_unexpected_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def job(report_stage: StageReporter) -> object:
        raise TypeError("bad operand")

    with caplog.at_level(logging.ERROR, logger="mrfoundry.app.analysis_worker"):
        failed, succeeded = _run_worker(job)
    assert len(failed) == 1
    assert isinstance(failed[0], TypeError)
    assert str(failed[0]) == "bad operand"
    assert succeeded == []
    assert any(r.exc_info for r in caplog.records)


def test_worker_passes_known_exceptions_on() -> None:
    error = ValueError("no model")

    def job(report_stage: StageReporter) -> object:
        raise error

    failed, succeeded = _run_worker(job)
    assert failed == [error]
    assert succeeded == []


def test_worker_emits_succeeded_with_the_result() -> None:
    failed, succeeded = _run_worker(lambda report_stage: 42)
    assert failed == []
    assert succeeded == [42]


def test_cli_reports_an_unexpected_exception_on_one_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    def boom(args: object, out: object, err: object) -> int:
        raise TypeError("bad operand")

    monkeypatch.setattr(cli, "_info", boom)
    with caplog.at_level(logging.ERROR, logger="mrfoundry.app.cli"):
        code = cli.main(["info", str(tmp_path / "x.mrcast")])
    assert code == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert err.strip().splitlines() == ["error: unexpected TypeError: bad operand"]
    assert any(r.exc_info for r in caplog.records)
