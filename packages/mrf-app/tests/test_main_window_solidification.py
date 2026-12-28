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

import pytest

from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN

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

    dialog.cancel()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)

    assert not window.is_busy
    assert window.analyze_action.isEnabled()
    assert dialog.can_estimate
    assert "calculating" not in window.statusBar().currentMessage()


def test_the_main_window_does_not_close_during_a_simulation(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open(qapp, window, bench)
    _hold(qapp, dialog, bench, monkeypatch)

    assert not window.close()
    assert window.isVisible()
    assert "simulation is running" in window.statusBar().currentMessage()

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
    save()  # a file written by another version could change here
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
