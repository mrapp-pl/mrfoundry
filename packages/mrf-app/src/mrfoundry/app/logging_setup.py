"""Logging configuration of the desktop app and the CLI.

Both attach handlers to the ``mrfoundry`` logger (the parent of every module logger of the
project), never to the root logger, and both are idempotent: calling a setup function again
replaces the handler it added earlier instead of adding a second one.

* The desktop app logs to a rotating file in the per-user app data folder
  (:func:`configure_file_logging`). The windowed installer build has no stderr, so the file
  is the only place a traceback survives; :func:`install_excepthooks` sends uncaught
  exceptions (also those of Qt slots and threads) there too. A failed rotation (on Windows,
  another app instance holding the file open) never loses records: the handler keeps
  appending to the current file and tries to rotate again later. A file that cannot be
  written (full disk) gives one line on stderr, not a traceback per record.
* The CLI keeps stderr to one line per message (:func:`configure_cli_logging`): warnings
  and errors logged without a traceback are shown; tracebacks go to stderr only with
  ``--verbose``.

This module does not import Qt, so the CLI can use it without a display.
"""

from __future__ import annotations

import contextlib
import io
import logging
import logging.handlers
import sys
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Final, cast

__all__ = [
    "LOG_FILE_NAME",
    "ROOT_LOGGER_NAME",
    "configure_cli_logging",
    "configure_file_logging",
    "current_log_file",
    "install_excepthooks",
    "log_file_write_error",
]

ROOT_LOGGER_NAME: Final = "mrfoundry"
"""Name of the parent logger of all project loggers."""

LOG_FILE_NAME: Final = "mrfoundry.log"
"""File name of the desktop app's log."""

LOG_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_MAX_LOG_BYTES: Final = 1_000_000
"""Size at which the log file is rotated."""

_BACKUP_COUNT: Final = 3
"""Number of rotated log files kept next to the current one."""

_ROLLOVER_RETRY_INTERVAL_S: Final = 60.0
"""Time after a failed rotation before the next attempt; records are appended meanwhile."""

_OWN_HANDLER_ATTRIBUTE: Final = "_mrfoundry_owned"
"""Marks the handlers added here, so a repeated setup can find and replace them."""


def _remove_own_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        if getattr(handler, _OWN_HANDLER_ATTRIBUTE, False):
            logger.removeHandler(handler)
            handler.close()


def _add_own_handler(logger: logging.Logger, handler: logging.Handler) -> None:
    setattr(handler, _OWN_HANDLER_ATTRIBUTE, True)
    logger.addHandler(handler)


def _reason(error: OSError) -> str:
    """Return the reason the system gave, without the path that ``str(error)`` may repeat."""
    return error.strerror or str(error)


class _RetryingRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """A rotating file handler that survives a failed rotation and a full disk.

    On Windows a file that another process holds open cannot be renamed, so a second app
    instance makes :meth:`doRollover` raise :class:`PermissionError`. The stock handler
    then drops the record and every later one, because it retries the failing rotation on
    each record with its stream closed. This handler reopens the current file, appends the
    record to it and does not try to rotate again for :data:`_ROLLOVER_RETRY_INTERVAL_S`.

    A failed attempt may already have shifted the older backups by one (``.1`` to ``.2``
    and so on), as the stock rotation does before it renames the current file, so repeated
    failures can drop old backups earlier than successful rotations would (with three
    backups, one more). The current file, which holds the newest records, is never lost.

    When the file cannot be written (for example a full disk), the stock handler prints a
    traceback on stderr for every record. This handler prints one line, drops the record and
    tries again with the next one. As soon as the file can be written, at the latest when the
    handler is closed, a note in it says how many records were lost. If the file still cannot
    be written then, no note is left. An error in the log call itself (for example wrong
    format arguments) is reported as by the stock handler.
    """

    _lost_records: int = 0
    """Number of dropped records that no note in the file tells about yet."""

    _next_rollover_attempt_s: float = float("-inf")
    """:func:`time.monotonic` value before which no rotation is attempted."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            # Formatted outside the inner try: an OSError raised by an argument of the log
            # call is an error of that call, not of the file.
            text = self.format(record) + self.terminator
            try:
                if self._lost_records:
                    self._write_loss_note()
                if self.shouldRollover(record):
                    self.doRollover()
                self._write(text)
            except OSError as error:
                self._drop_record(error)
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        self.acquire()
        try:
            if self._lost_records:  # the last chance to say so
                try:
                    self._write_loss_note()
                except OSError:
                    self._discard_stream()
            super().close()
        finally:
            self.release()

    def write_error(self) -> str | None:
        """Return why the file cannot be written, or ``None`` when no record is being lost.

        After a lost record this tries to write the note about the loss, so the answer is
        right also when no record was logged since the file can be written again.
        """
        self.acquire()
        try:
            if not self._lost_records:
                return None
            try:
                self._write_loss_note()
            except OSError as error:
                self._discard_stream()
                return _reason(error)
            return None
        finally:
            self.release()

    def _write(self, text: str) -> None:
        if self.stream is None:
            self.stream = self._open()
        self.stream.write(text)
        self.stream.flush()

    def _write_loss_note(self) -> None:
        """Say in the file how many records were lost, and start the count anew."""
        note = self._note(
            "%d log record(s) lost here: the log file could not be written", self._lost_records
        )
        # The failed write may have left part of a line, so start a new one. Without such a
        # part this leaves an empty line.
        self._write(self.terminator + note)
        self._lost_records = 0

    def _discard_stream(self) -> None:
        """Close the file without writing what is still in the buffers of the stream.

        Closing the stream itself would try to write the buffered record once more and could
        add a record that is counted as lost.
        """
        stream, self.stream = self.stream, None
        if stream is not None:
            with contextlib.suppress(OSError):
                cast(io.BufferedWriter, stream.buffer).raw.close()

    def _drop_record(self, error: OSError) -> None:
        """Count a record that could not be written; say so on stderr for the first one."""
        self._discard_stream()
        self._lost_records += 1
        if self._lost_records == 1 and sys.stderr is not None:
            with contextlib.suppress(OSError, ValueError):  # stderr is closed or full too
                print(
                    f"warning: cannot write to the log file {self.baseFilename}: {_reason(error)}",
                    file=sys.stderr,
                )

    def _note(self, message: str, *args: object) -> str:
        """Return a warning of this handler itself as a line for the log file."""
        record = logging.makeLogRecord(
            {
                "name": __name__,
                "levelno": logging.WARNING,
                "levelname": logging.getLevelName(logging.WARNING),
                "msg": message,
                "args": args,
            }
        )
        return self.format(record) + self.terminator

    def shouldRollover(self, record: logging.LogRecord) -> bool:
        if time.monotonic() < self._next_rollover_attempt_s:
            return False
        return bool(super().shouldRollover(record))

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except OSError as error:
            self._next_rollover_attempt_s = time.monotonic() + _ROLLOVER_RETRY_INTERVAL_S
            if self.stream is None:  # closed by the failed rotation
                self.stream = self._open()
            # Say in the file itself why it grows past its size limit.
            self.stream.write(
                self._note(
                    "log rotation failed (%s); appending to this file, next try in %g s",
                    error,
                    _ROLLOVER_RETRY_INTERVAL_S,
                )
            )


def configure_file_logging(folder: Path, level: int = logging.INFO) -> Path:
    """Log the project's records to a rotating file in ``folder`` and return its path.

    Creates ``folder`` if needed. If the file cannot be rotated (another app instance holds
    it open on Windows), records are still appended to it. While it cannot be written (full
    disk), records are lost: one line on stderr says so, and a note in the file once it can be
    written again. A character that UTF-8 cannot hold (a byte of a file name that is not valid
    UTF-8) is written as an escape such as ``\\udcff``. Safe to call repeatedly: the handler of
    an earlier call is replaced, so records are never written twice.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOG_FILE_NAME
    handler = _RetryingRotatingFileHandler(
        path,
        maxBytes=_MAX_LOG_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
        # A byte of a file name that is not UTF-8 reaches the log as a lone surrogate, which
        # "strict" refuses: the whole record would be lost.
        errors="backslashreplace",
    )
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    _remove_own_handlers(logger)
    logger.setLevel(level)
    _add_own_handler(logger, handler)
    return path


def current_log_file() -> Path | None:
    """Return the path of the log file configured by :func:`configure_file_logging`, if any."""
    for handler in logging.getLogger(ROOT_LOGGER_NAME).handlers:
        if getattr(handler, _OWN_HANDLER_ATTRIBUTE, False) and isinstance(
            handler, logging.handlers.RotatingFileHandler
        ):
            return Path(handler.baseFilename)
    return None


def log_file_write_error() -> str | None:
    """Return why the file of :func:`current_log_file` cannot be written now, if so.

    ``None`` means that no record is being lost, or that no log file is configured. A full
    disk is noticed when a record is lost, not before.
    """
    for handler in logging.getLogger(ROOT_LOGGER_NAME).handlers:
        if isinstance(handler, _RetryingRotatingFileHandler):
            return handler.write_error()
    return None


def configure_cli_logging(*, verbose: bool) -> None:
    """Set up logging for the CLI.

    With ``verbose``, records (tracebacks included) go to the current ``sys.stderr``.
    Without it, only warnings and errors logged *without* a traceback reach stderr, as
    ``level: message`` lines. A record with a traceback is dropped, so the CLI's own
    one-line error is not preceded by a traceback or a duplicate line, and Python's
    last-resort handler never fires.
    """
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    _remove_own_handlers(logger)
    handler = logging.StreamHandler(sys.stderr)
    if verbose:
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.setLevel(logging.INFO)
    else:
        handler.setLevel(logging.WARNING)
        handler.addFilter(lambda record: record.exc_info is None)
        handler.setFormatter(_LowercaseLevelFormatter("%(levelname)s: %(message)s"))
    _add_own_handler(logger, handler)


class _LowercaseLevelFormatter(logging.Formatter):
    """Format the level name in lower case, like the CLI's own ``warning:`` lines."""

    def format(self, record: logging.LogRecord) -> str:
        record = logging.makeLogRecord(record.__dict__)
        record.levelname = record.levelname.lower()
        return super().format(record)


_hooks_installed = False


def install_excepthooks() -> None:
    """Log uncaught exceptions of the main thread and of other threads (once).

    PySide6 reports an exception raised in a slot through :data:`sys.excepthook`, so a
    failing GUI callback ends up in the log file too. The previous hooks are still called.
    Repeated calls do nothing.
    """
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    logger = logging.getLogger(f"{ROOT_LOGGER_NAME}.uncaught")
    previous_hook = sys.excepthook
    previous_thread_hook = threading.excepthook

    def log_uncaught(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        logger.critical("uncaught exception", exc_info=(exc_type, exc_value, exc_traceback))
        previous_hook(exc_type, exc_value, exc_traceback)

    def log_uncaught_in_thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            thread_name = args.thread.name if args.thread is not None else "unknown"
            logger.critical(
                "uncaught exception in thread %s",
                thread_name,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        previous_thread_hook(args)

    sys.excepthook = log_uncaught
    threading.excepthook = log_uncaught_in_thread
