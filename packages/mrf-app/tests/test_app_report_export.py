"""File > Export report writes the HTML report of the open project (``mrfoundry.report``)."""

import errno
import io
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en")
    qapp.processEvents()
    yield created
    created.set_language("en")
    # A test may end with unsaved changes; closing must never open the real "Unsaved
    # changes" dialog (it blocks the whole run).
    created._set_modified(False)
    dispose_window(qapp, created)


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (create, export) has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _project(window: "MainWindow", tmp_path: Path) -> Path:
    import trimesh

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    assert window.create_project(model, "mm", project)
    _finish_job(window)
    assert window.project_path == project
    return project


def test_export_is_disabled_without_a_project(window: "MainWindow", tmp_path: Path) -> None:
    assert not window.export_report_action.isEnabled()
    assert not window.export_report(tmp_path / "r.html")
    _project(window, tmp_path)
    assert window.export_report_action.isEnabled()


def test_export_writes_the_rendered_report(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from mrfoundry.report import render_project_file

    project = _project(window, tmp_path)
    output = tmp_path / "out.html"
    asked: list[str] = []

    def save_dialog(_parent: object, _title: str, start: str, _filters: str) -> tuple[str, str]:
        asked.append(start)
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)

    assert window.export_report_dialog()
    _finish_job(window)

    assert asked == [str(project.with_suffix(".html"))]
    assert output.read_text(encoding="utf-8") == render_project_file(project)
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
    assert window.statusBar().currentMessage() == "Report written: out.html"


def test_cancelled_dialog_writes_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _project(window, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: ("", ""))
    assert not window.export_report_dialog()
    assert not list(tmp_path.glob("*.html"))


def test_export_error_shows_a_message(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )

    for output in (tmp_path / "missing_dir" / "r.html", project):
        assert window.export_report(output)
        _finish_job(window)
    project.write_bytes(b"not a zip archive")
    assert window.export_report(tmp_path / "r.html")
    _finish_job(window)

    assert [title for title, _text in shown] == ["Cannot export report"] * 3
    assert "must differ from the project file" in shown[1][1]
    assert not (tmp_path / "r.html").exists()


@pytest.mark.parametrize("suffix", [".html", ".pdf"])
def test_export_error_names_the_project_file_it_cannot_read(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    output = tmp_path / f"r{suffix}"
    content = project.read_bytes()

    project.unlink()
    assert window.export_report(output)
    _finish_job(window)
    project.write_bytes(b"not a zip archive")
    assert window.export_report(output)
    _finish_job(window)
    # A write error of the report still names the report.
    project.write_bytes(content)
    assert window.export_report(tmp_path / "missing_dir" / f"r{suffix}")
    _finish_job(window)

    assert shown == [
        (
            "Cannot export report",
            "The project block.mrcast could not be opened:\nThe file was not found.",
        ),
        (
            "Cannot export report",
            "The project block.mrcast could not be opened:\n"
            "The file is damaged or is not a valid mrFOUNDRY project.",
        ),
        (
            "Cannot export report",
            f"The report r{suffix} could not be written:\n"
            "The folder missing_dir was not found. Create the folder or choose another file.",
        ),
    ]
    assert not output.exists()


@pytest.mark.parametrize("suffix", [".html", ".pdf"])
def test_export_after_a_read_error_names_the_project(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.text(), box.detailedText()))
    )
    real_open = io.open

    class UnreadableFile(io.FileIO):
        def readall(self) -> bytes:
            # As the operating system reports it: without the name of the file.
            raise OSError(errno.EIO, os.strerror(errno.EIO))

        def read(self, _size: int | None = -1, /) -> bytes:
            return self.readall()

    def failing_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        return UnreadableFile(file) if file == project else real_open(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(io, "open", failing_open)  # what ``pathlib`` calls
        assert window.export_report(tmp_path / f"r{suffix}")
        _finish_job(window)

    ((text, details),) = shown
    assert text == (
        "The project block.mrcast could not be opened:\n"
        "A file operation failed (disk, permissions, or the file is in use)."
    )
    assert str(OSError(errno.EIO, os.strerror(errno.EIO), str(project))) in details
    assert not (tmp_path / f"r{suffix}").exists()


def test_step_export_error_names_the_project_file_it_cannot_read(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main_window_step import _show_step_export_error
    from mrfoundry.project.errors import CorruptedProjectError

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    project = tmp_path / "block.mrcast"
    output = tmp_path / "block.step"

    # The errors ``background_jobs.export_step`` gets from ``check_step_arguments`` and
    # ``read_project_once``: a missing project, then a damaged one.
    _show_step_export_error(
        window, output, FileNotFoundError(f"project file not found: {project}"), project=project
    )
    project.write_bytes(b"not a zip archive")
    _show_step_export_error(
        window, output, CorruptedProjectError(f"{project} is damaged"), project=project
    )
    # A write error of the STEP file still names the STEP file.
    missing = tmp_path / "missing_dir" / "block.step"
    _show_step_export_error(
        window,
        missing,
        FileNotFoundError(2, "No such file or directory", str(missing)),
        project=project,
    )

    assert shown == [
        (
            "Cannot export STEP",
            "The project block.mrcast could not be opened:\nThe file was not found.",
        ),
        (
            "Cannot export STEP",
            "The project block.mrcast could not be opened:\n"
            "The file is damaged or is not a valid mrFOUNDRY project.",
        ),
        (
            "Cannot export STEP",
            "The STEP file block.step could not be written:\n"
            "The folder missing_dir was not found. Create the folder or choose another file.",
        ),
    ]


def test_polish_texts(window: "MainWindow") -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    window.language_actions["pl"].trigger()
    text = translator.translate("MainWindow", "&Export report...")
    assert text
    assert text != "&Export report..."
    assert window.export_report_action.text() == text


def _choose(monkeypatch: pytest.MonkeyPatch, target: Path, selected_filter: str) -> None:
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda _parent, _title, _start, _filters: (str(target), selected_filter),
    )


def test_status_tip_names_both_report_formats(window: "MainWindow") -> None:
    assert "HTML or PDF report" in window.export_report_action.statusTip()


def test_dialog_offers_html_and_pdf_filters(window: "MainWindow") -> None:
    assert window.report_file_filters() == ["HTML reports (*.html)", "PDF files (*.pdf)"]


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_filter_writes_a_valid_pdf(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtPdf import QPdfDocument

    _project(window, tmp_path)
    _choose(monkeypatch, tmp_path / "out", "PDF files (*.pdf)")

    assert window.export_report_dialog()
    _finish_job(window)

    output = tmp_path / "out.pdf"
    assert output.read_bytes().startswith(b"%PDF")
    assert not (tmp_path / "out.html").exists()
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
    buffer = QBuffer()
    buffer.setData(QByteArray(output.read_bytes()))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    document.load(buffer)
    assert document.status() == QPdfDocument.Status.Ready
    assert document.pageCount() >= 1
    buffer.close()
    assert window.statusBar().currentMessage() == "Report written: out.pdf"


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_suffix_wins_over_the_html_filter(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(window, tmp_path)
    _choose(monkeypatch, tmp_path / "typed.pdf", "HTML reports (*.html)")
    assert window.export_report_dialog()
    _finish_job(window)
    assert (tmp_path / "typed.pdf").read_bytes().startswith(b"%PDF")


def test_html_filter_appends_html_and_keeps_the_html_report(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.report import render_project_file

    project = _project(window, tmp_path)
    _choose(monkeypatch, tmp_path / "plain", "HTML reports (*.html)")
    assert window.export_report_dialog()
    _finish_job(window)
    assert (tmp_path / "plain.html").read_text(encoding="utf-8") == render_project_file(project)


def test_report_output_path_appends_the_filter_suffix(window: "MainWindow") -> None:
    html, pdf = window.report_file_filters()
    assert window.report_output_path(Path("a"), html) == Path("a.html")
    assert window.report_output_path(Path("a"), pdf) == Path("a.pdf")
    # a name with a suffix that is not a report suffix gets the filter's suffix appended
    assert window.report_output_path(Path("a.name"), pdf) == Path("a.name.pdf")
    assert window.report_output_path(Path("a.PDF"), html) == Path("a.PDF")


def test_pdf_export_error_shows_a_message(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    assert window.export_report(tmp_path / "missing_dir" / "r.pdf")
    _finish_job(window)
    project.write_bytes(b"not a zip archive")
    assert window.export_report(tmp_path / "r.pdf")
    _finish_job(window)
    assert [title for title, _text in shown] == ["Cannot export report"] * 2
    assert not (tmp_path / "missing_dir").exists()
    assert not (tmp_path / "r.pdf").exists()


def test_polish_pdf_filter_text(window: "MainWindow") -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    text = translator.translate("MainWindow", "PDF files (*.pdf)")
    assert text
    assert text != "PDF files (*.pdf)"
    question = translator.translate(
        "MainWindow", "{name} already exists. Do you want to replace it?"
    )
    assert question
    assert "{name}" in question


def _answer_overwrite(monkeypatch: pytest.MonkeyPatch, answer: object) -> list[str]:
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


@pytest.mark.usefixtures("pdf_fonts")
def test_typed_name_without_suffix_asks_before_replacing_an_existing_file(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _project(window, tmp_path)
    existing = tmp_path / "out.pdf"
    existing.write_bytes(b"old")
    _choose(monkeypatch, tmp_path / "out", "PDF files (*.pdf)")

    asked = _answer_overwrite(monkeypatch, QMessageBox.StandardButton.No)
    assert not window.export_report_dialog()
    assert asked == ["out.pdf already exists. Do you want to replace it?"]
    assert existing.read_bytes() == b"old"
    assert not window.is_busy

    _answer_overwrite(monkeypatch, QMessageBox.StandardButton.Yes)
    assert window.export_report_dialog()
    _finish_job(window)
    assert existing.read_bytes().startswith(b"%PDF")


def test_typed_name_with_suffix_is_not_asked_again(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(window, tmp_path)
    (tmp_path / "out.html").write_text("old", encoding="utf-8")
    _choose(monkeypatch, tmp_path / "out.html", "HTML reports (*.html)")
    asked = _answer_overwrite(monkeypatch, None)
    assert window.export_report_dialog()
    _finish_job(window)
    assert asked == []


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_filter_replaces_the_suggested_html_suffix(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(window, tmp_path)
    _choose(monkeypatch, tmp_path / "block.html", "PDF files (*.pdf)")
    assert window.export_report_dialog()
    _finish_job(window)
    assert (tmp_path / "block.pdf").read_bytes().startswith(b"%PDF")
    assert not (tmp_path / "block.html").exists()


def test_pdf_filter_asks_before_replacing_the_file_it_changed_the_name_to(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _project(window, tmp_path)
    (tmp_path / "block.pdf").write_bytes(b"old")
    _choose(monkeypatch, tmp_path / "block.html", "PDF files (*.pdf)")
    asked = _answer_overwrite(monkeypatch, QMessageBox.StandardButton.No)
    assert not window.export_report_dialog()
    assert asked == ["block.pdf already exists. Do you want to replace it?"]
    assert (tmp_path / "block.pdf").read_bytes() == b"old"


def test_report_output_path_follows_the_filter_for_the_suggested_name(
    window: "MainWindow",
) -> None:
    html, pdf = window.report_file_filters()
    suggested = "a.html"
    assert window.report_output_path(Path("d/a.html"), pdf, suggested) == Path("d/a.pdf")
    assert window.report_output_path(Path("a.html"), html, suggested) == Path("a.html")
    # a suffix the user typed is kept, another one gets the filter's appended
    assert window.report_output_path(Path("b.html"), pdf, suggested) == Path("b.html")
    assert window.report_output_path(Path("raport.v2"), pdf, suggested) == Path("raport.v2.pdf")
    assert window.report_output_path(Path("raport.v2"), html, suggested) == Path("raport.v2.html")


def test_pdf_write_failure_reports_a_failed_job(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import report_pdf

    _project(window, tmp_path)
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))

    def broken(_html: str) -> bytes:
        raise RuntimeError("no fonts")

    monkeypatch.setattr(report_pdf, "html_to_pdf_bytes", broken)
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, ok: finished.append((kind, ok)))

    assert window.export_report(tmp_path / "r.pdf")
    _finish_job(window)

    assert shown == ["Cannot export report"]
    assert finished == [("export_report", False)]
    assert not (tmp_path / "r.pdf").exists()


def test_export_refuses_a_project_file_replaced_after_loading(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    import trimesh
    from PySide6.QtWidgets import QMessageBox

    project = _project(window, tmp_path)
    other_model = tmp_path / "other.stl"
    trimesh.creation.box(extents=[10.0, 20.0, 30.0]).export(other_model, file_type="stl")
    other = tmp_path / "other.mrcast"
    assert window.create_project(other_model, "mm", other)
    _finish_job(window)
    assert window.open_project(project)  # the window shows the first project again
    _finish_job(window)
    shutil.copyfile(other, project)  # another program replaces the file

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    for name in ("r.html", "r.pdf"):
        assert window.export_report(tmp_path / name)
        _finish_job(window)

    assert [title for title, _text in shown] == ["Cannot export report"] * 2
    assert all("replaced by another program" in text for _title, text in shown)
    assert not (tmp_path / "r.html").exists()
    assert not (tmp_path / "r.pdf").exists()


def _answer_unsaved_question(
    monkeypatch: pytest.MonkeyPatch, button_text: str | None, asked: list[str]
) -> None:
    """Make the unsaved-changes question click ``button_text`` (``None``: Cancel)."""
    from PySide6.QtWidgets import QMessageBox

    def fake_exec(box: QMessageBox) -> int:
        asked.append(box.text())
        wanted = button_text if button_text is not None else "Cancel"
        for button in box.buttons():
            if button.text().replace("&", "") == wanted:
                button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)


def _stub_file_dialog(monkeypatch: pytest.MonkeyPatch, output: Path) -> list[str]:
    from PySide6.QtWidgets import QFileDialog

    calls: list[str] = []

    def save_dialog(_parent: object, _title: str, start: str, _filters: str) -> tuple[str, str]:
        calls.append(start)
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", save_dialog)
    return calls


def test_unsaved_changes_save_and_export(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.project import load_project
    from mrfoundry.report import render_project_file

    output = tmp_path / "out.html"
    project = _project(window, tmp_path)
    before = render_project_file(project)
    assert window.set_mold_top("+x")
    assert window.is_modified
    _stub_file_dialog(monkeypatch, output)
    asked: list[str] = []
    _answer_unsaved_question(monkeypatch, "Save and export", asked)

    assert window.export_report_dialog()
    assert not output.exists()  # the save job runs first
    _finish_job(window)

    assert asked == [
        "The project block.mrcast has unsaved changes that the report would not show. "
        "Save them before exporting?"
    ]
    assert not window.is_modified
    casting_model = load_project(project).project.casting_model
    assert casting_model is not None
    assert casting_model.mold_orientation is not None
    after = render_project_file(project)
    assert after != before
    assert output.read_text(encoding="utf-8") == after


def test_unsaved_changes_export_saved_version(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.report import render_project_file

    output = tmp_path / "out.html"
    project = _project(window, tmp_path)
    saved = render_project_file(project)
    assert window.set_mold_top("+x")
    _stub_file_dialog(monkeypatch, output)
    asked: list[str] = []
    _answer_unsaved_question(monkeypatch, "Export saved version", asked)

    assert window.export_report_dialog()
    _finish_job(window)

    assert len(asked) == 1
    assert window.is_modified  # still unsaved
    assert output.read_text(encoding="utf-8") == saved
    assert render_project_file(project) == saved


def test_unsaved_changes_cancel_does_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.report import render_project_file

    output = tmp_path / "out.html"
    project = _project(window, tmp_path)
    saved = render_project_file(project)
    assert window.set_mold_top("+x")
    dialog_calls = _stub_file_dialog(monkeypatch, output)
    asked: list[str] = []
    _answer_unsaved_question(monkeypatch, None, asked)

    assert not window.export_report_dialog()

    assert len(asked) == 1
    assert dialog_calls == []  # no file dialog after Cancel
    assert not output.exists()
    assert window.is_modified
    assert render_project_file(project) == saved


def test_unsaved_changes_save_failure_exports_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs

    output = tmp_path / "out.html"
    _project(window, tmp_path)
    assert window.set_mold_top("+x")
    _stub_file_dialog(monkeypatch, output)
    _answer_unsaved_question(monkeypatch, "Save and export", [])

    def failing_save(*_args: object) -> object:
        raise OSError("disk full")

    monkeypatch.setattr(background_jobs, "save_project", failing_save)
    warned: list[str] = []
    question_exec = QMessageBox.exec

    def exec_box(box: QMessageBox) -> int:
        # The error dialog of the failed save is run with exec like the question before it.
        if box.windowTitle() == "Cannot save project":
            warned.append(box.windowTitle())
            return 0
        return question_exec(box)

    monkeypatch.setattr(QMessageBox, "exec", exec_box)

    assert window.export_report_dialog()
    _finish_job(window)

    assert warned
    assert not output.exists()
    assert window.is_modified


def test_no_question_without_unsaved_changes(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out.html"
    _project(window, tmp_path)
    _stub_file_dialog(monkeypatch, output)
    asked: list[str] = []
    _answer_unsaved_question(monkeypatch, None, asked)

    assert window.export_report_dialog()
    _finish_job(window)

    assert asked == []
    assert output.exists()


def test_typed_parting_plane_value_counts_as_unsaved_change_for_the_export(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A value typed without Enter is committed first: the question shows, the report has it."""
    from mrfoundry.project import load_project
    from mrfoundry.report import render_project_file

    output = tmp_path / "out.html"
    project = _project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0125)
    assert window.save_current_project()
    _finish_job(window)
    assert not window.is_modified
    old_report = render_project_file(project)
    window.parting_plane_panel.offset_spin.lineEdit().setText("20")  # no Enter, no focus-out
    _stub_file_dialog(monkeypatch, output)
    asked: list[str] = []
    _answer_unsaved_question(monkeypatch, "Save and export", asked)

    assert window.export_report_dialog()
    _finish_job(window)

    assert len(asked) == 1  # the typed value made the project modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.parting_plane is not None
    assert stored.parting_plane.offset_m == pytest.approx(0.020)
    new_report = render_project_file(project)
    assert new_report != old_report
    assert output.read_text(encoding="utf-8") == new_report
