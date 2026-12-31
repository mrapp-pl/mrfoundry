"""The form of the input file, opened from the window of the solidification simulation.

Every value is FICTITIOUS. The jobs are held at a certain point, so no test depends on the speed of
the machine.
"""

from __future__ import annotations

import importlib
import re
import shutil
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import solidification_job
from mrfoundry.app.solidification_input_file import read_solidification_input_file
from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN

if TYPE_CHECKING:
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget

    from mrfoundry.app.input_entries import Entry
    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog
    from mrfoundry.app.solidification_input_panel import SolidificationInputPanel

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")

_SPACING_MM = {"en": "12.5", "pl": "12,5"}
"""FICTITIOUS. A voxel size that the form shows with the separator of the language."""
_INPUTS_SAVED = {
    "en": "The input file was saved after the estimate. Estimate again before you start.",
    "pl": "Plik danych został zapisany po oszacowaniu. Przed rozpoczęciem oszacuj ponownie.",
}
_RESULT_IS_OLDER = {
    "en": "The input file was changed after this simulation.",
    "pl": "Plik danych został zmieniony po tej symulacji.",
}
_CHANGED_OUTSIDE = {
    "en": "in.toml was changed after the estimate. Estimate again before you start.",
    "pl": "in.toml: zawartość zmieniła się po oszacowaniu. Przed rozpoczęciem oszacuj ponownie.",
}
_SHEET_IS_OLDER = {
    "en": "The sheet of this simulation does not show the change either.",
    "pl": "Karta tej symulacji również nie pokazuje tej zmiany.",
}
_SPACING_AFTER_MM = "11"
"""FICTITIOUS. The voxel size that another program writes to the input file."""
_CHANGED_AGAIN = {
    "en": "Another program changed in.toml after it was read here.",
    "pl": "Inny program zmienił plik in.toml po tym, jak został tu odczytany.",
}
_CHANGED_AND_UNREADABLE = {
    "en": "Another program changed in.toml, and the file cannot be read now.",
    "pl": "Inny program zmienił plik in.toml i tego pliku nie można teraz odczytać.",
}
_FROM_BEFORE = {
    "en": "The form shows the inputs from before that change.",
    "pl": "Formularz pokazuje dane sprzed tej zmiany.",
}
_BLOCKED = {
    "en": "A calculation is running. Until it has finished, the inputs cannot be changed, and this "
    "window does not close with unsaved changes.",
    "pl": "Trwają obliczenia. Do ich zakończenia nie można zmieniać danych, a okna z niezapisanymi "
    "zmianami nie można zamknąć.",
}
"""True for an estimate, which simulates nothing, and for a run."""
_UNREADABLE = {
    "en": "in.toml cannot be read, so the form does not show it.",
    "pl": "Nie można odczytać pliku in.toml, więc formularz go nie pokazuje.",
}
_UNSAVED = {
    "en": "The inputs have unsaved changes. Save them?",
    "pl": "Dane mają niezapisane zmiany. Czy je zapisać?",
}
_NOT_SAVED = {"en": "{name} was not saved.", "pl": "Plik {name} nie został zapisany."}
_UNSAVED_IN_FORM = {
    "en": "The inputs in the form have unsaved changes. The simulation reads the file, so save or "
    "discard them first.",
    "pl": "Dane w formularzu mają niezapisane zmiany. Symulacja czyta plik, więc najpierw je "
    "zapisz lub odrzuć.",
}


class _Answers:
    """Answers the questions and the file dialogs, and records them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        self.answer = "Cancel"
        self.save_as: Path | None = None
        self.questions: list[str] = []
        self.messages: list[tuple[str, str]] = []
        self.starts: list[str] = []
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(
            QMessageBox,
            "exec",
            lambda box: self.messages.append((box.windowTitle(), box.text())),
        )
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._save_file)

    def _question(self, _parent: object, _title: str, text: str, *_args: object) -> object:
        from PySide6.QtWidgets import QMessageBox

        self.questions.append(text)
        return getattr(QMessageBox.StandardButton, self.answer)

    def _save_file(self, _parent: object, _title: str, start: str, *_args: object) -> Any:
        self.starts.append(start)
        return ("" if self.save_as is None else str(self.save_as)), ""


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    bench = helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))
    text = re.sub("(?m)^spacing_m = .*$", "spacing_m = 0.0125", helpers.INPUTS)
    bench.write(re.sub("(?m)^#.*\n", "", text))  # a save would ask about the comments
    return bench


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> _Answers:
    return _Answers(monkeypatch)


@pytest.fixture(params=["en", "pl"])
def language(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    language: str,
    answers: _Answers,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.profile_setting import save_profile_dir

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    save_profile_dir(settings, bench.profile)
    created = create_main_window(qapp, settings, language=language, view_3d=False)
    created.show()
    assert created.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not created.is_busy)
    created.solidification_action.trigger()
    yield created
    bench.let_go()
    helpers.wait_until(qapp, lambda: not created.is_busy)
    created._modified = False
    answers.answer = "Discard"
    dispose_window(qapp, created)
    created._switcher.set_language("en")


@pytest.fixture
def dialog(window: MainWindow) -> SolidificationDialog:
    dialog = window._solidification.dialog
    assert dialog is not None
    return dialog


def _edit(dialog: SolidificationDialog, bench: Any) -> SolidificationInputPanel:
    """Choose the input file and open it in the form."""
    dialog.set_inputs(bench.inputs)
    dialog.edit_inputs_button.click()
    form = dialog._input_form
    assert form is not None
    assert form.isVisible()
    return form


def _hold(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start an estimate that stops in the middle."""
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(solidification_dialog, "solidification_preview_job", make)
    dialog.estimate_button.click()
    helpers.wait_until(qapp, lambda: dialog._stage == helpers.job_helpers.HELD)


def _end(qapp: QApplication, dialog: SolidificationDialog) -> None:
    helpers.wait_until(qapp, lambda: not dialog.is_busy)


def _estimate(qapp: QApplication, dialog: SolidificationDialog) -> None:
    dialog.estimate_button.click()
    _end(qapp, dialog)
    assert dialog.can_start


def _activate(window: QWidget) -> None:
    from PySide6.QtTest import QTest

    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "the keys need an active window"


def _press_with_keys(button: QPushButton) -> None:
    """Go to ``button`` with Tab and press the space bar."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = button.window()
    _activate(window)
    for _stop in range(200):
        focused = window.focusWidget()
        if focused is button:
            QTest.keyClick(button, Qt.Key.Key_Space)
            return
        QTest.keyClick(focused or window, Qt.Key.Key_Tab)
    pytest.fail("Tab does not reach the button")


# -- a new file and the chosen one ---------------------------------------------------------------


def test_edit_needs_a_chosen_file_and_new_does_not(dialog: SolidificationDialog) -> None:
    assert dialog.new_inputs_button.isEnabled()
    assert not dialog.edit_inputs_button.isEnabled()

    dialog.edit_inputs()

    assert dialog._input_form is None


def test_a_new_file_becomes_the_input_file(
    dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    dialog.new_inputs_button.click()
    form = dialog._input_form
    assert form is not None
    assert form.isVisible()
    assert form.isWindow()
    assert form.path is None
    assert form.form.end_time.edit.text() == ""
    form.form.end_time.edit.setText("1000")
    answers.save_as = bench.folder / "new.toml"

    form.save_button.click()

    assert answers.starts == [str(bench.folder)]  # the folder of the project
    assert read_solidification_input_file(answers.save_as).end_time_s == 1000.0
    assert dialog.inputs_edit.text() == str(answers.save_as)
    assert dialog.edit_inputs_button.isEnabled()
    assert dialog.can_estimate


def test_a_new_file_after_an_edited_one_starts_empty(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    form = _edit(dialog, bench)
    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    form.form.spacing.edit.setText("10")

    dialog.new_inputs_button.click()
    assert answers.questions == [_UNSAVED[language]]
    assert form.path == bench.inputs  # canceled

    answers.answer = "Discard"
    dialog.new_inputs_button.click()
    assert form.path is None
    assert form.form.spacing.edit.text() == ""
    assert not form.is_modified
    assert dialog.inputs_edit.text() == str(bench.inputs)


def test_a_file_that_cannot_be_read_gives_the_reason_and_no_empty_form(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    bench.write("spacing_m = 'wide'\n")
    dialog.set_inputs(bench.inputs)

    dialog.edit_inputs_button.click()

    ((_title, text),) = answers.messages
    assert text.startswith(_UNREADABLE[language])
    assert "spacing_m" in text
    assert dialog._input_form is None or not dialog._input_form.isVisible()

    bench.inputs.unlink()
    dialog.edit_inputs_button.click()
    assert len(answers.messages) == 2
    assert dialog._input_form is None or not dialog._input_form.isVisible()


def test_an_unreadable_file_leaves_an_open_form_as_it_was(
    dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    broken = bench.folder / "broken.toml"
    broken.write_text("spacing_m = 'wide'\n", "utf-8")
    dialog.set_inputs(broken)

    dialog.edit_inputs_button.click()

    assert len(answers.messages) == 1
    assert answers.questions == []
    assert form.path == bench.inputs
    assert form.form.spacing.edit.text() == "10"


def test_edit_brings_back_the_unsaved_changes_of_the_same_file(
    dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")

    dialog.edit_inputs_button.click()

    assert answers.questions == []
    assert form.form.spacing.edit.text() == "10"


def test_the_changes_of_another_file_are_saved_without_choosing_it(
    dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    other = Path(shutil.copy(bench.inputs, bench.folder / "other.toml"))
    dialog.set_inputs(other)
    answers.answer = "Save"

    dialog.edit_inputs_button.click()

    assert read_solidification_input_file(bench.inputs).spacing_m == 0.01
    assert form.path == other
    assert dialog.inputs_edit.text() == str(other)


# -- after a save --------------------------------------------------------------------------------


def test_a_save_under_the_same_name_drops_the_estimate(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    form.form.spacing.edit.setText("10")
    assert dialog.details_text.toPlainText() != ""  # the file is as it was

    form.save_button.click()

    assert read_solidification_input_file(bench.inputs).spacing_m == 0.01
    assert not dialog.can_start
    assert dialog.can_estimate
    assert dialog.message_label.text() == _INPUTS_SAVED[language]
    assert dialog.details_text.toPlainText() == ""
    _estimate(qapp, dialog)
    dialog._preview = None  # else the text would not be shown in any case
    assert _INPUTS_SAVED[language] not in dialog.message_text()


def test_a_save_without_an_estimate_does_not_speak_of_one(
    dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    form.save_button.click()
    assert _INPUTS_SAVED[language] not in dialog.message_label.text()


def test_a_save_under_another_name_chooses_that_file_and_drops_the_rest(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    dialog._results = bench.results
    answers.save_as = bench.folder / "other.toml"

    form.save_as_button.click()

    assert dialog.inputs_edit.text() == str(answers.save_as)
    assert dialog.results_edit.text() == ""
    assert not dialog.can_start


def test_a_save_keeps_the_result_and_says_that_it_is_older(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    form.save_button.click()  # the file is then as the form writes it
    _estimate(qapp, dialog)
    dialog._results = bench.results
    dialog.start_button.click()
    _end(qapp, dialog)
    assert dialog._written == bench.results
    summary = dialog.details_text.toPlainText()
    form.save_button.click()  # with the same content
    assert not dialog.can_start
    assert _RESULT_IS_OLDER[language] not in dialog.message_label.text()
    form.form.spacing.edit.setText("10")

    form.save_button.click()

    assert _RESULT_IS_OLDER[language] in dialog.message_label.text()
    assert dialog.show_results_button.isEnabled()
    assert dialog.details_text.toPlainText() == summary
    assert not dialog.can_start
    _estimate(qapp, dialog)
    assert _RESULT_IS_OLDER[language] not in dialog.message_label.text()


def test_an_error_about_the_inputs_goes_when_they_are_saved(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    from mrfoundry.app.solidification_job import InputsChangedError

    form = _edit(dialog, bench)
    dialog._error = InputsChangedError(bench.inputs)
    form.save_button.click()
    assert dialog._error is None


def test_the_file_of_the_open_project_is_never_replaced(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, tmp_path: Path
) -> None:
    form = _edit(dialog, bench)
    content = bench.project.read_bytes()
    assert form.project_path() == bench.project
    link = tmp_path / "link.toml"  # its name does not give the project away
    link.hardlink_to(bench.project)

    assert not form.save_file(link)

    assert len(answers.messages) == 1
    assert bench.project.read_bytes() == content
    assert dialog.inputs_edit.text() == str(bench.inputs)


def test_the_form_follows_the_language(
    qapp: QApplication, window: MainWindow, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    other = "pl" if language == "en" else "en"

    window._switcher.set_language(other)
    qapp.processEvents()

    assert form.form.spacing.edit.text() == _SPACING_MM[other]
    assert not form.is_modified


# -- unsaved changes in the form -----------------------------------------------------------------


def _refuses(dialog: SolidificationDialog, language: str) -> bool:
    """Whether the window refuses because of the form; the buttons and the text have to agree."""
    refuses = _UNSAVED_IN_FORM[language] in dialog.message_label.text()
    assert dialog.estimate_button.isEnabled() != refuses
    assert dialog.can_estimate != refuses
    if refuses:
        assert not dialog.start_button.isEnabled()
        assert not dialog.estimate()
        assert not dialog.start()
        assert not dialog.is_busy
    return refuses


def test_unsaved_changes_of_the_input_file_let_nothing_start(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    assert not _refuses(dialog, language)
    _estimate(qapp, dialog)
    estimate = dialog.details_text.toPlainText()
    assert estimate

    form.form.spacing.edit.setText("10")

    assert _refuses(dialog, language)
    assert dialog.details_text.toPlainText() == estimate

    form.form.spacing.edit.setText(_SPACING_MM[language])  # typed back

    assert not _refuses(dialog, language)
    assert dialog.start_button.isEnabled()
    assert dialog.details_text.toPlainText() == estimate


@pytest.mark.parametrize("answer", ["Save", "Discard"])
def test_the_window_follows_when_the_changes_are_saved_or_discarded(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    answer: str,
) -> None:
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    form.form.spacing.edit.setText("10")
    assert _refuses(dialog, language)
    answers.answer = answer

    assert form.close()

    assert not _refuses(dialog, language)
    assert dialog.start_button.isEnabled() == (answer == "Discard")  # a save drops the estimate


def test_unsaved_changes_of_another_file_stop_nothing(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    dialog.set_inputs(Path(shutil.copy(bench.inputs, bench.folder / "other.toml")))
    assert not _refuses(dialog, language)
    dialog.set_inputs(bench.inputs)
    assert _refuses(dialog, language)
    answers.answer = "Discard"

    dialog.new_inputs_button.click()  # a new file has no name
    form.form.spacing.edit.setText("10")

    assert form.is_modified
    assert not _refuses(dialog, language)


@pytest.mark.parametrize("way", ["path", "hard link", "symbolic link"])
def test_the_same_file_reached_in_another_way_is_the_same_file(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str, way: str
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    other = bench.folder / "link.toml"
    if way == "path":
        other = bench.folder / ".." / bench.folder.name / bench.inputs.name
    elif way == "hard link":
        other.hardlink_to(bench.inputs)
    else:
        try:
            other.symlink_to(bench.inputs)
        except OSError as error:  # Windows asks for a right that not every user has
            pytest.skip(f"no symbolic links here: {error}")
    assert other != bench.inputs

    dialog.set_inputs(other)

    assert _refuses(dialog, language)
    dialog.edit_inputs_button.click()  # brings the changes to the front
    assert answers.questions == []
    assert form.form.spacing.edit.text() == "10"
    form.form.spacing.edit.setText(_SPACING_MM[language])
    assert not _refuses(dialog, language)


def _shown_texts_are_current(dialog: SolidificationDialog) -> bool:
    return (
        dialog.message_label.text() == dialog.message_text()
        and dialog.estimate_button.isEnabled() == dialog.can_estimate
        and dialog.start_button.isEnabled() == dialog.can_start
    )


def test_a_refusal_that_nothing_has_shown_yet_is_shown_when_estimate_is_pressed(
    dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    link = bench.folder.parent / "link.toml"
    link.hardlink_to(bench.inputs)
    dialog.set_inputs(link)
    form.form.spacing.edit.setText("10")
    away = bench.folder.rename(bench.folder.parent / "away")
    dialog._update()  # the file of the form cannot be found, so it is not known to be the same
    assert dialog.estimate_button.isEnabled()
    away.rename(bench.folder)

    dialog.estimate_button.click()

    assert not dialog.is_busy
    assert _refuses(dialog, language)


def test_the_form_holds_the_inputs_of_a_link_also_when_its_target_is_away(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    form = _edit(dialog, bench)
    dialog.set_inputs(_link(bench, "symbolic link"))
    form.form.spacing.edit.setText("10")
    away = bench.folder.rename(bench.folder.parent / "away")
    assert not form.save()
    answers.messages.clear()

    dialog.estimate_button.click()
    assert not dialog.is_busy
    assert _refuses(dialog, language)
    dialog.edit_inputs_button.click()  # brings the changes to the front

    assert answers.messages == []
    assert form.form.spacing.edit.text() == "10"
    away.rename(bench.folder)
    dialog.estimate_button.click()
    assert _refuses(dialog, language)


@pytest.mark.parametrize("question", ["sheet", "results file", "replace"])
def test_no_answer_leaves_an_outdated_window_behind(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    question: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _edit(dialog, bench)
    _estimate(qapp, dialog)
    dialog._results = None if question == "results file" else bench.results
    bench.results.write_bytes(b"FICTITIOUS")

    def refuse(*_args: object) -> bool:
        dialog._is_blocked = True  # without a refresh, as when a file has come back
        return False

    name = {"sheet": "_may_drop_sheet", "results file": "choose_results", "replace": "_may_replace"}
    monkeypatch.setattr(dialog, name[question], refuse)
    for press in (dialog.start, dialog.estimate) if question == "sheet" else (dialog.start,):
        dialog._is_blocked = False
        dialog._update()
        assert not press()
        assert not dialog.can_start
        assert _shown_texts_are_current(dialog)


def test_a_change_that_begins_during_a_question_lets_no_run_start(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    language: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    dialog._results = bench.results
    bench.results.write_bytes(b"FICTITIOUS")

    def change(_results: Path) -> bool:
        form.form.spacing.edit.setText("10")
        return True

    monkeypatch.setattr(dialog, "_may_replace", change)

    assert not dialog.start()

    assert _refuses(dialog, language)
    assert bench.results.read_bytes() == b"FICTITIOUS"


def test_a_file_changed_outside_waits_for_a_decision_in_the_form(
    dialog: SolidificationDialog, bench: Any, language: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.input_file_replacement import Replace

    form = _edit(dialog, bench)
    bench.write(bench.inputs.read_text("utf-8").replace("0.0125", "0.011"))
    monkeypatch.setattr(form, "_ask_about_losses", lambda _losses: Replace.CANCEL)

    assert not form.save()

    assert form.is_modified  # its inputs are in no file
    assert _refuses(dialog, language)


def _own_folder(bench: Any) -> Path:
    """Move the input file and its models to a folder that the project is not in."""
    folder = Path(bench.folder / "inputs")
    folder.mkdir()
    for name in ("riser.stl", "chill.stl", bench.inputs.name):
        (bench.folder / name).rename(folder / name)
    bench.inputs = folder / bench.inputs.name
    return folder


@pytest.mark.parametrize("look", ["save", "failed save to another file"])
def test_inputs_whose_file_is_gone_after_a_failed_save_let_nothing_start(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    look: str,
) -> None:
    folder = _own_folder(bench)
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    away = folder.rename(folder.with_name("renamed"))

    assert not form.save()

    ((_title, text),) = answers.messages
    assert text.startswith(_NOT_SAVED[language].format(name="in.toml"))
    assert form.is_modified  # nothing was edited, but its inputs are in no file
    assert _refuses(dialog, language)

    away.rename(folder)  # the same file is back; the form finds that out at the next save
    if look == "save":
        assert form.save()
    else:
        assert not form.save_file(bench.folder / "missing" / "other.toml")
        assert answers.messages[-1][1].startswith(_NOT_SAVED[language].format(name="other.toml"))

    assert not form.is_modified
    assert not _refuses(dialog, language)
    assert dialog.start_button.isEnabled() == (look != "save")  # a save drops the estimate
    _estimate(qapp, dialog)


# -- a file that another program changes while the form is open -----------------------------------


def _change_outside(bench: Any, before: str = "0.0125", after: str = "0.011") -> None:
    text = bench.inputs.read_text("utf-8")
    assert before in text
    bench.write(text.replace(before, after))


def _link(bench: Any, way: str) -> Path:
    """Another path of the input file, in another folder for ``symbolic link``."""
    if way == "path":
        return Path(bench.folder / ".." / bench.folder.name / bench.inputs.name)
    other = Path(bench.folder.parent / "elsewhere" / "link.toml")
    other.parent.mkdir()
    for name in ("riser.stl", "chill.stl"):
        shutil.copy(bench.folder / name, other.parent / name)
    try:
        other.symlink_to(bench.inputs)
    except OSError as error:  # Windows asks for a right that not every user has
        pytest.skip(f"no symbolic links here: {error}")
    return other


def test_an_open_form_shows_the_inputs_of_the_estimate_and_of_the_run(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    form = _edit(dialog, bench)
    spacing = form.form.spacing.edit
    assert spacing.text() == _SPACING_MM[language]
    _change_outside(bench)

    _hold(qapp, dialog, bench, monkeypatch)

    assert spacing.text() == _SPACING_AFTER_MM
    assert spacing.isReadOnly()
    bench.let_go()
    _end(qapp, dialog)
    assert dialog._preview is not None
    assert dialog._preview.given.spacing_m == 0.011
    assert spacing.text() == _SPACING_AFTER_MM
    assert not spacing.isReadOnly()
    assert not form.is_modified
    assert dialog.can_start

    dialog._results = bench.results
    dialog.start_button.click()
    _end(qapp, dialog)

    assert dialog._outcome is not None
    assert spacing.text() == _SPACING_AFTER_MM
    assert "in.toml" not in form.status_label.text()
    assert form.save()  # no question: the form knows the file as it is now
    assert (answers.questions, answers.messages) == ([], [])


def test_a_change_during_the_estimate_is_named_and_not_shown(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    form = _edit(dialog, bench)
    _change_outside(bench)
    _hold(qapp, dialog, bench, monkeypatch)  # it has read the file
    _change_outside(bench, "0.011", "0.01")

    bench.let_go()
    _end(qapp, dialog)

    assert dialog._preview is not None
    assert dialog._preview.given.spacing_m == 0.011
    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    assert _FROM_BEFORE[language] in form.status_label.text()
    assert not form.is_modified
    form.form.spacing.edit.setText("9")
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    assert _FROM_BEFORE[language] not in form.status_label.text()
    form.form.spacing.edit.setText(_SPACING_AFTER_MM)
    content = bench.inputs.read_bytes()
    assert not form.save()  # the question at a save stays, and its default is Cancel
    assert len(answers.messages) == 1
    assert bench.inputs.read_bytes() == content


def _run(qapp: QApplication, dialog: SolidificationDialog, bench: Any) -> str:
    """Estimate and run the chosen input file; return the summary."""
    _estimate(qapp, dialog)
    dialog._results = bench.results
    dialog.start_button.click()
    _end(qapp, dialog)
    assert dialog._written == bench.results
    return str(dialog.details_text.toPlainText())


def _check_older_result(dialog: SolidificationDialog, language: str, summary: str) -> None:
    """The result is there with its notes, and only a new estimate can start."""
    lines = dialog.message_label.text().splitlines()
    assert lines[2].startswith(_RESULT_IS_OLDER[language])
    assert lines[3:] == [_SHEET_IS_OLDER[language], _CHANGED_OUTSIDE[language]]
    assert dialog.details_text.toPlainText() == summary
    assert dialog.show_results_button.isEnabled()
    assert dialog.save_sheet_button.isEnabled()
    assert dialog.estimate_button.isEnabled()
    assert not dialog.start_button.isEnabled()


@pytest.mark.parametrize("press", ["edit", "start"])
def test_a_file_changed_outside_after_the_run_makes_the_result_older(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    press: str,
) -> None:
    dialog.set_inputs(bench.inputs)
    summary = _run(qapp, dialog, bench)
    outcome, content = dialog._outcome, bench.results.read_bytes()
    before = bench.inputs.read_text("utf-8")
    _change_outside(bench)

    if press == "edit":
        dialog.edit_inputs_button.click()
        assert dialog._input_form is not None
        assert dialog._input_form.form.spacing.edit.text() == _SPACING_AFTER_MM
    else:
        dialog.start_button.click()

    assert not dialog.is_busy
    assert answers.questions == []  # the results file is there, and would have been replaced
    assert dialog._outcome is outcome
    assert bench.results.read_bytes() == content
    _check_older_result(dialog, language, summary)

    bench.write(before)
    dialog.edit_inputs_button.click()
    assert _RESULT_IS_OLDER[language] not in dialog.message_label.text()
    _estimate(qapp, dialog)
    assert _CHANGED_OUTSIDE[language] not in dialog.message_label.text()


def test_a_file_with_its_former_content_gives_no_note(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    dialog.set_inputs(bench.inputs)
    _run(qapp, dialog, bench)
    message, before = dialog.message_label.text(), bench.inputs.read_text("utf-8")
    _change_outside(bench)
    bench.write(before)

    dialog.edit_inputs_button.click()

    assert dialog.message_label.text() == message
    assert dialog.can_start


def test_a_new_comment_counts_as_a_change(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    dialog.set_inputs(bench.inputs)
    summary = _run(qapp, dialog, bench)
    bench.write("# FICTITIOUS\n" + bench.inputs.read_text("utf-8"))

    dialog.start_button.click()

    assert not dialog.is_busy
    _check_older_result(dialog, language, summary)


def test_an_error_goes_with_the_estimate_that_it_asks_to_start_again(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    dialog._results = bench.folder / "no folder" / "out.h5"
    dialog.start_button.click()
    _end(qapp, dialog)
    assert dialog._error is not None
    assert dialog.can_start
    _change_outside(bench)

    dialog.start_button.click()

    assert dialog.message_label.text() == _CHANGED_OUTSIDE[language]
    assert dialog.details_text.toPlainText() == ""


@pytest.mark.parametrize("damage", ["not valid", "gone"])
def test_a_file_that_cannot_be_read_any_more_keeps_the_result(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    damage: str,
) -> None:
    dialog.set_inputs(bench.inputs)
    summary = _run(qapp, dialog, bench)
    if damage == "gone":
        bench.inputs.unlink()
    else:
        bench.write("spacing_m = ")

    message, before = dialog.message_label.text(), dialog._outcome

    dialog.edit_inputs_button.click()

    ((_title, text),) = answers.messages
    assert text.startswith(_UNREADABLE[language])
    if damage == "not valid":
        _check_older_result(dialog, language, summary)
        return
    assert dialog.message_label.text() == message  # the file can come back as it was
    assert dialog.can_start
    dialog.start_button.click()
    assert not dialog.is_busy
    assert answers.questions == []
    assert dialog._outcome is before
    assert _RESULT_IS_OLDER[language] not in dialog.message_label.text()
    assert _CHANGED_OUTSIDE[language] in dialog.message_label.text()
    assert not dialog.can_start


@pytest.mark.parametrize("answer", ["No", "Yes"])
def test_a_change_is_named_before_the_question_about_the_sheet(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    answer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialog.set_inputs(bench.inputs)
    summary = _run(qapp, dialog, bench)
    bench.results.unlink()  # the sheet is all that is left
    _change_outside(bench)
    dialog.start_button.click()
    assert answers.questions == []
    dialog._result_has_old_inputs = dialog._inputs_changed_outside = False
    may_drop = dialog._may_drop_sheet
    shown: list[str] = []

    def ask() -> bool:
        shown.append(dialog.message_label.text())
        return may_drop()

    monkeypatch.setattr(dialog, "_may_drop_sheet", ask)
    answers.answer = answer

    dialog.estimate_button.click()

    assert len(answers.questions) == 1
    assert _RESULT_IS_OLDER[language] in shown[0]
    assert dialog.is_busy == (answer == "Yes")
    if answer == "No":
        assert dialog.details_text.toPlainText() == summary
        assert _RESULT_IS_OLDER[language] in dialog.message_label.text()
    _end(qapp, dialog)


def test_a_change_during_the_question_keeps_the_result(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    language: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialog.set_inputs(bench.inputs)
    summary = _run(qapp, dialog, bench)

    def change(_results: Path) -> bool:
        _change_outside(bench)
        return True

    monkeypatch.setattr(dialog, "_may_replace", change)

    dialog.start_button.click()

    assert not dialog.is_busy
    _check_older_result(dialog, language, summary)


def test_a_start_refused_for_a_changed_file_shows_the_new_inputs_in_the_form(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    _change_outside(bench)

    dialog.start_button.click()  # asks for no results file, although none is chosen

    assert not dialog.is_busy
    assert dialog.message_label.text() == _CHANGED_OUTSIDE[language]
    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _CHANGED_AGAIN[language] not in form.status_label.text()


def test_a_run_refused_for_a_changed_file_shows_the_new_inputs(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    language: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import solidification_dialog

    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    dialog._results = bench.results
    make = solidification_job.solidification_run_job

    def make_after_change(*args: Any, **kwargs: Any) -> Any:
        _change_outside(bench)  # after the window has compared the file
        return make(*args, **kwargs)

    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make_after_change)

    dialog.start_button.click()
    assert form.form.spacing.edit.text() == _SPACING_MM[language]  # those of the estimate
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    _end(qapp, dialog)

    assert not dialog.can_start  # an estimate has to come first
    assert dialog._outcome is None
    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _CHANGED_AGAIN[language] not in form.status_label.text()


@pytest.mark.parametrize("damage", ["not valid", "gone"])
def test_a_changed_file_that_cannot_be_read_is_named_in_the_form(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    damage: str,
) -> None:
    form = _edit(dialog, bench)
    content = bench.inputs.read_text("utf-8")
    if damage == "gone":
        bench.inputs.unlink()
    else:
        bench.write("spacing_m = 'wide'\n")

    dialog.estimate_button.click()
    assert _CHANGED_AND_UNREADABLE[language] in form.status_label.text()
    _end(qapp, dialog)

    assert _CHANGED_AND_UNREADABLE[language] in form.status_label.text()
    assert _FROM_BEFORE[language] in form.status_label.text()
    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    assert form.is_modified  # the inputs are in no file
    bench.write(content)  # repaired
    _come_back(form, dialog)
    _estimate(qapp, dialog)
    assert _CHANGED_AND_UNREADABLE[language] not in form.status_label.text()
    assert (answers.questions, answers.messages) == ([], [])


def _come_back(form: SolidificationInputPanel, dialog: SolidificationDialog) -> None:
    """Give the focus to a window of the app, as after the work in another program."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    def has_focus(window: QWidget) -> bool:
        return QGuiApplication.focusWindow() == window.windowHandle()

    app = QApplication.instance()
    for window in (form, dialog):  # one of the two may have it already
        _activate(window)
        helpers.wait_until(app, partial(has_focus, window))


def _damage(bench: Any, damage: str) -> None:
    if damage == "not valid":
        bench.write("spacing_m = 'wide'\n")
        return
    bench.inputs.unlink()
    if damage == "folder":
        bench.inputs.mkdir()


def _find_damaged(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, damage: str, job: str
) -> SolidificationInputPanel:
    """Open the form, damage its file and let an estimate or the start of a run find that out.

    An estimate fails in its job. A run does not get that far: Start compares the file with the one
    of the estimate first and drops the estimate.
    """
    form = _edit(dialog, bench)
    if job == "run":
        _estimate(qapp, dialog)
        dialog._results = bench.results
    _damage(bench, damage)
    (dialog.start_button if job == "run" else dialog.estimate_button).click()
    _end(qapp, dialog)
    if job == "run":
        assert dialog._inputs_changed_outside
        assert dialog._error is None
        assert not dialog.can_start
    else:
        assert dialog._error is not None
    assert dialog._outcome is None
    return form


@pytest.mark.parametrize("job", ["estimate", "run"])
@pytest.mark.parametrize("damage", ["not valid", "gone", "folder"])
@pytest.mark.parametrize("end", ["form", "dialog", "main window", "new file", "other file"])
def test_inputs_whose_file_a_job_cannot_read_are_asked_about_once(
    qapp: QApplication,
    window: MainWindow,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    job: str,
    damage: str,
    end: str,
) -> None:
    other = Path(shutil.copy(bench.inputs, bench.folder / "other.toml"))
    form = _find_damaged(qapp, dialog, bench, damage, job)
    ends: dict[str, Callable[[], object]] = {
        "form": form.close,
        "dialog": dialog.close,
        "main window": window.close,
        "new file": dialog.new_inputs_button.click,
        "other file": lambda: form.open_file(other),
    }

    assert _refuses(dialog, language)
    ends[end]()

    assert answers.questions == [_UNSAVED[language]]  # and the answer was Cancel
    assert all(shown.isVisible() for shown in (form, dialog, window))
    assert form.path == bench.inputs
    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    answers.answer = "Discard"
    ends[end]()
    assert answers.questions == [_UNSAVED[language]] * 2
    assert not form.is_modified


@pytest.mark.parametrize("damage", ["not valid", "gone"])
@pytest.mark.parametrize("job", ["estimate", "run"])
def test_save_in_the_question_brings_back_a_file_that_a_job_cannot_read(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
    job: str,
    damage: str,
) -> None:
    from mrfoundry.app.input_file_replacement import Replace

    inputs = read_solidification_input_file(bench.inputs)
    form = _find_damaged(qapp, dialog, bench, damage, job)
    replaced: list[object] = []

    def replace(losses: object) -> Replace:
        replaced.append(losses)
        return Replace.YES

    monkeypatch.setattr(form, "_ask_about_losses", replace)
    answers.answer = "Save"

    assert form.close()

    assert len(answers.questions) == 1
    assert len(replaced) == (damage == "not valid")  # what another program wrote would be lost
    assert read_solidification_input_file(bench.inputs) == inputs
    _estimate(qapp, dialog)


@pytest.mark.parametrize("damage", ["not valid", "gone"])
@pytest.mark.parametrize("back", ["same content", "another comment"])
def test_nothing_is_asked_once_the_file_has_the_inputs_again(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    damage: str,
    back: str,
) -> None:
    content = bench.inputs.read_text("utf-8")
    form = _find_damaged(qapp, dialog, bench, damage, "estimate")
    _come_back(form, dialog)
    assert _refuses(dialog, language)  # the file is still damaged
    bench.write(content if back == "same content" else f"# FICTITIOUS\n{content}")

    _come_back(form, dialog)

    assert not form.is_modified
    assert _CHANGED_AND_UNREADABLE[language] not in form.status_label.text()
    assert not _refuses(dialog, language)
    _estimate(qapp, dialog)
    assert form.close()
    assert (answers.questions, answers.messages) == ([], [])


def test_nothing_is_asked_about_a_file_that_came_back_while_the_app_had_the_focus(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    content = bench.inputs.read_text("utf-8")
    form = _find_damaged(qapp, dialog, bench, "gone", "estimate")
    bench.write(content)

    assert form.close()

    assert answers.questions == []


def test_other_inputs_in_a_repaired_file_do_not_replace_those_of_the_form(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    content = bench.inputs.read_text("utf-8")
    form = _find_damaged(qapp, dialog, bench, "gone", "estimate")
    bench.write(content.replace("0.0125", "0.011"))

    _come_back(form, dialog)

    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    assert _refuses(dialog, language)
    answers.answer = "Discard"
    dialog.edit_inputs_button.click()  # shows the inputs that are being edited
    assert form.close()
    assert len(answers.questions) == 1
    dialog.edit_inputs_button.click()
    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    _estimate(qapp, dialog)


@pytest.mark.parametrize("first_read", [None, "FICTITIOUS reason"])
def test_a_look_that_could_not_read_the_file_does_not_hide_a_second_loss(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
    first_read: str | None,
) -> None:
    """The file comes back between the two reads of one look, and goes again."""
    from mrfoundry.app import solidification_input_panel
    from mrfoundry.app.input_file_replacement import Unreadable

    content = bench.inputs.read_text("utf-8")
    form = _find_damaged(qapp, dialog, bench, "gone", "estimate")
    bench.write(content)
    present = None if first_read is None else Unreadable(first_read)
    with monkeypatch.context() as patch:
        patch.setattr(solidification_input_panel, "_present_bytes", lambda _path: present)
        form.follow_file()
    assert form.is_modified
    bench.inputs.unlink()

    form.follow_file()

    assert not form.close()
    assert len(answers.questions) == 1


@pytest.mark.parametrize("look", ["follow_file", "show_used", "failed save"])
def test_every_look_at_the_file_finds_the_inputs_again(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    language: str,
    look: str,
) -> None:
    content = bench.inputs.read_text("utf-8")
    form = _find_damaged(qapp, dialog, bench, "gone", "estimate")
    bench.write(content)

    if look == "follow_file":
        form.follow_file()
    elif look == "show_used":
        sha256 = solidification_job._file_hash(bench.inputs)
        assert sha256 is not None
        form.show_used(read_solidification_input_file(bench.inputs), sha256)
    else:
        assert not form.save_file(bench.folder / "missing" / "other.toml")

    assert not form.is_modified
    assert _CHANGED_AND_UNREADABLE[language] not in form.status_label.text()
    assert not _refuses(dialog, language)


def test_a_canceled_save_over_a_new_comment_leaves_the_inputs_unsaved(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    form = _edit(dialog, bench)
    bench.write("# FICTITIOUS\n" + bench.inputs.read_text("utf-8"))
    assert not form.save()  # the default answer is Cancel
    assert len(answers.messages) == 1

    _come_back(form, dialog)

    assert form.is_modified
    assert _refuses(dialog, language)


@pytest.mark.parametrize("inputs", ["same", "other"])
def test_the_window_follows_when_the_target_of_a_chosen_link_comes_back(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str, inputs: str
) -> None:
    content = bench.inputs.read_text("utf-8")
    form = _edit(dialog, bench)
    dialog.set_inputs(_link(bench, "symbolic link"))
    bench.inputs.unlink()
    dialog.estimate_button.click()
    _end(qapp, dialog)
    assert form.is_modified
    bench.write(content if inputs == "same" else content.replace("0.0125", "0.011"))

    _come_back(form, dialog)

    assert _refuses(dialog, language) == (inputs == "other")
    if inputs == "same":
        _estimate(qapp, dialog)


def test_a_file_that_is_gone_after_the_job_has_read_it_makes_the_inputs_unsaved(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    form = _edit(dialog, bench)
    _change_outside(bench)
    _hold(qapp, dialog, bench, monkeypatch)
    content = bench.inputs.read_text("utf-8")
    bench.inputs.unlink()

    bench.let_go()
    _end(qapp, dialog)

    assert dialog._preview is not None
    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _refuses(dialog, language)
    bench.write(content)
    _come_back(form, dialog)
    assert not _refuses(dialog, language)
    assert dialog.can_start  # the estimate stays


@pytest.mark.parametrize("way", ["path", "symbolic link"])
def test_a_change_is_shown_when_the_file_was_chosen_in_another_way(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str, way: str
) -> None:
    form = _edit(dialog, bench)
    dialog.set_inputs(_link(bench, way))
    _change_outside(bench)

    _estimate(qapp, dialog)

    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert form.path == bench.inputs
    assert not form.is_modified
    # The files of the bodies are still those beside the file that the form names.
    assert [row.file.path for row in form.form.bodies.rows] == [
        bench.folder / "riser.stl",
        bench.folder / "chill.stl",
    ]


def test_a_link_to_a_file_changed_during_the_estimate_shows_what_was_used(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    form = _edit(dialog, bench)
    dialog.set_inputs(_link(bench, "symbolic link"))
    _change_outside(bench)
    _hold(qapp, dialog, bench, monkeypatch)
    _change_outside(bench, "0.011", "0.01")

    bench.let_go()
    _end(qapp, dialog)

    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    assert form.path == bench.inputs


def test_inputs_read_through_a_link_keep_the_body_files_of_the_form(
    dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    """The form has not seen the content that the job read, and the file is a newer one again."""
    form = _edit(dialog, bench)
    link = _link(bench, "symbolic link")
    bodies = [row.file.path for row in form.form.bodies.rows]
    _change_outside(bench)
    used, sha256 = read_solidification_input_file(link), solidification_job._file_hash(link)
    assert sha256 is not None
    assert [body.path for body in used.bodies] != bodies
    _change_outside(bench, "0.011", "0.01")

    form.show_used(used, sha256)

    assert form.form.spacing.edit.text() == _SPACING_AFTER_MM
    assert _CHANGED_AGAIN[language] in form.status_label.text()
    assert [row.file.path for row in form.form.bodies.rows] == bodies


def test_a_new_comment_in_the_file_leaves_the_form_where_it_is(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    bar = form.scroll_area.verticalScrollBar()
    qapp.processEvents()
    bar.setValue(bar.maximum())
    place = bar.value()
    assert place > 0
    bench.write("# FICTITIOUS\n" + bench.inputs.read_text("utf-8"))

    _estimate(qapp, dialog)

    assert bar.value() == place
    assert not form.save()  # the comment would be lost
    ((_title, text),) = answers.messages
    assert "Another program" not in text
    assert "Inny program" not in text


def test_a_form_of_another_file_does_not_change(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    dialog.set_inputs(Path(shutil.copy(bench.inputs, bench.folder / "other.toml")))
    _change_outside(bench)
    status = form.status_label.text()

    _estimate(qapp, dialog)

    assert form.path == bench.inputs
    assert form.form.spacing.edit.text() == _SPACING_MM[language]
    assert form.status_label.text() == status


def test_unsaved_changes_stay_when_the_file_was_changed_too(
    dialog: SolidificationDialog, bench: Any, answers: _Answers, language: str
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    _change_outside(bench)

    assert _refuses(dialog, language)
    form.follow_file()
    form.show_used(read_solidification_input_file(bench.inputs), "FICTITIOUS")

    assert form.form.spacing.edit.text() == "10"
    assert not form.save()  # asks first, and the default is Cancel
    assert len(answers.messages) == 1
    assert form.form.spacing.edit.text() == "10"


# -- during a job --------------------------------------------------------------------------------


def test_during_an_estimate_no_input_file_can_be_chosen_or_changed(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    # Nothing starts with unsaved changes of the chosen file, but with those of another one.
    dialog.set_inputs(Path(shutil.copy(bench.inputs, bench.folder / "other.toml")))
    field = form.form.spacing.edit
    field.setFocus()
    content = bench.inputs.read_bytes()
    answers.answer = "Save"

    _hold(qapp, dialog, bench, monkeypatch)

    for button in (dialog.inputs_button, dialog.new_inputs_button, dialog.edit_inputs_button):
        assert not button.isEnabled()
    for button in (form.open_button, form.save_button, form.save_as_button):
        assert not button.isEnabled()
    assert field.isReadOnly()
    assert field.isEnabled()  # what is calculated can be read
    assert form.scroll_area.isEnabled()
    assert form.status_label.text() == _BLOCKED[language]
    assert form.focusWidget() is form.status_label
    dialog.new_inputs()
    dialog.edit_inputs()
    assert not form.new_file()
    assert not form.open_file(bench.inputs)
    assert not form.save()
    assert not form.save_as_dialog()
    assert not form.close()
    assert form.isVisible()
    assert (answers.questions, answers.messages, answers.starts) == ([], [], [])
    assert bench.inputs.read_bytes() == content

    bench.let_go()
    _end(qapp, dialog)

    assert not field.isReadOnly()
    assert field.text() == "10"
    assert form.focusWidget() is field
    assert _BLOCKED[language] not in form.status_label.text()
    assert form.save()
    assert not dialog.can_start


def test_during_a_run_the_form_is_blocked_and_closes_without_changes(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_job.solidification_run_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)
    form = _edit(dialog, bench)
    _estimate(qapp, dialog)
    dialog._results = bench.results
    dialog.start_button.click()
    helpers.wait_until(qapp, lambda: dialog._stage == helpers.job_helpers.HELD)

    assert form.status_label.text() == _BLOCKED[language]
    assert not form.save_button.isEnabled()
    assert form.form.end_time.edit.isReadOnly()
    assert not form.new_file()
    assert not form.open_file(bench.inputs)
    assert form.path == bench.inputs
    assert form.close()

    bench.let_go()
    _end(qapp, dialog)
    dialog.edit_inputs_button.click()
    assert form.isVisible()
    assert not form.form.end_time.edit.isReadOnly()


def test_a_job_that_begins_during_a_question_of_the_form_forbids_the_save(
    dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.input_file_replacement import Replace

    form = _edit(dialog, bench)
    bench.write(bench.inputs.read_text("utf-8") + "# a comment\n")  # the save asks about it
    content = bench.inputs.read_bytes()

    def begin(_losses: object) -> Replace:
        form.set_blocked(True)
        return Replace.YES

    monkeypatch.setattr(form, "_ask_about_losses", begin)
    assert not form.save()
    assert bench.inputs.read_bytes() == content
    form.set_blocked(False)


def test_the_focus_goes_back_only_where_the_user_has_left_it(
    dialog: SolidificationDialog, bench: Any
) -> None:
    form = _edit(dialog, bench)
    form.save_button.setFocus()
    form.set_blocked(True)
    assert form.focusWidget() is form.status_label
    form.set_blocked(False)
    assert form.focusWidget() is form.save_button

    form.set_blocked(True)
    form.note_label.setFocus()
    form.set_blocked(False)
    assert form.focusWidget() is form.note_label


def _with_every_kind_of_field(form: SolidificationInputPanel) -> list[Entry]:
    """Fill a body, a thermocouple and a convection in; return the entries in use."""
    fields = form.form
    fields.bodies.add_button.click()
    fields.thermocouples.add_button.click()
    body = fields.bodies.rows[-1]
    body.name.edit.setText("riser")
    body.role.set_choice("riser")
    body.file.set_path(Path("riser.stl"))
    fields.thermocouples.rows[-1].name.edit.setText("T1")
    fields.open_metal.kind.set_choice("convection")
    fields.end_time.edit.setText("10")
    return fields.entries()


def _luminance(pixel: int) -> float:
    """The relative luminance of WCAG 2.2 of an sRGB pixel."""
    from PySide6.QtGui import QColor

    color = QColor(pixel)
    parts = [
        part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
        for part in (color.redF(), color.greenF(), color.blueF())
    ]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _text_contrast(widget: QWidget) -> float:
    """The contrast on the screen between the text of ``widget`` and what is behind it."""
    from PySide6.QtWidgets import (
        QCheckBox,
        QComboBox,
        QLineEdit,
        QStyle,
        QStyleOptionButton,
        QStyleOptionComboBox,
    )

    # Without the frame, the arrow and the check mark, which have colors of their own.
    area = widget.rect()
    if isinstance(widget, QLineEdit):
        area = area.adjusted(4, 4, -4, -4)
    elif isinstance(widget, QComboBox):
        combo = QStyleOptionComboBox()
        widget.initStyleOption(combo)
        area = (
            widget.style()
            .subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                combo,
                QStyle.SubControl.SC_ComboBoxEditField,
                widget,
            )
            .adjusted(2, 2, -2, -2)
        )
    elif isinstance(widget, QCheckBox):
        check = QStyleOptionButton()
        widget.initStyleOption(check)
        area = widget.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, check, widget)
    image = widget.grab(area).toImage()
    pixels = Counter(image.pixel(x, y) for x in range(image.width()) for y in range(image.height()))
    behind = _luminance(pixels.most_common(1)[0][0])
    others = [_luminance(pixel) for pixel in pixels]
    return max((max(behind, other) + 0.05) / (min(behind, other) + 0.05) for other in others)


@pytest.fixture
def dark_palette(qapp: QApplication) -> Iterator[QPalette]:
    """A palette with light text on dark gray; the one of the application comes back after it."""
    from PySide6.QtGui import QColor, QPalette

    before = qapp.palette()
    yield QPalette(QColor(53, 53, 53))
    qapp.setPalette(before)


@pytest.mark.parametrize("theme", ["light", "dark", "dark since the lock"])
def test_the_inputs_of_a_locked_form_are_as_readable_as_before(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    theme: str,
    dark_palette: QPalette,
) -> None:
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QLineEdit

    form = _edit(dialog, bench)
    entries = _with_every_kind_of_field(form)
    if theme == "dark":
        qapp.setPalette(dark_palette)
    qapp.processEvents()
    form.set_blocked(True)
    if theme == "dark since the lock":
        qapp.setPalette(dark_palette)
    qapp.processEvents()

    texts: list[QWidget] = [form.form.run_heading, form.form.bodies.rows[0].heading]
    for entry in entries:
        texts += [entry.label, entry.problem_label, entry.note_label]
        if not isinstance(entry.editor, QLineEdit) or entry.editor.text():
            texts.append(entry.editor)
    shown = [text for text in texts if text.isVisible()]
    assert {type(text).__name__ for text in shown} >= {
        "QLabel",
        "LineEdit",
        "QCheckBox",
        "_ChoiceBox",
    }
    # 4.5 to 1 is the least contrast of WCAG 2.2, success criterion 1.4.3.
    pale = [text.accessibleName() or text for text in shown if _text_contrast(text) < 4.5]
    assert pale == []

    # It can be seen that a field is locked: it has the color of the window and no white of its own.
    edit = form.form.end_time.edit
    window_color = form.palette().color(QPalette.ColorRole.Window)
    assert edit.palette().color(QPalette.ColorRole.Base) == window_color
    form.set_blocked(False)
    assert edit.palette().color(QPalette.ColorRole.Base) != window_color
    assert edit.palette() == qapp.palette(edit)


def test_nothing_in_a_locked_form_can_be_changed_and_everything_after_it(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QCheckBox, QComboBox, QLineEdit

    from mrfoundry.app.solidification_input_entries import FileEntry

    def use_everything() -> None:
        for editor in [entry.editor for entry in form.form.entries()]:
            QTest.mouseClick(editor, Qt.MouseButton.LeftButton)
            if isinstance(editor, QComboBox):
                editor.hidePopup()
            keys = (Qt.Key.Key_Space, Qt.Key.Key_Down, Qt.Key.Key_Backspace, Qt.Key.Key_Delete)
            for key in keys:
                QTest.keyClick(editor, key)
                if isinstance(editor, QComboBox):
                    editor.hidePopup()
            QTest.keyClicks(editor, "7")
            for shortcut in (Qt.Key.Key_V, Qt.Key.Key_Z, Qt.Key.Key_X):
                QTest.keyClick(editor, shortcut, Qt.KeyboardModifier.ControlModifier)

    form = _edit(dialog, bench)
    entries = _with_every_kind_of_field(form)
    qapp.processEvents()
    qapp.clipboard().setText("8")
    state = form.form.state()
    body = form.form.bodies.rows[-1]
    row_buttons: list[QAbstractButton] = [
        body.file.button,
        body.remove_button,
        form.form.bodies.add_button,
        form.form.thermocouples.rows[-1].remove_button,
        form.form.thermocouples.add_button,
    ]

    form.set_blocked(True)
    use_everything()
    for button in row_buttons:
        assert not button.isEnabled()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        QTest.keyClick(button, Qt.Key.Key_Space)
    assert form.form.state() == state
    assert form.form.entries() == entries

    form.set_blocked(False)
    assert all(button.isEnabled() for button in row_buttons)
    for entry in entries:
        editor = entry.editor
        assert editor.isEnabled()
        assert editor.focusPolicy() & Qt.FocusPolicy.TabFocus
        if isinstance(entry, FileEntry):
            assert entry.edit.isReadOnly()  # the button chooses the file
        elif isinstance(editor, QLineEdit):
            before = editor.text()
            QTest.keyClicks(editor, "7")
            assert editor.text() != before
        elif isinstance(editor, QCheckBox):
            checked = editor.isChecked()
            QTest.keyClick(editor, Qt.Key.Key_Space)
            assert editor.isChecked() != checked
    body.remove_button.click()
    assert body not in form.form.bodies.rows


def test_tab_passes_the_fields_of_a_locked_form_by(
    dialog: SolidificationDialog, bench: Any
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    form = _edit(dialog, bench)
    form.form.end_time.edit.setFocus()
    form.set_blocked(True)
    _activate(form.window())
    for _stop in range(20):
        QTest.keyClick(form.window().focusWidget(), Qt.Key.Key_Tab)
        assert not form.form.isAncestorOf(form.window().focusWidget())


@pytest.mark.parametrize("how", ["new", "open", "close"])
def test_a_job_that_begins_during_the_question_about_changes_keeps_them(
    dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """Else the form would show other inputs, in rows that are not locked."""
    from PySide6.QtWidgets import QMessageBox

    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    state = form.form.state()

    def discard(*_args: object) -> object:
        form.set_blocked(True)
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(QMessageBox, "question", discard)
    act = {"new": form.new_file, "open": lambda: form.open_file(bench.inputs), "close": form.close}
    assert not act[how]()
    assert form.isVisible()
    assert form.form.state() == state
    assert all(row.name.edit.isReadOnly() for row in form.form.bodies.rows)
    form.set_blocked(False)


def test_a_file_chosen_after_the_lock_changes_no_body(
    dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file dialog can be open when the calculation begins."""
    from PySide6.QtWidgets import QFileDialog

    form = _edit(dialog, bench)
    form.form.bodies.add_button.click()
    body = form.form.bodies.rows[-1]

    def choose(*_args: object) -> tuple[str, str]:
        form.set_blocked(True)
        return "riser.stl", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    body.file.button.click()
    assert body.file.path is None
    form.set_blocked(False)


# -- another project -----------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["save", "close", "new"])
def test_the_inputs_of_one_project_are_not_chosen_for_another_one(
    qapp: QApplication,
    window: MainWindow,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    how: str,
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    other = helpers.Bench(Path(shutil.copytree(bench.folder, bench.folder.parent / "other")))
    assert window.open_project(other.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    content = other.project.read_bytes()
    assert form.project_path() == other.project
    assert not form.save_file(other.project)
    assert other.project.read_bytes() == content
    answers.answer = "Save"

    if how == "save":
        form.save_button.click()
    elif how == "close":
        assert form.close()
    else:
        dialog.new_inputs_button.click()

    assert read_solidification_input_file(bench.inputs).spacing_m == 0.01
    assert dialog.inputs_edit.text() == ""
    _edit(dialog, other)
    answers.save_as = other.folder / "second.toml"
    form.save_as_button.click()
    assert dialog.inputs_edit.text() == str(answers.save_as)  # the form is for this project now


def test_changes_saved_before_a_new_file_keep_the_chosen_one(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    other = Path(shutil.copy(bench.inputs, bench.folder / "other.toml"))
    dialog.set_inputs(other)
    _estimate(qapp, dialog)
    answers.answer = "Save"

    dialog.new_inputs_button.click()

    assert form.path is None
    assert read_solidification_input_file(bench.inputs).spacing_m == 0.01
    assert dialog.inputs_edit.text() == str(other)
    assert dialog.can_start


def test_nothing_is_said_about_a_result_that_may_not_exist(
    dialog: SolidificationDialog, bench: Any, language: str
) -> None:
    form = _edit(dialog, bench)
    dialog._error, dialog._unsure_file = RuntimeError("FICTITIOUS"), bench.results
    form.form.spacing.edit.setText("10")
    form.save_button.click()
    assert _RESULT_IS_OLDER[language] not in dialog.message_label.text()


# -- closing -------------------------------------------------------------------------------------


@pytest.mark.parametrize("closed", ["form", "dialog", "main window"])
@pytest.mark.parametrize("answer", ["Cancel", "Discard", "Save"])
def test_unsaved_inputs_are_asked_about_once_before_anything_closes(
    window: MainWindow,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    language: str,
    closed: str,
    answer: str,
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    windows: dict[str, QWidget] = {"form": form, "dialog": dialog, "main window": window}
    answers.answer = answer

    assert windows[closed].close() == (answer != "Cancel")

    assert answers.questions == [_UNSAVED[language]]
    if answer == "Cancel":
        assert all(shown.isVisible() for shown in windows.values())
        assert form.form.spacing.edit.text() == "10"
    else:
        assert not form.isVisible()
        assert not form.is_modified
        assert dialog.isVisible() == (closed == "form")
        assert window.isVisible() == (closed != "main window")
    saved = read_solidification_input_file(bench.inputs).spacing_m
    assert saved == (0.01 if answer == "Save" else 0.0125)


@pytest.mark.parametrize("closed", ["dialog", "main window"])
def test_a_second_close_during_the_question_of_the_form_closes_nothing(
    window: MainWindow,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    closed: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    results: list[bool] = []

    def question(*_args: object) -> object:
        if not results:  # as at the end of the save of the project
            results.append(window.close() if closed == "main window" else dialog.close())
        return QMessageBox.StandardButton.Cancel

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", question)
        assert not form.close()

    assert results == [False]
    assert all(shown.isVisible() for shown in (form, dialog, window))
    assert form.is_modified


def test_the_gating_inputs_are_asked_about_before_the_form(
    window: MainWindow,
    dialog: SolidificationDialog,
    bench: Any,
    answers: _Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _edit(dialog, bench)
    form.form.spacing.edit.setText("10")
    seen: list[int] = []

    def ask() -> bool:
        seen.append(len(answers.questions))
        return True

    with monkeypatch.context() as patch:
        patch.setattr(window.gating_input_panel, "maybe_save_changes", ask)
        assert not window.close()
    assert seen == [0]
    assert len(answers.questions) == 1


# -- the keyboard --------------------------------------------------------------------------------


def test_the_form_works_with_the_keyboard_and_gives_the_focus_back(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, answers: _Answers
) -> None:
    from PySide6.QtTest import QTest

    _press_with_keys(dialog.new_inputs_button)
    form = dialog._input_form
    assert form is not None
    _activate(form)
    assert form.focusWidget() is form.form.end_time.edit
    QTest.keyClicks(form.form.end_time.edit, "1000")
    answers.save_as = bench.folder / "new.toml"
    _press_with_keys(form.save_button)
    assert dialog.inputs_edit.text() == str(answers.save_as)

    assert form.close()

    assert QTest.qWaitForWindowActive(dialog)
    assert dialog.focusWidget() is dialog.new_inputs_button
    _press_with_keys(dialog.edit_inputs_button)
    assert form.isVisible()
    _activate(form)
    assert form.focusWidget() is form.form.end_time.edit


def test_tab_goes_from_choose_to_new_and_edit(dialog: SolidificationDialog) -> None:
    assert dialog.inputs_button.nextInFocusChain() is dialog.new_inputs_button
    assert dialog.new_inputs_button.nextInFocusChain() is dialog.edit_inputs_button
