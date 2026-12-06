"""Workspace-wide pytest configuration.

Tests marked ``gui`` are skipped automatically when no usable Qt platform is available,
for example on a headless Linux machine without ``DISPLAY``, ``WAYLAND_DISPLAY`` or
``QT_QPA_PLATFORM`` (set ``QT_QPA_PLATFORM=offscreen`` to run them headless).
"""

import importlib.util
import os
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


@pytest.fixture
def qapp() -> "QApplication":
    """The process-wide ``QApplication`` (Qt allows one), created on first use.

    Qt tests use this fixture, so the application is a ``QApplication`` whichever test runs
    first. Code under test that needs an application (the PDF report) reuses the existing one
    and, when it has to create one, creates a ``QApplication`` too.
    """
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _gui_skip_reason() -> str | None:
    """Return why GUI tests cannot run here, or ``None`` when they can."""
    if importlib.util.find_spec("PySide6") is None:
        return "PySide6 is not installed"
    if sys.platform.startswith("linux") and not any(
        os.environ.get(name) for name in ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")
    ):
        return "no display: set QT_QPA_PLATFORM=offscreen or DISPLAY to run GUI tests"
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reason = _gui_skip_reason()
    if reason is None:
        return
    skip_gui = pytest.mark.skip(reason=reason)
    for item in items:
        if "gui" in item.keywords:
            item.add_marker(skip_gui)
