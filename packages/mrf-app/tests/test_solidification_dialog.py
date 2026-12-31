"""The window that estimates and starts a solidification simulation.

Every value is FICTITIOUS. The jobs are the real ones, in a child process where the test is marked
``real_child_process`` and in the worker thread elsewhere. One that must be at a certain point is
held there, so no test depends on the speed of the machine.
"""

from __future__ import annotations

import errno
import importlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import cli, solidification_job
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.project import MoldOrientation, MoldUpAxis, load_project, save_project
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN, STAGE_RESULTS_FILE, TemporaryFolderError

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
job_helpers = helpers.job_helpers
OLD = b"an older results file"
RUN_IS_SAVED = (
    "The results file out.h5 was written.\nSave the sheet now if you need it: it cannot be made "
    "later from the results file."
)


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def dialog(
    qapp: QApplication,
    bench: Any,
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


def _end(qapp: QApplication, dialog: SolidificationDialog) -> None:
    helpers.wait_until(qapp, lambda: not dialog.is_busy)


def _estimate(qapp: QApplication, dialog: SolidificationDialog, bench: Any) -> None:
    dialog.set_inputs(bench.inputs)
    dialog.estimate_button.click()
    assert dialog.is_busy
    _end(qapp, dialog)


def _answer(
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    during: Callable[[], object] = lambda: None,
    defaults: list[object] | None = None,
) -> list[str]:
    """Answer every question after ``during()``; return the list that gets their texts.

    ``defaults`` gets the default button of every question, which Enter presses.
    """
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def question(
        _parent: object, _title: str, text: str, _buttons: object, default: object
    ) -> object:
        asked.append(text)
        if defaults is not None:
            defaults.append(default)
        during()
        return getattr(QMessageBox.StandardButton, answer)

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def _hold_run(monkeypatch: pytest.MonkeyPatch, bench: Any, point: str) -> None:
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_job.solidification_run_job, point)
    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)


def _hold_estimate(monkeypatch: pytest.MonkeyPatch, bench: Any) -> None:
    """Hold every estimate in the middle until ``bench.let_go()``.

    A test that cancels one also needs ``real_child_process``: in the worker thread, a job that has
    started refuses the cancel.
    """
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(solidification_dialog, "solidification_preview_job", make)


def _is_held(dialog: SolidificationDialog) -> bool:
    return bool(dialog._stage == job_helpers.HELD)


# -- size --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("available_px", "dialog_px", "form_px"),
    [
        ((1920, 1040), (760, 640), (680, 720)),
        ((1280, 680), (760, 640), (680, 640)),  # 1920 x 1080 at 150 %, less a task bar of 40
        ((853, 440), (760, 400), (680, 400)),  # 1280 x 720 at 150 %, less a task bar of 40
    ],
)
def test_the_window_and_the_form_open_no_larger_than_their_screen(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, QWidget], None],
    available_px: tuple[int, int],
    dialog_px: tuple[int, int],
    form_px: tuple[int, int],
) -> None:
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app.solidification_dialog import SolidificationDialog

    available = QRect(0, 0, *available_px)

    class Screen:
        def availableGeometry(self) -> QRect:
            return QRect(available)

    parent = QWidget()
    parent.setGeometry(available)
    monkeypatch.setattr(QWidget, "screen", lambda _widget: Screen())
    dialog = SolidificationDialog(parent)
    try:
        form = dialog._form()
        # Before they are shown: a small real screen (a Windows CI runner) can limit the size then.
        assert dialog.size().toTuple() == dialog_px
        assert form.size().toTuple() == form_px
        dialog.show()
        dialog.new_inputs_button.click()
        assert form.isVisible()
        for window in (dialog, form):  # no least size of the content is above that
            assert available.contains(QRect(window.pos(), window.size() + QSize(16, 40)))
    finally:
        dispose_window(qapp, dialog)
        dispose_window(qapp, parent)


def test_a_path_with_an_emoji_shows_its_end(
    qapp: QApplication, dialog: SolidificationDialog, tmp_path: Path
) -> None:
    """Qt counts an emoji as two characters and Python as one."""
    path = tmp_path / ("deep folder \U0001f600\U0001f600" * 4) / "in.toml"

    dialog.set_inputs(path)

    edit = dialog.inputs_edit
    assert edit.text() == str(path)
    end = edit.cursorPosition()
    edit.end(False)
    assert end == edit.cursorPosition()


# -- before the start --------------------------------------------------------------------------


def test_nothing_starts_before_the_files_are_chosen(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    assert not dialog.estimate_button.isEnabled()
    assert not dialog.start_button.isEnabled()
    assert not dialog.show_results_button.isEnabled()
    assert not dialog.cancel_button.isVisible()
    assert not dialog.end_button.isVisible()
    assert dialog.message_text() == "Choose the input file, then estimate the run."
    assert "not compared with measured castings" in dialog.notes_label.text()
    # True also after a run whose results file could not be written: the sheet is left then.
    assert (
        "Nothing is stored in the project: save the results file or the sheet to keep the result."
        in dialog.notes_label.text()
    )

    dialog.set_inputs(bench.inputs)

    assert dialog.estimate_button.isEnabled()
    assert not dialog.start_button.isEnabled()
    assert dialog.start() is False
    assert not dialog.is_busy


@pytest.mark.parametrize(
    ("state", "text"),
    [
        ({"project": None}, "Open or create a project first."),
        ({"modified": True}, "unsaved changes"),
        ({"blocked": True}, "Please wait"),
    ],
)
def test_the_state_of_the_main_window_can_forbid_a_start(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, state: dict[str, Any], text: str
) -> None:
    _estimate(qapp, dialog, bench)
    assert dialog.can_start

    _set_state(dialog, bench, **state)

    assert text in dialog.message_label.text()
    assert not dialog.estimate_button.isEnabled()
    assert not dialog.start_button.isEnabled()


def test_an_installation_without_public_materials_says_so(
    qapp: QApplication, bench: Any, dispose_window: Callable[[QApplication, QWidget], None]
) -> None:
    from mrfoundry.app.solidification_dialog import SolidificationDialog

    dialog = SolidificationDialog(has_public_materials=False)
    _set_state(dialog, bench)
    dialog.set_inputs(bench.inputs)

    assert "Choose their folder first." in dialog.message_label.text()
    assert not dialog.estimate_button.isEnabled()
    dispose_window(qapp, dialog)


def test_the_estimate_shows_the_memory_the_warnings_the_inputs_and_the_materials(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    ended: list[bool] = []
    dialog.job_ended.connect(ended.append)

    _estimate(qapp, dialog, bench)

    assert ended == [True]
    text = dialog.details_text.toPlainText()
    preview = dialog._preview
    assert preview is not None
    assert preview.estimate.estimate is not None
    assert f"Voxels: {preview.estimate.estimate.cells}," in text
    assert "The program needs several hundred MB more, and much more for a model with" in text
    assert "more than 3 GB for 1.3 million triangles" in text
    assert "Duration on this computer: at most about" in text
    assert "Before the simulation, the model is prepared again." in text
    assert len(preview.estimate.warnings) > 1
    for warning in preview.estimate.warnings:
        assert warning.message.replace(" (TODO(source))", "") in text
    for line in (
        "Pouring temperature: 1000 K (726.85 °C), sources: FakePour2000",
        "Mold temperature: 300 K (26.85 °C), sources: FakeMold2000",
        "Sand thickness: 20 mm on every side",
        "End of the run: 1000 s, or when all metal is solid",
        "Voxel size: 5 x 5 x 5 mm",
        "Casting in voxels: 40 x 40 x 40 mm",
        "More warnings can come with the result.",
        "Body riser 1: riser, 20 x 20 x 20 mm, riser.stl, unit mm",
        "Body plate: chill, fictitious_chill, 10 x 20 x 20 mm, chill.stl, unit mm",
        "latent heat 50000 J/kg",
        "melting temperature 800 K (526.85 °C)",
        "fictitious_sand (sand): ",
        "thermal conductivity 50 W/(m·K) from 200 K (-73.15 °C) to 2500 K (2226.85 °C)",
        "Contact of the alloy with fictitious_chill: heat transfer coefficient 1000 W/(m²·K)",
        "solid density 1000 kg/m³",
        "specific heat 1000 J/(kg·K) from 200 K",
    ):
        assert line in text
    assert dialog.start_button.isEnabled()
    assert not bench.results.exists()


def test_every_missing_input_is_shown_and_no_run_can_start(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    bench.write(helpers.BODIES.replace('unit = "mm"\n', 'unit = "mm"\nopen_top = true\n', 1))

    _estimate(qapp, dialog, bench)

    text = dialog.details_text.toPlainText()
    preview = dialog._preview
    assert preview is not None
    missing = preview.estimate.missing
    assert len(missing) >= 6
    assert f"Missing inputs, in English ({len(missing)}):" in text
    for line in missing:
        assert line.split(":")[0] in text
    assert "Orientation > Mold top sets it in the project." in text
    assert "It is the table [outer.open_metal] of the input file" in text
    assert "because inputs are missing" in dialog.message_label.text()
    assert not dialog.start_button.isEnabled()
    assert dialog.start() is False


def test_a_missing_contact_that_only_the_grid_shows_is_named(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    fake = helpers.fake
    (bench.profile / "materials" / f"contact_{fake.CHILL}.toml").unlink()

    _estimate(qapp, dialog, bench)

    assert dialog.message_text() == "The run cannot start, because inputs are missing."
    lines = dialog.details_text.toPlainText().splitlines()
    head = lines.index("Missing inputs, in English (1):")
    assert lines[head + 1].endswith(
        f"interface of {fake.ALLOY} and {fake.CHILL}: heat_transfer_coefficient_w_per_m2_k"
    )
    assert not dialog.start_button.isEnabled()


@pytest.mark.parametrize(
    ("inputs", "message", "detail"),
    [
        ("unknown_key = 1\n" + helpers.INPUTS, "The input file cannot be used.", "unknown_key"),
        (
            helpers.INPUTS.replace("value = 1000.0", "value = 700.0"),
            "The simulation cannot use these inputs.",
            "must be above the liquidus",
        ),
        (
            helpers.INPUTS.replace("spacing_m = 0.005", "spacing_m = 0.000001"),
            "too many voxels",
            "cells",
        ),
    ],
)
def test_an_input_that_cannot_be_used_is_an_error_with_its_reason(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    inputs: str,
    message: str,
    detail: str,
) -> None:
    bench.write(inputs)
    ended: list[bool] = []
    dialog.job_ended.connect(ended.append)

    _estimate(qapp, dialog, bench)

    assert ended == [False]
    assert message in dialog.message_label.text()
    text = dialog.details_text.toPlainText()
    assert text.startswith("Details, in English:")
    assert detail in text
    assert not dialog.start_button.isEnabled()


def test_another_file_drops_the_estimate(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _estimate(qapp, dialog, bench)
    other = shutil.copytree(bench.profile, bench.folder / "other")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(other))

    dialog.profile_button.click()

    assert dialog.profile_edit.text() == str(other)
    assert not dialog.start_button.isEnabled()
    assert dialog.details_text.toPlainText() == ""
    _set_state(dialog, bench)  # the profile of the program does not replace the chosen one
    assert dialog.profile_edit.text() == str(other)

    _estimate(qapp, dialog, bench)
    assert dialog.can_start
    _set_state(dialog, bench, project=bench.folder / "another.mrcast")
    assert not dialog.can_start


def test_the_results_file_gets_a_suffix(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    dialog.set_inputs(bench.inputs)
    suggested: list[str] = []

    def choose(_parent: object, _title: str, start: str, *_args: object, **options: object) -> Any:
        suggested.append(start)
        assert options == {"options": QFileDialog.Option.DontConfirmOverwrite}
        return str(bench.folder / "my run"), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)

    assert dialog.choose_results()

    assert suggested == [str(bench.folder / "in.h5")]
    assert dialog.results_edit.text() == str(bench.folder / "my run.h5")


def _choose_files(monkeypatch: pytest.MonkeyPatch, during: Callable[[], object]) -> None:
    """Answer the questions for a file with ``x.toml`` and ``x.h5``, after ``during()``."""
    from PySide6.QtWidgets import QFileDialog

    def answer(name: str) -> Callable[..., tuple[str, str]]:
        def choose(*_args: object, **_options: object) -> tuple[str, str]:
            during()
            return name, ""

        return choose

    monkeypatch.setattr(QFileDialog, "getOpenFileName", answer("x.toml"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer("x.h5"))


def test_another_project_drops_the_files_of_the_one_before(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    _set_state(dialog, bench)
    assert dialog.inputs_edit.text() == str(bench.inputs)  # the same project keeps them
    assert dialog.results_edit.text() == str(bench.results)

    _set_state(dialog, bench, project=None)
    _set_state(dialog, bench)
    assert dialog.inputs_edit.text() == str(bench.inputs)
    assert dialog.results_edit.text() == str(bench.results)

    _set_state(dialog, bench, project=None)
    _set_state(dialog, bench, project=bench.folder / "another.mrcast")

    assert dialog.inputs_edit.text() == ""
    assert dialog.results_edit.text() == ""
    assert not dialog.can_estimate
    assert dialog.message_text() == "Choose the input file, then estimate the run."
    assert dialog.profile_edit.text() == str(bench.profile)


def test_files_chosen_before_a_project_is_open_stay(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _set_state(dialog, bench, project=None)
    dialog.set_inputs(bench.inputs)

    _set_state(dialog, bench)

    assert dialog.can_estimate


def test_a_file_chosen_while_another_project_opens_is_not_taken(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    projects = iter(bench.folder / name for name in ("b.mrcast", "c.mrcast"))
    _choose_files(monkeypatch, lambda: _set_state(dialog, bench, project=next(projects)))

    dialog.choose_inputs()
    assert dialog.choose_results() is False

    assert dialog.inputs_edit.text() == ""
    assert dialog.results_edit.text() == ""


def test_another_input_file_drops_the_results_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    dialog._results = bench.results
    dialog.set_inputs(bench.inputs)
    dialog.set_inputs(bench.inputs)
    assert dialog.results_edit.text() == str(bench.results)

    dialog.set_inputs(bench.folder / "second.toml")

    assert dialog.results_edit.text() == ""


# -- the run -----------------------------------------------------------------------------------


def test_a_run_shows_its_summary_all_warnings_and_its_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = bench.project.read_bytes()
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    opened: list[Path] = []
    dialog.results_requested.connect(opened.append)
    progress: list[Any] = []
    dialog._progress_reported.connect(progress.append)

    dialog.start_button.click()
    assert dialog.is_running
    assert not dialog.end_button.isEnabled()  # nothing to keep yet
    assert "prepared again" in dialog.message_label.text()
    assert dialog.progress_bar.maximum() == 0
    _end(qapp, dialog)

    outcome = dialog._outcome
    assert outcome is not None
    result = load_solidification_result(bench.results)
    assert dialog.message_label.text() == RUN_IS_SAVED
    text = dialog.details_text.toPlainText()
    assert "All metal is solid after" in text
    messages = {warning.message for warning in outcome.warnings}
    assert f"Warnings, in English ({len(messages)}):" in text
    for message in messages:
        assert message.replace(" (TODO(source))", "") in text
    assert progress
    assert progress[-1].time_s == pytest.approx(result.end_time_s)
    assert bench.project.read_bytes() == before
    dialog.show_results_button.click()
    assert opened == [bench.results]


@pytest.mark.real_child_process
def test_the_progress_is_shown_and_an_early_end_keeps_the_result(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.PROGRESS)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    assert dialog.message_label.text().startswith("Simulated: ")
    assert dialog.progress_bar.maximum() > dialog.progress_bar.value() > 0
    assert dialog.cancel_button.isEnabled()
    dialog.end_button.click()
    assert "Stopping after the current time step" in dialog.message_label.text()
    assert not dialog.end_button.isEnabled()
    bench.let_go()
    _end(qapp, dialog)

    assert load_solidification_result(bench.results).stopped_by_caller
    assert "Stopped by the user at" in dialog.details_text.toPlainText()
    assert "out.h5 was written" in dialog.message_label.text()


@pytest.mark.real_child_process
def test_a_cancel_asks_once_the_simulation_has_begun_and_leaves_no_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _hold_run(monkeypatch, bench, job_helpers.PROGRESS)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    defaults: list[object] = []
    asked = _answer(monkeypatch, "No", defaults=defaults)
    dialog.cancel_button.click()
    assert len(asked) == 1
    assert defaults == [QMessageBox.StandardButton.No]  # Enter does not end the run
    assert dialog.is_busy
    assert dialog.end_button.isEnabled()
    _answer(monkeypatch, "Yes")
    dialog.cancel_button.click()
    _end(qapp, dialog)

    assert "Canceled. No results file was written." in dialog.message_label.text()
    assert not bench.results.exists()
    assert not list(bench.folder.glob(".mrf-*"))
    assert dialog.start_button.isEnabled()  # the estimate still holds


@pytest.mark.real_child_process
def test_a_cancel_of_the_preparation_does_not_ask(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    dialog.end_early()  # there is nothing to keep
    assert not dialog._is_ending
    dialog.cancel_button.click()  # a question would fail the test
    _end(qapp, dialog)

    assert "Canceled." in dialog.message_label.text()


@pytest.mark.real_child_process
def test_a_cancel_during_the_save_comes_too_late(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, STAGE_RESULTS_FILE)
    _answer(monkeypatch, "Yes")
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    dialog.cancel()
    assert "Too late to cancel" in dialog.message_label.text()
    bench.let_go()
    _end(qapp, dialog)

    assert bench.results.exists()
    assert dialog.message_label.text() == RUN_IS_SAVED


@pytest.mark.real_child_process
def test_the_window_does_not_close_during_a_job(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    assert not dialog.close()
    assert dialog.isVisible()
    assert (
        "Stop or cancel the calculation before you close this window."
        in dialog.message_label.text()
    )
    _set_state(dialog, bench, project=None)  # ignored during a job
    assert dialog.project_edit.text() == str(bench.project)
    dialog.cancel()
    _end(qapp, dialog)

    assert dialog.close()


@pytest.mark.parametrize("answer", ["No", "Yes"])
def test_a_file_is_replaced_only_after_a_question(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    bench.results.write_bytes(OLD)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    defaults: list[object] = []
    asked = _answer(monkeypatch, answer, defaults=defaults)

    started = dialog.start()

    assert asked == [
        f"out.h5 already exists in the folder {bench.folder}. Do you want to replace it?"
    ]
    assert defaults == [QMessageBox.StandardButton.No]  # Enter does not replace the file
    assert started is (answer == "Yes")
    _end(qapp, dialog)
    assert (bench.results.read_bytes() == OLD) is (answer == "No")


@pytest.mark.real_child_process
def test_a_file_made_during_the_run_is_kept_and_the_window_says_so(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.SIMULATED)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    bench.results.write_bytes(OLD)
    bench.let_go()
    _end(qapp, dialog)

    assert bench.results.read_bytes() == OLD
    text = dialog.message_label.text()
    assert "The results file out-2.h5 was written." in text
    assert "Another program made out.h5" in text
    assert dialog._written == bench.folder / "out-2.h5"
    for next_results in (bench.folder / "second.h5", bench.folder / "out-2.h5", None):
        dialog._results = next_results  # chosen for the next run, or cleared by File > Save as
        assert dialog.message_text().startswith(
            "The results file out-2.h5 was written. Another program made out.h5 during the run, "
            "and that file was kept."
        )
    asked, opened = _view_results(monkeypatch, dialog, "No")
    assert (asked, opened) == ([], [bench.folder / "out-2.h5"])
    (bench.folder / "out-2.h5").write_bytes(OLD)
    asked, opened = _view_results(monkeypatch, dialog, "No")
    assert (len(asked), opened) == (1, [])


def test_another_results_file_for_the_next_run_was_not_made_by_another_program(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    _run(qapp, dialog, bench)
    second = str(bench.folder / "second.h5")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_options: (second, ""))

    assert dialog.choose_results()

    assert dialog.results_edit.text() == second
    text = dialog.message_label.text()
    assert "The results file out.h5 was written." in text
    assert "Another program" not in text
    assert "second.h5" not in text


def _view_results(
    monkeypatch: pytest.MonkeyPatch,
    dialog: SolidificationDialog,
    answer: str,
    during: Callable[[], object] = lambda: None,
) -> tuple[list[str], list[Path]]:
    """Press "View results"; the questions, each answered with ``answer``, and the opened files."""
    opened: list[Path] = []
    asked = _answer(monkeypatch, answer, during)
    connection = dialog.results_requested.connect(opened.append)
    dialog.show_results_button.click()
    dialog.results_requested.disconnect(connection)
    return asked, opened


@pytest.mark.parametrize("change", ["size", "time"])
def test_a_results_file_changed_after_the_run_is_opened_only_after_a_question(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    _run(qapp, dialog, bench)
    summary = dialog.details_text.toPlainText()
    before = bench.results.stat()
    if change == "size":
        bench.results.write_bytes(OLD)
        os.utime(bench.results, ns=(before.st_atime_ns, before.st_mtime_ns))
    else:
        os.utime(bench.results, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))

    for answer in ("No", "Yes"):
        asked, opened = _view_results(monkeypatch, dialog, answer)
        assert asked == [
            "The results file out.h5 was changed after this simulation. It may hold another "
            "simulation than the one that this window shows. Open it anyway?"
        ]
        assert opened == ([bench.results] if answer == "Yes" else [])
        assert dialog.message_label.text() == RUN_IS_SAVED
        assert dialog.details_text.toPlainText() == summary


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_results_file_written_through_a_link_opens_without_a_question(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    overwrite: bool,
) -> None:
    target = bench.folder / "target.h5"
    try:
        bench.results.symlink_to(target)
    except OSError:
        pytest.skip("this user cannot make links")
    if overwrite:
        target.write_bytes(OLD)
        _answer(monkeypatch, "Yes")
    _run(qapp, dialog, bench)
    assert bench.results.is_symlink()

    assert _view_results(monkeypatch, dialog, "No") == ([], [bench.results])
    target.write_bytes(OLD)
    asked, opened = _view_results(monkeypatch, dialog, "No")
    assert (len(asked), opened) == (1, [])


def test_a_deleted_results_file_is_left_to_the_player(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(qapp, dialog, bench)
    bench.results.unlink()
    assert _view_results(monkeypatch, dialog, "No") == ([], [bench.results])


def test_a_result_dropped_during_the_question_is_not_opened(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(qapp, dialog, bench)
    bench.results.write_bytes(OLD)
    asked, opened = _view_results(monkeypatch, dialog, "Yes", dialog._clear_result)
    assert (len(asked), opened) == (1, [])


def test_a_changed_input_file_needs_a_new_estimate(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _estimate(qapp, dialog, bench)
    bench.write(helpers.INPUTS + "\n# changed\n")
    dialog._results = bench.results

    dialog.start()
    _end(qapp, dialog)

    assert "in.toml was changed after the estimate" in dialog.message_label.text()
    assert not dialog.start_button.isEnabled()
    assert dialog.estimate_button.isEnabled()
    assert not bench.results.exists()


def test_a_missing_project_file_needs_a_new_estimate(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    bench.project.unlink()

    dialog.start()
    _end(qapp, dialog)

    assert "was not found" in dialog.message_label.text()
    assert not dialog.start_button.isEnabled()
    assert dialog.estimate_button.isEnabled()


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("full", "not enough free disk space for the results file."),
        ("too large", "would need up to"),
    ],
)
@pytest.mark.real_child_process
def test_a_failed_save_still_shows_the_summary(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    reason: str,
) -> None:
    from mrfoundry.app import solidification_dialog

    def make(*args: Any, **kwargs: Any) -> Any:
        job = solidification_job.solidification_run_job(*args, **kwargs)
        job._args = (job._job, kind, *job._args)
        job._job = job_helpers.fail_in_the_save
        return job

    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    _end(qapp, dialog)

    message = dialog.message_label.text()
    assert "its results file was not written" in message
    assert reason in message
    assert "can be missing" not in message
    assert "All metal is solid after" in dialog.details_text.toPlainText()
    assert not dialog.show_results_button.isEnabled()


@pytest.mark.real_child_process
def test_a_child_killed_during_the_save_leaves_it_open_whether_the_file_is_there(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, STAGE_RESULTS_FILE)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    assert dialog._job is not None
    assert dialog._job._process is not None

    dialog._job._process._process.kill()
    _end(qapp, dialog)

    assert "The computation process stopped unexpectedly." in dialog.message_label.text()
    assert "out.h5 can be missing" in dialog.message_label.text()


def test_a_run_does_not_start_when_the_project_goes_during_the_question(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.results.write_bytes(OLD)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    _answer(monkeypatch, "Yes", lambda: _set_state(dialog, bench, project=None))

    assert dialog.start() is False
    assert not dialog.is_busy
    assert bench.results.read_bytes() == OLD


@pytest.mark.real_child_process
def test_a_job_that_ends_during_the_question_keeps_its_result(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.PROGRESS)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    def finish_and_start_another() -> None:
        bench.let_go()
        _end(qapp, dialog)
        assert dialog.estimate()

    _answer(monkeypatch, "Yes", finish_and_start_another)
    dialog.cancel()

    assert not dialog._is_canceling  # the answer was about the job that has ended
    assert "Too late" not in dialog.message_label.text()
    assert bench.results.exists()
    _end(qapp, dialog)
    assert dialog.can_start


@pytest.mark.real_child_process
def test_a_second_run_begins_without_the_state_of_the_first(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    _end(qapp, dialog)
    assert dialog.show_results_button.isEnabled()
    _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN)
    dialog._results = bench.folder / "second.h5"

    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    assert not dialog.end_button.isEnabled()
    assert dialog.progress_bar.maximum() == 0
    dialog.cancel()  # a question would fail the test
    _end(qapp, dialog)

    assert not dialog.show_results_button.isEnabled()


def test_a_file_of_the_inputs_is_no_place_for_the_result(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    before = bench.project.read_bytes()
    _estimate(qapp, dialog, bench)
    dialog._results = bench.project

    dialog.start()  # a question would fail the test
    _end(qapp, dialog)

    assert "The results file cannot be written there." in dialog.message_label.text()
    assert "must differ from the project file" in dialog.details_text.toPlainText()
    assert bench.project.read_bytes() == before


def test_a_folder_is_no_place_for_the_result(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.profile
    _answer(monkeypatch, "Yes")

    dialog.start()
    _end(qapp, dialog)

    assert "The results file cannot be written there." in dialog.message_label.text()
    assert "cannot be a folder" in dialog.details_text.toPlainText()


def test_a_missing_results_folder_is_named_before_the_run(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, switcher: LanguageSwitcher
) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.folder / "gone" / "out.h5"

    dialog.start()
    _end(qapp, dialog)

    assert dialog.message_label.text() == (
        "The folder gone, chosen for the results file, was not found. Create the folder or choose "
        "another results file, then start the simulation."
    )
    assert repr(str(bench.folder / "gone")) in dialog.details_text.toPlainText()
    switcher.set_language("pl")
    qapp.processEvents()
    assert "Nie znaleziono folderu gone, wybranego dla pliku" in dialog.message_label.text()


@pytest.mark.real_child_process
def test_a_results_folder_that_goes_during_the_run_is_named(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = bench.folder / "results"
    folder.mkdir()
    _hold_run(monkeypatch, bench, job_helpers.SIMULATED)
    _estimate(qapp, dialog, bench)
    dialog._results = folder / "out.h5"

    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    folder.rmdir()
    bench.let_go()
    _end(qapp, dialog)

    message = dialog.message_label.text()
    assert "was not written. The summary is below. The folder results, chosen for the" in message
    details = dialog.details_text.toPlainText()
    assert repr(str(folder)) in details
    assert ".mrf-" not in details
    assert "Result:" in details


def _choose_results(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_options: (str(path), ""))


@pytest.mark.parametrize("number", [errno.EPERM, errno.EROFS])
def test_a_results_folder_that_cannot_be_written_is_named_until_another_file_is_chosen(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    switcher: LanguageSwitcher,
    monkeypatch: pytest.MonkeyPatch,
    number: int,
) -> None:
    folder = bench.folder / "locked"
    folder.mkdir()
    _estimate(qapp, dialog, bench)
    estimate = dialog.details_text.toPlainText()
    dialog._results = folder / "out.h5"
    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", job_helpers.refuse_new_folders(number))
        dialog.start()
        _end(qapp, dialog)

    text = (
        "The results file cannot be written to the folder locked: there is no write permission, or "
        "the disk is read-only. Choose another results file, then start the simulation."
    )
    assert dialog.message_label.text() == text
    assert repr(str(folder)) in dialog.details_text.toPlainText()
    switcher.set_language("pl")
    qapp.processEvents()
    assert "Pliku wyników nie można zapisać w folderze locked:" in dialog.message_label.text()
    switcher.set_language("en")
    qapp.processEvents()

    for same in (folder / "out.h5", folder / "other.h5"):
        _choose_results(monkeypatch, same)
        assert dialog.choose_results()
        assert dialog.message_label.text() == text  # the same folder

    _choose_results(monkeypatch, bench.results)
    assert dialog.choose_results()
    assert dialog.message_label.text() == (
        "Check the estimate, the warnings and the values, then start."
    )
    assert dialog.details_text.toPlainText() == estimate
    dialog.start()
    _end(qapp, dialog)
    assert dialog.message_label.text() == RUN_IS_SAVED


def test_a_model_of_a_body_is_no_place_for_the_result(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    riser = bench.folder / "riser.stl"
    before = riser.read_bytes()
    _estimate(qapp, dialog, bench)
    dialog._results = riser

    dialog.start()  # a question would fail the test
    _end(qapp, dialog)

    assert dialog.message_label.text() == (
        "The results file must not replace the model of a body. Choose another results file."
    )
    assert riser.read_bytes() == before
    _choose_results(monkeypatch, bench.results)
    dialog.choose_results()
    assert dialog.message_label.text().startswith("Check the estimate")


def test_an_error_about_something_else_stays_when_another_results_file_is_chosen(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _choose_results(monkeypatch, bench.results)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.folder / "out2.h5"
    with bench.inputs.open("a", encoding="utf-8") as file:
        file.write("\n# changed\n")
    dialog.start()
    _end(qapp, dialog)
    message = dialog.message_label.text()
    assert "was changed after the estimate" in message

    assert dialog.choose_results()

    assert dialog.message_label.text() == message


def test_an_error_of_an_estimate_stays_when_another_results_file_is_chosen(
    dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project cannot be read and was chosen as the results file, too."""
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.project
    dialog._error = PermissionError(errno.EACCES, "denied", str(bench.project))
    message = dialog.message_text()
    assert message == "Access to the file was denied."
    _choose_results(monkeypatch, bench.results)

    assert dialog.choose_results()

    assert dialog.message_text() == message


def test_a_run_whose_file_was_not_written_stays_when_another_results_file_is_chosen(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_run: object, path: object) -> None:
        monkeypatch.setattr(Path, "mkdir", job_helpers.refuse_new_folders(errno.EROFS))
        raise OSError(errno.EROFS, "Read-only file system", str(path))

    monkeypatch.setattr(solidification_job, "save_solidification_run", fail)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    _end(qapp, dialog)
    message, details = dialog.message_label.text(), dialog.details_text.toPlainText()
    assert "The summary is below. The results file cannot be written to the folder work:" in message
    assert "The sheet is all that you can still save of this simulation." in message
    assert "All metal is solid after" in details

    _choose_results(monkeypatch, bench.folder / "other.h5")
    assert dialog.choose_results()

    assert dialog.message_label.text() == message
    assert dialog.details_text.toPlainText() == details
    assert dialog.save_sheet_button.isEnabled()


def test_which_errors_are_about_the_place_of_the_results_file(tmp_path: Path) -> None:
    from mrfoundry.app.solidification_dialog_texts import error_message, is_about_old_place
    from mrfoundry.solid import ResultsFileTooLargeError

    results, beside = tmp_path / "out.h5", tmp_path / "other.h5"
    elsewhere = tmp_path / "other" / "out.h5"
    for about, is_folder in (
        (FileExistsError(errno.EEXIST, "exists", str(results)), False),
        (OSError(errno.ENOSPC, "full", str(tmp_path.resolve())), True),
        (ValueError(f"the results file cannot be a folder: {results}"), False),
        (solidification_job.ResultsFolderMissingError(errno.ENOENT, "x", str(tmp_path)), True),
    ):
        assert is_about_old_place(about, results, elsewhere)
        assert is_about_old_place(about, results, beside) is not is_folder
        assert not is_about_old_place(about, results, results)
    for other in (
        PermissionError(errno.EACCES, "denied", str(tmp_path / "in.toml")),
        OSError(errno.ENOSPC, "full"),
        ValueError("spacing_m must be positive"),
        ResultsFileTooLargeError("the results file is large", size_bytes=2, limit_bytes=1),
        RuntimeError("x"),
    ):
        assert not is_about_old_place(other, results, elsewhere)
    # An input that cannot be read has the general text.
    read = PermissionError(errno.EACCES, "denied", str(tmp_path / "in.toml"))
    assert error_message(read, ".") == "Access to the file was denied."


def test_a_missing_project_is_named(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, switcher: LanguageSwitcher
) -> None:
    bench.project.unlink()

    _estimate(qapp, dialog, bench)

    assert dialog.message_label.text() == (
        "The project cube.mrcast was not found. It may have been moved, renamed or deleted. Put "
        "the file back, or open the project from its new place, then estimate again."
    )
    assert repr(str(bench.project)) in dialog.details_text.toPlainText()
    switcher.set_language("pl")
    qapp.processEvents()
    assert "Nie znaleziono projektu cube.mrcast." in dialog.message_label.text()


@pytest.mark.real_child_process
def test_the_window_says_only_to_cancel_an_estimate_before_it_closes(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_estimate(monkeypatch, bench)
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    assert not dialog.close()
    assert not dialog.end_button.isVisible()  # an estimate has nothing to keep
    message = dialog.message_label.text()
    assert "Cancel the estimate before you close this window." in message
    assert "Stop or cancel" not in message
    dialog.cancel()
    _end(qapp, dialog)

    assert dialog.close()


@pytest.mark.real_child_process
@pytest.mark.parametrize("job", ["estimate", "run"])
@pytest.mark.parametrize(
    ("language", "canceling"), [("en", "Canceling..."), ("pl", "Anulowanie...")]
)
def test_after_cancel_the_window_no_longer_asks_to_cancel_before_it_closes(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    switcher: LanguageSwitcher,
    job: str,
    language: str,
    canceling: str,
) -> None:
    switcher.set_language(language)
    if job == "run":
        _estimate(qapp, dialog, bench)
        _hold_run(monkeypatch, bench, STAGE_MATERIAL_DOMAIN)
        dialog._results = bench.results
        dialog.start()
    else:
        _hold_estimate(monkeypatch, bench)
        dialog.set_inputs(bench.inputs)
        dialog.estimate()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    assert not dialog.close()
    assert len(dialog.message_label.text().splitlines()) == 2  # the job, and what to do first

    dialog.cancel()

    assert dialog.message_label.text() == canceling
    assert not dialog.close()  # the job has not ended yet
    assert dialog.message_label.text() == canceling
    _end(qapp, dialog)
    assert dialog.close()


def test_the_window_writes_every_unit_of_the_materials_as_its_form_does() -> None:
    from mrfoundry.app.solidification_dialog_texts import _UNIT_TEXTS
    from mrfoundry.core.materials import PROPERTY_CATALOG

    in_files = {spec.unit for spec in PROPERTY_CATALOG.values()} - {"1"}
    shown = {_UNIT_TEXTS.get(unit, unit) for unit in in_files}

    assert "W/(m²·K)" in shown
    assert [unit for unit in shown if re.search(r"[*0-9]", unit)] == []


@pytest.mark.real_child_process
def test_a_canceled_estimate_says_nothing_about_a_results_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_estimate(monkeypatch, bench)
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    dialog.cancel()
    _end(qapp, dialog)

    assert "The estimate was canceled." in dialog.message_label.text()
    assert "results file" not in dialog.message_label.text()


# -- a saved change of the project -------------------------------------------------------------

ESTIMATE_IS_OLD = "The project was changed after the estimate. Estimate again before you start."
RESULT_IS_OLD = "The project was changed after this simulation."


def _change(bench: Any, *, mold_top: MoldUpAxis | None = None, **changes: Any) -> None:
    """Write the project again with ``changes``, with ``mold_top`` and with a later time."""
    loaded = load_project(bench.project)
    project = loaded.project
    if mold_top is not None:
        assert project.casting_model is not None
        orientation = MoldOrientation.from_axis(mold_top)
        changes["casting_model"] = project.casting_model.model_copy(
            update={"mold_orientation": orientation, "parting_plane": None}
        )
    changes = {"modified_at": project.modified_at + timedelta(seconds=1), **changes}
    save_project(
        project.model_copy(update=changes),
        bench.project,
        loaded.files,
        provenance=loaded.provenance,
    )


def _run(qapp: QApplication, dialog: SolidificationDialog, bench: Any) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    _end(qapp, dialog)
    assert dialog.message_label.text() == RUN_IS_SAVED


def test_a_changed_project_drops_the_estimate(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _estimate(qapp, dialog, bench)
    _set_state(dialog, bench)  # read again without a change
    assert dialog.can_start

    _change(bench, mold_top="+x")
    _set_state(dialog, bench)

    assert dialog.message_label.text() == ESTIMATE_IS_OLD
    assert dialog.details_text.toPlainText() == ""
    assert not dialog.start_button.isEnabled()
    assert dialog.estimate_button.isEnabled()
    assert dialog.inputs_edit.text() == str(bench.inputs)
    _estimate(qapp, dialog, bench)
    assert ESTIMATE_IS_OLD not in dialog.message_label.text()
    assert dialog.can_start


def test_a_changed_project_keeps_the_result_and_says_that_it_is_older(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _change(bench, mold_top="+z")
    _set_state(dialog, bench)
    _run(qapp, dialog, bench)
    summary = dialog.details_text.toPlainText()
    assert "All metal is solid after" in summary
    opened: list[Path] = []
    dialog.results_requested.connect(opened.append)

    _change(bench)  # as by a stored analysis: nothing that the simulation reads
    _set_state(dialog, bench)
    assert RESULT_IS_OLD not in dialog.message_label.text()
    assert ESTIMATE_IS_OLD in dialog.message_label.text()

    _change(bench, mold_top="+x")
    _set_state(dialog, bench)
    lines = dialog.message_label.text().splitlines()
    assert lines[:2] == RUN_IS_SAVED.splitlines()
    assert lines[2].startswith(RESULT_IS_OLD)
    assert lines[3:] == [
        "The sheet of this simulation does not show the change either.",
        ESTIMATE_IS_OLD,
    ]
    assert dialog.details_text.toPlainText() == summary
    assert not dialog.start_button.isEnabled()
    dialog.show_results_button.click()
    assert opened == [bench.results]

    _change(bench, mold_top="+z")  # changed back
    _set_state(dialog, bench)
    assert RESULT_IS_OLD not in dialog.message_label.text()
    assert not dialog.start_button.isEnabled()


def test_a_change_by_another_program_before_the_estimate_is_no_change_after_it(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _change(bench, mold_top="+z")  # the main window still holds the project without it
    _run(qapp, dialog, bench)

    _set_state(dialog, bench)  # the main window reads it at last

    assert dialog.message_label.text() == RUN_IS_SAVED
    assert dialog.can_start


def test_another_model_under_the_same_name_makes_the_result_older(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _run(qapp, dialog, bench)
    loaded = load_project(bench.project)
    assert loaded.project.casting_model is not None
    name = loaded.project.casting_model.path
    files = {**loaded.files, name: (bench.folder / "chill.stl").read_bytes()}

    save_project(loaded.project, bench.project, files, provenance=loaded.provenance)
    _set_state(dialog, bench)

    assert RESULT_IS_OLD in dialog.message_label.text()


def test_a_new_project_over_the_file_of_the_one_before_is_another_one(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _run(qapp, dialog, bench)

    _change(bench, created_at=load_project(bench.project).project.created_at + timedelta(hours=-1))
    _set_state(dialog, bench)

    assert dialog.inputs_edit.text() == ""
    assert dialog.results_edit.text() == ""
    assert not dialog.show_results_button.isEnabled()
    assert dialog.message_label.text() == "Choose the input file, then estimate the run."


def test_an_error_goes_when_the_project_is_changed(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    bench.write("unknown_key = 1\n" + helpers.INPUTS)
    _estimate(qapp, dialog, bench)
    _set_state(dialog, bench)  # read again without a change
    assert "cannot be used" in dialog.message_label.text()

    _change(bench, mold_top="+x")
    _set_state(dialog, bench)

    assert dialog.message_label.text() == "Estimate the run first. Nothing is simulated yet."
    assert dialog.details_text.toPlainText() == ""


# -- the keyboard ------------------------------------------------------------------------------
#
# After a job these tests ask ``dialog.focusWidget()``, not ``hasFocus()``: another window can be
# active by then, and ``hasFocus()`` is false in that case (so on the Windows CI, where several
# test runs share one desktop).


def _activate(window: QWidget) -> None:
    from PySide6.QtTest import QTest

    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "the keys need an active window"


def _press(window: QWidget, key: str) -> None:
    """Press ``key`` in the widget of ``window`` that has the focus when the window is active."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    focused = window.focusWidget()
    assert focused is not None
    QTest.keyClick(focused, getattr(Qt.Key, f"Key_{key}"))


def _select_all(label: QWidget) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    assert label.window().focusWidget() is label
    QTest.keyClick(label, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyRelease(label, Qt.Key.Key_Control)


def _press_button(button: QWidget) -> None:
    """Go to ``button`` with Tab and press the space bar."""
    window = button.window()
    for _stop in range(20):
        if window.focusWidget() is button:
            _press(window, "Space")
            return
        _press(window, "Tab")
    pytest.fail("Tab does not reach the button")


def _start_held(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    """Start a run with the keyboard and wait until it is held at ``point``."""
    _hold_run(monkeypatch, bench, point)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    _activate(dialog)
    _press_button(dialog.start_button)
    helpers.wait_until(qapp, lambda: _is_held(dialog))


def test_tab_reaches_the_note_and_the_message_in_the_order_of_the_window(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    dialog.notes_label.setFocus()
    stops = [dialog.focusWidget()]  # also when another window is active
    for _stop in range(20):
        _press(dialog, "Tab")
        if dialog.focusWidget() is stops[0]:
            break
        stops.append(dialog.focusWidget())

    assert stops == [
        dialog.notes_label,
        dialog.project_edit,
        dialog.inputs_edit,
        dialog.inputs_button,
        dialog.new_inputs_button,
        dialog.profile_edit,
        dialog.profile_button,
        dialog.results_edit,
        dialog.results_button,
        dialog.message_label,
        dialog.details_text,
    ]


def test_after_stop_the_focus_is_on_the_message(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_held(qapp, dialog, bench, monkeypatch, job_helpers.PROGRESS)
    assert dialog.focusWidget() is dialog.message_label  # since the start
    asked = _answer(monkeypatch, "Yes")
    gained: list[object] = []

    def keep(_old: object, new: object) -> None:
        gained.append(new)

    # Qt reports a change of the focus only in the active window. Not _activate(), which waits for
    # the desktop: another window can become the active one right after that.
    with pytest.deprecated_call():
        qapp.setActiveWindow(dialog)
    qapp.focusChanged.connect(keep)
    _press_button(dialog.end_button)
    qapp.focusChanged.disconnect(keep)

    assert gained == [dialog.end_button, dialog.message_label]  # never "Cancel", not even briefly
    assert dialog.message_label.text().startswith("Stopping after the current time step.")
    _press(dialog, "Space")
    _press(dialog, "Space")
    assert asked == []
    bench.let_go()
    _end(qapp, dialog)
    assert dialog.focusWidget() is dialog.message_label
    assert dialog.message_label.text() == RUN_IS_SAVED


@pytest.mark.real_child_process
def test_after_an_estimate_its_cancel_and_an_error_the_focus_is_on_the_message(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_estimate(monkeypatch, bench)
    dialog.set_inputs(bench.inputs)
    _activate(dialog)
    dialog.notes_label.setFocus()

    _press_button(dialog.estimate_button)
    helpers.wait_until(qapp, lambda: _is_held(dialog))
    assert dialog.focusWidget() is dialog.message_label
    _press_button(dialog.cancel_button)
    assert dialog.focusWidget() is dialog.message_label
    _end(qapp, dialog)
    assert dialog.focusWidget() is dialog.message_label
    assert "The estimate was canceled." in dialog.message_label.text()

    bench.let_go()
    _press_button(dialog.estimate_button)
    _end(qapp, dialog)
    assert dialog.focusWidget() is dialog.message_label
    assert dialog.message_label.text().startswith("Check the estimate")

    bench.write("unknown_key = 1\n" + helpers.INPUTS)
    _press_button(dialog.estimate_button)
    _end(qapp, dialog)
    assert dialog.focusWidget() is dialog.message_label
    assert "cannot be used" in dialog.message_label.text()


def test_a_button_that_goes_at_the_end_of_the_run_gives_the_focus_to_the_message(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_held(qapp, dialog, bench, monkeypatch, job_helpers.SIMULATED)
    dialog.cancel_button.setFocus()

    bench.let_go()
    _end(qapp, dialog)

    assert dialog.focusWidget() is dialog.message_label


def test_a_focus_that_the_user_has_put_elsewhere_stays(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_held(qapp, dialog, bench, monkeypatch, job_helpers.PROGRESS)
    dialog.details_text.setFocus()
    dialog.end_early()
    assert dialog.focusWidget() is dialog.details_text

    bench.let_go()
    _end(qapp, dialog)

    assert dialog.focusWidget() is dialog.details_text


def test_the_progress_leaves_a_message_that_is_being_read(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app import solidification_dialog

    _start_held(qapp, dialog, bench, monkeypatch, job_helpers.PROGRESS)
    label = dialog.message_label
    first = dialog._progress
    assert first is not None

    def report(steps: int) -> str:
        """Report ``steps`` more time steps; return the message that belongs to them."""
        progress = replace(
            first, step_count=first.step_count + steps, time_s=first.time_s + 100.0 * steps
        )
        dialog._on_progress(progress)
        assert dialog.progress_bar.value() == progress.step_count  # the bar always goes on
        return dialog.message_text()

    monkeypatch.setattr(solidification_dialog, "_READING_TIME_S", 1000.0)
    dialog._progress = None
    dialog._update()
    assert dialog.focusWidget() is label
    assert not dialog.end_button.isEnabled()
    assert report(0) == label.text()  # the first progress is shown at once
    assert dialog.end_button.isEnabled()

    shown = label.text()
    assert report(1) != shown
    assert label.text() == shown

    monkeypatch.setattr(solidification_dialog, "_READING_TIME_S", 0.0)
    assert report(2) == label.text()  # the time is over
    _select_all(label)
    selected = label.selectedText()
    assert selected
    shown = label.text()
    assert report(3) != shown
    label.grab()  # Qt drops a selection only when it lays out the new text
    assert label.text() == shown
    assert label.selectedText() == selected

    other = QWidget()
    other.show()
    _activate(other)
    assert not label.hasFocus()
    assert report(4) != shown
    label.grab()
    assert label.text() == shown  # also while the user is in another window
    assert label.selectedText() == selected
    other.close()
    _activate(dialog)

    monkeypatch.setattr(solidification_dialog, "_READING_TIME_S", 1000.0)
    dialog.details_text.setFocus()
    assert report(5) == label.text()

    label.setFocus()
    _select_all(label)
    assert label.hasSelectedText()
    dialog.end_early()  # what the user asked for is said at once
    assert label.text().startswith("Stopping")


# -- texts -------------------------------------------------------------------------------------


def test_the_texts_of_errors_that_no_run_gives_here(qapp: QApplication) -> None:
    from mrfoundry.app.solidification_dialog_texts import error_detail, error_message
    from mrfoundry.core.profile import ProfileLoadError
    from mrfoundry.geometry.model_readers import ModelImportError

    assert "a component is missing" in error_message(ImportError("h5py"), ".")
    assert "free disk space" in error_message(OSError(errno.ENOSPC, "full"), ".")
    assert "The foundry profile cannot be used." in error_message(
        ProfileLoadError(Path("p"), "x"), "."
    )
    assert "casting model could not be imported" in error_message(ModelImportError("x"), ".")
    hot = ValueError("the run goes from 20 K; SymmetryPlane")
    assert "are in K, not in °C" in error_message(hot, ".")
    assert 'condition of kind "symmetry_plane"' in error_detail(hot)[1]


@pytest.mark.parametrize("name", ["ENOSPC", "EDQUOT"])
@pytest.mark.parametrize(
    ("place", "text"),
    [
        ("results", "There is not enough free disk space for the results file."),
        (
            "temporary",
            "There is not enough free disk space in the folder for temporary files, folder. Free "
            "some space on its disk, then try again.",
        ),
        ("sheet", "There is not enough free disk space for the sheet."),
    ],
)
def test_a_full_disk_and_a_used_up_quota_have_the_same_text(
    qapp: QApplication, name: str, place: str, text: str
) -> None:
    from mrfoundry.app.solidification_dialog_texts import error_message, sheet_error_reason

    code = getattr(errno, name)

    if place == "results":
        shown = error_message(OSError(code, "x"), ".")
    elif place == "temporary":
        shown = error_message(TemporaryFolderError(code, "x", "folder"), ".")
    else:
        shown = sheet_error_reason(OSError(code, "x"))

    assert shown == text


def test_another_error_of_a_file_does_not_name_the_disk_space(qapp: QApplication) -> None:
    from mrfoundry.app.solidification_dialog_texts import error_message, sheet_error_reason

    general = "A file operation failed (disk, permissions, or the file is in use)."

    assert error_message(OSError(errno.EIO, "x"), ".") == general
    assert error_message(TemporaryFolderError(errno.EIO, "x", "folder"), ".") == general
    assert sheet_error_reason(OSError(errno.EIO, "x")) == general


def test_the_values_of_a_file_with_open_top_sides_and_thermocouple(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    text = helpers.INPUTS.replace(
        "sand_thickness_m = 0.02",
        "sand_thickness_m = [[0.02, 0.03], [0.02, 0.02], [0.02, 0.02]]\nup = [0.0, 0.0, 1.0]\n"
        "mold_above_open_top_m = 0.0",
    ).replace('unit = "mm"\n', 'unit = "mm"\nopen_top = true\n', 1)
    condition = (
        'kind = "convection"\nheat_transfer_coefficient_w_per_m2_k = 20.0\n'
        "environment_temperature_k = 300.0\n"
    )
    bench.write(
        text
        + f'\n[outer.open_metal]\n{condition}source = "Fake2000"\n'
        + f"\n[outer.sides.z_max]\n{condition}"
        + '\n[[thermocouples]]\nname = "center"\nposition_m = [0.02, 0.0215, 0.02]\n'
    )

    _estimate(qapp, dialog, bench)

    shown = dialog.details_text.toPlainText()
    environment = "20 W/(m²·K), environment 300 K (26.85 °C)"
    for line in (
        "Sand thickness: x 20 / 30, y 20 / 20, z 20 / 20 mm (minimum / maximum side); not used on "
        "z_max, where the mold height above the open top replaces it",
        "Direction that is up: +Z, from the input file",
        "Mold above the open top: 0 mm",
        f"Open metal surface: {environment}, sources: Fake2000",
        f"Side z_max: {environment}, no source",
        "Thermocouple center: x 20, y 21.5, z 20 mm",
        "riser.stl, unit mm, open top",
    ):
        assert line in shown


_OPEN_TOP = "open_casting_top = true\nmold_above_open_top_m = 0.0\n"
_OPEN_METAL = '\n[outer.open_metal]\nkind = "adiabatic"\n'


@pytest.mark.parametrize(
    ("mold_top", "up", "english", "polish"),
    [
        ("+z", "", "+Z, the mold top of the project", "+Z, góra formy z projektu"),
        (
            "-x",
            "",
            "\N{MINUS SIGN}X, the mold top of the project",
            "\N{MINUS SIGN}X, góra formy z projektu",
        ),
        (None, "up = [0, 0, 2]\n", "+Z, from the input file", "+Z, z pliku danych"),
        (
            "-y",
            "up = [0, -1, 0]\n",
            "\N{MINUS SIGN}Y, from the input file",
            "\N{MINUS SIGN}Y, z pliku danych",
        ),
    ],
)
def test_the_direction_that_is_up_is_named_with_its_source(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    switcher: LanguageSwitcher,
    capsys: pytest.CaptureFixture[str],
    mold_top: MoldUpAxis | None,
    up: str,
    english: str,
    polish: str,
) -> None:
    from mrfoundry.app.project_panel import MOLD_TOP_LABELS

    if mold_top is not None:
        _change(bench, mold_top=mold_top)
        assert english.startswith(MOLD_TOP_LABELS[mold_top])  # as the main window writes it
    # The top of the casting itself is open: it is a cube, so every direction will do.
    bench.write(up + _OPEN_TOP + helpers.fake.INPUTS + _OPEN_METAL)

    _estimate(qapp, dialog, bench)

    shown = dialog.details_text.toPlainText().splitlines()
    assert [line for line in shown if "that is up" in line] == [
        f"• Direction that is up: {english}"
    ]

    # The command has a rule of its own for the source; both must say the same.
    capsys.readouterr()
    files = [str(bench.project), "--inputs", str(bench.inputs), "--profile", str(bench.profile)]
    assert cli.main(["solidify", *files, "--estimate-only"]) == cli.EXIT_OK
    printed = capsys.readouterr().out.splitlines()
    (command,) = [line for line in printed if line.startswith("input up: ")]
    in_the_window = english.replace("\N{MINUS SIGN}", "-").casefold()
    assert command.removeprefix("input up: ") == in_the_window

    switcher.set_language("pl")
    qapp.processEvents()
    assert f"• Kierunek do góry: {polish}" in dialog.details_text.toPlainText().splitlines()


@pytest.mark.parametrize(
    ("mold_top", "english", "polish"),
    [
        ("-x", "not used on x_min, where", "nieużywana po stronie x_min, gdzie"),
        (None, "not used on the upper side, where", "nieużywana po górnej stronie, gdzie"),
    ],
)
def test_the_sand_thickness_says_where_the_mold_height_replaces_it(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    switcher: LanguageSwitcher,
    mold_top: MoldUpAxis | None,
    english: str,
    polish: str,
) -> None:
    if mold_top is not None:  # else the direction is a missing input
        _change(bench, mold_top=mold_top)
    bench.write(_OPEN_TOP + helpers.fake.INPUTS + _OPEN_METAL)

    _estimate(qapp, dialog, bench)

    def line(label: str) -> str:
        shown = dialog.details_text.toPlainText().splitlines()
        (found,) = [text for text in shown if text.startswith(f"• {label}: ")]
        return found

    assert line("Sand thickness").startswith(f"• Sand thickness: 20 mm on every side; {english}")
    switcher.set_language("pl")
    qapp.processEvents()
    assert line("Grubość masy").startswith(f"• Grubość masy: 20 mm z każdej strony; {polish}")


def test_without_an_open_top_the_direction_that_is_up_is_not_named(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    _change(bench, mold_top="+z")
    bench.write("up = [0, 0, 1]\n" + helpers.INPUTS)

    _estimate(qapp, dialog, bench)

    shown = dialog.details_text.toPlainText()
    assert "Sand thickness" in shown
    assert "that is up" not in shown


def test_temperatures_of_the_profile_are_shown_with_their_origin(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    shutil.rmtree(bench.profile)
    helpers.fake.write_profile(bench.profile, temperatures=True)
    lines = [line for line in helpers.INPUTS.splitlines() if "_temperature_k" not in line]
    bench.write("\n".join(lines))

    _estimate(qapp, dialog, bench)

    shown = dialog.details_text.toPlainText()
    for line in ("Pouring temperature: 1000 K (726.85 °C)", "Mold temperature: 300 K (26.85 °C)"):
        (found,) = [text for text in shown.splitlines() if line in text]
        assert found.endswith("from the foundry profile")


def test_without_a_profile_or_an_alloy_the_window_says_what_to_do(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any
) -> None:
    cube = bench.folder / "bare.mrcast"
    assert (
        cli.main(["import", str(bench.folder / "cube.stl"), "-o", str(cube), "--unit", "mm"]) == 0
    )
    _set_state(dialog, bench, project=cube, profile=None)

    _estimate(qapp, dialog, bench)

    shown = dialog.details_text.toPlainText()
    assert "No foundry profile is chosen." in shown
    assert "Material > Alloy sets it in the project." in shown
    assert "Pouring temperature" not in shown


def test_the_window_follows_the_language(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, switcher: LanguageSwitcher
) -> None:
    bench.write(helpers.INPUTS + '\n[outer.sides.x_min]\nkind = "adiabatic"\n')
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    _end(qapp, dialog)
    dialog._clear_result()  # shows the estimate again

    switcher.set_language("pl")
    qapp.processEvents()

    text = dialog.details_text.toPlainText()
    assert dialog.windowTitle() == "Symulacja krzepnięcia"
    assert "nieporównana z pomiarami" in dialog.notes_label.text()
    assert "Temperatura zalewania: 1000 K (726,85 °C), źródła: FakePour2000" in text
    assert "Strona x_min: brak przepływu ciepła" in text
    assert "ciepło utajone 50000 J/kg" in text
    assert "Program potrzebuje kilkuset MB więcej, a dla modelu z wieloma" in text
    assert "Przed symulacją model jest przygotowywany ponownie." in text
    assert "zachowaj" in dialog.end_button.text()
    assert "bez wyniku" in dialog.cancel_button.text()


def _read_field(edit: QLineEdit) -> tuple[str, str]:
    """The value and the description that a screen reader gets for a field."""
    from PySide6.QtGui import QAccessible

    interface = QAccessible.queryAccessibleInterface(edit)
    assert interface is not None
    return interface.text(QAccessible.Text.Value), interface.text(QAccessible.Text.Description)


def test_a_screen_reader_hears_not_chosen_only_for_an_empty_field(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, switcher: LanguageSwitcher
) -> None:
    always_chosen = {
        dialog.project_edit: str(bench.project),
        dialog.profile_edit: str(bench.profile),
    }

    def check(inputs: Path | None, results: Path | None, not_chosen: str) -> None:
        files = {dialog.inputs_edit: inputs, dialog.results_edit: results}
        for edit, path in files.items():
            assert _read_field(edit) == (("", not_chosen) if path is None else (str(path), ""))
            assert edit.placeholderText() == ("" if path else not_chosen)  # what the field shows
        for edit, text in always_chosen.items():
            assert _read_field(edit) == (text, "")

    for language, not_chosen in (("en", "not chosen"), ("pl", "nie wybrano")):
        switcher.set_language(language)
        qapp.processEvents()
        check(None, None, not_chosen)

        dialog._results = bench.results
        dialog.set_inputs(bench.inputs)
        check(bench.inputs, bench.results, not_chosen)

        second = bench.folder / "second.toml"
        dialog.set_inputs(second)  # drops the results file
        check(second, None, not_chosen)

        # A change of the language in the open window, with a file and without one.
        for other, text in (("pl", "nie wybrano"), ("en", "not chosen"), (language, not_chosen)):
            switcher.set_language(other)
            qapp.processEvents()
            check(second, None, text)

        # Another project drops the input file; the first one is back for the next language.
        _set_state(dialog, bench, project=bench.folder / "another.mrcast")
        assert _read_field(dialog.inputs_edit) == ("", not_chosen)
        _set_state(dialog, bench)

    _set_state(dialog, bench, project=None, profile=None)
    for edit in always_chosen:
        assert _read_field(edit) == ("", "nie wybrano")


def test_the_description_is_right_already_when_the_text_of_the_field_changes(
    dialog: SolidificationDialog, bench: Any
) -> None:
    heard: list[tuple[str, str]] = []
    dialog.inputs_edit.textChanged.connect(lambda: heard.append(_read_field(dialog.inputs_edit)))

    dialog.set_inputs(bench.inputs)
    _set_state(dialog, bench, project=bench.folder / "another.mrcast")

    assert heard == [(str(bench.inputs), ""), ("", "not chosen")]


def test_a_screen_reader_hears_the_chosen_folder_of_the_public_materials(
    qapp: QApplication,
    bench: Any,
    switcher: LanguageSwitcher,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from mrfoundry.app.solidification_dialog import SolidificationDialog

    folder = str(bench.folder)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: folder)
    dialog = SolidificationDialog(has_public_materials=False)
    _set_state(dialog, bench)
    for language, not_chosen in (("pl", "nie wybrano"), ("en", "not chosen")):
        switcher.set_language(language)
        qapp.processEvents()
        assert _read_field(dialog.public_edit) == ("", not_chosen)

    dialog.choose_public_materials()

    for language in ("en", "pl"):
        switcher.set_language(language)
        qapp.processEvents()
        assert _read_field(dialog.public_edit) == (str(Path(folder)), "")
    dispose_window(qapp, dialog)


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_buttons_have_different_mnemonics(
    dialog: SolidificationDialog, switcher: LanguageSwitcher, language: str
) -> None:
    from PySide6.QtWidgets import QPushButton

    switcher.set_language(language)
    texts = [button.text() for button in dialog.findChildren(QPushButton) if button.text()]
    keys = [found[1].casefold() for text in texts if (found := re.search("&(.)", text))]
    assert len(texts) == len(keys) == len(set(keys)) == 11


@pytest.fixture
def temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _fill_disk_of(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """Let no file be written in ``folder``, as on a full disk; other folders have room."""
    write = Path.write_bytes

    def write_bytes(path: Path, data: Any) -> int:
        if path.is_relative_to(folder):
            raise OSError(errno.ENOSPC, "No space left on device")  # a write names no file
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", write_bytes)


@pytest.mark.parametrize("is_run", [False, True], ids=["estimate", "run"])
def test_a_full_disk_of_the_temporary_files_is_not_blamed_on_the_results_file(
    qapp: QApplication,
    dialog: SolidificationDialog,
    bench: Any,
    switcher: LanguageSwitcher,
    monkeypatch: pytest.MonkeyPatch,
    temporary_folder: Path,
    is_run: bool,
) -> None:
    if is_run:
        _estimate(qapp, dialog, bench)
        assert dialog.can_start
        dialog._results = temporary_folder / "out.h5"  # the same folder
    with monkeypatch.context() as patch:
        _fill_disk_of(patch, temporary_folder)
        if is_run:
            dialog.start()
            _end(qapp, dialog)
        else:
            _estimate(qapp, dialog, bench)

    text = (
        f"There is not enough free disk space in the folder for temporary files, "
        f"{temporary_folder}. Free some space on its disk, then try again."
    )
    assert dialog.message_label.text() == text
    assert "TemporaryFolderError: " in dialog.details_text.toPlainText()
    switcher.set_language("pl")
    qapp.processEvents()
    assert dialog.message_label.text() == (
        f"W folderze plików tymczasowych {temporary_folder} jest za mało wolnego miejsca. Zwolnij "
        "miejsce na dysku z tym folderem i spróbuj ponownie."
    )
    switcher.set_language("en")
    qapp.processEvents()

    if is_run:  # another results file does not help
        _choose_results(monkeypatch, bench.results)
        assert dialog.choose_results()
        assert dialog.message_label.text() == text


def test_a_full_disk_of_the_results_file_is_named_before_the_run(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(9, 9, 0))
        dialog.start()
        _end(qapp, dialog)

    assert dialog.message_label.text() == (
        "There is not enough free disk space for the results file."
    )
