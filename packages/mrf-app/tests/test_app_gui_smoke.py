"""GUI smoke test: a Qt application can start (skipped without a usable Qt platform)."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


@pytest.mark.gui
def test_qt_application_starts(qapp: "QApplication") -> None:
    assert qapp is not None
