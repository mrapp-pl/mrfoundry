"""The names behind the "What uninstall leaves behind" section of installer/README.md."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QCoreApplication, QSettings

from mrfoundry.app.logging_setup import LOG_FILE_NAME
from mrfoundry.app.main import ORGANIZATION_NAME, configure_application, default_log_folder
from mrfoundry.app.main_window import APP_NAME


@pytest.fixture
def restore_application_names() -> Iterator[None]:
    organization = QCoreApplication.organizationName()
    application = QCoreApplication.applicationName()
    version = QCoreApplication.applicationVersion()
    yield
    QCoreApplication.setOrganizationName(organization)
    QCoreApplication.setApplicationName(application)
    QCoreApplication.setApplicationVersion(version)


def test_names_match_the_installer_readme() -> None:
    assert ORGANIZATION_NAME == "mrapp"
    assert APP_NAME == "mrFOUNDRY Cast Design"
    assert LOG_FILE_NAME == "mrfoundry.log"


@pytest.mark.usefixtures("restore_application_names")
def test_log_folder_and_settings_are_named_after_organization_and_application() -> None:
    configure_application()

    assert default_log_folder().parts[-2:] == (ORGANIZATION_NAME, APP_NAME)
    settings = QSettings()
    assert settings.scope() == QSettings.Scope.UserScope
    assert settings.format() == QSettings.Format.NativeFormat
    assert settings.fileName().endswith(f"\\Software\\{ORGANIZATION_NAME}\\{APP_NAME}") or (
        settings.fileName().endswith(f"{ORGANIZATION_NAME}/{APP_NAME}.conf")
        or settings.fileName().endswith(f"{ORGANIZATION_NAME}/{APP_NAME}.plist")
    )
