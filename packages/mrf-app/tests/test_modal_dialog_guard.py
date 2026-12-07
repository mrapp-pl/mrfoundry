"""The autouse guard in the root ``conftest.py`` turns an unanswered modal dialog into a failure."""

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

pytestmark = pytest.mark.gui


def test_an_unpatched_modal_dialog_fails_instead_of_blocking(qapp: QApplication) -> None:
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox.warning(None, "Title", "text")
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QDialog().exec()
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox().exec()


def test_unpatched_file_and_input_dialogs_fail_instead_of_blocking(qapp: QApplication) -> None:
    with pytest.raises(AssertionError, match=r"QFileDialog\.getOpenFileName"):
        QFileDialog.getOpenFileName(None, "Open", "")
    with pytest.raises(AssertionError, match=r"QFileDialog\.getSaveFileName"):
        QFileDialog.getSaveFileName(None, "Save", "")
    with pytest.raises(AssertionError, match=r"QFileDialog\.getExistingDirectory"):
        QFileDialog.getExistingDirectory(None, "Folder")
    with pytest.raises(AssertionError, match=r"QFileDialog\.getOpenFileNames"):
        QFileDialog.getOpenFileNames(None, "Open many")
    with pytest.raises(AssertionError, match=r"QInputDialog\.getItem"):
        QInputDialog.getItem(None, "Pick", "Label", ["a", "b"])
    with pytest.raises(AssertionError, match=r"QInputDialog\.getText"):
        QInputDialog.getText(None, "Name", "Label")
    with pytest.raises(AssertionError, match=r"QInputDialog\.getDouble"):
        QInputDialog.getDouble(None, "Value", "Label")
    with pytest.raises(AssertionError, match=r"QInputDialog\.getInt"):
        QInputDialog.getInt(None, "Value", "Label")


def test_a_patch_in_the_test_takes_precedence_for_file_and_input_dialogs(
    monkeypatch: pytest.MonkeyPatch, qapp: QApplication
) -> None:
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: ("a.stl", ""))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args, **_kwargs: ("b", True))
    assert QFileDialog.getOpenFileName(None, "Open", "") == ("a.stl", "")
    assert QInputDialog.getItem(None, "Pick", "Label", ["a", "b"]) == ("b", True)
    with pytest.raises(AssertionError, match=r"QFileDialog\.getSaveFileName"):
        QFileDialog.getSaveFileName(None, "Save", "")


def test_a_patch_in_the_test_takes_precedence(
    monkeypatch: pytest.MonkeyPatch, qapp: QApplication
) -> None:
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: QMessageBox.StandardButton.Ok)
    assert QMessageBox.warning(None, "Title", "text") == QMessageBox.StandardButton.Ok


def test_the_guard_is_back_after_a_patched_test(qapp: QApplication) -> None:
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        QMessageBox.question(None, "Title", "text")
