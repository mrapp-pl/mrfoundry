"""GUI smoke test: a Qt application can start (skipped without a usable Qt platform)."""

import pytest


@pytest.mark.gui
def test_qt_application_starts() -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert app is not None
