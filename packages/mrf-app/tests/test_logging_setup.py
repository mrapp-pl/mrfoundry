"""Logging set-up: a rotating log file for the desktop app, one-line errors in the CLI."""

import logging
import logging.handlers
import os
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import cli, logging_setup
from mrfoundry.app import main as app_main
from mrfoundry.app.logging_setup import (
    LOG_FILE_NAME,
    ROOT_LOGGER_NAME,
    configure_file_logging,
    current_log_file,
    install_excepthooks,
)
from mrfoundry.app.main import setup_logging

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


@pytest.fixture(autouse=True)
def _restore_project_logger(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give every test a clean ``mrfoundry`` logger and restore it afterwards.

    Also restores the file logging failure that ``setup_logging`` records for Help > About,
    so a failed set-up here does not change the About text of later tests.
    """
    saved = getattr(app_main, "_file_logging_off", None)
    monkeypatch.setattr(app_main, "_file_logging_off", saved, raising=False)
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


def test_cli_without_verbose_still_shows_warnings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def warn(args: object, out: object, err: object) -> int:
        logging.getLogger("mrfoundry.example").warning("grid is coarse")
        logging.getLogger("mrfoundry.example").info("not shown")
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_info", warn)
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers.clear()
    try:
        code = cli.main(["info", str(tmp_path / "x.mrcast")])
    finally:
        root.handlers[:] = saved
    assert code == cli.EXIT_OK
    assert capsys.readouterr().err.splitlines() == ["warning: grid is coarse"]


def test_setup_logging_survives_an_unwritable_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(logging_setup, "_hooks_installed", True)  # leave the hooks alone
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    assert setup_logging(blocker / "logs") is None
    assert current_log_file() is None
    assert "file logging is off" in capsys.readouterr().err


def test_setup_logging_returns_the_log_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logging_setup, "_hooks_installed", True)
    assert setup_logging(tmp_path) == tmp_path / LOG_FILE_NAME


def _about_text_after_setup_logging(
    folder: Path,
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: "Callable[[QApplication, MainWindow], None]",
) -> tuple[str, str]:
    """Run ``setup_logging(folder)``, then return the English and Polish About texts."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    setup_logging(folder)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en")
    try:
        english = window.about_text()
        window.set_language("pl")
        polish = window.about_text()
    finally:
        window.set_language("en")
        dispose_window(qapp, window)
    return english, polish


@pytest.mark.gui
def test_about_says_why_no_log_file_is_written_when_the_folder_cannot_be_written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    qapp: "QApplication",
    dispose_window: "Callable[[QApplication, MainWindow], None]",
) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    monkeypatch.setattr(logging_setup, "_hooks_installed", True)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    folder = blocker / "logs"
    # NotADirectoryError on POSIX; FileExistsError on Windows (mkdir of the parent).
    with pytest.raises((NotADirectoryError, FileExistsError, FileNotFoundError)) as raised:
        folder.mkdir(parents=True)
    error = str(raised.value)  # what configure_file_logging(folder) fails with
    english, polish = _about_text_after_setup_logging(folder, qapp, tmp_path, dispose_window)

    source = "No log file is written: cannot write to {folder}: {error}"
    assert english.endswith("\n\n" + source.format(folder=folder, error=error))
    assert "Log file:" not in english
    # A console start still gets the stderr line.
    assert "warning: file logging is off" in capsys.readouterr().err
    # The Polish text comes from the compiled translation file, not from this test.
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    translation = translator.translate("MainWindow", source)
    assert translation, "untranslated"
    assert translation != source, "untranslated"
    assert polish.endswith("\n\n" + translation.format(folder=folder, error=error))


@pytest.mark.gui
def test_about_forgets_the_failure_after_a_successful_set_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qapp: "QApplication",
    dispose_window: "Callable[[QApplication, MainWindow], None]",
) -> None:
    monkeypatch.setattr(logging_setup, "_hooks_installed", True)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    assert setup_logging(blocker / "logs") is None
    english, _ = _about_text_after_setup_logging(tmp_path / "logs", qapp, tmp_path, dispose_window)
    assert english.endswith(f"\n\nLog file: {tmp_path / 'logs' / LOG_FILE_NAME}")
    assert "No log file" not in english


def test_setup_logging_prints_nothing_without_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The windowed build has no stderr; the failure must not go to stdout or raise."""
    monkeypatch.setattr(logging_setup, "_hooks_installed", True)
    monkeypatch.setattr(sys, "stderr", None)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    assert setup_logging(blocker / "logs") is None
    assert getattr(app_main, "_file_logging_off", None) is not None
    assert capsys.readouterr().out == ""


def test_uncaught_exceptions_are_logged_to_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc_info: calls.append("main"))
    monkeypatch.setattr(threading, "excepthook", lambda args: calls.append("thread"))
    monkeypatch.setattr(logging_setup, "_hooks_installed", False)
    path = configure_file_logging(tmp_path)
    install_excepthooks()
    hook = sys.excepthook
    install_excepthooks()  # idempotent
    assert sys.excepthook is hook

    try:
        raise KeyError("slot failed")
    except KeyError:
        sys.excepthook(*sys.exc_info())

    def fail() -> None:
        raise RuntimeError("thread failed")

    thread = threading.Thread(target=fail, name="worker-x")
    thread.start()
    thread.join()

    _flush(logging.getLogger(ROOT_LOGGER_NAME))
    text = path.read_text(encoding="utf-8")
    assert "CRITICAL mrfoundry.uncaught: uncaught exception" in text
    assert "KeyError: 'slot failed'" in text
    assert "uncaught exception in thread worker-x" in text
    assert "RuntimeError: thread failed" in text
    assert calls == ["main", "thread"]


def _record_count(path: Path) -> int:
    return path.read_text(encoding="utf-8").count("record ")


def _lock_like_windows(monkeypatch: pytest.MonkeyPatch, locked: Path) -> None:
    """Make renaming ``locked`` fail as on Windows when another process holds it open.

    Other files (the backups) are renamed normally, as on Windows.
    """
    real_rename = os.rename

    def windows_rename(src: str, dst: str) -> None:
        if Path(src) == locked:
            raise PermissionError(32, "The process cannot access the file", src)
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", windows_rename)


def _file_handler() -> logging.handlers.RotatingFileHandler:
    (handler,) = logging.getLogger(ROOT_LOGGER_NAME).handlers
    assert isinstance(handler, logging.handlers.RotatingFileHandler)
    return handler


def test_a_failed_rotation_loses_no_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logging_setup, "_MAX_LOG_BYTES", 200)
    monkeypatch.setattr(logging, "raiseExceptions", False)  # as in the windowed build
    path = configure_file_logging(tmp_path)
    _lock_like_windows(monkeypatch, path)
    logger = logging.getLogger("mrfoundry.demo")
    for i in range(20):
        logger.warning("record %d %s", i, "x" * 40)
    _flush(logging.getLogger(ROOT_LOGGER_NAME))
    text = path.read_text(encoding="utf-8")
    assert _record_count(path) == 20
    assert text.count("log rotation failed") == 1  # one note, no retry within the interval
    assert not (tmp_path / f"{LOG_FILE_NAME}.1").exists()


def test_rotation_is_retried_after_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logging_setup, "_MAX_LOG_BYTES", 200)
    monkeypatch.setattr(logging, "raiseExceptions", False)
    path = configure_file_logging(tmp_path)
    # Backups of earlier runs: .1 is the newest, .3 the oldest.
    for number, content in ((1, "A"), (2, "B"), (3, "C")):
        (tmp_path / f"{LOG_FILE_NAME}.{number}").write_text(content, encoding="utf-8")
    logger = logging.getLogger("mrfoundry.demo")
    with monkeypatch.context() as patch:
        _lock_like_windows(patch, path)
        for i in range(10):
            logger.warning("record %d %s", i, "x" * 40)
    # The other instance has closed the file, but the retry interval has not passed yet.
    logger.warning("record 10 %s", "x" * 40)
    _flush(logging.getLogger(ROOT_LOGGER_NAME))
    assert _record_count(path) == 11
    # The failed attempt shifted the backups, as the stock rotation does before it renames
    # the current file.
    assert not (tmp_path / f"{LOG_FILE_NAME}.1").exists()
    assert (tmp_path / f"{LOG_FILE_NAME}.2").read_text(encoding="utf-8") == "A"
    assert (tmp_path / f"{LOG_FILE_NAME}.3").read_text(encoding="utf-8") == "B"
    # Once the interval has passed, the next record rotates the grown file.
    _file_handler()._next_rollover_attempt_s = float("-inf")  # type: ignore[attr-defined]
    logger.warning("record 11 %s", "x" * 40)
    _flush(logging.getLogger(ROOT_LOGGER_NAME))
    backup = tmp_path / f"{LOG_FILE_NAME}.1"
    assert _record_count(backup) == 11
    assert _record_count(path) == 1
    assert (tmp_path / f"{LOG_FILE_NAME}.3").read_text(encoding="utf-8") == "A"
