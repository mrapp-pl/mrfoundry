"""The autouse guard in the root ``conftest.py`` turns an unanswered modal dialog into a failure."""

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

pytestmark = pytest.mark.gui


def test_an_unpatched_modal_dialog_fails_instead_of_blocking(qapp: QApplication) -> None:
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox.warning(None, "Title", "text")
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QDialog().exec()
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox().exec()


def test_a_patch_in_the_test_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, qapp: QApplication
) -> None:
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: QMessageBox.StandardButton.Ok)
    assert QMessageBox.warning(None, "Title", "text") == QMessageBox.StandardButton.Ok


def test_the_guard_is_back_after_a_patched_test(qapp: QApplication) -> None:
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox.question(None, "Title", "text")
