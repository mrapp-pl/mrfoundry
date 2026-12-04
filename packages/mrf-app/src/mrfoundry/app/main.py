"""Application entry point: ``mrf-app`` or ``python -m mrfoundry.app``."""

import sys
from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from mrfoundry.app.languages import LanguageSwitcher, load_language
from mrfoundry.app.main_window import APP_NAME, MainWindow, app_version

ORGANIZATION_NAME = "mrapp"
"""Organization name used by QSettings to locate the settings store."""


def create_main_window(
    app: QApplication,
    settings: QSettings | None = None,
    language: str | None = None,
) -> MainWindow:
    """Create the main window with the stored (or the given) UI language.

    Args:
        app: The running application; translators are installed on it.
        settings: Settings store; the default per-user store when ``None``.
        language: Language to start with; the stored choice when ``None``. Passing it
            does not change the stored choice.
    """
    if settings is None:
        settings = QSettings()
    switcher = LanguageSwitcher(app)
    switcher.set_language(language if language is not None else load_language(settings))
    return MainWindow(switcher, settings)


def main(argv: Sequence[str] | None = None) -> int:
    """Start the GUI and return its exit code."""
    QCoreApplication.setOrganizationName(ORGANIZATION_NAME)
    QCoreApplication.setApplicationName(APP_NAME)
    QCoreApplication.setApplicationVersion(app_version())
    app = QApplication(list(argv) if argv is not None else sys.argv)
    window = create_main_window(app)
    window.show()
    return app.exec()
