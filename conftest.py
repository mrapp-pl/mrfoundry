"""Workspace-wide pytest configuration.

Tests marked ``gui`` are skipped automatically when no usable Qt platform is available,
for example on a headless Linux machine without ``DISPLAY``, ``WAYLAND_DISPLAY`` or
``QT_QPA_PLATFORM`` (set ``QT_QPA_PLATFORM=offscreen`` to run them headless).
"""

import importlib.util
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication


def _gui_skip_reason() -> str | None:
    """Return why GUI tests cannot run here, or ``None`` when they can."""
    if importlib.util.find_spec("PySide6") is None:
        return "PySide6 is not installed"
    if sys.platform.startswith("linux") and not any(
        os.environ.get(name) for name in ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")
    ):
        return "no display: set QT_QPA_PLATFORM=offscreen or DISPLAY to run GUI tests"
    return None


def _qt_application() -> "QCoreApplication | None":
    """Return the process-wide Qt application, creating it on first use.

    Qt allows one application object per process and ``QApplication`` cannot replace an
    existing ``QCoreApplication``, so every test goes through here instead of creating its own.
    Without a usable Qt platform a plain ``QCoreApplication`` is enough (the GUI tests are
    skipped); with PySide6 missing there is none.
    """
    if importlib.util.find_spec("PySide6") is None:
        return None
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance()
    if app is None:
        if _gui_skip_reason() is None:
            from PySide6.QtWidgets import QApplication

            app = QApplication([])
        else:
            app = QCoreApplication([])
    return app


def _in_app_package(path: Path, rootpath: Path) -> bool:
    """Whether a test file lives in ``packages/mrf-app`` (by its workspace-relative path)."""
    try:
        return path.relative_to(rootpath).parts[:2] == ("packages", "mrf-app")
    except ValueError:
        return False


@pytest.fixture(scope="session")
def qapp() -> "QApplication":
    """The session-wide ``QApplication`` shared by all Qt tests."""
    from PySide6.QtWidgets import QApplication

    app = _qt_application()
    assert isinstance(app, QApplication)
    return app


@pytest.fixture(scope="session", autouse=True)
def _qt_application_first(request: pytest.FixtureRequest) -> None:
    """Create the Qt application before any test of the app package runs.

    The first application object decides its type for the whole process; creating it here,
    once, makes the result independent of the order and the selection of the test files (a
    test that needed a ``QCoreApplication`` used to make a later ``qapp`` fail).
    """
    if any(_in_app_package(item.path, request.config.rootpath) for item in request.session.items):
        _qt_application()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reason = _gui_skip_reason()
    if reason is None:
        return
    skip_gui = pytest.mark.skip(reason=reason)
    for item in items:
        if "gui" in item.keywords:
            item.add_marker(skip_gui)
