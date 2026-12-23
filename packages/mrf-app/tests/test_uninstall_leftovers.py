"""The names behind the "What uninstall leaves behind" section of installer/README.md."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QSettings

from mrfoundry.app.compute_settings import MEMORY_SETTINGS_KEY, THREADS_SETTINGS_KEY
from mrfoundry.app.languages import LANGUAGE_SETTINGS_KEY
from mrfoundry.app.logging_setup import LOG_FILE_NAME
from mrfoundry.app.main import ORGANIZATION_NAME, configure_application, default_log_folder
from mrfoundry.app.main_window import APP_NAME
from mrfoundry.app.recent_projects import RECENT_PROJECTS_SETTINGS_KEY

INSTALLER_README = Path(__file__).resolve().parents[3] / "installer" / "README.md"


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


def _settings_row() -> str:
    rows = [
        line
        for line in INSTALLER_README.read_text(encoding="utf-8").splitlines()
        if line.startswith("| Settings (")
    ]
    assert len(rows) == 1, rows
    return rows[0]


@pytest.mark.parametrize(
    ("key", "symbol"),
    [
        (LANGUAGE_SETTINGS_KEY, "LANGUAGE_SETTINGS_KEY"),
        (RECENT_PROJECTS_SETTINGS_KEY, "RECENT_PROJECTS_SETTINGS_KEY"),
        (THREADS_SETTINGS_KEY, "THREADS_SETTINGS_KEY"),
        (MEMORY_SETTINGS_KEY, "MEMORY_SETTINGS_KEY"),
    ],
)
def test_installer_readme_lists_each_settings_key(key: str, symbol: str) -> None:
    # Fails when a key changes in the code but not in the README, or the other way round.
    assert key.count("/") == 1, key
    subkey, value = key.split("/")
    row = _settings_row()

    assert f"the key `{key}` is the value `{value}` under the subkey `{subkey}`" in row
    assert f"`{symbol}`" in row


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
