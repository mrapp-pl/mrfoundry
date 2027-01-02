"""Analysis > List of solidification simulations: several runs one after the other.

Every value is FICTITIOUS (``fictitious_solidification.py``).
"""

from __future__ import annotations

import importlib
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import solidification_job
from mrfoundry.app.compute_settings import ComputeSettings, save_compute_settings
from mrfoundry.app.main_window_riser_bodies import TakenBodies
from mrfoundry.app.solidification_list import ListRow, RowState
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN, BodyRole

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_list_window import SolidificationListWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]
# A test whose job patches a module (``solidification_job_helpers``) needs the child process.

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
job_helpers = helpers.job_helpers

_LIST = "mrfoundry.app.solidification_list"
OLD = b"an older file"
NAMES = ("a", "b", "c")


class Answers:
    """Answers the questions with ``answer`` and records them with the warnings."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from PySide6.QtWidgets import QMessageBox

        self.answer = "No"
        self.questions: list[str] = []
        self.warnings: list[str] = []
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(QMessageBox, "warning", lambda *args: self.warnings.append(args[2]))

    def _question(self, _parent: object, _title: str, text: str, *_rest: object) -> object:
        from PySide6.QtWidgets import QMessageBox

        self.questions.append(text)
        return getattr(QMessageBox.StandardButton, self.answer)


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The files of the tests, with an input file for each of :data:`NAMES`."""
    bench = helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()
    for number, name in enumerate(NAMES):
        text = helpers.INPUTS.replace("value = 1000.0", f"value = {1000.0 + 10.0 * number}")
        (bench.folder / f"{name}.toml").write_text(text, "utf-8")
    return bench


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Answers:
    return Answers(monkeypatch)


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    answers: Answers,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    """The main window with the project."""
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.profile_setting import save_profile_dir

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    save_profile_dir(settings, bench.profile)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    assert created.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not created.is_busy)
    yield created
    bench.let_go()
    helpers.wait_until(qapp, lambda: not created.is_busy)
    answers.answer = "Yes"  # a sheet that is left
    created.set_language("en")
    created._modified = False
    dispose_window(qapp, created)


@pytest.fixture
def listed(window: MainWindow) -> SolidificationListWindow:
    """The window of the list."""
    window.solidification_list_action.trigger()
    shown = window._solidification.list_window
    assert shown is not None
    return shown


def _add(listed: SolidificationListWindow, bench: Any, *names: str) -> tuple[ListRow, ...]:
    return tuple(
        listed.list.add(bench.folder / f"{name}.toml", bench.folder / f"{name}.h5")
        for name in names
    )


def _wait(qapp: QApplication, listed: SolidificationListWindow) -> None:
    helpers.wait_until(qapp, lambda: not listed.is_busy)


def _estimate(qapp: QApplication, listed: SolidificationListWindow) -> None:
    listed.estimate_button.click()
    assert listed.is_busy
    _wait(qapp, listed)


def _states(listed: SolidificationListWindow) -> list[RowState]:
    return [row.state for row in listed.list.rows]


def _select(listed: SolidificationListWindow, *numbers: int) -> None:
    from PySide6.QtCore import QItemSelectionModel

    flags = QItemSelectionModel.SelectionFlag
    listed.table.clearSelection()
    for number in numbers:
        listed.table.selectionModel().select(
            listed.table.model().index(number, 0), flags.Select | flags.Rows
        )


def _cell(listed: SolidificationListWindow, row: int, column: int) -> str:
    item = listed.table.item(row, column)
    assert item is not None
    return item.text()


def _hold_run(monkeypatch: pytest.MonkeyPatch, bench: Any, point: str, name: str) -> None:
    """Stop the run of the input file ``name`` at ``point`` until ``bench.let_go()``."""
    held = bench.held(solidification_job.solidification_run_job, point)

    def make(estimate: Any, results: Path, **options: Any) -> Any:
        is_held = results.stem == name
        make_job = held if is_held else solidification_job.solidification_run_job
        return make_job(estimate, results, **options)

    monkeypatch.setattr(f"{_LIST}.solidification_run_job", make)


def _fail_run(
    monkeypatch: pytest.MonkeyPatch, name: str, fail: Callable[..., Any], *args: Any
) -> None:
    """Let the run of the input file ``name`` be ``fail`` of its real job and ``args``."""

    def make(estimate: Any, results: Path, **options: Any) -> Any:
        job = solidification_job.solidification_run_job(estimate, results, **options)
        if results.stem == name:
            job._args = (job._job, *args, *job._args)
            job._job = fail
        return job

    monkeypatch.setattr(f"{_LIST}.solidification_run_job", make)


def _break(_report: object, _job: object, *_args: object) -> None:
    raise MemoryError("no memory today")


def _wait_for_hold(qapp: QApplication, listed: SolidificationListWindow) -> None:
    helpers.wait_until(qapp, lambda: listed.list.stage == job_helpers.HELD)


# -- to the end ----------------------------------------------------------------------------------


@pytest.mark.real_child_process
def test_two_runs_go_to_the_end_one_after_the_other_and_are_compared(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    _add(listed, bench, "a", "b")
    assert not listed.start_button.isEnabled()
    _estimate(qapp, listed)
    assert _states(listed) == [RowState.READY] * 2
    assert "Simulations that can start: 2. Estimate for all of them" in listed.total_label.text()
    assert _cell(listed, 0, 2).startswith("at most ")

    busy: list[bool] = []
    listed.list.busy_changed.connect(lambda: busy.append(listed.is_busy))
    running: list[int] = []
    listed.list.changed.connect(
        lambda: running.append(_states(listed).count(RowState.RUNNING)) if listed.is_busy else None
    )
    listed.start_button.click()
    assert window.is_busy
    _wait(qapp, listed)

    assert busy == [True, False]  # never idle between the two
    assert max(running) == 1
    assert _states(listed) == [RowState.COMPLETE] * 2
    assert [_cell(listed, row, 4) for row in (0, 1)] == ["Complete", "Complete"]
    temperatures = []
    for name in ("a", "b"):
        result = load_solidification_result(bench.folder / f"{name}.h5")
        temperatures.append(result.solidification_time_s is not None)
    assert temperatures == [True, True]
    assert "Every simulation has its result" in listed.message_label.text()
    assert not listed.estimate_button.isEnabled()
    assert not window.is_busy

    _select(listed, 0)
    assert "Warnings, in English" in listed.details_text.toPlainText()
    assert int(_cell(listed, 0, 3)) > 0
    assert not listed.compare_button.isEnabled()
    _select(listed, 0, 1)
    listed.compare_button.click()
    comparison = window._solidification.comparison
    assert comparison is not None
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert comparison.paths == (bench.folder / "a.h5", bench.folder / "b.h5")
    assert comparison.comparison is not None
    assert len(comparison.comparison.inputs) == 1  # the pouring temperature


def test_the_list_uses_the_threads_of_the_settings(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("mrfoundry.app.main_window_solidification.analysis_threads", lambda: 3)
    save_compute_settings(window._settings, ComputeSettings(threads=2))
    (row,) = _add(listed, bench, "a")
    _estimate(qapp, listed)
    assert row.preview is not None
    assert row.preview.estimate.request.threads == 2
    save_compute_settings(window._settings, ComputeSettings(threads=1))
    assert not listed.start()  # the duration was measured with two
    assert row.state is RowState.NEW
    assert "number of threads was changed" in listed.message_label.text()


def test_the_list_starts_only_with_a_valid_estimate_of_every_row(
    qapp: QApplication, listed: SolidificationListWindow, bench: Any
) -> None:
    (bench.folder / "b.toml").write_text("end_time_s = 1000.0\n", "utf-8")
    (bench.folder / "c.toml").write_text("no TOML", "utf-8")
    _good, missing, broken = _add(listed, bench, "a", "b", "c")
    _estimate(qapp, listed)

    assert _states(listed) == [RowState.READY, RowState.MISSING, RowState.REFUSED]
    assert _cell(listed, 1, 4).startswith("Cannot start: inputs are missing")
    assert "The input file cannot be used" in _cell(listed, 2, 4)
    _select(listed, 1)
    assert "Missing inputs, in English" in listed.details_text.toPlainText()
    assert not listed.start_button.isEnabled()

    listed.list.remove([missing, broken])
    assert listed.start_button.isEnabled()


def test_a_place_that_cannot_be_written_shows_in_the_estimate(
    qapp: QApplication, listed: SolidificationListWindow, bench: Any
) -> None:
    listed.list.add(bench.folder / "a.toml", bench.folder / "not there" / "a.h5")
    _estimate(qapp, listed)
    assert _states(listed) == [RowState.REFUSED]
    assert "was not found" in _cell(listed, 0, 4)


# -- failures ------------------------------------------------------------------------------------


def test_a_failure_in_the_middle_does_not_stop_the_next_run(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fail_run(monkeypatch, "b", _break)
    _add(listed, bench, "a", "b", "c")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)

    assert _states(listed) == [RowState.COMPLETE, RowState.FAILED, RowState.COMPLETE]
    assert _cell(listed, 1, 4).startswith("Failed. ")
    window.set_language("pl")
    assert _cell(listed, 1, 4).startswith("Nie powiodła się. ")
    assert not (bench.folder / "b.h5").exists()


def test_a_job_that_cannot_even_be_made_does_not_stop_the_next_run(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def make(estimate: Any, results: Path, **options: Any) -> Any:
        if results.stem == "a":
            raise OSError(24, "Too many open files")
        return solidification_job.solidification_run_job(estimate, results, **options)

    monkeypatch.setattr(f"{_LIST}.solidification_run_job", make)
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.FAILED, RowState.COMPLETE]


@pytest.mark.real_child_process
def test_a_results_file_that_was_not_written_leaves_the_texts_and_the_sheet(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _fail_run(monkeypatch, "a", job_helpers.fail_in_the_save, "disk")
    row, _other = _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.FAILED, RowState.COMPLETE]
    assert "its results file was not written" in _cell(listed, 0, 4)
    _select(listed, 0)
    assert "Result:" in listed.details_text.toPlainText()
    assert not listed.view_button.isEnabled()

    # The sheet is all that is left, so nothing drops it without a question.
    assert not window.close()
    assert not listed.estimate_all()
    listed.remove_button.click()
    assert len(answers.questions) == 3
    assert all("sheets are not saved:\na.toml" in text for text in answers.questions)
    assert row in listed.list.rows

    sheet = bench.folder / "sheet.html"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(sheet), ""))
    listed.sheet_button.click()
    assert sheet.stat().st_size > 0
    listed.remove_button.click()
    assert len(answers.questions) == 3
    assert row not in listed.list.rows


@pytest.mark.real_child_process
@pytest.mark.parametrize("changed", ["inputs", "model"])
def test_changed_inputs_of_a_later_row_are_refused_and_the_next_one_starts(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    if changed == "model":
        shutil.copy(bench.folder / "riser.stl", bench.folder / "other.stl")
        text = (bench.folder / "b.toml").read_text("utf-8")
        (bench.folder / "b.toml").write_text(text.replace("riser.stl", "other.stl"), "utf-8")
    _add(listed, bench, "a", "b", "c")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    path = bench.folder / ("b.toml" if changed == "inputs" else "other.stl")
    path.write_bytes(path.read_bytes() + b"\n# changed")
    bench.let_go()
    _wait(qapp, listed)

    assert _states(listed) == [RowState.COMPLETE, RowState.FAILED, RowState.COMPLETE]
    assert f"{path.name} was changed after the estimate" in _cell(listed, 1, 4)


def test_inputs_changed_before_the_start_are_found_while_somebody_is_there(
    qapp: QApplication, listed: SolidificationListWindow, bench: Any, answers: Answers
) -> None:
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    (bench.folder / "a.h5").write_bytes(OLD)
    with (bench.folder / "b.toml").open("a") as file:
        file.write("# changed\n")
    assert not listed.start()
    assert answers.questions == []
    assert _states(listed) == [RowState.READY, RowState.REFUSED]
    assert not listed.start_button.isEnabled()


# -- results files -------------------------------------------------------------------------------


def test_two_rows_with_the_same_results_file_are_refused(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _first, second = _add(listed, bench, "a", "b")
    names = [str(bench.folder / "a.toml"), str(bench.folder / "c.toml")]
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_args: (names, ""))
    listed.add_button.click()
    assert [row.inputs.stem for row in listed.list.rows] == ["a", "b", "c"]
    assert str(bench.folder / "a.h5") in answers.warnings[0]

    _select(listed, 1)
    same = bench.folder / "profile" / ".." / "a.h5"  # the same file by another path
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(same), ""))
    listed.results_button.click()
    assert len(answers.warnings) == 2
    assert second.results == bench.folder / "b.h5"


def test_an_existing_results_file_is_asked_about_before_the_start(
    qapp: QApplication, listed: SolidificationListWindow, bench: Any, answers: Answers
) -> None:
    for name in ("a", "b"):
        (bench.folder / f"{name}.h5").write_bytes(OLD)
    _add(listed, bench, "a", "b", "c")
    _estimate(qapp, listed)
    assert not listed.start()
    assert not listed.is_busy
    (question,) = answers.questions
    assert [str(bench.folder / f"{name}.h5") in question for name in NAMES] == [True, True, False]
    assert (bench.folder / "a.h5").read_bytes() == OLD

    answers.answer = "Yes"
    assert listed.start()
    _wait(qapp, listed)
    assert len(answers.questions) == 2
    assert _states(listed) == [RowState.COMPLETE] * 3
    assert (bench.folder / "b.h5").read_bytes() != OLD


@pytest.mark.real_child_process
@pytest.mark.parametrize("was_there", [False, True])
def test_a_file_that_another_program_writes_during_the_list_is_not_replaced(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
    was_there: bool,
) -> None:
    answers.answer = "Yes"
    other = bench.folder / "b.h5"
    if was_there:
        other.write_bytes(OLD)
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    other.write_bytes(b"the work of another program")
    bench.let_go()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE, RowState.FAILED]
    assert other.read_bytes() == b"the work of another program"


def test_a_results_file_that_another_row_reads_is_refused(
    qapp: QApplication, listed: SolidificationListWindow, bench: Any
) -> None:
    listed.list.add(bench.folder / "a.toml", bench.folder / "b.toml")
    _add(listed, bench, "b")
    _estimate(qapp, listed)
    assert _states(listed) == [RowState.REFUSED, RowState.READY]
    assert "b.toml is a file that a simulation of the list reads" in _cell(listed, 0, 4)


# -- three ways to stop --------------------------------------------------------------------------


@pytest.mark.real_child_process
def test_stop_after_this_run_keeps_the_others_for_later(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    listed.stop_button.click()
    assert "The list stops after this simulation." in listed.message_label.text()
    assert not listed.stop_button.isEnabled()
    bench.let_go()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE, RowState.NOT_STARTED]
    assert answers.questions == []

    assert listed.start()  # the estimate still holds, and the finished row is left alone
    written = (bench.folder / "a.h5").stat().st_mtime_ns
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE] * 2
    assert (bench.folder / "a.h5").stat().st_mtime_ns == written


@pytest.mark.real_child_process
def test_ending_a_run_early_keeps_its_result_and_goes_on(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.PROGRESS, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    helpers.wait_until(qapp, lambda: listed.list.progress is not None)
    _wait_for_hold(qapp, listed)
    assert listed.end_button.isEnabled()
    listed.end_button.click()
    assert "The result is kept." in listed.message_label.text()
    bench.let_go()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.ENDED_EARLY, RowState.COMPLETE]
    assert _cell(listed, 0, 4) == "Ended early"
    assert (bench.folder / "a.h5").exists()
    assert answers.questions == []


@pytest.mark.real_child_process
def test_cancel_asks_and_then_ends_the_list_without_a_result(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.PROGRESS, "b")
    _add(listed, bench, "a", "b", "c")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    listed.cancel_button.click()
    assert len(answers.questions) == 1
    assert not listed.list.is_canceling
    answers.answer = "Yes"
    listed.cancel_button.click()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE, RowState.CANCELED, RowState.NOT_STARTED]
    assert (bench.folder / "a.h5").exists()
    assert not (bench.folder / "b.h5").exists()


@pytest.mark.real_child_process
def test_a_cancel_that_comes_too_late_still_starts_no_other_run(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers.answer = "Yes"
    _hold_run(monkeypatch, bench, job_helpers.WRITTEN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    listed.cancel_button.click()
    assert "Too late to cancel this simulation" in listed.message_label.text()
    bench.let_go()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE, RowState.NOT_STARTED]


@pytest.mark.real_child_process
def test_a_cancel_of_the_estimates_does_not_ask(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.solidification_preview import solidification_preview_job

    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(f"{_LIST}.solidification_preview_job", make)
    _add(listed, bench, "a", "b")
    assert listed.estimate_all()
    _wait_for_hold(qapp, listed)
    assert not listed.stop_button.isVisible()
    listed.cancel_button.click()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.NEW] * 2
    assert answers.questions == []


# -- the main window -----------------------------------------------------------------------------


@pytest.mark.real_child_process
def test_while_the_list_runs_nothing_else_starts_and_no_window_closes(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog.set_inputs(bench.inputs)
    assert dialog.can_estimate
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)

    assert not dialog.can_estimate
    assert not dialog.estimate()
    assert not window.start_analysis()
    assert window.solidification_list_action.isEnabled()
    assert not listed.close()
    assert "Stop or cancel the list before you close" in listed.message_label.text()
    assert not window.close()
    assert window.isVisible()
    assert window.statusBar().currentMessage() == (
        "The list of solidification simulations is running. Stop or cancel it in its window, then "
        "close."
    )
    bench.let_go()
    _wait(qapp, listed)
    assert dialog.can_estimate
    assert window.close()
    assert not listed.isVisible()


@pytest.mark.real_child_process
def test_while_the_dialog_works_the_list_starts_nothing(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.solidification_preview import solidification_preview_job

    _add(listed, bench, "a")
    _estimate(qapp, listed)
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr("mrfoundry.app.solidification_dialog.solidification_preview_job", make)
    dialog.set_inputs(bench.inputs)
    assert dialog.estimate()
    assert not listed.can_start
    assert not listed.start()
    assert not listed.estimate_all()
    assert "Please wait" in listed.message_label.text()
    bench.let_go()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert listed.can_start


def test_another_project_removes_the_rows(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    _add(listed, bench, "a")
    _estimate(qapp, listed)
    other = helpers.Bench(Path(shutil.copytree(bench.folder, bench.folder.parent / "other")))
    assert window.open_project(other.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert listed.list.rows == ()
    assert listed.project_edit.text() == str(other.project)


@pytest.mark.real_child_process
def test_a_project_that_is_replaced_while_the_list_waits_is_not_calculated(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import cli

    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    bench.project.unlink()
    args = ["import", str(bench.folder / "riser.stl"), "-o", str(bench.project), "--unit", "mm"]
    assert cli.main(args) == cli.EXIT_OK
    bench.let_go()
    _wait(qapp, listed)
    assert _states(listed) == [RowState.COMPLETE, RowState.FAILED]
    assert "another casting model" in _cell(listed, 1, 4)
    assert window._file_holds_another_model


def test_a_saved_change_of_the_project_needs_a_new_estimate_and_marks_the_result(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    _add(listed, bench, "a")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)
    _add(listed, bench, "b")
    _estimate(qapp, listed)
    assert window.set_mold_top("+x")
    assert "unsaved changes" in listed.message_label.text()
    assert window.save_current_project()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert _states(listed) == [RowState.COMPLETE, RowState.REFUSED]
    assert _cell(listed, 0, 4) == "Complete (with older inputs)"


def test_save_as_and_another_profile_drop_only_the_estimates(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    _add(listed, bench, "a")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)
    _add(listed, bench, "b")
    _estimate(qapp, listed)
    assert window.save_project_as(bench.folder / "copy.mrcast")
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert _states(listed) == [RowState.COMPLETE, RowState.NEW]
    assert _cell(listed, 0, 4) == "Complete"

    window.set_profile_dir(Path(shutil.copytree(bench.profile, bench.folder / "other")))
    assert _states(listed) == [RowState.COMPLETE, RowState.NEW]
    assert _cell(listed, 0, 4) == "Complete (with older inputs)"


@pytest.mark.real_child_process
def test_a_profile_that_changes_while_the_list_runs_costs_no_result(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = Path(shutil.copytree(bench.profile, bench.folder / "other"))
    _fail_run(monkeypatch, "b", job_helpers.fail_in_the_save, "disk")
    _failed, good = _add(listed, bench, "b", "a")
    _estimate(qapp, listed)
    assert listed.start()
    window.set_profile_dir(other)
    _wait(qapp, listed)
    assert listed.list.profile == other
    assert _states(listed) == [RowState.FAILED, RowState.COMPLETE]
    assert good.written == bench.folder / "a.h5"
    _select(listed, 0)
    assert listed.sheet_button.isEnabled()
    # Another project would drop that sheet, so it is asked about.
    assert not window.maybe_save_changes(lambda: None)
    assert "sheets are not saved:\nb.toml" in answers.questions[-1]


def test_an_error_of_the_old_profile_is_not_told_of_the_new_one(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    broken = bench.folder / "broken"
    broken.mkdir()
    (row,) = _add(listed, bench, "a")
    window.set_profile_dir(broken)
    _estimate(qapp, listed)
    assert "The foundry profile cannot be used" in _cell(listed, 0, 4)
    window.set_profile_dir(bench.profile)
    assert row.state is RowState.NEW
    assert _cell(listed, 0, 4) == "Not estimated"


def test_inputs_or_a_results_file_changed_after_a_run_are_noticed(
    qapp: QApplication,
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    answers: Answers,
) -> None:
    (row,) = _add(listed, bench, "a")
    _estimate(qapp, listed)
    assert listed.start()
    _wait(qapp, listed)
    with row.inputs.open("a") as file:
        file.write("# changed\n")
    listed.inputs_saved()
    assert _cell(listed, 0, 4) == "Complete (with older inputs)"

    _select(listed, 0)
    row.results.write_bytes(OLD)
    listed.view_button.click()
    assert "was changed after this simulation" in answers.questions[-1]
    assert window._solidification.results == []


def test_a_file_changed_during_the_question_is_not_replaced(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (row,) = _add(listed, bench, "a")
    _estimate(qapp, listed)
    row.results.write_bytes(OLD)

    def change_and_agree(_files: object) -> bool:
        row.results.write_bytes(b"the work of another program")
        return True

    monkeypatch.setattr(listed, "_may_replace", change_and_agree)
    assert listed.start()
    _wait(qapp, listed)
    assert row.state is RowState.FAILED
    assert row.results.read_bytes() == b"the work of another program"


@pytest.mark.parametrize(
    ("role", "panel", "signal", "text"),
    [
        (
            BodyRole.RISER,
            "riser_panel",
            "risers_changed",
            "The riser bodies of the input file are not those of the present list",
        ),
        (
            BodyRole.GATING,
            "gating_parts_panel",
            "parts_changed",
            "The gating bodies of the input file are not those of the present gating system",
        ),
        (
            BodyRole.CHILL,
            "chill_panel",
            "chills_changed",
            "The chill bodies of the input file are not the present chills of the panel",
        ),
    ],
)
def test_a_row_says_that_its_bodies_are_not_those_of_the_panel(
    window: MainWindow,
    listed: SolidificationListWindow,
    bench: Any,
    role: BodyRole,
    panel: str,
    signal: str,
    text: str,
) -> None:
    (row,) = _add(listed, bench, "a")
    _select(listed, 0)
    assert text not in listed.details_text.toPlainText()
    taken = TakenBodies("bodies of before", lambda: (), {})
    saved = window._solidification.saved_bodies[role]
    saved[os.path.realpath(row.inputs)] = taken
    getattr(getattr(window, panel), signal).emit()
    assert text in listed.details_text.toPlainText()


def test_unsaved_inputs_in_the_form_stop_the_list_until_they_are_saved(
    qapp: QApplication, window: MainWindow, listed: SolidificationListWindow, bench: Any
) -> None:
    from PySide6.QtWidgets import QLineEdit

    inputs = bench.folder / "a.toml"
    inputs.write_text(re.sub("#.*", "", inputs.read_text("utf-8")), "utf-8")  # no lost comments
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog.set_inputs(inputs)
    dialog.edit_inputs()
    form = window._solidification.form
    assert form is not None
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    editor = form.form.end_time.editor
    assert isinstance(editor, QLineEdit)
    editor.setText("900")
    assert form.is_modified
    assert not listed.can_start
    assert form.save()
    assert _states(listed) == [RowState.REFUSED, RowState.READY]


# -- the window ----------------------------------------------------------------------------------


def test_the_rows_are_moved_and_removed(listed: SolidificationListWindow, bench: Any) -> None:
    _add(listed, bench, *NAMES)
    _select(listed, 2)
    assert not listed.down_button.isEnabled()
    listed.up_button.click()
    listed.up_button.click()
    assert [row.inputs.stem for row in listed.list.rows] == ["c", "a", "b"]
    assert not listed.up_button.isEnabled()
    listed.down_button.click()
    assert [_cell(listed, row, 0) for row in range(3)] == ["a.toml", "c.toml", "b.toml"]
    listed.remove_button.click()
    assert [row.inputs.stem for row in listed.list.rows] == ["a", "b"]
    assert listed.table.rowCount() == 2


@pytest.mark.real_child_process
def test_the_rows_do_not_change_while_the_list_works(
    qapp: QApplication,
    listed: SolidificationListWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN, "a")
    _add(listed, bench, "a", "b")
    _estimate(qapp, listed)
    assert listed.start()
    _wait_for_hold(qapp, listed)
    _select(listed, 1)
    for button in (
        listed.add_button,
        listed.results_button,
        listed.remove_button,
        listed.up_button,
        listed.estimate_button,
        listed.start_button,
        listed.profile_button,
    ):
        assert not button.isEnabled()
    with pytest.raises(RuntimeError):
        listed.list.add(bench.inputs, bench.results)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_window_says_what_it_does_not_do_and_its_keys_differ(
    window: MainWindow, listed: SolidificationListWindow, language: str
) -> None:
    from PySide6.QtWidgets import QPushButton

    window.set_language(language)
    text = listed.notes_label.text()
    expected = (
        ("The list is not stored", "does not go to sleep")
        if language == "en"
        else ("Lista nie jest zapisywana", "nie został uśpiony")
    )
    assert all(part in text for part in expected)
    texts = [button.text() for button in listed.findChildren(QPushButton) if button.text()]
    keys = [found[1].casefold() for text in texts if (found := re.search("&(.)", text))]
    assert len(texts) == len(keys) == len(set(keys)) == 14
