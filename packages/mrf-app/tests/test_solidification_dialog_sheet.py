"""Saving the sheet of a run from the window of the solidification simulation.

Every value is FICTITIOUS. The runs are real ones in the worker thread; those that must fail do so
in a child process of their own.
"""

from __future__ import annotations

import errno
import importlib
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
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
        self.defaults: list[object] = []
        """The default button of every question, which Enter presses."""
        self.messages: list[tuple[str, str]] = []
        self.details: list[str] = []
        self.starts: list[str] = []
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._message(box))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._save_file)

    def _question(
        self, _parent: object, _title: str, text: str, _buttons: object, default: object
    ) -> object:
        from PySide6.QtWidgets import QMessageBox

        self.questions.append(text)
        self.defaults.append(default)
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
    dialog._result_is_old = True
    assert "does not show the change either" not in dialog.message_text()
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


def test_after_changed_inputs_the_sheet_is_still_that_of_the_run(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _run(qapp, dialog, bench)
    bench.write(re.sub("(?m)^spacing_m = .*$", "spacing_m = 0.0125", helpers.INPUTS))

    dialog._on_inputs_saved(bench.inputs)

    either = "The sheet of this simulation does not show the change either."
    assert either in dialog.message_label.text()
    assert dialog.save_sheet_button.isEnabled()


def test_the_proposed_name_is_that_of_the_file_that_was_written(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)
    assert dialog._outcome is not None
    dialog._outcome = replace(dialog._outcome, results=bench.folder / "out-2.h5")

    assert not dialog.save_sheet()

    assert answers.starts == [str(bench.folder / "out-2-sheet.html")]


def test_a_sheet_saved_while_another_project_opens_is_not_one_of_that_project(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _run(qapp, dialog, bench)
    other = Path(shutil.copy(bench.project, bench.folder / "second.mrcast"))
    output = bench.folder / "sheet.html"

    def choose(*_args: object, **_options: object) -> tuple[str, str]:
        _set_state(dialog, bench, project=other)
        return str(output), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)

    assert dialog.save_sheet()

    assert output.exists()
    assert dialog._sheet_file is None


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
    from PySide6.QtWidgets import QFileDialog, QMessageBox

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
        assert answers.defaults[-1] == QMessageBox.StandardButton.No  # Enter keeps the sheet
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


@pytest.mark.real_child_process
def test_the_window_says_that_the_sheet_is_all_that_is_left(
    qapp: QApplication, unsaved: SolidificationDialog, switcher: LanguageSwitcher
) -> None:
    text = "The sheet is all that you can still save of this simulation."
    assert text in unsaved.message_label.text()
    assert NOW_OR_NEVER not in unsaved.message_label.text()

    switcher.set_language("pl")
    qapp.processEvents()

    assert "Karta to wszystko, co można jeszcze zapisać" in unsaved.message_label.text()


@pytest.mark.real_child_process
@pytest.mark.parametrize("closed", ["owner", "window"])
def test_inputs_saved_while_the_form_closes_ask_nothing_more_about_the_sheet(
    unsaved: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    closed: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    unsaved.new_inputs()
    form = unsaved._input_form
    assert form is not None
    asked: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return QMessageBox.StandardButton.Yes if len(asked) == 1 else QMessageBox.StandardButton.No

    def close_and_save() -> bool:
        assert unsaved.isVisible()  # so that the user sees what the question is about
        assert len(asked) == (1 if closed == "owner" else 0)  # the sheet comes before the inputs
        form.saved.emit(bench.folder / "new.toml")
        form.hide()
        return True

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(form, "close", close_and_save)
    outcome = unsaved._outcome
    if closed == "owner":
        unsaved.hide()
        assert unsaved.close_input_form()
        assert len(asked) == 1
        assert GO_ON in asked[0]
    else:
        unsaved.close()
        assert unsaved.isHidden()
        assert asked == []
    assert unsaved._outcome is outcome
    assert unsaved.inputs_edit.text() == str(bench.inputs)


@pytest.mark.real_child_process
@pytest.mark.parametrize("action", ["choose_inputs", "saved in the form", "estimate"])
def test_another_project_that_opens_during_the_question_gets_nothing_of_the_one_before(
    unsaved: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    other = Path(shutil.copy(bench.project, bench.folder / "second.mrcast"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(bench.inputs), ""))
    unsaved._form_project = unsaved._files_project

    def question(*_args: object) -> object:
        _set_state(unsaved, bench, project=other)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    if action == "choose_inputs":
        unsaved.choose_inputs()
    elif action == "estimate":
        assert not unsaved.estimate()
    else:
        unsaved._on_inputs_saved(bench.folder / "new.toml")

    assert unsaved.project_edit.text() == str(other)
    assert unsaved.inputs_edit.text() == ""
    assert not unsaved.is_busy


@pytest.mark.real_child_process
def test_the_next_run_has_an_unsaved_sheet_again(
    qapp: QApplication, unsaved: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    answers.save_as = bench.folder / "sheet.html"
    assert unsaved.save_sheet()

    _run(qapp, unsaved, bench)

    assert "sheet.html" not in unsaved.message_label.text()
    assert not unsaved.close_input_form()
    assert len(answers.questions) == 1


def test_a_run_with_a_results_file_is_dropped_without_a_question(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)

    assert dialog.close_input_form()
    assert dialog.estimate()

    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert answers.questions == []


# -- when the results file was written, and is gone or changed since ----------------------------

LOST = {
    "en": "The results file out.h5 was changed, moved or deleted after the last simulation, and "
    "its sheet is not saved. The sheet cannot be made later. Go on without it?",
    "pl": "Plik wyników out.h5 został zmieniony, przeniesiony lub usunięty po ostatniej "
    "symulacji, a jej karta nie jest zapisana. Karty nie da się utworzyć później. Kontynuować "
    "bez niej?",
}


def _lose(results: Path, how: str) -> None:
    """Do to the results file what another program or the user can do after the run."""
    if how == "deleted":
        results.unlink()
    elif how == "folder deleted":
        shutil.rmtree(results.parent)
    elif how == "replaced":
        results.write_bytes(OLD)
    else:
        status = results.stat()
        os.utime(results, ns=(status.st_atime_ns, status.st_mtime_ns + 2_000_000_000))


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("how", ["deleted", "replaced", "new time"])
def test_a_lost_results_file_makes_the_sheet_the_only_record(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: Answers,
    switcher: LanguageSwitcher,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    language: str,
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    folder = str(bench.profile)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: folder)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(bench.inputs), ""))
    _run(qapp, dialog, bench)
    dialog._form_project = dialog._files_project  # as after New file...
    outcome, summary = dialog._outcome, dialog.details_text.toPlainText()
    switcher.set_language(language)
    qapp.processEvents()
    answers.questions.clear()
    _lose(bench.results, how)

    drops: tuple[Callable[[], object], ...] = (
        dialog.estimate,
        dialog.start,
        dialog.choose_inputs,
        dialog.choose_profile,
        dialog.choose_public_materials,
        dialog.close_input_form,
        dialog.may_drop_result,
        lambda: dialog.may_take_profile(bench.folder / "other profile"),
        lambda: dialog._on_inputs_saved(bench.folder / "other.toml"),
    )
    for count, drop in enumerate(drops, start=1):
        assert not drop()
        assert answers.questions == [LOST[language]] * count
        assert answers.defaults[-1] == QMessageBox.StandardButton.No  # Enter keeps the sheet
        assert dialog._outcome is outcome
        assert not dialog.is_busy
    assert dialog.inputs_edit.text() == str(bench.inputs)
    assert language != "en" or dialog.details_text.toPlainText() == summary
    assert dialog.save_sheet_button.isEnabled()

    dialog.close()  # only hidden, with its result
    assert len(answers.questions) == len(drops)
    answers.answer = "Yes"
    assert dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert len(answers.questions) == len(drops) + 1
    assert dialog._outcome is None


def test_a_saved_sheet_needs_no_question_after_the_results_file_is_lost(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)
    answers.save_as = bench.folder / "sheet.html"
    assert dialog.save_sheet()
    bench.results.unlink()

    assert dialog.close_input_form()
    assert dialog.may_drop_result()
    assert answers.questions == []


def test_the_file_that_the_run_wrote_counts_and_not_the_one_for_the_next_run(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    _run(qapp, dialog, bench)
    dialog._results = bench.folder / "second.h5"  # does not exist

    assert dialog.may_drop_result()
    assert answers.questions == []
    bench.results.unlink()
    assert not dialog.may_drop_result()
    assert answers.questions == [LOST["en"]]


def test_the_results_file_is_looked_at_only_when_the_sheet_would_go(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import solidification_dialog

    looks: list[Path] = []

    def is_lost(results: Path, _mark: object) -> bool:
        looks.append(results)
        return False

    _run(qapp, dialog, bench)
    monkeypatch.setattr(solidification_dialog, "_is_lost", is_lost)

    _set_state(dialog, bench)  # comes again and again from the main window
    dialog.retranslate_ui()
    dialog._update()
    assert looks == []

    assert dialog.may_drop_result()
    assert looks == [bench.results]


@pytest.mark.parametrize("place", ["file", "folder", "link"])
def test_a_results_file_that_is_not_there_is_lost(tmp_path: Path, place: str) -> None:
    from mrfoundry.app.solidification_dialog import _is_lost

    results = tmp_path / "runs" / "out.h5"
    results.parent.mkdir()
    results.write_bytes(OLD)
    mark = solidification_job.file_mark(results)
    path = results
    if place == "link":
        path = tmp_path / "link.h5"
        try:
            path.symlink_to(results)
        except OSError:
            pytest.skip("this user cannot make links")
    assert not _is_lost(path, mark)
    assert not _is_lost(path, None)  # nothing to compare with

    _lose(results, "folder deleted" if place == "folder" else "deleted")

    assert _is_lost(path, mark)
    assert _is_lost(path, None)


@pytest.mark.parametrize(
    "error",
    [PermissionError(errno.EACCES, "no access"), OSError(errno.ETIMEDOUT, "no answer")],
    ids=["no access", "no answer"],
)
def test_a_results_file_that_cannot_be_reached_is_not_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    from mrfoundry.app.solidification_dialog import _is_lost

    results = tmp_path / "out.h5"
    results.write_bytes(OLD)
    mark = solidification_job.file_mark(results)

    def stat(_path: Path, **_options: object) -> os.stat_result:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", stat)
        assert not _is_lost(results, mark)


def test_a_share_that_windows_does_not_find_is_not_a_deleted_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows gives ``ENOENT`` for the file and for the root of a share that does not answer."""
    from mrfoundry.app.solidification_dialog import _is_lost

    def stat(path: Path, **_options: object) -> os.stat_result:
        raise FileNotFoundError(errno.ENOENT, "not found", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", stat)
        assert not _is_lost(tmp_path / "out.h5", None)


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
    links: dict[str, Path] = {}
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
        (
            OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)),
            "There is not enough free disk space for the sheet.",
        ),
        (OSError(errno.EIO, os.strerror(errno.EIO)), "A file operation failed"),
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
