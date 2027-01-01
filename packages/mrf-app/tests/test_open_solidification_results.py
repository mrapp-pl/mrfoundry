"""Results files from the Analysis menu, to play one or compare two, and one job at a time.

Every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import shutil
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import cli, solidification_comparison, solidification_series
from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.workflow import STAGE_MATERIAL_DOMAIN

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.app.solidification_results_window import SolidificationResultsWindow

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")

_HOLD_S = 60.0
_WAIT = "Please wait until the current operation has finished."


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The bench with a results file that ``mrf solidify`` wrote."""
    bench = helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()
    args = ("solidify", bench.project, "--inputs", bench.inputs, "--profile", bench.profile)
    assert cli.main([str(arg) for arg in (*args, "-o", bench.results, "--yes")]) == cli.EXIT_OK
    return bench


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def release() -> Iterator[threading.Event]:
    """Ends the reading that :func:`_hold_reading` holds."""
    event = threading.Event()
    yield event
    event.set()


@pytest.fixture
def window(
    qapp: QApplication,
    tmp_path: Path,
    release: threading.Event,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    yield created
    release.set()
    helpers.wait_until(qapp, lambda: not created.is_busy)
    created._modified = False
    dispose_window(qapp, created)


def _answer(monkeypatch: pytest.MonkeyPatch, path: Path | None) -> list[str]:
    """Let every open-file dialog answer ``path``; returns the folders they started in."""
    from PySide6.QtWidgets import QFileDialog

    folders: list[str] = []

    def ask(_parent: object, _title: str, folder: str, _filter: str) -> tuple[str, str]:
        folders.append(folder)
        return ("" if path is None else str(path), "")

    monkeypatch.setattr(QFileDialog, "getOpenFileName", ask)
    return folders


def _hold_reading(monkeypatch: pytest.MonkeyPatch, release: threading.Event) -> None:
    """Let a results file be read only after ``release``."""
    load = solidification_series.load_playback

    def held(path: Path) -> object:
        assert release.wait(_HOLD_S)
        return load(path)

    monkeypatch.setattr("mrfoundry.app.solidification_results_window.load_playback", held)


def _open(
    qapp: QApplication, window: MainWindow, monkeypatch: pytest.MonkeyPatch, path: Path
) -> SolidificationResultsWindow:
    """Open ``path`` with the menu entry and wait until it has been read."""
    _answer(monkeypatch, path)
    window.open_solidification_results_action.trigger()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    player: SolidificationResultsWindow = window._solidification.results[-1]
    return player


def test_the_entry_plays_a_file_without_a_project(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert window._project_path is None
    assert window.open_solidification_results_action.isEnabled()
    folders = _answer(monkeypatch, bench.results)

    window.open_solidification_results_action.trigger()

    (player,) = window._solidification.results
    assert player.isVisible()
    assert player.isWindow()
    helpers.wait_until(qapp, lambda: not player.is_busy)
    assert player.path == bench.results
    assert player.player is not None
    assert folders == [""]

    # Each file gets a window of its own, and the dialog starts where the newest one was.
    other = bench.folder / "other"
    other.mkdir()
    folders = _answer(monkeypatch, Path(shutil.copy(bench.results, other)))
    window.open_solidification_results_action.trigger()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    window.open_solidification_results_action.trigger()
    assert len(window._solidification.results) == 3
    assert folders == [str(bench.folder), str(other)]


def test_the_file_dialog_starts_at_the_project(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert window.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    folders = _answer(monkeypatch, None)

    window.open_solidification_results_action.trigger()

    assert folders == [str(bench.folder)]


def test_a_canceled_file_dialog_changes_nothing(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = _answer(monkeypatch, None)
    status = window.statusBar().currentMessage()

    window.open_solidification_results_action.trigger()

    assert len(folders) == 1
    assert window._solidification.results == []
    assert window.statusBar().currentMessage() == status
    assert not window.is_busy


def test_a_file_that_cannot_be_read_gives_the_message_of_the_results_window(
    qapp: QApplication, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "broken.h5"
    broken.write_bytes(b"not a results file")

    player = _open(qapp, window, monkeypatch, broken)

    assert player.isVisible()
    assert player.path is None
    assert "broken.h5 was not opened. It is damaged" in player.message_label.text()
    assert window.open_solidification_results_action.isEnabled()


def test_reading_a_file_counts_as_a_job(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    release: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert window.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    window.show_solidification_dialog()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog._profile, dialog._profile_chosen = bench.profile, True
    dialog.set_inputs(bench.inputs)
    assert dialog.can_estimate
    _hold_reading(monkeypatch, release)
    _answer(monkeypatch, bench.results)

    window.open_solidification_results_action.trigger()

    assert window.is_busy
    assert not window.open_solidification_results_action.isEnabled()
    assert not window.analyze_action.isEnabled()
    assert not window.start_analysis()
    assert not dialog.can_estimate  # no simulation starts beside it
    assert _WAIT in dialog.message_label.text()
    assert "Reading a results file" in window.statusBar().currentMessage()
    assert not window.close()
    assert window.isVisible()
    assert "then close" in window.statusBar().currentMessage()

    release.set()
    helpers.wait_until(qapp, lambda: not window.is_busy)

    assert window.open_solidification_results_action.isEnabled()
    assert window.analyze_action.isEnabled()
    assert dialog.can_estimate
    assert "Reading" not in window.statusBar().currentMessage()
    assert window.close()


def test_a_file_chosen_in_a_results_window_counts_as_a_job_too(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    release: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app.main_window_solidification import open_results

    first = _open(qapp, window, monkeypatch, bench.results)
    second = _open(qapp, window, monkeypatch, bench.results)
    _hold_reading(monkeypatch, release)

    first.open_button.click()

    assert first.is_busy
    assert not window.open_solidification_results_action.isEnabled()
    assert not second.open_button.isEnabled()
    assert second.open_button.toolTip() == _WAIT
    assert open_results(window, bench.results) is None  # no second file is read beside it
    assert window._solidification.results == [first, second]
    window.set_language("pl")
    assert second.open_button.toolTip() == "Poczekaj, aż zakończy się bieżąca operacja."
    window.set_language("en")

    release.set()
    helpers.wait_until(qapp, lambda: not first.is_busy)

    assert window.open_solidification_results_action.isEnabled()
    for player in (first, second):
        assert player.open_button.isEnabled()
        assert player.open_button.toolTip() == ""


def test_no_results_file_is_opened_during_a_job_of_the_main_window(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.main_window_solidification import open_results

    player = _open(qapp, window, monkeypatch, bench.results)

    assert window.open_project(bench.project)  # its worker ends only in the event loop
    assert not window.open_solidification_results_action.isEnabled()
    assert not player.open_button.isEnabled()
    assert open_results(window, bench.results) is None  # as "View results" of the dialog does
    assert window._solidification.results == [player]
    assert window.statusBar().currentMessage() == _WAIT

    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert window.open_solidification_results_action.isEnabled()
    assert player.open_button.isEnabled()


def test_no_results_file_is_opened_during_a_simulation(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import solidification_dialog

    player = _open(qapp, window, monkeypatch, bench.results)
    assert window.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    window.show_solidification_dialog()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog._profile, dialog._profile_chosen = bench.profile, True
    dialog.set_inputs(bench.inputs)
    make = bench.held(solidification_preview_job, STAGE_MATERIAL_DOMAIN)
    monkeypatch.setattr(solidification_dialog, "solidification_preview_job", make)
    assert dialog.estimate()
    try:
        assert not window.open_solidification_results_action.isEnabled()
        assert not player.open_button.isEnabled()
    finally:
        bench.let_go()
        helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert window.open_solidification_results_action.isEnabled()
    assert player.open_button.isEnabled()


def test_view_results_waits_for_a_job_of_the_main_window(
    qapp: QApplication, window: MainWindow, bench: Any
) -> None:
    assert window.open_project(bench.project)
    helpers.wait_until(qapp, lambda: not window.is_busy)
    window.show_solidification_dialog()
    dialog = window._solidification.dialog
    assert dialog is not None
    dialog._written = bench.results  # as after a run
    dialog._update()
    assert dialog.show_results_button.isEnabled()

    assert window.set_mold_top("+z")
    assert window.save_current_project()
    assert not dialog.show_results_button.isEnabled()
    assert _WAIT in dialog.message_label.text()

    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert dialog.show_results_button.isEnabled()


def test_canceling_in_a_results_window_keeps_the_status_message(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    player = _open(qapp, window, monkeypatch, bench.results)
    window.statusBar().showMessage("Project saved")
    _answer(monkeypatch, None)

    player.open_button.click()

    assert window.statusBar().currentMessage() == "Project saved"


def test_the_entry_has_a_free_letter_in_both_languages(window: MainWindow) -> None:
    letters, compare_letters = {}, {}
    for language in ("en", "pl"):
        window.set_language(language)
        texts = [action.text() for action in window.analysis_menu.actions() if action.text()]
        keys = [text[text.index("&") + 1].casefold() for text in texts]
        assert len(set(keys)) == len(texts)
        text = window.open_solidification_results_action.text()
        letters[language] = text[text.index("&") + 1]
        assert window.open_solidification_results_action.statusTip()
        text = window.compare_solidification_results_action.text()
        compare_letters[language] = text[text.index("&") + 1]
        assert window.compare_solidification_results_action.statusTip()
    window.set_language("en")
    assert letters == {"en": "O", "pl": "w"}
    assert compare_letters == {"en": "m", "pl": "r"}


# -- Compare solidification results --------------------------------------------------------


def _hold_comparison(monkeypatch: pytest.MonkeyPatch, release: threading.Event) -> None:
    """Let the comparison read a file only after ``release``."""
    load = solidification_comparison.load_run_record

    def held(path: Path) -> object:
        assert release.wait(_HOLD_S)
        return load(path)

    monkeypatch.setattr("mrfoundry.app.solidification_comparison_window.load_run_record", held)


def test_the_entry_compares_two_files_without_a_project(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert window._project_path is None
    window.compare_solidification_results_action.trigger()
    comparison = window._solidification.comparison
    assert comparison is not None
    assert comparison.isVisible()
    assert comparison.isWindow()

    folders = _answer(monkeypatch, bench.results)
    for button in comparison.open_buttons:
        button.click()
        helpers.wait_until(qapp, lambda: not window.is_busy)
    assert comparison.paths == (bench.results, bench.results)
    assert comparison.comparison is not None
    assert comparison.comparison.inputs == ()
    # The second dialog starts where the first file is.
    assert folders == ["", str(bench.folder)]

    # The same window comes back, with its files.
    comparison.close()
    assert not comparison.isVisible()
    window.compare_solidification_results_action.trigger()
    assert window._solidification.comparison is comparison
    assert comparison.isVisible()
    assert comparison.paths == (bench.results, bench.results)


def test_the_first_dialog_of_the_comparison_starts_at_an_open_result(
    qapp: QApplication, window: MainWindow, bench: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open(qapp, window, monkeypatch, bench.results)
    window.compare_solidification_results_action.trigger()
    comparison = window._solidification.comparison
    assert comparison is not None
    folders = _answer(monkeypatch, None)
    comparison.open_buttons[0].click()
    assert folders == [str(bench.folder)]
    assert not window.is_busy


def test_reading_a_file_for_the_comparison_counts_as_a_job(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    release: threading.Event,
) -> None:
    player = _open(qapp, window, monkeypatch, bench.results)
    window.compare_solidification_results_action.trigger()
    comparison = window._solidification.comparison
    assert comparison is not None
    _hold_comparison(monkeypatch, release)
    _answer(monkeypatch, bench.results)

    comparison.open_buttons[0].click()

    assert window.is_busy
    text = "Reading a results file of a solidification simulation..."
    assert window.statusBar().currentMessage() == text
    assert not window.open_solidification_results_action.isEnabled()
    assert not player.open_button.isEnabled()
    assert [button.isEnabled() for button in comparison.open_buttons] == [False, False]
    # Neither window closes under the thread.
    assert not comparison.close()
    assert not window.close()
    assert window.isVisible()

    release.set()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert comparison.paths == (bench.results, None)
    assert player.open_button.isEnabled()
    assert window.open_solidification_results_action.isEnabled()
    assert [button.isEnabled() for button in comparison.open_buttons] == [True, True]


def test_the_comparison_opens_no_file_during_another_job(
    qapp: QApplication,
    window: MainWindow,
    bench: Any,
    monkeypatch: pytest.MonkeyPatch,
    release: threading.Event,
) -> None:
    window.compare_solidification_results_action.trigger()
    comparison = window._solidification.comparison
    assert comparison is not None
    _hold_reading(monkeypatch, release)
    _answer(monkeypatch, bench.results)
    window.open_solidification_results_action.trigger()

    assert window.is_busy
    # The entry still shows the window, whose buttons wait.
    assert window.compare_solidification_results_action.isEnabled()
    for button in comparison.open_buttons:
        assert not button.isEnabled()
        assert button.toolTip() == _WAIT
    assert not comparison.open_file(0, bench.results)

    release.set()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    assert all(button.isEnabled() for button in comparison.open_buttons)
    assert comparison.open_buttons[0].toolTip() == ""


def test_closing_the_main_window_closes_the_comparison(window: MainWindow) -> None:
    window.compare_solidification_results_action.trigger()
    comparison = window._solidification.comparison
    assert comparison is not None
    assert window.close()
    assert not comparison.isVisible()
