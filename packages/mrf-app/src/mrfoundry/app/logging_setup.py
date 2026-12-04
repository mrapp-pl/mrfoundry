"""Logging configuration of the desktop app and the CLI.

Both attach handlers to the ``mrfoundry`` logger (the parent of every module logger of the
project), never to the root logger, and both are idempotent: calling a setup function again
replaces the handler it added earlier instead of adding a second one.

* The desktop app logs to a rotating file in the per-user app data folder
  (:func:`configure_file_logging`). The windowed installer build has no stderr, so the file
  is the only place a traceback survives.
* The CLI keeps stderr to one line per error (:func:`configure_cli_logging`); tracebacks go
  to stderr only with ``--verbose``.

This module does not import Qt, so the CLI can use it without a display.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Final

__all__ = [
    "LOG_FILE_NAME",
    "ROOT_LOGGER_NAME",
    "configure_cli_logging",
    "configure_file_logging",
    "current_log_file",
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
    Without it, a null handler swallows them, so Python's last-resort handler does not print
    a traceback before the CLI's one-line error.
    """
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    _remove_own_handlers(logger)
    if verbose:
        handler: logging.Handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.setLevel(logging.INFO)
    else:
        handler = logging.NullHandler()
    _add_own_handler(logger, handler)
