"""Saving the sheet of a run from the window of the solidification simulation.

Every value is FICTITIOUS. The runs are real ones in the worker thread; those that must fail do so
in a child process of their own.
"""

from __future__ import annotations

import errno
import importlib
import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import solidification_job
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.report_export import PdfFontsMissingError, PdfQtMissingError
from mrfoundry.app.solidification_sheet import SolidificationSheet
from mrfoundry.project import load_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
job_helpers = helpers.job_helpers

NOW_OR_NEVER = "it cannot be made later from the results file"
OLD = b"an older file"


class Answers:
    """Answers the questions and the file dialog, and records them with the messages."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        self.answer = "No"
        self.save_as: Path | None = None
        self.filter = 0
        """The index of the file type that is chosen."""
        self.questions: list[str] = []
        self.messages: list[tuple[str, str]] = []
        self.details: list[str] = []
        self.starts: list[str] = []
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._message(box))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._save_file)

    def _question(self, _parent: object, _title: str, text: str, *_args: object) -> object:
        from PySide6.QtWidgets import QMessageBox

        self.questions.append(text)
        return getattr(QMessageBox.StandardButton, self.answer)

    def _message(self, box: Any) -> None:
        self.messages.append((box.windowTitle(), box.text()))
        self.details.append(box.detailedText())

    def _save_file(
        self, _parent: object, _title: str, start: str, filters: str, **options: object
    ) -> tuple[str, str]:
        from PySide6.QtWidgets import QFileDialog

        assert options == {"options": QFileDialog.Option.DontConfirmOverwrite}
        self.starts.append(start)
        return ("" if self.save_as is None else str(self.save_as)), filters.split(";;")[self.filter]


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Answers:
    return Answers(monkeypatch)


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def dialog(
    qapp: QApplication,
    bench: Any,
    answers: Answers,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[SolidificationDialog]:
    from mrfoundry.app.solidification_dialog import SolidificationDialog

    dialog = SolidificationDialog(decimal_point=lambda: language_decimal_point(switcher.language))
    _set_state(dialog, bench)
    dialog.show()
    yield dialog
    bench.let_go()
    dispose_window(qapp, dialog)


def _set_state(dialog: SolidificationDialog, bench: Any, **changes: Any) -> None:
    state = {
        "saved": load_project(bench.project),
        "modified": False,
        "blocked": False,
        "profile": bench.profile,
        **changes,
    }
    dialog.set_state(state.pop("project", bench.project), **state)


def _run(qapp: QApplication, dialog: SolidificationDialog, bench: Any) -> SolidificationSheet:
    """Run the simulation; return its sheet."""
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    dialog._results = bench.results
    assert dialog.start()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog._outcome is not None
    sheet = dialog._outcome.sheet
    assert isinstance(sheet, SolidificationSheet)
    return sheet


def _fail_in(monkeypatch: pytest.MonkeyPatch, fail: Callable[..., Any], *args: Any) -> None:
    from mrfoundry.app import solidification_dialog

    def make(*job_args: Any, **kwargs: Any) -> Any:
        job = solidification_job.solidification_run_job(*job_args, **kwargs)
        job._args = (job._job, *args, *job._args)
        job._job = fail
        return job

    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)


# -- saving ------------------------------------------------------------------------------------


def test_the_sheet_of_a_run_is_saved_as_html_next_to_the_results_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    sheet = _run(qapp, dialog, bench)
    assert NOW_OR_NEVER in dialog.message_label.text()
    answers.save_as = bench.folder / "out-sheet.html"

    dialog.save_sheet_button.click()

    assert answers.starts == [str(bench.folder / "out-sheet.html")]
    assert answers.save_as.read_bytes() == sheet.html.encode("utf-8")
    message = dialog.message_label.text()
    assert "The sheet out-sheet.html was written." in message
    assert NOW_OR_NEVER not in message
    assert answers.questions == []
    assert answers.messages == []
    assert dialog.save_sheet_button.isEnabled()  # for the other format


@pytest.mark.parametrize(
    ("chosen", "file_type", "written"),
    [
        ("out-sheet.html", 1, "out-sheet.pdf"),  # only the type was changed
        ("my sheet", 1, "my sheet.pdf"),
        ("my sheet", 0, "my sheet.html"),
        ("sheet.v2", 0, "sheet.v2.html"),
        ("mine.html", 1, "mine.html"),
        ("mine.htm", 0, "mine.htm"),
        ("mine.PDF", 0, "mine.PDF"),
    ],
)
def test_the_suffix_and_the_file_type_decide_the_format(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
    chosen: str,
    file_type: int,
    written: str,
) -> None:
    from mrfoundry.app import solidification_sheet

    monkeypatch.setattr(solidification_sheet, "render_pdf_bytes", lambda *_args, **_kw: b"%PDF")
    sheet = _run(qapp, dialog, bench)
    before = set(bench.folder.iterdir())
    answers.save_as, answers.filter = bench.folder / chosen, file_type

    assert dialog.save_sheet()

    assert set(bench.folder.iterdir()) - before == {bench.folder / written}
    is_pdf = written.lower().endswith(".pdf")
    content = (bench.folder / written).read_bytes()
    assert content == (b"%PDF" if is_pdf else sheet.html.encode("utf-8"))


@pytest.mark.usefixtures("pdf_fonts")
def test_a_real_pdf(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)
    answers.save_as = bench.folder / "sheet.pdf"

    assert dialog.save_sheet()

    assert answers.save_as.read_bytes().startswith(b"%PDF-")


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_a_file_is_replaced_only_after_one_question(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers, answer: str
) -> None:
    sheet = _run(qapp, dialog, bench)
    output = bench.folder / "mine.html"
    output.write_bytes(OLD)
    answers.save_as, answers.answer = bench.folder / "mine", answer

    assert dialog.save_sheet() is (answer == "Yes")

    assert answers.questions == [
        f"mine.html already exists in the folder {bench.folder}. Do you want to replace it?"
    ]
    assert output.read_bytes() == (sheet.html.encode("utf-8") if answer == "Yes" else OLD)
    assert (NOW_OR_NEVER in dialog.message_label.text()) is (answer == "No")
    assert answers.messages == []


def test_a_canceled_file_dialog_writes_nothing(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)
    before = set(bench.folder.iterdir())

    assert not dialog.save_sheet()

    assert len(answers.starts) == 1
    assert set(bench.folder.iterdir()) == before
    assert NOW_OR_NEVER in dialog.message_label.text()


# -- when there is nothing to save -------------------------------------------------------------


def test_the_button_is_off_with_a_reason_until_a_run_has_ended(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import solidification_dialog

    button = dialog.save_sheet_button

    def check(reason: str) -> None:
        assert not button.isEnabled()
        assert button.toolTip() == reason
        assert not dialog.save_sheet()
        assert answers.starts == []

    wait = "Please wait until the current operation has finished."
    check("There is no result of a simulation in this window.")
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    check(wait)
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    check("There is no result of a simulation in this window.")
    make = bench.held(solidification_job.solidification_run_job, job_helpers.SIMULATED)
    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)
    dialog._results = bench.results
    dialog.start()
    check(wait)
    bench.let_go()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert button.isEnabled()
    assert "draft PDF" in button.toolTip()

    _set_state(dialog, bench, blocked=True)  # another job of the program
    check(wait)
    _set_state(dialog, bench)
    assert button.isEnabled()


@pytest.mark.real_child_process
@pytest.mark.parametrize("also_in_the_save", [False, True])
def test_a_run_without_a_sheet_says_why(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
    also_in_the_save: bool,
) -> None:
    _fail_in(monkeypatch, job_helpers.fail_in_the_sheet, also_in_the_save)
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)

    message = dialog.message_label.text()
    assert "No sheet of this simulation could be made. The reason is below." in message
    assert NOW_OR_NEVER not in message
    details = dialog.details_text.toPlainText()
    assert "Why there is no sheet, in English:\n• ValueError: no page today" in details
    assert "All metal is solid after" in details
    assert not dialog.save_sheet_button.isEnabled()
    assert dialog.save_sheet_button.toolTip() == "No sheet of this simulation could be made."
    assert not dialog.save_sheet()
    assert dialog.close_input_form()  # there is nothing to ask about
    assert answers.questions == []


# -- the sheet belongs to its run --------------------------------------------------------------


def test_after_a_changed_project_the_sheet_is_still_that_of_the_run(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    from mrfoundry.app import cli

    sheet = _run(qapp, dialog, bench)
    either = "The sheet of this simulation does not show the change either."
    assert either not in dialog.message_label.text()
    assert cli.main(["set-mold", str(bench.project), "--top", "+x"]) == cli.EXIT_OK
    _set_state(dialog, bench)
    assert dialog._preview is None  # the estimate went, but the sheet needs the one of its run

    assert either in dialog.message_label.text()
    answers.save_as = bench.folder / "sheet.html"
    assert dialog.save_sheet()

    assert answers.save_as.read_bytes() == sheet.html.encode("utf-8")
    assert either in dialog.message_label.text()


@pytest.mark.real_child_process
def test_a_run_that_was_ended_early_has_a_sheet(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: dialog._progress is not None or not dialog.is_busy)
    dialog.end_early()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    answers.save_as = bench.folder / "sheet.html"

    assert dialog.save_sheet()


# -- when the results file was not written -----------------------------------------------------


@pytest.fixture
def unsaved(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> SolidificationDialog:
    """The window after a run whose results file could not be written."""
    _fail_in(monkeypatch, job_helpers.fail_in_the_save, "full")
    _run(qapp, dialog, bench)
    assert "its results file was not written" in dialog.message_label.text()
    return dialog


GO_ON = "its sheet is not saved. The sheet cannot be made later. Go on without it?"


@pytest.mark.real_child_process
def test_the_only_record_of_a_run_is_not_dropped_without_a_question(
    qapp: QApplication,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    folder = str(bench.profile)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: folder)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(bench.inputs), ""))
    unsaved._form_project = unsaved._files_project  # as after New file...
    outcome = unsaved._outcome

    drops: tuple[Callable[[], object], ...] = (
        unsaved.estimate,
        unsaved.start,
        unsaved.choose_inputs,
        unsaved.choose_profile,
        unsaved.choose_public_materials,
        unsaved.close_input_form,
        lambda: unsaved._on_inputs_saved(bench.folder / "other.toml"),
    )

    for count, drop in enumerate(drops, start=1):
        assert not drop()
        assert len(answers.questions) == count
        assert GO_ON in answers.questions[-1]
        assert unsaved._outcome is outcome
        assert not unsaved.is_busy
    assert unsaved.inputs_edit.text() == str(bench.inputs)

    unsaved.close()  # only hidden, with its result
    assert len(answers.questions) == len(drops)
    assert unsaved._outcome is outcome
    answers.answer = "Yes"
    assert unsaved.close_input_form()
    assert unsaved.estimate()
    helpers.wait_until(qapp, lambda: not unsaved.is_busy)


@pytest.mark.real_child_process
def test_a_saved_sheet_needs_no_question(
    unsaved: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    answers.save_as = bench.folder / "out-sheet.html"
    assert unsaved.save_sheet()
    assert answers.starts == [str(bench.folder / "out-sheet.html")]

    assert unsaved.close_input_form()
    assert answers.questions == []


def test_a_run_with_a_results_file_is_dropped_without_a_question(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)

    assert dialog.close_input_form()
    assert dialog.estimate()

    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert answers.questions == []


# -- errors ------------------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_refused_place_has_a_message_and_no_question(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    switcher: LanguageSwitcher,
    language: str,
) -> None:
    public = bench.folder / "public"
    public.mkdir()
    dialog._public_materials = public
    _run(qapp, dialog, bench)
    switcher.set_language(language)
    qapp.processEvents()
    links = {}
    for name, target in (("project", bench.project), ("inputs", bench.inputs)):
        if sys.platform != "win32":
            links[name] = bench.folder / f"{name}.html"
            links[name].symlink_to(target)
    (bench.folder / "folder.html").mkdir()
    before = {path: path.read_bytes() for path in bench.folder.rglob("*") if path.is_file()}
    texts = {
        "en": (
            "Cannot save the sheet",
            "The sheet {name} could not be written:\n",
            "The output file must differ from the project file.",
            "The sheet must not replace the input file.",
            "The sheet must not replace the results file.",
            "The sheet must not replace the model of a body.",
            "The folder belongs to the foundry profile or to the public materials. Choose another "
            "one.",
            "The name ends in .mrcast, the suffix of a project, or is a link to such a file.",
            "The path is a folder, not a file.",
            "The folder was not found. Choose another one.",
        ),
        "pl": (
            "Nie można zapisać karty",
            "Nie udało się zapisać karty {name}:\n",
            "Plik wynikowy musi być inny niż plik projektu.",
            "Karta nie może zastąpić pliku danych.",
            "Karta nie może zastąpić pliku wyników.",
            "Karta nie może zastąpić modelu bryły.",
            "Folder należy do profilu odlewni lub do materiałów publicznych. Wybierz inny.",
            "Nazwa kończy się na .mrcast, czyli rozszerzeniem projektu, albo jest dowiązaniem do "
            "takiego pliku.",
            "Ścieżka wskazuje folder, a nie plik.",
            "Nie znaleziono folderu. Wybierz inny.",
        ),
    }[language]
    title, start, project, inputs, results, body, materials, suffix, is_folder, missing = texts
    for output, reason in (
        *(
            (links[name], text)
            for name, text in (("project", project), ("inputs", inputs))
            if links
        ),
        (bench.profile / "sheet.html", materials),
        (public / "sheet.html", materials),
        (bench.folder / "folder.html", is_folder),
        (bench.folder / "gone" / "sheet.html", missing),
    ):
        answers.save_as = output
        assert not dialog.save_sheet()
        assert answers.messages.pop() == (title, start.format(name=output.name) + reason)
        assert answers.details.pop()
    # A name in the file dialog gets a suffix, so only a link leads to these.
    if links:
        for target, reason in (
            (bench.results, results),
            (bench.folder / "riser.stl", body),
            (bench.folder / "other.mrcast", suffix),
        ):
            link = bench.folder / f"{target.name}.html"
            link.symlink_to(target)
            answers.save_as = link
            assert not dialog.save_sheet()
            assert answers.messages.pop() == (title, start.format(name=link.name) + reason)
            link.unlink()
    assert answers.questions == []
    assert before == {path: path.read_bytes() for path in bench.folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (PdfQtMissingError("no libEGL"), "cannot write a PDF"),
        (PdfFontsMissingError("no fonts"), "Save the sheet as HTML."),
        (OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)), "A file operation failed"),
        (MemoryError(), "Not enough memory."),
    ],
)
def test_an_error_of_the_pdf_is_shown_and_the_sheet_can_be_saved_as_html(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    reason: str,
) -> None:
    from mrfoundry.app import solidification_sheet

    def fail(*_args: object, **_kwargs: object) -> bytes:
        raise error

    monkeypatch.setattr(solidification_sheet, "render_pdf_bytes", fail)
    _run(qapp, dialog, bench)
    answers.save_as = bench.folder / "sheet.pdf"

    assert not dialog.save_sheet()

    assert reason in answers.messages[0][1]
    assert not answers.save_as.exists()
    assert NOW_OR_NEVER in dialog.message_label.text()
    answers.save_as = bench.folder / "sheet.html"
    assert dialog.save_sheet()
