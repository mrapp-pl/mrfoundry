"""The window that estimates and starts a solidification simulation.

Every value is FICTITIOUS. The jobs are the real ones in a child process; one that must be at a
certain point is held there, so no test depends on the speed of the machine.
"""

from __future__ import annotations

import errno
import importlib
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import solidification_job
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN, STAGE_RESULTS_FILE

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
job_helpers = helpers.job_helpers
OLD = b"an older results file"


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
    state = {"modified": False, "blocked": False, "profile": bench.profile, **changes}
    dialog.set_state(state.pop("project", bench.project), **state)


def _end(qapp: QApplication, dialog: SolidificationDialog) -> None:
    helpers.wait_until(qapp, lambda: not dialog.is_busy)


def _estimate(qapp: QApplication, dialog: SolidificationDialog, bench: Any) -> None:
    dialog.set_inputs(bench.inputs)
    dialog.estimate_button.click()
    assert dialog.is_busy
    _end(qapp, dialog)


def _answer(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    """Answer every question; return the list that gets their texts."""
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return getattr(QMessageBox.StandardButton, answer)

    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def _hold_run(monkeypatch: pytest.MonkeyPatch, bench: Any, point: str) -> None:
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_job.solidification_run_job, point)
    monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)


def _is_held(dialog: SolidificationDialog) -> bool:
    return dialog._stage == job_helpers.HELD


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
    assert "Nothing is stored in the project" in dialog.notes_label.text()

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

    assert "--public-materials" in dialog.message_label.text()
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
    assert "The program needs several hundred MB more." in text
    assert "Duration on this computer: at most about" in text
    assert len(preview.estimate.warnings) > 1
    for warning in preview.estimate.warnings:
        assert warning.message.replace(" (TODO(source))", "") in text
    for line in (
        "Pouring temperature: 1000 K (726.85 °C), sources: FakePour2000",
        "Mold temperature: 300 K (26.85 °C), sources: FakeMold2000",
        "Sand thickness: 20 mm on every side",
        "End of the run: 1000 s, or when all metal is solid",
        "Voxel size: 5 mm",
        "Body riser 1: riser, riser.stl, unit mm",
        "Body plate: chill, chill.stl, unit mm",
        "latent heat 50000 J/kg",
        "melting temperature 800 K (526.85 °C)",
        "fictitious_sand (sand): ",
        "thermal conductivity 50 W/(m*K) from 200 K (-73.15 °C) to 2500 K (2226.85 °C)",
        "Contact of the alloy with fictitious_chill: heat transfer coefficient 1000 W/(m2*K)",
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
    assert dialog.message_label.text() == "The results file out.h5 was written."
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


def test_a_cancel_asks_once_the_simulation_has_begun_and_leaves_no_file(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_run(monkeypatch, bench, job_helpers.PROGRESS)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: _is_held(dialog))

    asked = _answer(monkeypatch, "No")
    dialog.cancel_button.click()
    assert len(asked) == 1
    assert dialog.is_busy
    assert dialog.end_button.isEnabled()
    _answer(monkeypatch, "Yes")
    dialog.cancel_button.click()
    _end(qapp, dialog)

    assert "Canceled. No results file was written." in dialog.message_label.text()
    assert not bench.results.exists()
    assert not list(bench.folder.glob(".mrf-*"))
    assert dialog.start_button.isEnabled()  # the estimate still holds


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
    assert dialog.message_label.text() == "The results file out.h5 was written."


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
    assert "before you close this window" in dialog.message_label.text()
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
    bench.results.write_bytes(OLD)
    _estimate(qapp, dialog, bench)
    dialog._results = bench.results
    asked = _answer(monkeypatch, answer)

    started = dialog.start()

    assert asked == ["out.h5 already exists. Do you want to replace it?"]
    assert started is (answer == "Yes")
    _end(qapp, dialog)
    assert (bench.results.read_bytes() == OLD) is (answer == "No")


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


@pytest.mark.parametrize(
    ("kind", "reason"), [("full", "not enough free disk space"), ("too large", "would need up to")]
)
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
    assert "may be there" not in message
    assert "All metal is solid after" in dialog.details_text.toPlainText()
    assert not dialog.show_results_button.isEnabled()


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
    assert "so out.h5 may be there" in dialog.message_label.text()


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
    assert "Program potrzebuje kilkuset MB więcej." in text


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_buttons_have_different_mnemonics(
    dialog: SolidificationDialog, switcher: LanguageSwitcher, language: str
) -> None:
    from PySide6.QtWidgets import QPushButton

    switcher.set_language(language)
    texts = [button.text() for button in dialog.findChildren(QPushButton) if button.text()]
    keys = [found[1].casefold() for text in texts if (found := re.search("&(.)", text))]
    assert len(texts) == len(keys) == len(set(keys)) == 8
