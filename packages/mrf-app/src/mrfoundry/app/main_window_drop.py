"""Opening a project or starting a new one by dropping a file on the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as`: module-level functions that take the window as
their first argument, ``MainWindow`` imported only for type checking, one-line event handlers
in ``MainWindow`` that call the functions here, and translated texts in the ``MainWindow``
context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The window accepts a drag of exactly one local file:

- a project (``.mrcast``) is opened as File > Open project opens a chosen file;
- a casting model whose suffix the reader registry knows (STL, STEP, see
  :func:`mrfoundry.app.model_readers.model_format_for`) starts File > New project from model
  with that file.

Several files, a folder, a URL that is not a local file and an unknown suffix are refused
when the drag enters the window, so no drop cursor is shown; so is every drag while a
background job runs. If such a drop still arrives, the status bar says why and nothing
changes.

The accepted drop is handled after the drop event has returned (a zero-time single shot):
opening asks questions in modal dialogs, and a modal dialog inside the drop event would keep
the program the file was dragged from waiting until the dialog is closed.
"""

from dataclasses import dataclass
from enum import Enum
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QMimeData, Qt, QTimer
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from mrfoundry.app.model_readers import model_format_for
from mrfoundry.geometry.model_readers import UnsupportedFormatError

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow


class DropKind(Enum):
    """What a dropped file is opened as."""

    PROJECT = "project"
    """A ``.mrcast`` project: File > Open project."""
    MODEL = "model"
    """A casting model the reader registry reads: File > New project from model."""


class Refusal(Enum):
    """Why a drag is refused."""

    NO_FILE = "no_file"
    """The drag carries no URL (for example plain text)."""
    SEVERAL_FILES = "several_files"
    """The drag carries more than one URL."""
    NOT_LOCAL = "not_local"
    """The URL is not a local file (for example a web address)."""
    NOT_A_FILE = "not_a_file"
    """The local path is a folder or does not exist."""
    UNKNOWN_SUFFIX = "unknown_suffix"
    """The file is neither a project nor a casting model the registry reads."""


@dataclass(frozen=True)
class DroppedFile:
    """A dropped file the window can open, and how it opens it."""

    path: Path
    kind: DropKind


def dropped_file(mime_data: QMimeData) -> DroppedFile | Refusal:
    """Return the file a drag carries and how to open it, or why the drag is refused.

    Only the URLs of ``mime_data`` count. The suffixes are those of the window: the project
    suffix of ``MainWindow`` and the reader registry's (case-insensitive, as both use them).
    """
    from mrfoundry.app.main_window import PROJECT_SUFFIX

    urls = mime_data.urls() if mime_data.hasUrls() else []
    if not urls:
        return Refusal.NO_FILE
    if len(urls) > 1:
        return Refusal.SEVERAL_FILES
    url = urls[0]
    if not url.isLocalFile():
        return Refusal.NOT_LOCAL
    path = Path(url.toLocalFile())
    if not path.is_file():
        return Refusal.NOT_A_FILE
    if path.suffix.lower() == PROJECT_SUFFIX:
        return DroppedFile(path, DropKind.PROJECT)
    try:
        model_format_for(path)
    except UnsupportedFormatError:
        return Refusal.UNKNOWN_SUFFIX
    return DroppedFile(path, DropKind.MODEL)


def drag_enter(window: "MainWindow", event: QDragEnterEvent) -> None:
    """Accept a drag the window can open (no job runs, one known local file), refuse others."""
    if not window.is_busy and isinstance(dropped_file(event.mimeData()), DroppedFile):
        _accept_as_copy(event)
    else:
        event.ignore()


def drop(window: "MainWindow", event: QDropEvent) -> None:
    """Open the dropped file after the event has returned, or say in the status bar why not."""
    found = dropped_file(event.mimeData())
    if window.is_busy:
        event.ignore()
        window.statusBar().showMessage(busy_text())
        return
    if isinstance(found, Refusal):
        event.ignore()
        window.statusBar().showMessage(refusal_text(found, event.mimeData()))
        return
    _accept_as_copy(event)
    if not event.isAccepted():
        return
    QTimer.singleShot(0, window, partial(open_dropped_file, window, found))


def _accept_as_copy(event: QDropEvent) -> None:
    """Accept ``event`` as a copy, or refuse it when the source does not offer one.

    The window only reads the file. Accepting a move the source proposed (for example
    Shift+drag in a file manager) could make the file manager remove the original.
    """
    if event.possibleActions() & Qt.DropAction.CopyAction:
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
    else:
        event.ignore()


def open_dropped_file(window: "MainWindow", dropped: DroppedFile) -> bool:
    """Open ``dropped`` as the matching File menu action opens a chosen file.

    A project is opened as by File > Open project (unsaved changes are offered for saving
    first, and it goes to File > Open recent); a casting model starts File > New project from
    model with that file. Returns whether the opening goes on: ``False`` while a job runs, or
    when the user cancels a question.
    """
    if window.is_busy:
        window.statusBar().showMessage(busy_text())
        return False
    if dropped.kind is DropKind.PROJECT:
        return window.maybe_save_changes(partial(window.open_project, dropped.path))
    return window.new_project_from_model(dropped.path)


def busy_text() -> str:
    """Return the status bar message for a drop while a background job runs."""
    return QCoreApplication.translate(
        "MainWindow", "Please wait until the current operation has finished, then drop the file."
    )


def refusal_text(refusal: Refusal, mime_data: QMimeData) -> str:
    """Return the status bar message that says why a drop is refused."""
    if refusal is Refusal.SEVERAL_FILES:
        return QCoreApplication.translate("MainWindow", "Drop one file at a time.")
    if refusal is Refusal.NOT_LOCAL:
        return QCoreApplication.translate(
            "MainWindow", "Only files on this computer can be opened."
        )
    if refusal is Refusal.NO_FILE:
        return QCoreApplication.translate("MainWindow", "Only files can be dropped here.")
    name = Path(mime_data.urls()[0].toLocalFile()).name
    if refusal is Refusal.NOT_A_FILE:
        return QCoreApplication.translate("MainWindow", "{name} is not a file.").format(name=name)
    return QCoreApplication.translate(
        "MainWindow",
        "{name} is neither a project (.mrcast) nor a casting model in STL or STEP format.",
    ).format(name=name)
