"""Opening a project or starting a new one by dropping a file on the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as`: module-level functions that take the window as
their first argument, ``MainWindow`` imported only for type checking, one-line event handlers
in ``MainWindow`` that call the functions here, and translated texts in the ``MainWindow``
context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The window accepts a drag of exactly one local file:

- a project (``.mrcast``) is opened as File > Open project opens a chosen file; a file is a
  project by the rule that names a new project file
  (:func:`mrfoundry.app.project_file_name.project_output_path`, see :func:`is_project_path`),
  so a file named just ``.mrcast`` (in any case) is a project too, although
  :func:`mrfoundry.app.file_suffix.file_suffix` of such a dot-file name is empty;
- a casting model whose suffix the reader registry knows (STL, STEP, see
  :func:`mrfoundry.app.model_readers.model_format_for`) starts File > New project from model
  with that file.

Several files, a folder, a URL that is not a local file and an unknown suffix are refused
when the drag enters the window, so no drop cursor is shown; so is every drag while a
background job runs. If such a drop still arrives, the status bar says why and nothing
changes.

A dock panel that the user has floated is its own top-level window, and Qt routes a drag only
within the top-level window under the cursor. While a panel floats, it therefore takes drops
itself and an event filter of the window (:func:`forward_floating_dock_drops`) hands its
drag-enter, drag-move and drop events to the same handlers, so a file dropped on a floating
panel is handled exactly as a drop on the window. A docked panel takes no drops, and Qt passes
its drags on to the window as before.

The accepted drop is handled after the drop event has returned (a zero-time single shot):
opening asks questions in modal dialogs, and a modal dialog inside the drop event would keep
the program the file was dragged from waiting until the dialog is closed.
"""

from dataclasses import dataclass
from enum import Enum
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QObject, Qt, QTimer
from PySide6.QtGui import QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QDockWidget

from mrfoundry.app.model_readers import model_format_for
from mrfoundry.app.project_file_name import project_output_path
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
    """The local path is a folder, does not exist, or cannot be checked (an ``OSError``, for
    example a file name that is too long)."""
    UNKNOWN_SUFFIX = "unknown_suffix"
    """The file is neither a project nor a casting model the registry reads."""


@dataclass(frozen=True)
class DroppedFile:
    """A dropped file the window can open, and how it opens it."""

    path: Path
    kind: DropKind


def is_existing_file(path: Path) -> bool:
    """Return whether ``path`` is an existing file; a path that cannot be checked is not.

    ``Path.is_file`` raises ``OSError`` for some paths it cannot check (for example
    ``ENAMETOOLONG`` for a file name that is too long); such a path is read as no file.
    """
    try:
        return path.is_file()
    except OSError:
        return False


def is_project_path(path: Path) -> bool:
    """Return whether ``path`` names a project file.

    The rule is that of :func:`mrfoundry.app.project_file_name.project_output_path`: a path
    names a project when that function keeps it unchanged, so ``Part.MRCAST`` and a name that
    is just the suffix (``.mrcast``, in any case, also in a folder) are projects, and
    ``project.zip`` is not. A path without a name (``""``, ``"."``, ``"/"``) is not a project.
    The drop path and the command line (:mod:`mrfoundry.app.main`) both use this check.
    """
    return bool(path.name) and project_output_path(path) == path


def dropped_file(mime_data: QMimeData) -> DroppedFile | Refusal:
    """Return the file a drag carries and how to open it, or why the drag is refused.

    Only the URLs of ``mime_data`` count. A project is recognized by :func:`is_project_path`
    (so a file named just ``.mrcast`` is one), a casting model by the reader registry's
    suffixes (case-insensitive).
    """
    urls = mime_data.urls() if mime_data.hasUrls() else []
    if not urls:
        return Refusal.NO_FILE
    if len(urls) > 1:
        return Refusal.SEVERAL_FILES
    url = urls[0]
    if not url.isLocalFile():
        return Refusal.NOT_LOCAL
    path = Path(url.toLocalFile())
    if not is_existing_file(path):
        return Refusal.NOT_A_FILE
    if is_project_path(path):
        return DroppedFile(path, DropKind.PROJECT)
    try:
        model_format_for(path)
    except UnsupportedFormatError:
        return Refusal.UNKNOWN_SUFFIX
    return DroppedFile(path, DropKind.MODEL)


def drag_enter(window: "MainWindow", event: QDragMoveEvent) -> None:
    """Accept a drag the window can open (no job runs, one known local file), refuse others.

    Also used for the drag-move events of a floating dock panel (a ``QDragEnterEvent`` is a
    ``QDragMoveEvent``).
    """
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


class _FloatingDockDrops(QObject):
    """Event filter that hands the drag and drop events of floating dock panels to the window."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Handle a drag or drop on a floating dock panel as one on the window."""
        if not (isinstance(watched, QDockWidget) and watched.isFloating()):
            return False
        if isinstance(event, QDragMoveEvent) and event.type() in (
            QEvent.Type.DragEnter,
            QEvent.Type.DragMove,
        ):
            drag_enter(self._window, event)
            return True
        if isinstance(event, QDropEvent) and event.type() is QEvent.Type.Drop:
            drop(self._window, event)
            return True
        return False


def forward_floating_dock_drops(window: "MainWindow") -> None:
    """Make every dock panel of ``window`` pass the drops it gets while floating to the window.

    Covers the dock panels that ``window`` has when this is called, so the window calls it
    after creating all of them. A panel takes drops only while it floats (``topLevelChanged``);
    docked, it leaves them to the window, which Qt routes them to as for any other child
    widget. A floating panel checks the drag again on every drag-move, so a drag that entered
    before a job started shows no drop cursor once it runs.
    """
    drops = _FloatingDockDrops(window)
    for dock in window.findChildren(QDockWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
        dock.installEventFilter(drops)
        dock.setAcceptDrops(dock.isFloating())
        dock.topLevelChanged.connect(dock.setAcceptDrops)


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
    path = Path(mime_data.urls()[0].toLocalFile())
    # A root such as "/" or "C:\\" has no name: show the whole path instead.
    name = path.name or str(path)
    if refusal is Refusal.NOT_A_FILE:
        return QCoreApplication.translate("MainWindow", "{name} is not a file.").format(name=name)
    return QCoreApplication.translate(
        "MainWindow",
        "{name} is neither a project (.mrcast) nor a casting model in STL or STEP format.",
    ).format(name=name)
