"""Analysis > Solidification simulation: the main window and the windows of the simulation.

Every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.app import cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.compute_settings import ComputeSettings, save_compute_settings
from mrfoundry.app.solidification_job import SolidificationEstimate, solidification_run_job
from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.solid import load_solidification_result
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN, LossCoefficientInput

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    bench: Any,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.profile_setting import save_profile_dir

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    save_profile_dir(settings, bench.profile)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    yield created
    bench.let_go()
    dialog = created._solidification.dialog
    if dialog is not None:
        helpers.wait_until(qapp, lambda: not dialog.is_busy)
    created._modified = False
    dispose_window(qapp, created)


def _open(qapp: QApplication, window: MainWindow, bench: Any) -> SolidificationDialog:
    """Open the project and the dialog."""
    assert window.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    window.solidification_action.trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    return dialog


def _hold(
    qapp: QApplication, dialog: SolidificationDialog, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start an estimate that stops in the middle."""
    from mrfoundry.app import solidification_dialog

    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(solidification_dialog, "solidification_preview_job", make)
    dialog.set_inputs(bench.inputs)
    assert dialog.estimate()
    helpers.wait_until(qapp, lambda: dialog._stage == helpers.job_helpers.HELD)


def test_the_entry_needs_a_project_and_opens_one_dialog(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    assert not window.solidification_action.isEnabled()

    dialog = _open(qapp, window, bench)

    assert window.solidification_action.isEnabled()
    assert dialog.isVisible()
    assert dialog.project_edit.text() == str(bench.project)
    assert dialog.profile_edit.text() == str(bench.profile)
    dialog.set_inputs(bench.inputs)
    assert dialog.close()
    window.solidification_action.trigger()
    assert window._solidification.dialog is dialog
    assert dialog.isVisible()
    assert dialog.inputs_edit.text() == str(bench.inputs)  # what was chosen is still there


def test_unsaved_changes_forbid_an_estimate_until_they_are_saved(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    assert dialog.can_estimate

    assert window.set_mold_top("+z")
    assert not dialog.can_estimate
    assert "unsaved changes" in dialog.message_label.text()

    assert window.save_current_project()
    assert not dialog.can_estimate  # the save is a job of the main window
    assert "Please wait" in dialog.message_label.text()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert dialog.can_estimate


def test_the_simulation_and_the_other_jobs_exclude_each_other(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open(qapp, window, bench)
    _hold(qapp, dialog, bench, monkeypatch)

    assert window.is_busy
    assert not window.analyze_action.isEnabled()
    assert not window.quit_action.isEnabled()
    assert not window.start_analysis()
    assert window.solidification_action.isEnabled()  # it brings the dialog to the front
    assert "simulation is calculating" in window.statusBar().currentMessage()
    window.set_language("pl")
    message = window.statusBar().currentMessage()
    window.set_language("en")  # the language is that of the whole test process
    assert message == "Trwają obliczenia w oknie symulacji krzepnięcia."  # no simulation runs yet

    dialog.cancel()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)

    assert not window.is_busy
    assert window.analyze_action.isEnabled()
    assert dialog.can_estimate
    assert "calculating" not in window.statusBar().currentMessage()


@pytest.mark.parametrize("job", ["estimate", "run"])
def test_the_main_window_does_not_close_during_an_estimate_or_a_run(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch, job: str
) -> None:
    from mrfoundry.app import solidification_dialog

    dialog = _open(qapp, window, bench)
    if job == "estimate":
        _hold(qapp, dialog, bench, monkeypatch)
        expected = (
            "An estimate of the solidification simulation is running. Cancel it in its window, "
            "then close."
        )
    else:
        make = bench.held(solidification_run_job, STAGE_MATERIAL_DOMAIN)
        monkeypatch.setattr(solidification_dialog, "solidification_run_job", make)
        dialog.set_inputs(bench.inputs)
        assert dialog.estimate()
        helpers.wait_until(qapp, lambda: not dialog.is_busy)
        dialog._results = bench.results
        assert dialog.start()
        helpers.wait_until(qapp, lambda: dialog._stage == helpers.job_helpers.HELD)
        expected = (
            "A solidification simulation is running. Stop or cancel it in its window, then close."
        )

    assert not window.close()
    assert window.isVisible()
    assert window.statusBar().currentMessage() == expected

    dialog.cancel()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert window.close()
    assert not dialog.isVisible()


def test_a_result_opens_in_a_window_that_the_main_window_waits_for(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    dialog._results = bench.results
    dialog.start()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)

    dialog.show_results_button.click()

    (player,) = window._solidification.results
    assert player.is_busy  # its worker ends only in the event loop
    assert not window.close()
    assert "Please wait" in window.statusBar().currentMessage()
    helpers.wait_until(qapp, lambda: not player.is_busy)
    assert player.path == bench.results
    assert player._decimal_point == window.decimal_point
    assert player.isVisible()

    assert player.close()
    dialog.show_results_button.click()
    (second,) = window._solidification.results  # the closed one is gone
    assert second is not player
    helpers.wait_until(qapp, lambda: not second.is_busy)
    assert window.close()
    assert not second.isVisible()


def test_a_profile_chosen_in_the_menu_reaches_the_dialog(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    other = shutil.copytree(bench.profile, bench.folder / "other")

    window.set_profile_dir(other)

    assert dialog.profile_edit.text() == str(other)


def test_a_typed_parting_plane_is_a_change_that_the_dialog_knows(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    dialog.close()
    monkeypatch.setattr(
        window.parting_plane_panel, "commit_pending_input", lambda: window.set_mold_top("+z")
    )

    window.solidification_action.trigger()

    assert "unsaved changes" in dialog.message_label.text()


def test_another_project_is_not_calculated_with_the_files_of_the_one_before(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    other = helpers.Bench(Path(shutil.copytree(bench.folder, bench.folder.parent / "other")))

    assert window.open_project(other.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)

    assert dialog.project_edit.text() == str(other.project)
    assert dialog.inputs_edit.text() == ""
    assert dialog.results_edit.text() == ""
    assert not dialog.can_estimate


def test_save_as_begins_with_no_files(qapp: QApplication, window: MainWindow, bench: Any) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results

    assert window.save_project_as(bench.folder / "copy.mrcast")
    helpers.wait_until(qapp, lambda: not window.is_busy)

    assert dialog.project_edit.text() == str(bench.folder / "copy.mrcast")
    assert dialog.inputs_edit.text() == ""
    assert dialog.results_edit.text() == ""


def test_a_saved_change_needs_a_new_estimate_and_a_save_without_one_does_not(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    def save() -> None:
        assert window.save_current_project()
        helpers.wait_until(qapp, lambda: not window.is_busy)

    dialog = _open(qapp, window, bench)
    save()  # the file is then as the main window writes it
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog.can_start
    content = bench.project.read_bytes()

    save()
    assert bench.project.read_bytes() == content
    assert dialog.can_start

    assert window.set_mold_top("+x")
    save()
    assert not dialog.can_start
    assert dialog.can_estimate
    assert "changed after the estimate" in dialog.message_label.text()


def test_a_stored_analysis_needs_a_new_estimate(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    content = bench.project.read_bytes()

    assert window.start_analysis()
    helpers.wait_until(qapp, lambda: not window.is_busy)

    assert bench.project.read_bytes() != content  # the run would refuse it
    assert not dialog.can_start
    assert "changed after the estimate" in dialog.message_label.text()


# -- the number of threads -----------------------------------------------------------------------

_AVAILABLE = 3
_THREADS_CHANGED = "The number of threads was changed after the estimate. Estimate again"


@pytest.fixture
def run_threads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The threads of every run that starts, with 3 available; the run itself is the real one."""
    from mrfoundry.app import compute_settings_dialog, main_window_solidification
    from mrfoundry.app import solidification_dialog as module

    given: list[int] = []

    def recorded(estimate: SolidificationEstimate, *args: Any, **options: Any) -> Any:
        given.append(estimate.request.threads)
        return solidification_run_job(estimate, *args, **options)

    monkeypatch.setattr(module, "solidification_run_job", recorded)
    for used_by in (compute_settings_dialog, main_window_solidification):
        monkeypatch.setattr(used_by, "analysis_threads", lambda: _AVAILABLE)
    return given


def _store_threads(window: MainWindow, threads: int | None) -> None:
    """Store a number as another copy of the program does: this window is not told."""
    save_compute_settings(window._settings, ComputeSettings(threads=threads))


def _choose_threads(window: MainWindow, monkeypatch: pytest.MonkeyPatch, threads: int) -> None:
    """Choose a number in Analysis > Computation settings."""
    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog

    def accept(dialog: ComputeSettingsDialog) -> int:
        dialog.threads_radio.click()
        dialog.threads_edit.setText(str(threads))
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(ComputeSettingsDialog, "exec", accept)
    assert window.choose_compute_settings_dialog()


def _estimate(qapp: QApplication, dialog: SolidificationDialog) -> int:
    """Make an estimate and return the threads that its duration was measured with."""
    assert dialog.estimate()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog.can_start
    assert dialog._preview is not None
    return dialog._preview.estimate.request.threads


def _run(qapp: QApplication, dialog: SolidificationDialog, results: Path) -> None:
    dialog._results = results
    assert dialog.start()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog._written == results


def test_a_run_uses_the_threads_of_the_settings_and_gives_the_same_result_with_any(
    qapp: QApplication, window: MainWindow, bench: Any, run_threads: list[int]
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    results = []
    for stored, used in ((1, 1), (2, 2), (None, _AVAILABLE)):  # stored after the window was opened
        _store_threads(window, stored)
        assert _estimate(qapp, dialog) == used
        path = bench.folder / f"{used}.h5"
        _run(qapp, dialog, path)
        results.append(load_solidification_result(path))

    assert run_threads == [1, 2, _AVAILABLE]
    one, *others = results
    for other in others:
        assert other.end_time_s == one.end_time_s
        np.testing.assert_array_equal(other.solidification_time_s, one.solidification_time_s)


def test_threads_above_the_available_ones_are_reduced_with_a_warning_in_the_log(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    run_threads: list[int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = "mrfoundry.app.solidification_dialog"
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _store_threads(window, 64)

    with caplog.at_level("WARNING", logger=logger):
        assert _estimate(qapp, dialog) == _AVAILABLE
        _run(qapp, dialog, bench.results)

    assert run_threads == [_AVAILABLE]
    messages = [record.getMessage() for record in caplog.records if record.name == logger]
    assert len(messages) == 2  # one for the estimate and one for the run
    for message in messages:
        assert f"(64) is above the number available ({_AVAILABLE})" in message


def test_another_number_of_threads_needs_a_new_estimate_and_keeps_the_result(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    run_threads: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _choose_threads(window, monkeypatch, 1)
    assert _estimate(qapp, dialog) == 1
    _choose_threads(window, monkeypatch, 1)
    assert dialog.can_start
    _run(qapp, dialog, bench.results)

    _choose_threads(window, monkeypatch, 2)

    assert not dialog.can_start
    assert _THREADS_CHANGED in dialog.message_label.text()
    assert dialog._written == bench.results
    assert dialog.show_results_button.isEnabled()
    assert _estimate(qapp, dialog) == 2
    assert _THREADS_CHANGED not in dialog.message_label.text()
    _run(qapp, dialog, bench.folder / "second.h5")
    assert run_threads == [1, 2]


@pytest.mark.parametrize("during_the_question", [False, True])
def test_a_number_of_threads_stored_elsewhere_after_the_estimate_is_found_at_the_start(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    run_threads: list[int],
    monkeypatch: pytest.MonkeyPatch,
    during_the_question: bool,
) -> None:
    asked: list[Path] = []

    def replace_file(results: Path) -> bool:
        asked.append(results)
        _store_threads(window, 2)
        return True

    dialog = _open(qapp, window, bench)
    monkeypatch.setattr(dialog, "_may_replace", replace_file)
    dialog.set_inputs(bench.inputs)
    _store_threads(window, 1)
    assert _estimate(qapp, dialog) == 1
    dialog._results = bench.results
    bench.results.write_bytes(b"an older file")
    if not during_the_question:
        _store_threads(window, 2)

    assert not dialog.start()

    assert not dialog.is_busy
    assert bool(asked) == during_the_question  # no question for a run that cannot start
    assert bench.results.read_bytes() == b"an older file"
    assert _THREADS_CHANGED in dialog.message_label.text()
    assert not dialog.start_button.isEnabled()
    assert _estimate(qapp, dialog) == 2
    _run(qapp, dialog, bench.results)
    assert run_threads == [2]


def test_a_change_of_the_threads_is_not_named_after_a_later_canceled_estimate(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _store_threads(window, 1)
    _estimate(qapp, dialog)
    _store_threads(window, 2)
    assert not dialog.start()
    assert _THREADS_CHANGED in dialog.message_label.text()

    _hold(qapp, dialog, bench, monkeypatch)
    dialog.cancel()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)

    assert _THREADS_CHANGED not in dialog.message_label.text()
    assert "Estimate the run first." in dialog.message_label.text()


# -- a project file that another program replaced or deleted -------------------------------------

_REFUSED = (
    "The project file now holds another casting model than the one in the main window, so nothing "
    "was calculated. "
)
_KEEP_ANALYSES = (
    "To keep the analyses listed in the main window, first save the project under another name "
    "there (File > Save as), then estimate again. Opening the project again without that drops "
    "them."
)
_REOPEN = "Open the project again in the main window, then estimate again."


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts of the questions of the main window, which are all answered with Cancel."""
    from PySide6.QtWidgets import QMessageBox

    texts: list[str] = []

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        texts.append(text)
        return QMessageBox.StandardButton.Cancel

    def execute(box: QMessageBox) -> int:
        texts.append(box.text())
        box.escapeButton().click()
        return 0

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "exec", execute)
    return texts


def _analyze(qapp: QApplication, window: MainWindow) -> None:
    assert window.start_analysis(AnalysisResolution(spacing_mm=5.0))
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert window._loaded_project is not None
    assert len(window._loaded_project.project.analyses) == 1


def _import_over(bench: Any, model: str) -> None:
    """Replace the project file as another program does, by a new project of ``model``."""
    for args in (
        ("import", bench.folder / model, "-o", bench.project, "--unit", "mm", "--force"),
        ("set-alloy", bench.project, "--alloy", helpers.fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK


def _end_of_job(qapp: QApplication, dialog: SolidificationDialog) -> str:
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    return dialog.message_label.text()


@pytest.mark.parametrize("analyzed", [True, False])
@pytest.mark.parametrize("job", ["estimate", "run"])
def test_another_casting_in_the_file_is_not_simulated_and_no_analysis_is_lost(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str], job: str, analyzed: bool
) -> None:
    dialog = _open(qapp, window, bench)
    if analyzed:
        _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    if job == "run":
        _estimate(qapp, dialog)
    _import_over(bench, "chill.stl")

    assert dialog.estimate() if job == "estimate" else dialog.start()
    text = _end_of_job(qapp, dialog)

    assert text == _REFUSED + (_KEEP_ANALYSES if analyzed else _REOPEN)
    assert not dialog.can_start
    assert not bench.results.exists()
    went_on: list[bool] = []
    assert window.maybe_save_changes(lambda: went_on.append(True)) is not analyzed
    assert went_on == ([] if analyzed else [True])
    assert len(asked) == analyzed
    if analyzed:
        assert "now holds another casting model, so only this window still holds" in asked[0]
        assert not window.close()


@pytest.mark.parametrize("analyzed", [True, False])
@pytest.mark.parametrize("job", ["estimate", "run"])
def test_a_deleted_project_file_drops_no_analysis_without_a_question(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str], job: str, analyzed: bool
) -> None:
    dialog = _open(qapp, window, bench)
    if analyzed:
        _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    if job == "run":
        _estimate(qapp, dialog)
    bench.project.unlink()

    assert dialog.estimate() if job == "estimate" else dialog.start()
    assert "The project cube.mrcast was not found." in _end_of_job(qapp, dialog)

    assert window.maybe_save_changes(lambda: None) is not analyzed
    assert len(asked) == analyzed
    if analyzed:
        assert "may no longer hold all earlier analyses" in asked[0]


@pytest.mark.parametrize("analyzed", [True, False])
@pytest.mark.parametrize("found", ["damaged", "folder"])
@pytest.mark.parametrize("job", ["estimate", "run"])
def test_a_project_file_that_is_no_project_drops_no_analysis_without_a_question(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    asked: list[str],
    job: str,
    found: str,
    analyzed: bool,
) -> None:
    """Issue #3295: the dialog reported the damage, and the main window did not know of it."""
    dialog = _open(qapp, window, bench)
    if analyzed:
        _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    if job == "run":
        _estimate(qapp, dialog)
    _lose(bench, found)

    assert dialog.estimate() if job == "estimate" else dialog.start()
    _end_of_job(qapp, dialog)
    assert dialog._error is not None
    assert not bench.results.exists()

    assert window.maybe_save_changes(lambda: None) is not analyzed
    assert len(asked) == analyzed
    if analyzed:
        assert "can no longer be read as a project, so perhaps only this window" in asked[0]
        assert not window.close()


@pytest.mark.parametrize("wrong", ["inputs", "inputs folder", "profile", "body model"])
def test_an_error_about_another_file_says_nothing_about_the_project_file(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str], wrong: str
) -> None:
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    if wrong == "inputs":
        bench.inputs.write_bytes(b"\x00 no TOML")
    elif wrong == "inputs folder":
        bench.inputs.unlink()
        bench.inputs.mkdir()
    elif wrong == "profile":
        for file in bench.profile.rglob("*.toml"):
            file.write_bytes(b"\x00 no TOML")
    else:
        (bench.folder / "chill.stl").write_bytes(b"no model")

    assert dialog.estimate()
    _end_of_job(qapp, dialog)
    assert dialog._error is not None

    assert not window._file_is_no_project
    assert window.maybe_save_changes(lambda: None)
    assert asked == []


def test_the_same_casting_with_other_settings_is_estimated_and_nothing_is_asked(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str]
) -> None:
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    assert cli.main(["set-mold", str(bench.project), "--top", "+x"]) == cli.EXIT_OK

    _estimate(qapp, dialog)

    assert window.maybe_save_changes(lambda: None)
    assert asked == []


def test_an_estimate_finds_that_the_file_of_the_same_casting_lacks_an_analysis(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str]
) -> None:
    before = bench.project.read_bytes()
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    bench.project.write_bytes(before)  # another program has put the older state back

    _estimate(qapp, dialog)

    assert not window.maybe_save_changes(lambda: None)
    assert "may no longer hold all earlier analyses" in asked[0]


def _lose(bench: Any, lost: str) -> None:
    """Another program replaces, deletes or damages the project file."""
    if lost == "replaced":
        _import_over(bench, "chill.stl")
    elif lost == "damaged":
        bench.project.write_bytes(bench.project.read_bytes()[:200])
    else:
        bench.project.unlink()
        if lost == "folder":
            bench.project.mkdir()


@pytest.mark.parametrize("lost", ["replaced", "deleted", "damaged", "folder"])
def test_nothing_is_asked_once_the_file_is_back(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str], lost: str
) -> None:
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    content = bench.project.read_bytes()
    _lose(bench, lost)
    assert dialog.estimate()
    _end_of_job(qapp, dialog)
    assert not dialog.can_start

    if lost == "folder":
        bench.project.rmdir()
    bench.project.write_bytes(content)
    _estimate(qapp, dialog)

    assert window.maybe_save_changes(lambda: None)
    assert asked == []


@pytest.mark.parametrize("lost", ["damaged", "folder"])
def test_a_run_that_was_refused_needs_a_new_estimate_which_finds_the_repaired_file(
    qapp: QApplication, window: MainWindow, bench: Any, asked: list[str], lost: str
) -> None:
    """A run reports nothing about the project, so it must not follow without an estimate."""
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    dialog._results = bench.results
    _estimate(qapp, dialog)
    content = bench.project.read_bytes()
    _lose(bench, lost)
    assert dialog.start()
    _end_of_job(qapp, dialog)
    assert not dialog.can_start

    if lost == "folder":
        bench.project.rmdir()
    bench.project.write_bytes(content)
    _estimate(qapp, dialog)

    assert dialog.can_start
    assert window.maybe_save_changes(lambda: None)
    assert asked == []


def test_the_refusal_follows_the_language(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    _analyze(qapp, window)
    dialog.set_inputs(bench.inputs)
    _import_over(bench, "chill.stl")
    assert dialog.estimate()
    _end_of_job(qapp, dialog)

    window.set_language("pl")
    qapp.processEvents()
    text = dialog.message_label.text()
    window.set_language("en")  # the language is that of the whole test process

    assert "inny model odlewu" in text
    assert "(Plik > Zapisz jako)" in text


@pytest.mark.parametrize("lost", ["replaced", "deleted", "damaged", "folder"])
def test_the_refusal_goes_when_the_main_window_has_used_the_file_again(
    qapp: QApplication, window: MainWindow, bench: Any, lost: str
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    content = bench.project.read_bytes()
    _lose(bench, lost)
    assert dialog.estimate()
    text = _end_of_job(qapp, dialog)
    texts = {
        "replaced": _REFUSED,
        "deleted": "was not found",
        "damaged": "is damaged",
        "folder": "is a folder",
    }
    assert texts[lost] in text

    if lost == "folder":
        bench.project.rmdir()
    bench.project.write_bytes(content)
    _analyze(qapp, window)

    assert dialog.message_label.text() == "Estimate the run first. Nothing is simulated yet."


# -- a foundry profile that was changed while the program runs ------------------------------------


def _write_revision_2(profile: Path) -> None:
    """Make revision 2 of the FICTITIOUS profile, with twice the latent heat."""
    for name, old, new in (
        ("profile.toml", "revision = 1\nstatus", "revision = 2\nstatus"),
        (f"materials/{helpers.fake.ALLOY}.toml", "value = 50000.0", "value = 100000.0"),
    ):
        path = profile / name
        text = path.read_text("utf-8")
        assert text.count(old) == 1
        path.write_text(text.replace(old, new), "utf-8")


def _status(window: MainWindow) -> str:
    """The whole text about the foundry profile in the status bar."""
    return window.profile_label.accessibleDescription()


def _estimate_warnings(dialog: SolidificationDialog) -> str:
    """The warnings of the shown estimate; one names the revision of the draft profile."""
    assert dialog._preview is not None
    return "\n".join(warning.message for warning in dialog._preview.estimate.warnings)


def _gating_profile(window: MainWindow) -> object:
    return window.gating_input_panel._profile_picker._profile


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """One entry for each time that the main window reads the profile."""
    from mrfoundry.app import main_window_profile
    from mrfoundry.app.profile_setting import check_profile_setting

    made: list[object] = []

    def counted(*args: Any, **kwargs: Any) -> Any:
        made.append(None)
        return check_profile_setting(*args, **kwargs)

    monkeypatch.setattr(main_window_profile, "check_profile_setting", counted)
    return made


def test_after_an_estimate_the_main_window_has_the_same_revision(
    qapp: QApplication, window: MainWindow, bench: Any, checks: list[object]
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    assert checks == []  # nothing was changed, so the folder is not read again
    assert "(r1)" in _status(window)
    _write_revision_2(bench.profile)

    _estimate(qapp, dialog)

    assert len(checks) == 1
    assert "'fictitious_solidification' r2" in _estimate_warnings(dialog)
    assert "(r2)" in _status(window)
    check = window._profile_check
    assert check is not None
    assert check.profile is not None
    assert _gating_profile(window) is check.profile
    assert dialog.can_start  # the estimate stays


def test_after_an_estimate_a_value_changed_without_a_new_revision_is_offered(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    values = bench.profile / "process" / "loss_coefficient.toml"
    values.parent.mkdir()
    text = """# FICTITIOUS
[[parameters]]
id = "loss_coefficient"
entry_id = "loss_coefficient_steel"
value = 0.111
unit = "1"
valid_range = { min = 0.1, max = 0.2, unit = "1" }
applies_to = { alloy_family = "cast_steel" }
description = "FICTITIOUS loss coefficient of a test."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test value."
"""
    values.write_text(text, "utf-8")
    window.check_profile()

    def offered() -> list[float]:
        candidates = window.gating_input_panel.loss_offer.offer.candidates
        values = [candidate.value for candidate in candidates]
        return [value.value for value in values if isinstance(value, LossCoefficientInput)]

    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    assert offered() == [0.111]
    manifest = (bench.profile / "profile.toml").read_bytes()
    values.write_text(text.replace("0.111", "0.177"), "utf-8")

    _estimate(qapp, dialog)

    assert (bench.profile / "profile.toml").read_bytes() == manifest  # only the hash tells
    assert offered() == [0.177]


def test_after_an_estimate_a_released_draft_is_not_shown_as_a_draft(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    from mrfoundry.core.profile import profile_content_hash

    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    manifest = bench.profile / "profile.toml"
    draft = manifest.read_text("utf-8")
    content = profile_content_hash(bench.profile)
    released = f'status = "released"\ncontent_hash = "{content}"'
    released_text = draft.replace('status = "draft"', released)
    manifest.write_text(f'{released_text}content_hash = "{content}"\n', "utf-8")  # the changelog
    assert profile_content_hash(bench.profile) == content  # the hash alone does not tell

    _estimate(qapp, dialog)
    assert "draft" not in _estimate_warnings(dialog)
    assert "DRAFT" not in _status(window)
    assert "(r1)" in _status(window)

    manifest.write_text(draft, "utf-8")
    _estimate(qapp, dialog)
    assert "draft" in _estimate_warnings(dialog)
    assert "DRAFT" in _status(window)


def test_a_run_refused_for_a_changed_profile_updates_the_main_window(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    _write_revision_2(bench.profile)
    dialog._results = bench.results

    assert dialog.start()

    assert "was changed after the estimate" in _end_of_job(qapp, dialog)
    assert "(r2)" in _status(window)


@pytest.mark.parametrize("lost", ["renamed", "damaged"])
def test_a_profile_that_an_estimate_cannot_load_is_shown_as_that(
    qapp: QApplication, window: MainWindow, bench: Any, lost: str
) -> None:
    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    away = bench.folder / "away"
    manifest = bench.profile / "profile.toml"
    content = manifest.read_bytes()
    if lost == "renamed":
        bench.profile.rename(away)
    else:
        manifest.write_text("damaged", "utf-8")

    assert dialog.estimate()
    assert "The foundry profile cannot be used" in _end_of_job(qapp, dialog)

    assert ("not found" if lost == "renamed" else "cannot be loaded") in _status(window)
    assert _gating_profile(window) is None

    if lost == "renamed":
        away.rename(bench.profile)
    else:
        manifest.write_bytes(content)
    _estimate(qapp, dialog)
    assert "(r1)" in _status(window)


def test_a_profile_of_the_simulation_window_alone_changes_nothing_in_the_main_window(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    checks: list[object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    other = shutil.copytree(bench.profile, bench.folder / "other")
    _write_revision_2(other)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(other))
    dialog.choose_profile()
    before = _status(window)

    _estimate(qapp, dialog)
    assert "'fictitious_solidification' r2" in _estimate_warnings(dialog)
    shutil.rmtree(other)
    assert dialog.estimate()
    assert "The foundry profile cannot be used" in _end_of_job(qapp, dialog)

    assert checks == []
    assert _status(window) == before


def test_the_check_for_the_gating_inputs_keeps_the_sheet_of_a_simulation(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    from mrfoundry.app.profile_setting import save_profile_dir

    dialog = _open(qapp, window, bench)
    dialog.set_inputs(bench.inputs)
    _estimate(qapp, dialog)
    _run(qapp, dialog, bench.results)
    outcome = dialog._outcome
    assert outcome is not None
    _write_revision_2(bench.profile)

    window.gating_inputs_action.trigger()

    assert "(r2)" in _status(window)
    assert dialog._outcome is outcome

    # Another copy of the program has stored another profile: this window is not told.
    other = shutil.copytree(bench.profile, bench.folder / "other")
    save_profile_dir(window._settings, other)
    window.gating_inputs_action.trigger()
    assert str(other) in _status(window)
    assert dialog._outcome is outcome
