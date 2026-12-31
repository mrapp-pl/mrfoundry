"""Analyze keeps earlier analyses that the project file has lost (issue #2940).

Another program can replace the project file by an older state while the window has it open. The
window still holds the analyses stored since then, so it stores them in the file again after the
new one, or names them when that fails.
"""

import dataclasses
import errno
import json
import re
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import analysis_worker, background_jobs, child_jobs, cli
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.solver_process import JobCrashedError
from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    LoadedProject,
    load_project,
    save_project,
)
from mrfoundry.workflow import load_distance_field, run_distance_analysis

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

_COARSE = AnalysisResolution(spacing_mm=5.0)
_FINE = AnalysisResolution(spacing_mm=4.0)

_PUT_BACK = "Earlier analyses stored in the project file again: {count}."
_TITLE = "Earlier analyses not stored"
_TEXT = (
    "Another program replaced the project file {name}, and these earlier analyses are no longer in "
    "it:\n{analyses}\nThey could not be stored again:\n{reason}\n"
    "Only this window still holds them. To store them, save the project. To go on without them, "
    "open the project again without saving."
)
_LINE = "- {date}, voxel spacing {spacing} mm"
_SETTINGS_TITLE = "Project settings changed"
_SETTINGS_INTRO = "Another program changed the project file box.mrcast while it was open here."
_LOST_TITLE = "Analysis not stored"

_NOT_SHOWN = "Cannot show analysis"
_MAYBE_STORED = "Analysis may not be stored"
_SAVE_KEEPS = (
    " Saving also keeps the earlier analyses listed in this window, should the file no longer "
    "hold them."
)
_UNREAD_TEXTS = {
    _NOT_SHOWN: (
        "The analysis finished and was stored in the project {name}, but the project could not be "
        "read back:\n{reason}\n"
    ),
    _MAYBE_STORED: (
        "The analysis finished, but the program failed while it stored the result in the project "
        "{name}:\n{reason}\n"
    ),
}
_REOPEN = {
    _NOT_SHOWN: "Open the project again to see the result.",
    _MAYBE_STORED: "Open the project again to see whether the result was stored.",
}
_SAVE_AND_REOPEN = {
    _NOT_SHOWN: "Save the project first, then open it again to see the result." + _SAVE_KEEPS,
    _MAYBE_STORED: (
        "Save the project first, then open it again to see whether the result was stored."
        + _SAVE_KEEPS
    ),
}

_SAVE_FAILED = "Cannot save project"
_UNSAVED = "Unsaved changes"
_CHANGES = "The project {name} has unsaved changes. Save them?"
_IN_DOUBT = (
    "The project file {name} may no longer hold all earlier analyses listed in this window. "
    "Save the project to keep them?"
)
_EXPORT_CHANGES = (
    "The project {name} has unsaved changes that the report would not show. "
    "Save them before exporting?"
)
_EXPORT_IN_DOUBT = (
    "The project file {name} may no longer hold all earlier analyses listed in this window. "
    "The report would not show the missing ones. Save the project before exporting?"
)
_NOTE = _SAVE_KEEPS.strip()
_SAVE_AND_EXPORT = "Save and export"
_EXPORT_SAVED = "Export saved version"

_NO_NEW = "No new analysis"
_NO_REPORT = "Cannot export report"
_NOT_MERGED = "Analyses not merged"
_REPORT_NOT_WRITTEN = "The report {name} could not be written:\n{reason}"
_OTHER_MODEL = (
    "The project file now holds another casting model than the one shown, so there is no new "
    "analysis."
)
_FILE_REPLACED = "The project file was replaced by another program."
_DROPS_THEM = "Opening the project again without that drops them."


@pytest.fixture
def project(tmp_path: Path) -> Path:
    stl = tmp_path / "box.stl"
    trimesh.creation.box(extents=(60.0, 40.0, 30.0)).export(stl, file_type="stl")
    path = tmp_path / "box.mrcast"
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(path)]) == cli.EXIT_OK
    return path


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    project: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    assert window.open_project(project)
    _finish_job(window)
    yield window
    window.language_actions["en"].trigger()  # the translator belongs to the application
    window._set_modified(False)  # closing must not ask about analyses left unsaved
    window._file_may_lack_analyses = False
    dispose_window(qapp, window)


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The title and text of every message box, which closes at once."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []

    def close_at_once(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText  # a file name may look like markup
        shown.append((box.windowTitle(), box.text()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", close_at_once)
    return shown


@pytest.fixture(params=["en", "pl"])
def tr(
    request: pytest.FixtureRequest, qapp: "QApplication", window: "MainWindow"
) -> Callable[[str], str]:
    """Switch the window to a language and return its texts (rule 0: no Polish in the tests)."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    if request.param == "en":
        return lambda source: source
    window.language_actions["pl"].trigger()
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))

    def translate(source: str) -> str:
        text = translator.translate("MainWindow", source)
        assert text, f"no Polish translation for {source!r}"
        assert text != source
        return text

    return translate


def _finish_job(window: "MainWindow") -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


def _analyze(window: "MainWindow", resolution: AnalysisResolution) -> None:
    results: list[bool] = []
    window.analysis_finished.connect(results.append)
    assert window.start_analysis(resolution)
    _finish_job(window)
    window.analysis_finished.disconnect(results.append)
    assert results == [True]


def _save(window: "MainWindow") -> None:
    assert window.save_current_project()
    _finish_job(window)


def _write(other: LoadedProject, path: Path) -> None:
    """A program that read the project earlier as ``other`` writes it now."""
    save_project(other.project, path, other.files, provenance=other.provenance)


def _spacings_mm(loaded: LoadedProject) -> list[float]:
    return [round(max(a.spacing_m) * 1000.0, 3) for a in loaded.project.analyses]


def _rows(window: "MainWindow") -> int:
    return window.project_panel.analyses_list.topLevelItemCount()


def _replace_by_another_model(project: Path) -> bytes:
    """Another program writes a project of another casting model; return its bytes."""
    stl = project.with_name("b.stl")
    trimesh.creation.box(extents=(80.0, 50.0, 20.0)).export(stl, file_type="stl")
    command = ["import", str(stl), "--unit", "mm", "-o", str(project), "--force"]
    assert cli.main(command) == cli.EXIT_OK
    return project.read_bytes()


def _start_refused(window: "MainWindow", title: str, report: Path) -> None:
    """Start the job that the replaced file refuses with the dialog ``title``."""
    if title == _NO_NEW:
        assert window.start_analysis(_COARSE)
    else:
        assert window.export_report(report)
    _finish_job(window)


def _replaced_text(tr: Callable[[str], str], title: str, report: Path, *, analyses: bool) -> str:
    """The text of the dialog ``title``, with or without analyses listed in the window."""
    from PySide6.QtCore import QCoreApplication

    keep = (
        " To keep the analyses listed in this window, first save the project under another name "
        "(File > Save as), then {again} again. " + _DROPS_THEM
    )
    if title == _NO_NEW:
        advice = (
            keep.format(again="analyze")
            if analyses
            else (" Reopen the project, then analyze again.")
        )
        return tr(_OTHER_MODEL + advice)
    advice = keep.format(again="export") if analyses else " Reopen it, then export again."
    reason = QCoreApplication.translate("ErrorTexts", _FILE_REPLACED + advice)
    return tr(_REPORT_NOT_WRITTEN).format(name=report.name, reason=reason)


def _fail_to_write(monkeypatch: pytest.MonkeyPatch, project: Path) -> None:
    """Let the second write fail; the job has stored the new analysis before it."""

    def disk_full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(project))

    monkeypatch.setattr(analysis_worker, "save_project", disk_full)


def _analyze_without_reading_back(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, title: str
) -> Exception:
    """Store a new analysis, then fail with the dialog ``title``; return the error."""
    error: Exception
    with monkeypatch.context() as patch:
        if title == _NOT_SHOWN:
            error = PermissionError(errno.EACCES, "in use")

            def in_use(_path: Path) -> None:
                raise error

            patch.setattr(analysis_worker, "load_project", in_use)
        else:
            error = JobCrashedError("the computation stopped unexpectedly", -9)

            def crash_after_the_save(*args: Any, **kwargs: Any) -> None:
                run_distance_analysis(*args, **kwargs)
                raise error

            patch.setattr(child_jobs, "run_distance_analysis", crash_after_the_save)
        results: list[bool] = []
        window.analysis_finished.connect(results.append)
        assert window.start_analysis(_FINE)
        _finish_job(window)
        window.analysis_finished.disconnect(results.append)
    assert results == [False]
    return error


def test_analyze_puts_back_an_analysis_the_replaced_file_has_lost(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    tr: Callable[[str], str],
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    [lost] = load_project(project).project.analyses
    _write(old, project)

    _analyze(window, _FINE)

    stored = load_project(project)
    assert _spacings_mm(stored) == [5.0, 4.0]
    # Both were stored as the first results file; each keeps its own field.
    assert len({record.results_file for record in stored.project.analyses}) == 2
    for record in stored.project.analyses:
        assert load_distance_field(stored, record).grid.spacing_m == record.spacing_m
    back = stored.project.analyses[0]
    assert back.model_copy(update={"results_file": lost.results_file}) == lost
    assert len([step for step in stored.provenance.steps if step.name == "analysis"]) == 2
    assert _rows(window) == 2
    assert window.project_panel.selected_index == 1  # the new one is shown
    assert dialogs == []
    assert not window.is_modified
    status = window.statusBar().currentMessage()
    assert status == f"{window.status_text()} {tr(_PUT_BACK).format(count=1)}"

    # Nothing more to do: neither a save nor another analysis adds it a second time.
    _save(window)
    _analyze(window, AnalysisResolution(spacing_mm=3.0))
    assert _spacings_mm(load_project(project)) == [5.0, 4.0, 3.0]
    assert window.statusBar().currentMessage() == window.status_text()
    assert dialogs == []


def test_an_analysis_put_back_and_changed_settings_give_one_dialog(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    old = load_project(project)
    assert window.set_mold_top("+z")
    _analyze(window, _COARSE)  # saves the mold top first
    _write(old, project)

    _analyze(window, _FINE)

    stored = load_project(project)
    assert _spacings_mm(stored) == [5.0, 4.0]
    # The settings stay those of the file, as before.
    assert stored.project.casting_model is not None
    assert stored.project.casting_model.mold_orientation is None
    assert window.mold_orientation is None
    [(title, text)] = dialogs
    assert title == _SETTINGS_TITLE
    assert text.startswith(_SETTINGS_INTRO)
    assert _PUT_BACK.format(count=1) in window.statusBar().currentMessage()


def test_an_analysis_stored_under_another_results_file_is_not_lost(
    window: "MainWindow", project: Path, dialogs: list[tuple[str, str]]
) -> None:
    _analyze(window, _COARSE)
    held = load_project(project)
    [record] = held.project.analyses
    assert record.results_file is not None
    name = "results/distance_field_007.npz"
    files = {**held.files, name: held.files[record.results_file]}
    del files[record.results_file]
    renamed = held.project.model_copy(
        update={"analyses": [record.model_copy(update={"results_file": name})]}
    )
    _write(dataclasses.replace(held, project=renamed, files=files), project)

    _analyze(window, _FINE)

    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert _rows(window) == 2
    assert window.statusBar().currentMessage() == window.status_text()
    assert dialogs == []


def test_analyses_that_cannot_be_put_back_are_named_and_kept_for_the_next_save(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
) -> None:
    from mrfoundry.app.error_texts import describe_error
    from mrfoundry.app.project_panel import DATE_FORMAT, format_analysis_time

    old = load_project(project)
    _analyze(window, _COARSE)
    [lost] = load_project(project).project.analyses
    _write(old, project)

    with monkeypatch.context() as patch:
        _fail_to_write(patch, project)
        _analyze(window, _FINE)

    date = format_analysis_time(lost.created_at, DATE_FORMAT)
    reason = describe_error(OSError(errno.ENOSPC, "No space left on device", str(project)))
    text = tr(_TEXT).format(
        name=project.name, analyses=tr(_LINE).format(date=date, spacing="5"), reason=reason
    )
    assert dialogs == [(tr(_TITLE), text)]
    # The new analysis is stored; the earlier one is an unsaved change of the window.
    assert _spacings_mm(load_project(project)) == [4.0]
    assert _rows(window) == 2
    assert window.is_modified
    assert tr(_PUT_BACK).format(count=1) not in window.statusBar().currentMessage()

    _save(window)  # the advice of the message works
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert not window.is_modified
    assert len(dialogs) == 1


def test_the_window_can_go_on_without_analyses_that_never_fit(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project too large with them cannot be saved either, so the message says what else to do."""
    from PySide6.QtWidgets import QMessageBox

    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    with monkeypatch.context() as patch:
        _fail_to_write(patch, project)
        _analyze(window, _FINE)
    assert len(dialogs) == 1

    asked: list[str] = []

    def discard(_parent: object, title: str, *_args: object) -> QMessageBox.StandardButton:
        asked.append(title)
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(QMessageBox, "question", discard)
    window.maybe_save_changes(lambda: window.open_project(project))
    _finish_job(window)
    assert asked == ["Unsaved changes"]
    assert not window.is_modified
    assert _rows(window) == 1
    _analyze(window, AnalysisResolution(spacing_mm=3.0))
    assert _spacings_mm(load_project(project)) == [4.0, 3.0]


def test_one_dialog_names_everything_that_is_lost(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The new analysis, an earlier one and a setting; the second write fails too."""
    old = load_project(project)
    assert window.set_mold_top("+z")
    _analyze(window, _COARSE)

    def read_back(path: Path) -> LoadedProject:
        _write(old, path)
        return load_project(path)

    monkeypatch.setattr(analysis_worker, "load_project", read_back)
    _fail_to_write(monkeypatch, project)
    _analyze(window, _FINE)

    [(title, text)] = dialogs
    assert title == _LOST_TITLE
    new, earlier, settings, not_restored = (
        text.index("The analysis shown is not stored in the project."),
        text.index("these earlier analyses are no longer in it:"),
        text.index(_SETTINGS_INTRO),
        text.index("Running the analysis again does not restore the earlier settings."),
    )
    assert new < earlier < settings < not_restored


def test_the_new_analysis_is_in_the_file_before_the_second_write(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The versions the new analysis recorded also win over the older ones of the window."""
    assert cli.main(["analyze", str(project), "--spacing-mm", "5"]) == cli.EXIT_OK
    held = load_project(project)
    versions = dict.fromkeys(held.provenance.tool_versions, "0.0.1")
    held = dataclasses.replace(
        held, provenance=held.provenance.model_copy(update={"tool_versions": versions})
    )
    empty = held.project.model_copy(update={"analyses": []})
    _write(dataclasses.replace(held, project=empty), project)
    before: list[LoadedProject] = []

    def write(*args: Any, **kwargs: Any) -> None:
        before.append(load_project(project))
        save_project(*args, **kwargs)

    monkeypatch.setattr(analysis_worker, "save_project", write)
    result = analysis_worker.analyze_project(
        project, held, build_reader_registry, _FINE, lambda _stage: None
    )

    [with_the_new_one] = before
    assert _spacings_mm(with_the_new_one) == [4.0]
    assert len(result.put_back) == 1
    assert result.put_back_error is None
    assert result.flat_walls is not None
    stored = load_project(project)
    assert _spacings_mm(stored) == [5.0, 4.0]
    assert stored.provenance.tool_versions == with_the_new_one.provenance.tool_versions
    assert stored.provenance.tool_versions != versions


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_the_advice_after_an_unread_result_keeps_the_earlier_analyses(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    title: str,
) -> None:
    """Issue #2956: opening the project again without saving could drop them."""
    from mrfoundry.app.error_texts import describe_error

    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)

    error = _analyze_without_reading_back(window, monkeypatch, title)

    text = tr(_UNREAD_TEXTS[title] + _SAVE_AND_REOPEN[title])
    assert dialogs == [(tr(title), text.format(name=project.name, reason=describe_error(error)))]
    assert _spacings_mm(load_project(project)) == [4.0]  # only the window holds the earlier one

    _save(window)
    window.maybe_save_changes(lambda: window.open_project(project))
    _finish_job(window)
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert _rows(window) == 2
    assert len(dialogs) == 1


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_without_earlier_analyses_the_advice_is_only_to_open_the_project_again(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    title: str,
) -> None:
    from mrfoundry.app.error_texts import describe_error

    error = _analyze_without_reading_back(window, monkeypatch, title)

    text = tr(_UNREAD_TEXTS[title] + _REOPEN[title])
    assert dialogs == [(tr(title), text.format(name=project.name, reason=describe_error(error)))]
    window.maybe_save_changes(lambda: window.open_project(project))
    _finish_job(window)
    assert _rows(window) == 1


def _save_fails(window: "MainWindow", monkeypatch: pytest.MonkeyPatch) -> None:
    """File > Save while another program has the project file in use."""

    def in_use(_path: Path) -> None:
        raise PermissionError(errno.EACCES, "in use")

    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "load_project", in_use)
        _save(window)


@pytest.fixture
def questions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The title of every question, which is answered with Cancel."""
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def cancel(_parent: object, title: str, *_args: object) -> QMessageBox.StandardButton:
        asked.append(title)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    return asked


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_after_a_failed_save_the_window_asks_before_it_drops_the_earlier_analyses(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    """Issue #3073: what kept the window from reading the file makes the advised save fail too."""
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    _analyze_without_reading_back(window, monkeypatch, title)
    assert not window.is_modified  # normally the file has them

    _save_fails(window, monkeypatch)

    assert [shown for shown, _text in dialogs] == [title, _SAVE_FAILED]
    assert _spacings_mm(load_project(project)) == [4.0]  # only the window holds the earlier one
    assert window.is_modified

    # Open, New project and closing the window ask; Cancel keeps the analysis in the window.
    assert not window.open_recent_project(project)
    model = project.with_name("box.stl")
    monkeypatch.setattr(window, "ask_stl_unit", lambda _name: "mm")
    monkeypatch.setattr(window, "ask_project_target", lambda _m: project.with_name("n.mrcast"))
    assert not window.new_project_from_model(model)
    assert not window.close()
    assert questions == [_UNSAVED] * 3
    assert not window.is_busy
    assert _rows(window) == 1

    _save_fails(window, monkeypatch)  # still asks after a second failed save
    assert window.is_modified

    _save(window)
    assert not window.is_modified
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert window.open_recent_project(project)
    _finish_job(window)
    assert questions == [_UNSAVED] * 3  # no question after a save that worked
    assert _rows(window) == 2


def _analyze_with_zones_and_lose_it(window: "MainWindow", project: Path) -> None:
    """Store an analysis, find its hot spots, then let another program restore the older file."""
    old = load_project(project)
    _analyze(window, _COARSE)
    assert window.find_hot_spots()
    _finish_job(window)
    window.feeding_zone_panel.select_zone(1)
    _write(old, project)


def _start_failing_analysis(window: "MainWindow", monkeypatch: pytest.MonkeyPatch) -> bool:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("the calculation failed")

    monkeypatch.setattr(child_jobs, "run_distance_analysis", fail)
    return window.start_analysis(_FINE)


_BETWEEN: dict[str, Callable[["MainWindow", pytest.MonkeyPatch], bool]] = {
    "stored analysis": lambda window, _patch: window.show_stored_analysis(0),
    "hot spots": lambda window, _patch: window.find_hot_spots(),
    "convergence": lambda window, _patch: window.check_hot_spot_convergence(),
    "routes": lambda window, _patch: window.find_feeding_routes(),
    "failed analysis": _start_failing_analysis,
}
"""What the user can do between the dialog and the save; each ends the status bar message."""


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
@pytest.mark.parametrize("between", _BETWEEN)
def test_another_action_before_the_failed_save_does_not_hide_the_earlier_analyses(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
    between: str,
) -> None:
    """Issue #3108: these actions clear or replace the failure that the status bar names."""
    _analyze_with_zones_and_lose_it(window, project)
    _analyze_without_reading_back(window, monkeypatch, title)
    failure = window._analysis_failure
    with monkeypatch.context() as patch:
        assert _BETWEEN[between](window, patch)
        _finish_job(window)
    assert window._analysis_failure is not failure

    _save_fails(window, monkeypatch)

    assert dialogs[-1][0] == _SAVE_FAILED
    assert window.is_modified
    assert not window.open_recent_project(project)
    assert questions == [_UNSAVED]

    _save(window)
    assert not window.is_modified
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_a_failed_save_as_makes_the_earlier_analyses_an_unsaved_change(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    _analyze_without_reading_back(window, monkeypatch, title)
    copy = project.with_name("copy.mrcast")

    def disk_full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(copy))

    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "write_project", disk_full)
        assert window.save_project_as(copy)
        _finish_job(window)

    assert [shown for shown, _text in dialogs] == [title, _SAVE_FAILED]
    assert window.is_modified
    assert not window.open_recent_project(project)
    assert questions == [_UNSAVED]

    assert window.save_project_as(copy)
    _finish_job(window)
    assert not window.is_modified
    assert _spacings_mm(load_project(copy)) == [5.0, 4.0]
    assert window.open_recent_project(project)
    _finish_job(window)
    assert questions == [_UNSAVED]


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_the_window_asks_before_any_save_was_tried(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    """Without the advised save the loss is the same; Save in the question keeps the analyses."""
    from PySide6.QtWidgets import QMessageBox

    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    _analyze_without_reading_back(window, monkeypatch, title)

    assert not window.open_recent_project(project)
    assert not window.close()
    assert questions == [_UNSAVED] * 2
    assert not window.is_modified  # normally the file has them

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)
    assert window.open_recent_project(project)
    _finish_job(window)  # the save
    _finish_job(window)  # the opening
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert _rows(window) == 2
    assert [shown for shown, _text in dialogs] == [title]


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("cleared_by", ["analysis", "discard"])
def test_nothing_is_asked_once_the_project_was_read_again(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    cleared_by: str,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _analyze(window, _COARSE)
    _analyze_without_reading_back(window, monkeypatch, _NOT_SHOWN)
    if cleared_by == "analysis":
        _analyze(window, AnalysisResolution(spacing_mm=3.0))
    else:
        with monkeypatch.context() as patch:
            patch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.Discard)
            assert window.open_recent_project(project)
            _finish_job(window)
    rows = _rows(window)
    assert rows == (3 if cleared_by == "analysis" else 2)

    _save_fails(window, monkeypatch)
    assert not window.is_modified
    assert window.open_recent_project(project)
    _finish_job(window)
    assert questions == []
    assert _rows(window) == rows
    assert [shown for shown, _text in dialogs] == [_NOT_SHOWN, _SAVE_FAILED]


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_after_a_failed_save_without_earlier_analyses_nothing_is_asked(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    _analyze_without_reading_back(window, monkeypatch, title)
    _save_fails(window, monkeypatch)

    assert [shown for shown, _text in dialogs] == [title, _SAVE_FAILED]
    assert not window.is_modified
    assert window.open_recent_project(project)
    _finish_job(window)
    assert questions == []
    assert _rows(window) == 1  # the new analysis, which the window had not read


@pytest.mark.parametrize("replaced", [False, True])
def test_another_failed_save_does_not_make_the_analyses_an_unsaved_change(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    replaced: bool,
) -> None:
    """Without an unread result, also after "No new analysis", a failed save changes nothing."""
    _analyze(window, _COARSE)
    if replaced:
        _replace_by_another_model(project)
        _start_refused(window, _NO_NEW, project.with_name("r.html"))
        _save(window)
    else:
        _save_fails(window, monkeypatch)

    assert [shown for shown, _text in dialogs] == [_NO_NEW] * replaced + [_SAVE_FAILED]
    assert not window.is_modified


@pytest.mark.parametrize("title", [_NO_NEW, _NO_REPORT])
def test_the_advice_after_another_model_replaced_the_file_keeps_the_analyses(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    tr: Callable[[str], str],
    title: str,
) -> None:
    """Issue #3063: opening the project again drops them, and Save is refused."""
    _analyze(window, _COARSE)
    _analyze(window, _FINE)
    other = _replace_by_another_model(project)
    report = project.with_name("r.html")

    _start_refused(window, title, report)

    assert dialogs == [(tr(title), _replaced_text(tr, title, report, analyses=True))]
    assert not report.exists()
    assert _rows(window) == 2
    assert not window.is_modified

    # The advice of the dialog: save under another name, then do the step again.
    kept = project.with_name("kept.mrcast")
    assert window.save_project_as(kept)
    _finish_job(window)
    assert [shown for shown, _text in dialogs[1:]] == [tr(_NOT_MERGED)]
    stored = load_project(kept)
    assert _spacings_mm(stored) == [5.0, 4.0]
    for record in stored.project.analyses:
        assert load_distance_field(stored, record).grid.spacing_m == record.spacing_m
    assert project.read_bytes() == other  # the file of the other program stays as it is

    if title == _NO_NEW:
        _analyze(window, AnalysisResolution(spacing_mm=3.0))
        assert _spacings_mm(load_project(kept)) == [5.0, 4.0, 3.0]
    else:
        _start_refused(window, title, report)  # not refused any more
        assert report.exists()
    assert len(dialogs) == 2


@pytest.mark.parametrize("title", [_NO_NEW, _NO_REPORT])
def test_without_analyses_the_replaced_file_is_only_to_be_opened_again(
    window: "MainWindow",
    project: Path,
    dialogs: list[tuple[str, str]],
    tr: Callable[[str], str],
    title: str,
) -> None:
    _replace_by_another_model(project)
    report = project.with_name("r.html")

    _start_refused(window, title, report)

    assert dialogs == [(tr(title), _replaced_text(tr, title, report, analyses=False))]


def _lose_one_of_two_analyses(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, title: str
) -> None:
    """The file loses the second analysis, then a third one runs that is not read back.

    The file still holds the first one, which the window shows, so no other dialog of the export
    has anything to say.
    """
    _analyze(window, _COARSE)
    old = load_project(project)
    _analyze(window, AnalysisResolution(spacing_mm=3.0))
    assert window.show_stored_analysis(0)
    _finish_job(window)
    _write(old, project)
    _analyze_without_reading_back(window, monkeypatch, title)
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert _rows(window) == 2
    assert not window.is_modified


def _export_with_answer(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> tuple[bool, list[tuple[str, str, list[str]]], Path]:
    """Use File > Export report and click ``answer`` (``None``: Esc) in every message box.

    Return whether a job started, the title, text and buttons of each box, and the report file.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    assert window.project_path is not None
    report = window.project_path.with_name("report.html")
    boxes: list[tuple[str, str, list[str]]] = []

    def click(box: QMessageBox) -> int:
        assert box.textFormat() == Qt.TextFormat.PlainText  # a file name may look like markup
        buttons = {button.text().replace("&", ""): button for button in box.buttons()}
        boxes.append((box.windowTitle(), box.text(), list(buttons)))
        button = box.escapeButton() if answer is None else buttons.get(answer)
        if button is not None:
            button.click()
        return 0

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "exec", click)
        patch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(report), ""))
        started = window.export_report_dialog()
        _finish_job(window)  # the save, or the export
        _finish_job(window)  # the export after the save
    return started, boxes, report


def _spacings_in_report_mm(report: Path) -> list[float]:
    """The voxel spacing of every analysis in the HTML ``report``."""
    html = report.read_text(encoding="utf-8")
    rows = re.findall(r"Voxel spacing \(x, y, z\)</th><td><span[^>]*>([\d.]+) mm", html)
    return [float(spacing) for spacing in rows]


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
@pytest.mark.parametrize("changed", [False, True])
def test_the_export_asks_one_question_when_the_file_may_lack_analyses(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    title: str,
    changed: bool,
) -> None:
    """Issue #3134: the report is made from the file, so it could lack an analysis silently."""
    _lose_one_of_two_analyses(window, project, monkeypatch, title)
    if changed:
        assert window.set_mold_top("+z")

    started, boxes, report = _export_with_answer(window, monkeypatch, None)

    assert not started
    assert not report.exists()
    assert window.is_modified is changed
    text = f"{tr(_EXPORT_CHANGES)}\n\n{tr(_NOTE)}" if changed else tr(_EXPORT_IN_DOUBT)
    [(box_title, box_text, buttons)] = boxes
    assert (box_title, box_text) == (tr(_UNSAVED), text.format(name=project.name))
    assert len(buttons) == 3
    assert {tr(_SAVE_AND_EXPORT), tr(_EXPORT_SAVED)} < set(buttons)


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize("changed", [False, True])
def test_after_a_failed_save_the_questions_still_say_what_is_in_doubt(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    """A failed save marks the project as modified, also when the user changed nothing."""
    from PySide6.QtWidgets import QMessageBox

    _lose_one_of_two_analyses(window, project, monkeypatch, _NOT_SHOWN)
    if changed:
        assert window.set_mold_top("+z")
    _save_fails(window, monkeypatch)
    assert window.is_modified

    _started, boxes, _report = _export_with_answer(window, monkeypatch, None)
    asked: list[str] = []

    def cancel(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    assert not window.maybe_save_changes(lambda: None)

    texts = [f"{_EXPORT_CHANGES}\n\n{_NOTE}", f"{_CHANGES}\n\n{_NOTE}"]
    if not changed:
        texts = [_EXPORT_IN_DOUBT, _IN_DOUBT]
    assert [text for _title, text, _buttons in boxes] + asked == [
        text.format(name=project.name) for text in texts
    ]


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_saving_before_the_export_gives_a_report_with_all_analyses(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    title: str,
    changed: bool,
) -> None:
    _lose_one_of_two_analyses(window, project, monkeypatch, title)
    if changed:
        assert window.set_mold_top("+z")

    started, boxes, report = _export_with_answer(window, monkeypatch, tr(_SAVE_AND_EXPORT))

    assert started
    assert [box_title for box_title, _text, _buttons in boxes] == [tr(_UNSAVED)]
    assert sorted(_spacings_in_report_mm(report)) == [3.0, 4.0, 5.0]
    assert sorted(_spacings_mm(load_project(project))) == [3.0, 4.0, 5.0]
    assert _rows(window) == 3

    # The save has settled it: the next export does not ask.
    started, boxes, _report = _export_with_answer(window, monkeypatch, None)
    assert started
    assert boxes == []


@pytest.mark.usefixtures("dialogs")
def test_exporting_the_saved_version_leaves_the_analyses_in_doubt(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lose_one_of_two_analyses(window, project, monkeypatch, _NOT_SHOWN)

    for _export in range(2):  # nothing was saved, so the second export asks again
        started, boxes, report = _export_with_answer(window, monkeypatch, _EXPORT_SAVED)
        assert started
        assert [text for _title, text, _buttons in boxes] == [
            _EXPORT_IN_DOUBT.format(name=project.name)
        ]
        assert _spacings_in_report_mm(report) == [5.0, 4.0]
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]


@pytest.mark.usefixtures("dialogs")
@pytest.mark.parametrize(("in_doubt", "changed"), [(True, False), (False, True), (True, True)])
def test_the_question_before_the_project_is_dropped_says_what_is_in_doubt(
    window: "MainWindow",
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    in_doubt: bool,
    changed: bool,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    asked: list[tuple[str, str]] = []

    def cancel(_parent: object, title: str, text: str, *_args: object) -> object:
        asked.append((title, text))
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    if in_doubt:
        _lose_one_of_two_analyses(window, project, monkeypatch, _NOT_SHOWN)
    if changed:
        assert window.set_mold_top("+z")

    assert not window.maybe_save_changes(lambda: None)

    text = tr(_CHANGES) if changed else tr(_IN_DOUBT)
    if in_doubt and changed:
        text += f"\n\n{tr(_NOTE)}"
    assert asked == [(tr(_UNSAVED), text.format(name=project.name))]


_OTHER_MODEL_QUESTION = (
    "The project file {name} now holds another casting model, so only this window still holds the "
    "analyses it lists. Save the project under another name to keep them?"
)
_OTHER_MODEL_CHANGES = (
    "The project {name} has unsaved changes, and its file now holds another casting model. Save "
    "the project under another name to keep the changes?"
)
_SAVE_AS = "Save &as..."
_DIFFERS = "Report differs from the window"
_LACKS_OTHERS = (
    "The report does not contain these analyses, which are listed in the window but not shown, "
    "because they are no longer in the file:\n{analyses}\nTo get them into the report, use File > "
    "Save, which stores them again, and then export the report again."
)
_LACKS_SHOWN = "The report does not contain the analysis shown in the window"

_ANALYZE, _REPORT, _PDF, _STEP, _FILE_SAVE = "analyze", "report", "pdf", "step", "save"


class _Boxes:
    """Answers every message box with the button ``answer`` and records its title and text."""

    def __init__(self) -> None:
        self.answer = "Cancel"
        self.shown: list[tuple[str, str]] = []
        self.buttons: list[str] = []

    @property
    def titles(self) -> list[str]:
        return [title for title, _text in self.shown]


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> _Boxes:
    from PySide6.QtWidgets import QMessageBox

    boxes = _Boxes()

    def click(box: QMessageBox) -> int:
        boxes.shown.append((box.windowTitle(), box.text()))
        buttons = {button.text().replace("&", ""): button for button in box.buttons()}
        boxes.buttons = list(buttons)
        if boxes.answer in buttons:
            buttons[boxes.answer].click()
        elif box.escapeButton() is not None:
            box.escapeButton().click()
        return 0

    def question(_parent: object, title: str, text: str, *_args: object) -> object:
        boxes.shown.append((title, text))
        return QMessageBox.StandardButton[boxes.answer]

    monkeypatch.setattr(QMessageBox, "exec", click)

    def warning(_parent: object, title: str, text: str, *_args: object) -> object:
        boxes.shown.append((title, text))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    return boxes


def _use_the_file(window: "MainWindow", monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    """Do ``action``, which reads or writes the project file, and wait for its end."""
    path = window.project_path
    assert path is not None
    if action == _ANALYZE:
        assert window.start_analysis(_FINE)
    elif action == _FILE_SAVE:
        assert window.save_current_project()
    elif action == _STEP:
        with monkeypatch.context() as patch:
            patch.setattr(type(window), "has_step_solid", True)  # the box is an STL model
            assert window.export_step(path.with_name("solid.step"))
    else:
        assert window.export_report(path.with_name("r.pdf" if action == _PDF else "r.html"))
    _finish_job(window)


def _choose_file(monkeypatch: pytest.MonkeyPatch, *names: Path | str) -> None:
    """The files that the next file dialogs return; an empty name is a canceled dialog."""
    from PySide6.QtWidgets import QFileDialog

    left = [str(name) for name in names]
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (left.pop(0), ""))


def _leave(window: "MainWindow", monkeypatch: pytest.MonkeyPatch, way: str) -> bool:
    """Drop the open project in one of the ways the window has; return whether that went on."""
    path = window.project_path
    assert path is not None
    if way == "close":
        return window.close()
    if way == "open project":
        return window.open_recent_project(path)
    monkeypatch.setattr(window, "ask_stl_unit", lambda _name: "mm")
    monkeypatch.setattr(window, "ask_project_target", lambda _model: path.with_name("n.mrcast"))
    return window.new_project_from_model(path.with_name("box.stl"))


@pytest.mark.parametrize("action", [_ANALYZE, _REPORT, _PDF, _STEP, _FILE_SAVE])
def test_the_window_asks_once_it_has_found_another_casting_model(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    action: str,
) -> None:
    """Issue #3196: the window knew that only it held the analyses, and dropped them silently."""
    _analyze(window, _COARSE)
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, action)
    boxes.shown.clear()

    for way in ("close", "open project", "new project"):
        assert not _leave(window, monkeypatch, way)

    question = (tr(_UNSAVED), tr(_OTHER_MODEL_QUESTION).format(name=project.name))
    assert boxes.shown == [question] * 3
    assert tr(_SAVE_AS).replace("&", "") in boxes.buttons
    assert not window.is_busy
    assert _rows(window) == 1


@pytest.mark.parametrize("action", [_ANALYZE, _REPORT])
def test_the_window_asks_once_it_has_found_that_the_file_is_gone(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    _analyze(window, _COARSE)
    project.unlink()
    _use_the_file(window, monkeypatch, action)
    boxes.shown.clear()

    assert not _leave(window, monkeypatch, "close")
    assert not _leave(window, monkeypatch, "new project")
    assert boxes.shown == [(_UNSAVED, _IN_DOUBT.format(name=project.name))] * 2

    boxes.answer = "Save"
    assert _leave(window, monkeypatch, "new project")
    _finish_job(window)  # the save
    _finish_job(window)  # the new project
    assert _spacings_mm(load_project(project)) == [5.0]
    assert _rows(window) == 0


def test_a_missing_report_folder_says_nothing_about_the_project_file(
    window: "MainWindow", project: Path, boxes: _Boxes
) -> None:
    _analyze(window, _COARSE)
    assert window.export_report(project.parent / "missing" / "r.html")
    _finish_job(window)
    assert boxes.titles == [_NO_REPORT]
    assert not window._could_lose_changes


@pytest.mark.parametrize("name", [_REPORT, _PDF])
@pytest.mark.parametrize("shown_is_missing", [True, False])
def test_the_window_asks_once_a_report_lacked_a_listed_analysis(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    name: str,
    shown_is_missing: bool,
) -> None:
    from mrfoundry.app.main_window_analysis import named_analyses

    _analyze(window, _COARSE)
    old = load_project(project)
    _analyze(window, _FINE)
    if not shown_is_missing:
        assert window.show_stored_analysis(0)
        _finish_job(window)
    _write(old, project)

    _use_the_file(window, monkeypatch, name)

    [(title, text)] = boxes.shown
    assert title == tr(_DIFFERS)
    assert window._loaded_project is not None
    lost = window._loaded_project.project.analyses[1:]
    others = tr(_LACKS_OTHERS).format(analyses=named_analyses(window, lost))
    assert (others in text) is not shown_is_missing
    boxes.shown.clear()
    assert not _leave(window, monkeypatch, "close")
    assert not _leave(window, monkeypatch, "open project")
    assert boxes.shown == [(tr(_UNSAVED), tr(_IN_DOUBT).format(name=project.name))] * 2

    _save(window)
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    boxes.shown.clear()
    _use_the_file(window, monkeypatch, name)
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert boxes.shown == []


def test_a_report_without_all_listed_analyses_names_the_shown_one_and_the_others(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    _analyze(window, _FINE)
    _write(old, project)
    _use_the_file(window, monkeypatch, _REPORT)
    [(_title, text)] = boxes.shown
    assert _LACKS_SHOWN in text
    assert "voxel spacing 5 mm" in text
    assert "voxel spacing 4 mm" not in text  # the one shown


@pytest.mark.parametrize("way", ["close", "open project", "new project"])
@pytest.mark.parametrize("changed", [False, True])
def test_save_as_in_the_question_keeps_the_analyses_and_goes_on(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    changed: bool,
) -> None:
    _analyze(window, _COARSE)
    other = _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _REPORT)
    if changed:
        assert window.set_mold_top("+z")
    boxes.shown.clear()
    boxes.answer = "Save as..."
    kept = project.with_name("kept.mrcast")

    _choose_file(monkeypatch, "")  # Save as is canceled: nothing goes on, nothing is dropped
    assert not _leave(window, monkeypatch, way)
    assert not window.is_busy
    assert window.project_path == project
    assert _rows(window) == 1
    text = _OTHER_MODEL_QUESTION
    if changed:
        text = f"{_OTHER_MODEL_CHANGES}\n\n{_NOTE}"
    assert boxes.shown == [(_UNSAVED, text.format(name=project.name))]

    _choose_file(monkeypatch, kept)
    went_on = _leave(window, monkeypatch, way)
    assert went_on is (way != "close")  # the window closes when the save has ended
    _finish_job(window)  # Save as
    _finish_job(window)  # what the user wanted to do
    assert boxes.titles == [_UNSAVED, _UNSAVED, _NOT_MERGED]
    stored = load_project(kept)
    assert _spacings_mm(stored) == [5.0]
    model = stored.project.casting_model
    assert model is not None
    assert (model.mold_orientation is not None) is changed
    assert project.read_bytes() == other
    if way == "close":
        assert window._closed
    else:
        opened = project if way == "open project" else project.with_name("n.mrcast")
        assert window.project_path == opened
        assert _rows(window) == 0


def test_a_failed_save_as_from_the_question_drops_nothing(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _COARSE)
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _ANALYZE)
    boxes.shown.clear()
    boxes.answer = "Save as..."

    # Also when the user chooses the same file, which is not overwritten.
    for target in (project.parent / "missing" / "kept.mrcast", project):
        _choose_file(monkeypatch, target)
        _leave(window, monkeypatch, "open project")
        _finish_job(window)
        assert window.project_path == project
        assert _rows(window) == 1
    assert boxes.titles == [_UNSAVED, _SAVE_FAILED] * 2


def test_discard_drops_the_analyses(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _COARSE)
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _ANALYZE)
    [button] = [name for name in ("Discard", "Don't Save") if name in _buttons_of_question(window)]
    boxes.answer = button
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert _rows(window) == 0
    assert not window._could_lose_changes
    assert not window._file_holds_another_model


def _buttons_of_question(window: "MainWindow") -> list[str]:
    """The buttons of the question of ``window``; the platform names the one that discards."""
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(window)
    button = box.addButton(QMessageBox.StandardButton.Discard)
    name = button.text().replace("&", "")
    box.deleteLater()
    return [name]


@pytest.mark.parametrize("analyses", [True, False])
def test_the_refused_save_names_save_as_when_the_window_lists_analyses(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    analyses: bool,
) -> None:
    from PySide6.QtCore import QCoreApplication

    if analyses:
        _analyze(window, _COARSE)
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _FILE_SAVE)

    source = "The file on disk now holds another casting model, so it was not overwritten."
    if analyses:
        source += (
            " To keep the analyses listed in this window, save the project under another name "
            "(File > Save as)."
        )
    reason = QCoreApplication.translate("ErrorTexts", source)
    [(title, text)] = boxes.shown
    assert title == tr(_SAVE_FAILED)
    assert text.endswith(f"\n{reason}")
    assert window._could_lose_changes is analyses  # without analyses nothing can be lost


@pytest.mark.parametrize("gone", [False, True])
def test_nothing_is_asked_once_the_file_holds_the_analyses_again(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    """The other program puts the file back, and the window reads it for a report."""
    _analyze(window, _COARSE)
    complete = project.read_bytes()
    if gone:
        project.unlink()
    else:
        _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _ANALYZE)
    project.write_bytes(complete)
    _save_fails(window, monkeypatch)
    assert window.is_modified is gone
    assert window._could_lose_changes

    boxes.shown.clear()
    _use_the_file(window, monkeypatch, _REPORT)
    assert not window.is_modified
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert boxes.shown == []
    assert _rows(window) == 1


def test_a_report_does_not_forget_a_changed_setting(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _COARSE)
    complete = project.read_bytes()
    project.unlink()
    _use_the_file(window, monkeypatch, _ANALYZE)
    project.write_bytes(complete)
    assert window.set_mold_top("+z")
    boxes.shown.clear()

    _use_the_file(window, monkeypatch, _REPORT)
    assert window.is_modified
    assert not _leave(window, monkeypatch, "open project")
    assert boxes.shown == [(_UNSAVED, _CHANGES.format(name=project.name))]


def test_the_export_offers_save_as_when_the_file_holds_another_casting_model(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _COARSE)
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _ANALYZE)
    boxes.shown.clear()
    boxes.answer = "Save as..."
    kept, report = project.with_name("kept.mrcast"), project.with_name("report.html")
    _choose_file(monkeypatch, kept, report)

    assert window.export_report_dialog()
    _finish_job(window)  # Save as
    _finish_job(window)  # the export, which asks for its file after the save

    assert boxes.shown[0] == (_UNSAVED, _OTHER_MODEL_QUESTION.format(name=project.name))
    assert boxes.titles == [_UNSAVED, _NOT_MERGED]
    assert _spacings_in_report_mm(report) == [5.0]
    assert window.project_path == kept


def test_a_refused_save_does_not_block_the_next_analysis(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refused save itself finds the other model, with analyses in doubt before it."""
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    _use_the_file(window, monkeypatch, _REPORT)
    _replace_by_another_model(project)

    _use_the_file(window, monkeypatch, _FILE_SAVE)
    assert not window.is_modified
    _use_the_file(window, monkeypatch, _ANALYZE)

    assert boxes.titles == [_DIFFERS, _SAVE_FAILED, _NO_NEW]
    assert not _leave(window, monkeypatch, "close")


def test_a_second_export_names_all_missing_analyses_again(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    _analyze(window, _FINE)
    _write(old, project)
    _use_the_file(window, monkeypatch, _REPORT)
    _use_the_file(window, monkeypatch, _REPORT)
    first, second = boxes.shown
    assert first == second


def test_the_export_does_not_name_analyses_the_user_was_asked_about(
    window: "MainWindow", project: Path, monkeypatch: pytest.MonkeyPatch, boxes: _Boxes
) -> None:
    """After "Earlier analyses not stored" the question names the doubt, so nothing follows it."""
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    with monkeypatch.context() as patch:
        _fail_to_write(patch, project)
        _analyze(window, _FINE)
    assert boxes.titles == [_TITLE]

    started, asked, _report = _export_with_answer(window, monkeypatch, _EXPORT_SAVED)
    assert started
    assert [text for _title, text, _buttons in asked] == [
        _EXPORT_IN_DOUBT.format(name=project.name)
    ]


def _export_no_solid(
    path: Path, _held: LoadedProject, _output: Path, _schema: str, _report_stage: object
) -> LoadedProject:
    """Read the project as ``background_jobs.export_step`` does, but write no STEP file."""
    return load_project(path)


def test_a_step_export_that_worked_has_found_the_right_casting_model(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _analyze(window, _COARSE)
    complete = project.read_bytes()
    _replace_by_another_model(project)
    _use_the_file(window, monkeypatch, _ANALYZE)
    project.write_bytes(complete)
    # The box has no solid: the job is replaced, its handler is the real one.
    monkeypatch.setattr(background_jobs, "export_step", _export_no_solid)
    boxes.shown.clear()
    _use_the_file(window, monkeypatch, _STEP)
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert boxes.shown == []
    assert _rows(window) == 1


def test_the_window_asks_once_a_step_export_has_read_an_older_state(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3282: the export read the file and said nothing about the missing analysis."""
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    monkeypatch.setattr(background_jobs, "export_step", _export_no_solid)
    _use_the_file(window, monkeypatch, _STEP)
    assert boxes.shown == []
    assert "solid.step" in window.statusBar().currentMessage()

    assert not _leave(window, monkeypatch, "open project")
    assert boxes.shown == [(_UNSAVED, _IN_DOUBT.format(name=project.name))]
    boxes.answer = "Save"
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)  # the save
    _finish_job(window)  # the project again
    assert _rows(window) == 1
    assert _spacings_mm(load_project(project)) == [5.0]


_NO_PROJECT_QUESTION = (
    "The project file {name} can no longer be read as a project, so perhaps only this window still "
    "holds the analyses it lists. Save the project under another name to keep them?"
)
_NO_PROJECT_CHANGES = (
    "The project {name} has unsaved changes, and its file can no longer be read as a project. Save "
    "the project under another name to keep the changes?"
)
_REOPEN_IT = "open again"
_DAMAGED, _FOLDER, _NEWER = "damaged", "folder", "newer"


def _spoil(project: Path, how: str) -> None:
    """Another program leaves something under the name of the project that is no project."""
    if how == _DAMAGED:
        project.write_bytes(project.read_bytes()[:200])
    elif how == _NEWER:
        with zipfile.ZipFile(project) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        content = json.loads(entries["project.json"])
        content["schema_version"] = CURRENT_SCHEMA_VERSION + 1
        entries["project.json"] = json.dumps(content).encode()
        with zipfile.ZipFile(project, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
    else:
        project.unlink()
        project.mkdir()


def _find_it(window: "MainWindow", monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    if action != _REOPEN_IT:
        _use_the_file(window, monkeypatch, action)
        return
    assert window.project_path is not None
    assert window.open_project(window.project_path)
    _finish_job(window)


@pytest.mark.parametrize("how", [_DAMAGED, _FOLDER, _NEWER])
@pytest.mark.parametrize("action", [_ANALYZE, _REPORT, _PDF, _STEP, _FILE_SAVE, _REOPEN_IT])
def test_the_window_asks_once_it_has_found_no_readable_project(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    action: str,
) -> None:
    """Issue #3282: the window reported the damaged file, then dropped the analyses silently."""
    _analyze(window, _COARSE)
    _spoil(project, how)
    _find_it(window, monkeypatch, action)
    assert len(boxes.shown) == 1  # why the action failed
    boxes.shown.clear()

    for way in ("close", "open project", "new project"):
        assert not _leave(window, monkeypatch, way)
    assert boxes.shown == [(_UNSAVED, _NO_PROJECT_QUESTION.format(name=project.name))] * 3
    assert "Save as..." in boxes.buttons

    boxes.answer = "Save as..."
    kept = project.with_name("kept.mrcast")
    _choose_file(monkeypatch, kept)
    assert _leave(window, monkeypatch, "new project")
    _finish_job(window)  # Save as
    _finish_job(window)  # the new project
    assert _spacings_mm(load_project(kept)) == [5.0]
    assert _rows(window) == 0
    assert not window._could_lose_changes


_STORED_THEN_SPOILED = (
    "The analysis finished and was stored in the project {name}, but the project could not be read "
    "back:\n{reason}\n"
    "File > Save would be refused now, so save the project under another name (File > Save as). "
    "The new file holds all that this window lists, but not the new analysis: run the analysis "
    "again there."
)


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("how", [_DAMAGED, _FOLDER, _NEWER])
@pytest.mark.parametrize("earlier", [True, False])
def test_the_advice_after_a_result_in_a_spoiled_file_is_save_as(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    how: str,
    earlier: bool,
) -> None:
    """Issue #3295: the dialog advised File > Save, which is refused for such a file."""
    from mrfoundry.app.error_texts import describe_error

    if earlier:
        _analyze(window, _COARSE)
    errors: list[Exception] = []

    def spoil_and_load(path: Path) -> LoadedProject:
        _spoil(path, how)
        try:
            return load_project(path)
        except Exception as error:
            errors.append(error)
            raise

    with monkeypatch.context() as patch:
        patch.setattr(analysis_worker, "load_project", spoil_and_load)
        assert window.start_analysis(_FINE)
        _finish_job(window)
    text = tr(_STORED_THEN_SPOILED).format(name=project.name, reason=describe_error(errors[0]))
    assert boxes.shown == [(tr(_NOT_SHOWN), text)]

    # The advice works.
    kept = project.with_name("kept.mrcast")
    assert window.save_project_as(kept)
    _finish_job(window)
    assert window.project_path == kept
    _analyze(window, _FINE)
    assert _spacings_mm(load_project(kept)) == ([5.0, 4.0] if earlier else [4.0])


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("title", [_NOT_SHOWN, _MAYBE_STORED])
def test_the_advice_forgets_a_damage_that_was_repaired_before_the_analysis(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    from mrfoundry.app.error_texts import describe_error

    _analyze(window, _COARSE)
    complete = project.read_bytes()
    _spoil(project, _DAMAGED)
    _use_the_file(window, monkeypatch, _REPORT)
    project.write_bytes(complete)
    boxes.shown.clear()

    error = _analyze_without_reading_back(window, monkeypatch, title)

    text = _UNREAD_TEXTS[title] + _SAVE_AND_REOPEN[title]
    assert boxes.shown == [(title, text.format(name=project.name, reason=describe_error(error)))]
    boxes.shown.clear()
    assert not _leave(window, monkeypatch, "close")
    assert boxes.shown == [(_UNSAVED, _IN_DOUBT.format(name=project.name))]


@pytest.mark.parametrize("changed", [False, True])
def test_the_questions_say_that_the_file_is_no_readable_project(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    changed: bool,
) -> None:
    _analyze(window, _COARSE)
    _spoil(project, _DAMAGED)
    _use_the_file(window, monkeypatch, _FILE_SAVE)
    assert not window.is_modified  # the next analysis would first try the refused save
    text = tr(_NO_PROJECT_QUESTION)
    if changed:
        assert window.set_mold_top("+z")
        text = f"{tr(_NO_PROJECT_CHANGES)}\n\n{tr(_NOTE)}"
    boxes.shown.clear()

    assert not _leave(window, monkeypatch, "close")
    assert not window.export_report_dialog()
    assert boxes.shown == [(tr(_UNSAVED), text.format(name=project.name))] * 2
    assert tr(_SAVE_AS).replace("&", "") in boxes.buttons
    assert tr(_EXPORT_SAVED) not in boxes.buttons  # that export would be refused


@pytest.mark.parametrize("recent", [False, True])
def test_the_window_asks_after_the_missing_project_was_opened_again(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    recent: bool,
) -> None:
    _analyze(window, _COARSE)
    project.unlink()
    if recent:  # File > Open recent finds the missing file itself
        assert not window.open_recent_project(project)
        assert boxes.titles == ["Project not found"]
    else:
        _find_it(window, monkeypatch, _REOPEN_IT)
    boxes.shown.clear()

    assert not _leave(window, monkeypatch, "close")
    assert boxes.shown == [(_UNSAVED, _IN_DOUBT.format(name=project.name))]
    boxes.answer = "Save"
    assert _leave(window, monkeypatch, "new project")
    _finish_job(window)  # the save
    _finish_job(window)  # the new project
    assert _spacings_mm(load_project(project)) == [5.0]


@pytest.mark.parametrize("how", [_DAMAGED, _FOLDER, "missing"])
def test_a_failed_attempt_to_open_another_project_changes_nothing(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    _analyze(window, _COARSE)
    other = project.with_name("other.mrcast")
    if how != "missing":
        other.write_bytes(project.read_bytes())
        _spoil(other, how)
    assert window.open_project(other)
    _finish_job(window)
    assert len(boxes.shown) == 1
    if how == "missing":
        assert not window.open_recent_project(other)
        del boxes.shown[1:]
    assert not window._could_lose_changes
    assert not window._file_is_no_project
    assert window.project_path == project
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert len(boxes.shown) == 1


@pytest.mark.parametrize("how", [_DAMAGED, _FOLDER])
@pytest.mark.parametrize("action", [_ANALYZE, _FILE_SAVE, _REOPEN_IT])
def test_without_analyses_a_file_that_is_no_project_leads_to_no_question(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    action: str,
) -> None:
    _spoil(project, how)
    _find_it(window, monkeypatch, action)
    boxes.shown.clear()
    assert not window._could_lose_changes
    assert _leave(window, monkeypatch, "new project")
    _finish_job(window)
    assert boxes.shown == []


@pytest.mark.parametrize("action", [_REPORT, _FILE_SAVE, _REOPEN_IT])
def test_nothing_is_asked_once_the_damaged_file_was_put_back_and_read(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    _analyze(window, _COARSE)
    complete = project.read_bytes()
    _spoil(project, _DAMAGED)
    _use_the_file(window, monkeypatch, _ANALYZE)
    project.write_bytes(complete)
    boxes.shown.clear()
    _find_it(window, monkeypatch, action)
    assert _leave(window, monkeypatch, "open project")
    _finish_job(window)
    assert boxes.shown == []
    assert _rows(window) == 1


@pytest.mark.parametrize("action", [_ANALYZE, _REPORT, _FILE_SAVE, _REOPEN_IT])
def test_a_file_that_cannot_be_reached_says_nothing_about_its_content(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    _analyze(window, _COARSE)

    def no_access(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError(errno.EACCES, "Permission denied", str(project))

    with monkeypatch.context() as patch:
        for name in ("load_project", "read_project_once"):
            patch.setattr(background_jobs, name, no_access)
        patch.setattr(child_jobs, "run_distance_analysis", no_access)
        _find_it(window, monkeypatch, action)
    assert len(boxes.shown) == 1
    assert not window._could_lose_changes


def test_a_project_too_large_to_write_says_nothing_about_a_readable_file(
    window: "MainWindow", project: Path
) -> None:
    """The size errors are project file errors too, but here not about what is in the file."""
    from mrfoundry.app.main_window_unsaved import note_file_error
    from mrfoundry.project import ArchiveTooLargeError
    from mrfoundry.workflow import AnalysisTooLargeToStoreError

    _analyze(window, _COARSE)
    size = project.stat().st_size
    note_file_error(window, AnalysisTooLargeToStoreError(3 * 10**9, 2 * 10**9))
    note_file_error(window, ArchiveTooLargeError("too large", size_bytes=9, limit_bytes=10**9))
    assert not window._could_lose_changes
    assert not window._file_is_no_project

    # The same error from reading: the file itself is over the limit.
    note_file_error(window, ArchiveTooLargeError("too large", size_bytes=size, limit_bytes=1))
    assert window._could_lose_changes
    assert window._file_is_no_project


_MENU, _RECENT, _LINK = "open project", "open recent", "link"
_ANOTHER_MODEL, _OLDER_STATE = "another model", "older state"


def _replace(project: Path, how: str, old: LoadedProject) -> None:
    """Another program replaces the project; the window has not found out about it."""
    if how == _ANOTHER_MODEL:
        _replace_by_another_model(project)
    else:
        _write(old, project)


def _open_same_again(window: "MainWindow", monkeypatch: pytest.MonkeyPatch, way: str) -> Path:
    """Open the project of the window again and wait for the job; return the path used."""
    from PySide6.QtWidgets import QFileDialog

    path = window.project_path
    assert path is not None
    if way == _LINK:
        link = path.with_name("link.mrcast")
        if not link.is_symlink():
            try:
                link.symlink_to(path)
            except OSError:
                pytest.skip("the system does not allow symbolic links")
        path = link
    if way == _RECENT:
        assert window.open_recent_project(path)
    else:
        with monkeypatch.context() as patch:
            patch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
            window.open_project_dialog()
    _finish_job(window)
    return path


@pytest.mark.parametrize("way", [_MENU, _RECENT, _LINK])
@pytest.mark.parametrize("how", [_ANOTHER_MODEL, _OLDER_STATE])
def test_opening_the_same_project_again_asks_before_the_analyses_go(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    tr: Callable[[str], str],
    how: str,
    way: str,
) -> None:
    """Issue #3294: the window found out only by opening the file, and dropped them silently."""
    old = load_project(project)
    _analyze(window, _COARSE)
    held = window._loaded_project
    _replace(project, how, old)
    on_disk = project.read_bytes()
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: finished.append((kind, succeeded)))

    _open_same_again(window, monkeypatch, way)

    text = _OTHER_MODEL_QUESTION if how == _ANOTHER_MODEL else _IN_DOUBT
    question = (tr(_UNSAVED), tr(text).format(name=project.name))
    assert boxes.shown == [question]
    # Cancel keeps the project that the window shows, and the window still knows about the file.
    assert finished == [("open_project", False)]
    assert window._loaded_project is held
    assert window.project_path == project
    assert _rows(window) == 1
    assert not window.is_modified
    assert project.read_bytes() == on_disk
    assert not _leave(window, monkeypatch, "close")
    assert boxes.shown == [question] * 2


@pytest.mark.parametrize("way", [_MENU, _RECENT, _LINK])
@pytest.mark.parametrize("how", [_ANOTHER_MODEL, _OLDER_STATE])
def test_discard_opens_the_replaced_project_that_was_read(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    way: str,
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    _replace(project, how, old)
    on_disk = project.read_bytes()
    reads: list[Path] = []

    def read(path: Path) -> LoadedProject:
        reads.append(path)
        return load_project(path)

    monkeypatch.setattr(background_jobs, "load_project", read)
    [boxes.answer] = _buttons_of_question(window) if how == _ANOTHER_MODEL else ["Discard"]

    opened = _open_same_again(window, monkeypatch, way)

    assert boxes.titles == [_UNSAVED]
    assert reads == [opened]
    assert window.project_path == opened
    assert _rows(window) == 0
    assert not window._could_lose_changes
    assert not window._file_holds_another_model
    assert project.read_bytes() == on_disk


@pytest.mark.parametrize("way", [_MENU, _RECENT, _LINK])
def test_save_puts_the_analyses_into_the_older_state_and_opens_it(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    _analyze(window, _COARSE)
    old = load_project(project)
    _analyze(window, _FINE)
    _write(old, project)
    boxes.answer = "Save"

    opened = _open_same_again(window, monkeypatch, way)  # ends with the save
    _finish_job(window)  # the project again

    assert boxes.shown == [(_UNSAVED, _IN_DOUBT.format(name=project.name))]
    assert _spacings_mm(load_project(project)) == [5.0, 4.0]
    assert window.project_path == opened
    assert _rows(window) == 2
    assert not window._could_lose_changes


@pytest.mark.parametrize("way", [_MENU, _RECENT, _LINK])
def test_save_as_keeps_the_analyses_and_opens_the_other_casting_model(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    _analyze(window, _COARSE)
    other = _replace_by_another_model(project)
    boxes.answer = "Save as..."
    kept = project.with_name("kept.mrcast")

    _choose_file(monkeypatch, "")  # Save as is canceled: nothing is opened or dropped
    held = window._loaded_project
    finished: list[tuple[str, bool]] = []
    window.job_finished.connect(lambda kind, succeeded: finished.append((kind, succeeded)))
    _open_same_again(window, monkeypatch, way)
    assert window._loaded_project is held
    assert window.project_path == project
    assert finished == [("open_project", False)]
    assert boxes.titles == [_UNSAVED]

    # The window knows about the file now and would ask before it reads the file again. Forget that:
    # this test is about the question that comes after the file was read.
    window._file_may_lack_analyses = window._file_holds_another_model = False
    _choose_file(monkeypatch, kept)
    opened = _open_same_again(window, monkeypatch, way)  # ends with Save as
    _finish_job(window)  # the other casting model
    assert boxes.titles == [_UNSAVED, _UNSAVED, _NOT_MERGED]
    assert _spacings_mm(load_project(kept)) == [5.0]
    assert project.read_bytes() == other
    assert window.project_path == opened
    assert _rows(window) == 0


def test_save_opens_the_saved_file_when_a_hard_link_keeps_the_older_state(
    window: "MainWindow", project: Path, boxes: _Boxes
) -> None:
    """Saving replaces the file, so the link is then another file, without the analyses."""
    old = load_project(project)
    _analyze(window, _COARSE)
    older = project.with_name("older.mrcast")
    _write(old, older)
    project.write_bytes(older.read_bytes())
    link = project.with_name("hard.mrcast")
    try:
        link.hardlink_to(project)
    except OSError:
        pytest.skip("the file system has no hard links")
    boxes.answer = "Save"

    assert window.open_recent_project(link)
    _finish_job(window)  # ends with the save
    _finish_job(window)  # the project again

    assert boxes.titles == [_UNSAVED]
    assert _spacings_mm(load_project(project)) == [5.0]
    assert window.project_path == project
    assert _rows(window) == 1


def test_a_failed_save_from_the_question_keeps_the_open_project(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = load_project(project)
    _analyze(window, _COARSE)
    _write(old, project)
    boxes.answer = "Save"

    def disk_full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(project))

    monkeypatch.setattr(background_jobs, "write_project", disk_full)
    _open_same_again(window, monkeypatch, _MENU)
    assert boxes.titles == [_UNSAVED, _SAVE_FAILED]
    assert not window.is_busy
    assert _rows(window) == 1
    assert window.is_modified


@pytest.mark.parametrize("how", [_ANOTHER_MODEL, _OLDER_STATE])
def test_discarded_settings_do_not_give_up_the_analyses(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """The first question is only about the settings: the window does not know of the file yet."""
    old = load_project(project)
    _analyze(window, _COARSE)
    assert window.set_mold_top("+z")
    _replace(project, how, old)
    answers = iter(["Discard", "Cancel"])
    ask = window._ask_save_changes

    def answer_next(path: Path) -> object:
        boxes.answer = next(answers)
        return ask(path)

    monkeypatch.setattr(window, "_ask_save_changes", answer_next)
    _open_same_again(window, monkeypatch, _MENU)

    text = _CHANGES if how == _OLDER_STATE else _OTHER_MODEL_CHANGES
    assert boxes.shown == [
        (_UNSAVED, _CHANGES.format(name=project.name)),
        (_UNSAVED, f"{text}\n\n{_NOTE}".format(name=project.name)),
    ]
    assert _rows(window) == 1
    assert window.is_modified


def test_save_after_discarded_settings_saves_them_with_the_analyses(
    window: "MainWindow", project: Path, boxes: _Boxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second question says that the project has unsaved changes, so Save writes them."""
    old = load_project(project)
    _analyze(window, _COARSE)
    assert window.set_mold_top("+z")
    _write(old, project)
    answers = iter(["Discard", "Save"])
    ask = window._ask_save_changes

    def answer_next(path: Path) -> object:
        boxes.answer = next(answers)
        return ask(path)

    monkeypatch.setattr(window, "_ask_save_changes", answer_next)
    _open_same_again(window, monkeypatch, _MENU)  # ends with the save
    _finish_job(window)  # the project again

    stored = load_project(project)
    assert _spacings_mm(stored) == [5.0]
    assert stored.project.casting_model is not None
    assert stored.project.casting_model.mold_orientation is not None
    assert _rows(window) == 1
    assert not window._could_lose_changes


@pytest.mark.parametrize("way", [_MENU, _RECENT, _LINK])
def test_nothing_is_asked_when_the_file_holds_all_listed_analyses(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    _analyze(window, _COARSE)
    run_distance_analysis(
        project, 0.004, registry=build_reader_registry()
    )  # another program adds one
    opened = _open_same_again(window, monkeypatch, way)
    assert boxes.shown == []
    assert window.project_path == opened
    assert _rows(window) == 2


@pytest.mark.parametrize("how", [_ANOTHER_MODEL, _OLDER_STATE])
def test_nothing_is_asked_when_the_window_lists_no_analyses(
    window: "MainWindow",
    project: Path,
    boxes: _Boxes,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    _replace(project, how, load_project(project))
    held = window._loaded_project
    _open_same_again(window, monkeypatch, _MENU)
    assert boxes.shown == []
    assert window._loaded_project is not held


def test_opening_another_project_without_the_analyses_asks_nothing(
    window: "MainWindow", project: Path, boxes: _Boxes
) -> None:
    other = project.with_name("other.mrcast")
    other.write_bytes(project.read_bytes())
    _analyze(window, _COARSE)
    assert window.open_recent_project(other)
    _finish_job(window)
    assert boxes.shown == []
    assert window.project_path == other
    assert _rows(window) == 0
