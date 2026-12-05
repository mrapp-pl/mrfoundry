"""User-facing, translatable texts for the errors that reach the dialogs of the window.

The libraries and the CLI raise exceptions with English technical messages. The window
must not show them in a translated UI: it shows :func:`describe_error` instead and writes
the technical detail to the log (:func:`log_error`).
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication

from mrfoundry.geometry.model_readers import ModelImportError, UnsupportedFormatError
from mrfoundry.project import (
    ArchiveTooLargeError,
    CorruptedProjectError,
    ProjectFileError,
    UnsafeArchiveError,
    UnsupportedSchemaVersionError,
)

__all__ = ["describe_error", "log_error"]


def describe_error(error: BaseException) -> str:
    """Return a short description of ``error`` in the current UI language.

    The text never contains the exception's own (English) message. The more specific
    classes are checked first.
    """
    if isinstance(error, MemoryError):
        return QCoreApplication.translate(
            "ErrorTexts", "Not enough memory. Try a coarser resolution or close other programs."
        )
    if isinstance(error, UnsupportedSchemaVersionError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project was created by an unsupported version of mrFOUNDRY."
        )
    if isinstance(error, UnsafeArchiveError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project file contains unsafe paths and was not opened."
        )
    if isinstance(error, ArchiveTooLargeError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project would be too large when unpacked."
        )
    if isinstance(error, CorruptedProjectError):
        return QCoreApplication.translate(
            "ErrorTexts", "The file is damaged or is not a valid mrFOUNDRY project."
        )
    if isinstance(error, ProjectFileError):
        return QCoreApplication.translate(
            "ErrorTexts", "The project file could not be read or written."
        )
    if isinstance(error, UnsupportedFormatError):
        return QCoreApplication.translate("ErrorTexts", "This file format is not supported.")
    if isinstance(error, ModelImportError):
        return QCoreApplication.translate(
            "ErrorTexts", "The file is damaged or is not a valid casting model."
        )
    if isinstance(error, FileNotFoundError):
        return QCoreApplication.translate("ErrorTexts", "The file was not found.")
    if isinstance(error, PermissionError):
        return QCoreApplication.translate("ErrorTexts", "Access to the file was denied.")
    if isinstance(error, OSError):
        return QCoreApplication.translate(
            "ErrorTexts", "A file operation failed (disk, permissions, or the file is in use)."
        )
    if isinstance(error, KeyError):
        return QCoreApplication.translate("ErrorTexts", "The stored data is incomplete.")
    if isinstance(error, ValueError):
        return QCoreApplication.translate("ErrorTexts", "The data is not valid for this operation.")
    if isinstance(error, RuntimeError):
        return QCoreApplication.translate("ErrorTexts", "An internal error occurred.")
    return QCoreApplication.translate("ErrorTexts", "An unexpected error occurred.")


def log_error(logger: logging.Logger, what: str, error: BaseException) -> None:
    """Log that ``what`` failed, with the technical (English) detail and the traceback."""
    logger.error("%s: %s: %s", what, type(error).__name__, error, exc_info=error)
