"""Message boxes show a file name that looks like markup as it is (issue #2654).

Linux and macOS allow a file name such as ``gear<b>2.mrcast``. The dialogs are patched, and
the text given to them is read as Qt shows it: as rich text when its format says so.
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_NAME = "gear<b>2 &amp;  x.mrcast"


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    dispose_window(qapp, created)


def _as_shown(text: str, text_format: "Qt.TextFormat") -> str:
    """Return ``text`` as a label with ``text_format`` shows it."""
    from PySide6 import QtGui
    from PySide6.QtCore import Qt

    if text_format == Qt.TextFormat.PlainText or not QtGui.Qt.mightBeRichText(text):
        return text
    document = QtGui.QTextDocument()
    document.setHtml(text)
    return document.toPlainText()


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer every message box and unit question; return the list of the texts they show."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    texts: list[str] = []
    automatic = Qt.TextFormat.AutoText  # the static functions cannot set another format

    def static_box(
        _parent: object, _title: str, text: str, *_buttons: object
    ) -> "QMessageBox.StandardButton":
        texts.append(_as_shown(text, automatic))
        return QMessageBox.StandardButton.Cancel

    def get_item(_parent: object, _title: str, label: str, *_args: object) -> tuple[str, bool]:
        # The label is the buddy of the input field: "&x" is shown as an underlined x.
        texts.append(re.sub("&(.)", r"\1", _as_shown(label, automatic)))
        return "", False

    for kind in ("question", "warning", "information", "critical", "about"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(static_box))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(get_item))
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: texts.append(_as_shown(box.text(), box.textFormat()))
    )
    return texts


def test_the_error_dialog_keeps_the_name_and_the_line_break(
    window: "MainWindow", shown: list[str]
) -> None:
    from mrfoundry.project import CorruptedProjectError

    window._show_project_error(Path(_NAME), CorruptedProjectError("bad"))
    assert shown == [
        f"The project {_NAME} could not be opened:\n"
        "The file is damaged or is not a valid mrFOUNDRY project."
    ]


def test_the_unsaved_changes_question_keeps_the_name(
    window: "MainWindow", shown: list[str]
) -> None:
    window._ask_save_changes(Path(_NAME))
    assert shown == [f"The project {_NAME} has unsaved changes. Save them?"]


def test_the_lost_results_question_keeps_the_name(window: "MainWindow", shown: list[str]) -> None:
    from mrfoundry.app import main_window_save_as

    assert not main_window_save_as._ask_save_without_results(window, Path(_NAME))
    assert shown == [
        f"The analysis of {_NAME} was run without a project. Its results are not stored in "
        "the new project and are cleared from the window: you have to run the analysis "
        "again in the new project."
    ]


def test_the_report_export_question_keeps_the_name(window: "MainWindow", shown: list[str]) -> None:
    from mrfoundry.app import main_window_report

    main_window_report._ask_export_with_unsaved_changes(window, Path(_NAME))
    assert shown == [
        f"The project {_NAME} has unsaved changes that the report would not show. "
        "Save them before exporting?"
    ]


def test_the_save_dialog_boxes_keep_the_name(
    window: "MainWindow", shown: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window

    # Windows cannot create a file with such a name, so only the checks are replaced.
    file = Path(_NAME)
    folder = Path(f"folder {_NAME}")
    monkeypatch.setattr(main_window, "path_exists", lambda path: path in (file, folder))
    monkeypatch.setattr(main_window, "path_is_dir", lambda path: path == folder)
    for final in (file, folder):
        assert not window._confirm_added_suffix_overwrite(Path("chosen"), final)
    assert shown == [
        f"{file.name} already exists. Do you want to replace it?",
        f"A folder named {folder.name} already exists. Choose another name.",
    ]


def test_the_gating_inputs_replace_question_keeps_the_name(
    window: "MainWindow", shown: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import gating_input_panel

    # Windows cannot create a file with such a name, so only the check is replaced.
    path = Path("gear<b>2 &amp;  x.toml")
    monkeypatch.setattr(gating_input_panel, "path_exists", lambda checked: checked == path)
    panel = gating_input_panel.GatingInputPanel(window)
    assert not panel._may_replace(path)
    assert shown == [f"{path.name} already exists. Do you want to replace it?"]


def test_the_startup_error_box_keeps_the_folder(
    qapp: "QApplication", shown: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app import main as main_module

    # The box is shown only where somebody could close it.
    monkeypatch.setattr(QApplication, "platformName", lambda: "windows")
    monkeypatch.setenv("DISPLAY", ":0")
    error = OSError("no folder /ro/gear<b>2 &amp;  x; set the MPLCONFIGDIR environment variable")
    main_module._report_no_writable_folder(error, ["mrf-app"], message_box=True)
    [text] = shown
    assert text.endswith(f"then start the app again: {error}")


def test_the_stl_unit_question_keeps_the_name(window: "MainWindow", shown: list[str]) -> None:
    names = (_NAME, "a&b.stl")
    for name in names:
        assert window.ask_stl_unit(name) is None
    assert shown == [f"Length unit of the coordinates in {name}:" for name in names]


def test_the_missing_recent_project_warning_keeps_the_path(
    window: "MainWindow", shown: list[str], tmp_path: Path
) -> None:
    path = tmp_path / _NAME
    assert not window.open_recent_project(path)
    assert shown == [
        f"The project {path.name} no longer exists at {path}. It was removed from the "
        "list of recent projects."
    ]


def test_the_help_warnings_keep_the_path(
    window: "MainWindow", shown: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtGui import QDesktopServices

    from mrfoundry.app import main_window

    path = tmp_path / _NAME
    monkeypatch.setattr(main_window, "user_guide_dir", lambda: path)
    monkeypatch.setattr(main_window, "notices_file", lambda: path)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda _url: False)
    window.user_guide_action.trigger()
    window.licenses_action.trigger()
    assert shown == [
        f"The user guide is missing: {path}",
        f"The file could not be opened: {path}",
    ]


@pytest.mark.parametrize("write_error", [None, "no <b>space</b> &amp; left"])
def test_the_about_box_keeps_the_log_file_path(
    window: "MainWindow",
    shown: list[str],
    monkeypatch: pytest.MonkeyPatch,
    write_error: str | None,
) -> None:
    from mrfoundry.app import main_window_help

    path = Path("logs & a<b>c") / _NAME
    monkeypatch.setattr(main_window_help, "current_log_file", lambda: path)
    monkeypatch.setattr(main_window_help, "log_file_write_error", lambda: write_error)
    window.about_action.trigger()
    [text] = shown
    assert text == window.about_text()
    if write_error is None:
        assert text.endswith(f"\n\nLog file: {path}")
    else:
        assert f"The log file {path} cannot be written: {write_error}. " in text


def test_the_about_box_never_reads_its_text_as_markup(
    window: "MainWindow", shown: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Qt takes today's text for plain text, because line breaks come before the path.
    from mrfoundry.app import main_window_help

    monkeypatch.setattr(main_window_help, "about_text", lambda _window: _NAME)
    window.about_action.trigger()
    assert shown == [_NAME]


def test_the_language_warning_keeps_the_path(
    window: "MainWindow", shown: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    error = FileNotFoundError(f"no translation {_NAME}")

    def fail(_language: str) -> None:
        raise error

    monkeypatch.setattr(window._switcher, "set_language", fail)
    window.set_language("pl")
    assert shown == [f"The language Polski could not be loaded: {error}"]


def test_a_text_without_markup_is_not_changed() -> None:
    from mrfoundry.app.error_texts import plain_box_text

    for text in ("The project gear.mrcast", "a < b & c\nnext line", ""):
        assert plain_box_text(text) == text
