"""Logging set-up: a rotating log file for the desktop app, one-line errors in the CLI."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.app.logging_setup import (
    LOG_FILE_NAME,
    ROOT_LOGGER_NAME,
    configure_file_logging,
    current_log_file,
)


@pytest.fixture(autouse=True)
def _restore_project_logger() -> Iterator[None]:
    """Give every test a clean ``mrfoundry`` logger and restore it afterwards."""
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    handlers, level = list(logger.handlers), logger.level
    yield
    for handler in list(logger.handlers):
        if handler not in handlers:
            logger.removeHandler(handler)
            handler.close()
    logger.handlers[:] = handlers
    logger.setLevel(level)


def _flush(logger: logging.Logger) -> None:
    for handler in logger.handlers:
        handler.flush()


def test_file_logging_creates_the_folder_and_the_log_file(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "logs"
    path = configure_file_logging(folder)
    assert path == folder / LOG_FILE_NAME
    assert current_log_file() == path
    logger = logging.getLogger("mrfoundry.app.example")
    logger.info("hello log")
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    _flush(logging.getLogger(ROOT_LOGGER_NAME))
    text = path.read_text(encoding="utf-8")
    assert "INFO mrfoundry.app.example: hello log" in text
    assert "ERROR mrfoundry.app.example: failed" in text
    assert "ValueError: boom" in text


def test_file_logging_is_idempotent(tmp_path: Path) -> None:
    configure_file_logging(tmp_path)
    configure_file_logging(tmp_path)
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    assert len(logger.handlers) == 1
    logging.getLogger("mrfoundry.app.example").info("only once")
    _flush(logger)
    assert (tmp_path / LOG_FILE_NAME).read_text(encoding="utf-8").count("only once") == 1


def _boom(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(args: object, out: object, err: object) -> int:
        raise TypeError("bad operand")

    monkeypatch.setattr(cli, "_info", boom)


def test_cli_without_verbose_prints_one_line_and_no_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _boom(monkeypatch)
    # pytest keeps handlers on the root logger, which would hide Python's last-resort handler
    # (the thing the CLI's null handler guards against). Empty the root as a script has it.
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers.clear()
    try:
        code = cli.main(["info", str(tmp_path / "x.mrcast")])
    finally:
        root.handlers[:] = saved
    assert code == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert err.splitlines() == ["error: unexpected TypeError: bad operand"]
    assert "Traceback" not in err


def test_cli_with_verbose_prints_the_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _boom(monkeypatch)
    code = cli.main(["--verbose", "info", str(tmp_path / "x.mrcast")])
    assert code == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "Traceback (most recent call last)" in err
    assert "TypeError: bad operand" in err
    assert err.rstrip().splitlines()[-1] == "error: unexpected TypeError: bad operand"


def test_cli_logging_does_not_pile_up_handlers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _boom(monkeypatch)
    for _ in range(2):
        cli.main(["--verbose", "info", str(tmp_path / "x.mrcast")])
    assert len(logging.getLogger(ROOT_LOGGER_NAME).handlers) == 1
