"""File > Open recent of the main window.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_save_as` and :mod:`mrfoundry.app.main_window_help`:
module-level functions that take the window as their first argument, ``MainWindow`` imported
only for type checking, one-line members in ``MainWindow`` that call the functions here, and
translated texts in the ``MainWindow`` context as literal
``QCoreApplication.translate("MainWindow", "...")`` calls.

The submenu (``MainWindow.recent_menu``) and its "Clear list" action are created by
:func:`mrfoundry.app.main_window_menus.build_menus`; the functions here fill the submenu and
handle its entries. The stored list itself is kept by
:mod:`mrfoundry.app.recent_projects`.
"""

import errno
import logging
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app import recent_projects as stored_projects
from mrfoundry.app.error_texts import (
    describe_error,
    log_error,
    plain_box_text,
    show_error_dialog,
)
from mrfoundry.app.main_window_unsaved import note_open_error
from mrfoundry.app.path_checks import path_exists

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)


def recent_projects(window: "MainWindow") -> list[Path]:
    """The projects listed in File > Open recent, newest first."""
    return stored_projects.load_recent_projects(window._settings)


def open_recent_project(window: "MainWindow", path: Path) -> bool:
    """Open the recent project ``path`` as File > Open project opens a chosen file.

    Unsaved changes of the open project are offered for saving first. When ``path`` no
    longer exists, a message says so and it is removed from the list instead; if it is the open
    project, only the window still holds its analyses (:func:`note_open_error`). When the
    check itself fails (for example permission denied on a parent folder, a name that is
    too long, or a network share that cannot be reached), a message names the path and
    the reason, and the entry stays in the list: the folder may be reachable again
    later. Returns whether the opening goes on (as ``MainWindow.maybe_save_changes``);
    ``False`` also while another job runs.
    """
    if window.is_busy:
        return False
    try:
        exists = path_exists(path)
    except OSError as error:
        log_error(_log, f"checking recent project {path}", error)
        show_error_dialog(
            window,
            QCoreApplication.translate("MainWindow", "Cannot open project"),
            QCoreApplication.translate(
                "MainWindow",
                "The project {name} at {path} cannot be reached:\n{reason}\nIt stays in "
                "the list of recent projects.",
            ).format(name=path.name, path=path, reason=describe_error(error)),
            error,
        )
        return False
    if not exists:
        note_open_error(window, path, FileNotFoundError(errno.ENOENT, "not found", str(path)))
        stored_projects.remove_recent_project(window._settings, path)
        window._update_recent_menu()
        QMessageBox.warning(
            window,
            QCoreApplication.translate("MainWindow", "Project not found"),
            plain_box_text(
                QCoreApplication.translate(
                    "MainWindow",
                    "The project {name} no longer exists at {path}. It was removed from the "
                    "list of recent projects.",
                ).format(name=path.name, path=path)
            ),
        )
        return False
    return window.maybe_save_changes(partial(window.open_project, path))


def clear_recent_projects(window: "MainWindow") -> None:
    """Empty the list of File > Open recent."""
    stored_projects.clear_recent_projects(window._settings)
    window._update_recent_menu()


def remember_project(window: "MainWindow", path: Path) -> None:
    """Put ``path`` at the top of File > Open recent (it was opened or saved)."""
    stored_projects.add_recent_project(window._settings, path)
    window._update_recent_menu()


def update_recent_menu(window: "MainWindow") -> None:
    """Fill File > Open recent from the stored list and enable it when it fits."""
    window.recent_menu.clear()  # the entry actions are owned by the window: delete them
    for action in window.recent_project_actions:
        action.deleteLater()
    window.recent_project_actions = []
    paths = window.recent_projects
    for number, path in enumerate(paths, start=1):
        # The number is the keyboard mnemonic; a "&" in the name is shown as it is.
        label = path.name.replace("&", "&&")
        action = QAction(f"&{number} {label}" if number < 10 else label, window)
        action.setStatusTip(str(path))
        action.setToolTip(str(path))
        action.triggered.connect(partial(window._open_recent_entry, path))
        window.recent_menu.addAction(action)
        window.recent_project_actions.append(action)
    window.recent_menu.addSeparator()
    window.recent_menu.addAction(window.clear_recent_action)
    window.recent_menu.menuAction().setEnabled(not window.is_busy and bool(paths))


def open_recent_entry(window: "MainWindow", path: Path, _checked: bool = False) -> None:
    """Open the project of a submenu entry (``_checked`` comes from ``QAction.triggered``)."""
    window.open_recent_project(path)
