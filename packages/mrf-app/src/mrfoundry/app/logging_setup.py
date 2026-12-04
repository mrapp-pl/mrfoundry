"""Logging configuration of the desktop app and the CLI.

Both attach handlers to the ``mrfoundry`` logger (the parent of every module logger of the
project), never to the root logger, and both are idempotent: calling a setup function again
replaces the handler it added earlier instead of adding a second one.

* The desktop app logs to a rotating file in the per-user app data folder
  (:func:`configure_file_logging`). The windowed installer build has no stderr, so the file
  is the only place a traceback survives; :func:`install_excepthooks` sends uncaught
  exceptions (also those of Qt slots and threads) there too.
* The CLI keeps stderr to one line per message (:func:`configure_cli_logging`): warnings
  and errors logged without a traceback are shown; tracebacks go to stderr only with
  ``--verbose``.

This module does not import Qt, so the CLI can use it without a display.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
from pathlib import Path
from types import TracebackType
from typing import Final

__all__ = [
    "LOG_FILE_NAME",
    "ROOT_LOGGER_NAME",
    "configure_cli_logging",
    "configure_file_logging",
    "current_log_file",
    "install_excepthooks",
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


def configure_file_logging(folder: Path, level: int = logging.INFO) -> Path:
    """Log the project's records to a rotating file in ``folder`` and return its path.

    Creates ``folder`` if needed. Safe to call repeatedly: the handler of an earlier call is
    replaced, so records are never written twice.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOG_FILE_NAME
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=_MAX_LOG_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8"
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
