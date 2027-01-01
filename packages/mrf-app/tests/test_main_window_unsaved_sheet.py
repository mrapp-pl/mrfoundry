"""The main window and a sheet that is all that is left of a simulation.

The results file of the run could not be written, or it was changed or deleted since. What the main
window does next must not drop the sheet without a question. Every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import solidification_job
from mrfoundry.app.profile_setting import load_profile_dir, save_profile_dir

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")

SHEET = "its sheet is not saved. The sheet cannot be made later. Go on without it?"
CHANGES = "has unsaved changes. Save them?"


class Answers:
    """Answers the questions and the file dialogs, and records the questions."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, window: MainWindow) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        self.replies: list[str] = []
        """The buttons to press, in order; a question without one fails the test."""
        self.questions: list[str] = []
        self.sheet_window_was_shown: list[bool] = []
        self.messages: list[str] = []
        self.chosen: Path | None = None
        """What each file dialog returns; ``None`` cancels it."""
        self._window = window

        def choose(*_args: object, **_options: object) -> tuple[str, str]:
            return ("" if self.chosen is None else str(self.chosen)), ""

        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self.messages.append(box.text()))
        monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: choose()[0])

    def _question(self, _parent: object, _title: str, text: str, *_args: object) -> object:
        from PySide6.QtWidgets import QMessageBox

        self.questions.append(text)
        if SHEET in text:
            dialog = self._window._solidification.dialog
            assert dialog is not None
            self.sheet_window_was_shown.append(dialog.isVisible())
        return getattr(QMessageBox.StandardButton, self.replies.pop(0))


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    bench = helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))
    shutil.copy(bench.project, bench.folder / "other.mrcast")
    shutil.copytree(bench.profile, bench.folder / "other profile")
    return bench


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    save_profile_dir(settings, bench.profile)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    yield created
    if created._solidification.dialog is not None:
        created._solidification.dialog._forget_results()  # else closing asks about the sheet
    created._modified = False
    dispose_window(qapp, created)


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch, window: MainWindow) -> Answers:
    return Answers(monkeypatch, window)


def _run(qapp: QApplication, window: MainWindow, bench: Any, results: Path) -> SolidificationDialog:
    """Open the project and run its simulation."""
    assert window.open_project(bench.project)
    _wait(qapp, window)
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog.set_inputs(bench.inputs)
    assert dialog.estimate()
    _wait(qapp, window)
    dialog._results = results
    assert dialog.start()
    _wait(qapp, window)
    assert dialog._outcome is not None
    return dialog


def _wait(qapp: QApplication, window: MainWindow) -> None:
    helpers.wait_until(qapp, lambda: not window.is_busy)


@pytest.fixture
def unsaved(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> SolidificationDialog:
    """The window of the simulation after a run whose results file could not be written."""
    from mrfoundry.app import solidification_dialog

    def make(*args: Any, **kwargs: Any) -> Any:
        job = solidification_job.solidification_run_job(*args, **kwargs)
        job._args = (job._job, "full", *job._args)
        job._job = helpers.job_helpers.fail_in_the_save
        return job

    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)
    dialog = _run(qapp, window, bench, bench.results)
    assert "The sheet is all that you can still save" in dialog.message_label.text()
    return dialog


Action = Callable[["MainWindow", Any, Answers], None]


def _new_project(window: MainWindow, bench: Any, answers: Answers) -> None:
    answers.chosen = bench.folder / "new.mrcast"
    window.new_project_from_model(bench.folder / "cube.stl")


def _open_model(window: MainWindow, bench: Any, answers: Answers) -> None:
    answers.chosen = bench.folder / "cube.stl"
    window.open_model_dialog()


def _open_project(window: MainWindow, bench: Any, answers: Answers) -> None:
    answers.chosen = bench.folder / "other.mrcast"
    window.open_project_dialog()


def _open_recent(window: MainWindow, bench: Any, _answers: Answers) -> None:
    window.open_recent_project(bench.folder / "other.mrcast")


def _drop(window: MainWindow, bench: Any, _answers: Answers) -> None:
    from mrfoundry.app.main_window_drop import DropKind, DroppedFile, open_dropped_file

    open_dropped_file(window, DroppedFile(bench.folder / "other.mrcast", DropKind.PROJECT))


OTHER_PROJECT = [_new_project, _open_model, _open_project, _open_recent, _drop]


@pytest.fixture
def millimeters(monkeypatch: pytest.MonkeyPatch, window: MainWindow) -> None:
    monkeypatch.setattr(window, "ask_stl_unit", lambda _name: "mm")


@pytest.mark.usefixtures("millimeters")
@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("act", OTHER_PROJECT)
def test_another_project_asks_once_and_no_changes_nothing(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
    act: Action,
    closed: bool,
) -> None:
    outcome = unsaved._outcome
    assert window.set_mold_top("+z")  # an unsaved change
    if closed:
        assert unsaved.close()

    answers.replies = ["No"]
    act(window, bench, answers)

    assert len(answers.questions) == 1  # nothing was asked about the changes yet
    assert SHEET in answers.questions[0]
    assert answers.sheet_window_was_shown == [True]
    assert not window.is_busy
    assert window.project_path == bench.project
    assert window.is_modified
    assert unsaved._outcome is outcome
    assert unsaved.inputs_edit.text() == str(bench.inputs)
    assert unsaved.save_sheet_button.isEnabled()
    assert unsaved.isVisible()  # with the button that saves the sheet

    if closed:
        assert unsaved.close()
    answers.questions.clear()
    answers.replies = ["Yes", "Discard"]
    act(window, bench, answers)
    _wait(qapp, window)

    assert [SHEET in answers.questions[0], CHANGES in answers.questions[1]] == [True, True]
    assert len(answers.questions) == 2
    assert window.project_path != bench.project
    assert unsaved._outcome is None
    assert unsaved.isHidden() == closed


def test_a_minimized_window_is_minimized_again_after_yes(
    window: MainWindow, unsaved: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    unsaved.showMinimized()
    answers.replies = ["No", "Yes"]

    _open_project(window, bench, answers)
    assert not unsaved.isMinimized()

    unsaved.showMinimized()
    _open_project(window, bench, answers)
    assert unsaved.isMinimized()


def test_the_same_project_opened_again_keeps_the_result_after_yes(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    outcome = unsaved._outcome
    answers.chosen = bench.project
    answers.replies = ["Yes"]

    window.open_project_dialog()
    _wait(qapp, window)

    assert len(answers.questions) == 1  # the file could have been replaced
    assert unsaved._outcome is outcome


def test_cancel_at_the_changes_keeps_the_sheet_after_yes(
    window: MainWindow, unsaved: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    outcome = unsaved._outcome
    assert window.set_mold_top("+z")
    answers.replies = ["Yes", "Cancel"]

    _open_project(window, bench, answers)

    assert not window.is_busy
    assert unsaved._outcome is outcome


def test_a_save_before_another_project_asks_nothing_more(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    assert window.set_mold_top("+z")
    answers.replies = ["Yes", "Save"]

    _open_project(window, bench, answers)
    helpers.wait_until(qapp, lambda: window.project_path == bench.folder / "other.mrcast")
    _wait(qapp, window)

    assert len(answers.questions) == 2
    assert unsaved._outcome is None


def test_a_canceled_file_dialog_asks_and_drops_nothing(
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    outcome = unsaved._outcome

    window.open_project_dialog()
    window.open_model_dialog()
    window.new_project_dialog()
    assert not window.choose_profile_dialog()
    assert not window.save_as_dialog()

    assert answers.questions == []
    assert not window.is_busy
    assert unsaved._outcome is outcome
    assert unsaved.inputs_edit.text() == str(bench.inputs)


def test_a_project_that_cannot_be_opened_drops_nothing(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    outcome = unsaved._outcome
    (bench.folder / "other.mrcast").write_bytes(b"damaged")
    answers.replies = ["Yes"]

    _open_project(window, bench, answers)
    _wait(qapp, window)

    assert len(answers.messages) == 1
    assert window.project_path == bench.project
    assert unsaved._outcome is outcome


def test_save_as_keeps_the_result_without_a_question(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    outcome = unsaved._outcome
    copy = answers.chosen = bench.folder / "copy.mrcast"

    assert window.save_as_dialog()
    _wait(qapp, window)

    assert answers.questions == []
    assert window.project_path == copy
    assert unsaved._outcome is outcome
    assert unsaved.project_edit.text() == str(copy)
    assert unsaved.inputs_edit.text() == unsaved.results_edit.text() == ""
    text = unsaved.message_label.text()
    assert "The sheet is all that you can still save" in text
    assert "Choose the input file" in text
    assert "was changed after this simulation" not in text
    assert not unsaved.can_start

    window._update_actions()  # the state comes again and again
    assert unsaved._outcome is outcome
    answers.chosen = bench.folder / "sheet.html"
    assert unsaved.save_sheet()
    assert answers.chosen.is_file()


def test_after_save_as_with_a_changed_mold_top_the_result_is_an_older_one(
    qapp: QApplication, window: MainWindow, unsaved: SolidificationDialog, bench: Any
) -> None:
    assert window.set_mold_top("+z")

    assert window.save_project_as(bench.folder / "copy.mrcast")
    _wait(qapp, window)

    assert "The project was changed after this simulation." in unsaved.message_label.text()


def test_after_save_as_the_form_of_the_old_project_asks_nothing(
    qapp: QApplication,
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
) -> None:
    unsaved.new_inputs()
    form = unsaved._input_form
    assert form is not None
    outcome = unsaved._outcome
    assert window.save_project_as(bench.folder / "copy.mrcast")
    _wait(qapp, window)

    form.saved.emit(bench.folder / "new.toml")

    assert answers.questions == []
    assert unsaved._outcome is outcome
    assert unsaved.inputs_edit.text() == ""


def test_save_as_keeps_a_written_result_but_no_estimate(
    qapp: QApplication, window: MainWindow, bench: Any, answers: Answers
) -> None:
    dialog = _run(qapp, window, bench, bench.results)

    assert window.save_project_as(bench.folder / "copy.mrcast")
    _wait(qapp, window)

    assert dialog.show_results_button.isEnabled()
    assert "out.h5 was written" in dialog.message_label.text()
    dialog.set_inputs(bench.inputs)
    assert dialog.estimate()
    _wait(qapp, window)
    assert dialog.can_start
    assert window.save_project_as(bench.folder / "copy 2.mrcast")
    _wait(qapp, window)
    dialog.set_inputs(bench.inputs)
    assert not dialog.can_start  # the estimate read the file before
    assert answers.questions == []


@pytest.mark.parametrize("forget", [False, True])
def test_another_profile_asks_once_and_no_keeps_the_one_before(
    window: MainWindow,
    unsaved: SolidificationDialog,
    bench: Any,
    answers: Answers,
    forget: bool,
) -> None:
    outcome = unsaved._outcome
    other = answers.chosen = bench.folder / "other profile"
    action = window.forget_profile_action if forget else window.choose_profile_action
    answers.replies = ["No", "Yes"]

    action.trigger()

    assert len(answers.questions) == 1
    assert SHEET in answers.questions[0]
    assert load_profile_dir(window._settings) == bench.profile
    assert unsaved.profile_edit.text() == str(bench.profile)
    assert unsaved._outcome is outcome

    action.trigger()

    assert len(answers.questions) == 2
    assert load_profile_dir(window._settings) == (None if forget else other)
    assert unsaved._outcome is None


def test_a_profile_that_drops_nothing_needs_no_question(
    window: MainWindow, unsaved: SolidificationDialog, bench: Any, answers: Answers
) -> None:
    outcome = unsaved._outcome
    answers.chosen = bench.profile
    assert window.choose_profile_dialog()  # the same one again
    assert unsaved._outcome is outcome

    unsaved._profile_chosen = True  # as after "Choose profile..." in the window
    answers.chosen = bench.folder / "other profile"
    assert window.choose_profile_dialog()
    assert load_profile_dir(window._settings) == answers.chosen
    window.forget_profile_dir()

    assert unsaved._outcome is outcome
    assert unsaved.profile_edit.text() == str(bench.profile)
    assert answers.questions == []


LOST = "The results file out.h5 was changed, moved or deleted after the last simulation"


@pytest.mark.parametrize("how", ["deleted", "replaced"])
def test_a_results_file_that_is_lost_after_the_run_is_asked_about_as_one_never_written(
    qapp: QApplication, window: MainWindow, bench: Any, answers: Answers, how: str
) -> None:
    dialog = _run(qapp, window, bench, bench.results)
    outcome = dialog._outcome
    assert dialog.close()
    if how == "deleted":
        bench.results.unlink()
    else:
        bench.results.write_bytes(b"another file")

    def choose_profile() -> None:
        answers.chosen = bench.folder / "other profile"
        window.choose_profile_action.trigger()

    drops: tuple[Callable[[], object], ...] = (
        lambda: _open_project(window, bench, answers),
        choose_profile,
        window.close,
    )
    for count, drop in enumerate(drops, start=1):
        answers.replies = ["No"]
        drop()
        assert len(answers.questions) == count
        assert LOST in answers.questions[-1]
        assert SHEET in answers.questions[-1]
        assert answers.sheet_window_was_shown == [True] * count
        assert window.isVisible()
        assert window.project_path == bench.project
        assert load_profile_dir(window._settings) == bench.profile
        assert dialog._outcome is outcome
        assert dialog.save_sheet_button.isEnabled()
        assert dialog.close()  # only hidden

    answers.replies = ["Yes"]
    _open_project(window, bench, answers)
    _wait(qapp, window)
    assert len(answers.questions) == len(drops) + 1
    assert window.project_path == bench.folder / "other.mrcast"
    assert dialog._outcome is None
    assert dialog.isHidden()


@pytest.mark.parametrize("record", ["results file", "sheet", "nothing has run"])
def test_no_question_when_nothing_would_be_lost(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    answers: Answers,
    request: pytest.FixtureRequest,
    record: str,
) -> None:
    if record == "results file":
        _run(qapp, window, bench, bench.results)
    elif record == "sheet":
        dialog = request.getfixturevalue("unsaved")
        answers.chosen = bench.folder / "sheet.html"
        assert dialog.save_sheet()
    else:
        assert window.open_project(bench.project)
        _wait(qapp, window)
        window.solidification_action.trigger()

    answers.chosen = bench.folder / "other profile"
    assert window.choose_profile_dialog()
    _open_project(window, bench, answers)
    _wait(qapp, window)

    assert window.project_path == bench.folder / "other.mrcast"
    assert answers.questions == []
