"""Help menu of the main window: About, User guide, Keyboard shortcuts, licenses, About Qt.

This block of :mod:`mrfoundry.app.main_window` follows the pattern described in
:mod:`mrfoundry.app.main_window_report`: module-level functions that take the window as
their first argument, one-line methods of the same name on ``MainWindow`` that call them,
and translated texts written as literal ``QCoreApplication.translate("MainWindow", ...)``
calls so the ``.ts`` files do not change. The Help menu itself is built by
:func:`mrfoundry.app.main_window_menus.build_menus` and translated in
``MainWindow.retranslate_ui``.

``user_guide_dir``, ``notices_file`` and ``bring_to_front`` are looked up in
:mod:`mrfoundry.app.main_window` when a function runs, not imported here: tests replace
the first two there, and ``bring_to_front`` is defined there.
"""

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.error_texts import plain_box_text
from mrfoundry.app.help_viewer import USER_GUIDE_INDEX_NAME, HelpViewer, LinkKind, classify_link
from mrfoundry.app.logging_setup import current_log_file, log_file_write_error
from mrfoundry.app.notices import NOTICES_NAME
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.app.shortcuts import WINDOW_SHORTCUTS
from mrfoundry.app.shortcuts_dialog import ShortcutsDialog
from mrfoundry.app.version import app_version

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)


def about_title(window: "MainWindow") -> str:
    """Return the title of the About dialog."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    return QCoreApplication.translate("MainWindow", "About {app}").format(app=main_window.APP_NAME)


def about_text(window: "MainWindow") -> str:
    """Return the text of the About dialog."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    text = QCoreApplication.translate(
        "MainWindow",
        "{app}, version {version}.\n\n"
        "Design of risers and gating systems for castings, "
        "with a source for every number.",
    ).format(app=main_window.APP_NAME, version=app_version())
    text += "\n\n" + QCoreApplication.translate(
        "MainWindow",
        "Source-available under the {license}. Commercial use needs a separate license: {contact}",
    ).format(license=main_window.LICENSE_NAME, contact=main_window.LICENSE_CONTACT)
    log_file = current_log_file()
    if log_file is not None:
        write_error = log_file_write_error()
        if write_error is None:
            text += "\n\n" + QCoreApplication.translate("MainWindow", "Log file: {path}").format(
                path=log_file
            )
        else:
            text += "\n\n" + QCoreApplication.translate(
                "MainWindow",
                "The log file {path} cannot be written: {error}. Messages are being lost.",
            ).format(path=log_file, error=write_error)
    else:
        # Imported here: mrfoundry.app.main imports the main window.
        from mrfoundry.app.main import file_logging_off

        failure = file_logging_off()
        if failure is None:
            return text
        folder, error = failure
        text += "\n\n" + QCoreApplication.translate(
            "MainWindow", "No log file is written: cannot write to {folder}: {error}"
        ).format(folder=folder, error=error)
    return text


def show_about(window: "MainWindow") -> None:
    """Show the About dialog."""
    QMessageBox.about(window, window.about_title(), plain_box_text(window.about_text()))


def show_user_guide(window: "MainWindow") -> None:
    """Open the offline user guide at its first page, or say why it is not shown."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    guide_dir = main_window.user_guide_dir()
    if window.help_viewer is None or window.help_viewer.guide_dir != guide_dir:
        index = guide_dir / USER_GUIDE_INDEX_NAME
        try:
            found = path_is_file(index)
        except OSError as error:  # for example no access to the folder
            _log.warning("the user guide cannot be checked: %s", error)
            _show_not_opened(
                window, QCoreApplication.translate("MainWindow", "User guide"), str(index)
            )
            return
        if not found:
            QMessageBox.warning(
                window,
                QCoreApplication.translate("MainWindow", "User guide"),
                plain_box_text(
                    QCoreApplication.translate(
                        "MainWindow", "The user guide is missing: {path}"
                    ).format(path=guide_dir)
                ),
            )
            return
        kind, _url = classify_link(QUrl(), QUrl.fromLocalFile(str(index)), guide_dir)
        if kind is LinkKind.UNREADABLE:  # classify_link has logged the reason
            _show_not_opened(
                window, QCoreApplication.translate("MainWindow", "User guide"), str(index)
            )
            return
        if window.help_viewer is not None:  # the guide moved: drop the old window
            window.help_viewer.close()
            window.help_viewer.deleteLater()
        window.help_viewer = HelpViewer(guide_dir, window)
        window.help_viewer.show_index()
    main_window.bring_to_front(window.help_viewer)


def show_keyboard_shortcuts(window: "MainWindow") -> None:
    """Show the list of the window's keyboard shortcuts (Help > Keyboard shortcuts)."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    if window.shortcuts_dialog is None:
        actions = {name: getattr(window, name) for name in WINDOW_SHORTCUTS}
        window.shortcuts_dialog = ShortcutsDialog(actions, window)
    main_window.bring_to_front(window.shortcuts_dialog)


def show_third_party_notices(window: "MainWindow") -> None:
    """Open the installed third-party notices file, or say that this run has none."""
    from mrfoundry.app import main_window  # imported here: it imports this module

    title = QCoreApplication.translate("MainWindow", "Third-party licenses")
    try:
        path = main_window.notices_file()
    except OSError as error:  # for example no access to the folder
        _log.warning("the third-party notices cannot be checked: %s", error)
        _show_not_opened(window, title, str(error.filename or NOTICES_NAME))
        return
    if path is None:
        QMessageBox.information(
            window,
            title,
            QCoreApplication.translate(
                "MainWindow",
                "The third-party license notices are installed with the {app} setup "
                "(the licenses folder next to the program). They are not available "
                "in this run.",
            ).format(app=main_window.APP_NAME),
        )
    elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        _show_not_opened(window, title, str(path))


def _show_not_opened(window: "MainWindow", title: str, path: str) -> None:
    """Say in a message box that the file ``path`` could not be opened."""
    QMessageBox.warning(
        window,
        title,
        plain_box_text(
            QCoreApplication.translate("MainWindow", "The file could not be opened: {path}").format(
                path=path
            )
        ),
    )


def show_about_qt(window: "MainWindow") -> None:
    """Show the standard "About Qt" dialog."""
    QMessageBox.aboutQt(window)
