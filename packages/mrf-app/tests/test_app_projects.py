"""The desktop app creates, opens, analyzes and saves ``.mrcast`` projects.

The STEP and STL models are generated in ``tmp_path``; no CAD files are committed. With a
project open, Analyze runs ``mrfoundry.workflow.run_distance_analysis`` (as ``mrf analyze``
does) and stores the analysis in the project; a stored analysis is shown from its results
file without recomputing it.
"""

import errno
import io
import os
import re
import sys
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

WaitUntil = Callable[[Callable[[], bool]], bool]
Translate = Callable[[str, str, str], str]
"""(language, context, English source) -> translation."""

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_NOT_SAVED = "Without a project, analysis results are not saved."
_BOX_MM = (100.0, 80.0, 50.0)


@pytest.fixture
def make_window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main import create_main_window

    windows: list[MainWindow] = []

    def make() -> "MainWindow":
        settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(qapp, settings, language="en")
        # As in test_field_preview.py: the Windows CI runners cannot create the VTK OpenGL
        # context, so there the tests check the unshown window.
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        windows.append(window)
        return window

    yield make
    # A test may leave unsaved changes: closing would then open the modal "Unsaved changes"
    # question and block the run (headless CI included). Answer it with Discard.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
        try:
            for window in windows:
                dispose_window(qapp, window)
        finally:
            # Translators are installed application-wide: leave the next test in English.
            for window in windows:
                window._switcher.set_language("en")


@pytest.fixture
def window(make_window: Callable[[], "MainWindow"]) -> "MainWindow":
    return make_window()


@pytest.fixture
def wait_until(qapp: "QApplication") -> WaitUntil:
    def wait(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        return True

    return wait


@pytest.fixture
def ui_translation() -> Translate:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translators: dict[str, QTranslator] = {}

    def translate(language: str, context: str, source: str) -> str:
        if language not in translators:
            translator = QTranslator()
            assert translator.load(str(translation_binary(language)))
            translators[language] = translator
        text = translators[language].translate(context, source)
        assert text, f"no {language} translation for {source!r}"
        assert text != source, f"the {language} translation equals the source {source!r}"
        return text

    return translate


_GLOSSARY = Path(__file__).resolve().parents[3] / "docs" / "GLOSSARY.md"


def _glossary_polish(english: str) -> str:
    """The Polish column of the glossary row whose English column is ``english``."""
    for line in _GLOSSARY.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[1] == english:
            return cells[0]
    raise AssertionError(f"{english!r} is not in {_GLOSSARY}")


@pytest.fixture(scope="module")
def step_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    path = tmp_path_factory.mktemp("step") / "housing.step"
    write_step(make_box_with_cylinder(), path)
    return path


def _stl_file(path: Path) -> Path:
    import trimesh

    trimesh.creation.box(extents=list(_BOX_MM)).export(path, file_type="stl")
    return path


def _analyze(window: "MainWindow", wait_until: WaitUntil) -> None:
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [True]


def _finish_job(window: "MainWindow") -> None:
    """Process events until the window's background job (import, open, save...) has ended."""
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _new_project(window: "MainWindow", step_file: Path, tmp_path: Path) -> Path:
    project = tmp_path / "housing.mrcast"
    assert window.create_project(step_file, None, project)
    _finish_job(window)
    assert window.project_path == project
    return project


def test_project_from_step_is_analyzed_and_stored(
    window: "MainWindow", step_file: Path, tmp_path: Path, wait_until: WaitUntil
) -> None:
    from mrfoundry.project import load_project

    project = _new_project(window, step_file, tmp_path)
    assert project.is_file()
    assert window.project_path == project
    assert window.windowTitle() == "housing.mrcast - mrFOUNDRY Cast Design"
    assert not window.project_panel.isHidden()
    assert window.project_panel.analyses_list.topLevelItemCount() == 0
    assert window.save_project_action.isEnabled()
    assert window.statusBar().currentMessage() == "Project: housing."

    _analyze(window, wait_until)

    loaded = load_project(project)
    assert len(loaded.project.analyses) == 1
    record = loaded.project.analyses[0]
    assert record.results_file is not None
    assert record.results_file in loaded.files
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == record
    assert shown.max_distance_m == record.max_distance_m
    assert shown.thinnest_wall_m == record.thinnest_wall_m
    panel = window.project_panel
    assert panel.analyses_list.topLevelItemCount() == 1
    assert panel.selected_index == 0
    from mrfoundry.app.field_panel import format_spacing_mm, format_spacing_range_mm
    from mrfoundry.app.wall_text import format_with_uncertainty_mm

    assert record.thinnest_wall_m is not None
    assert record.thinnest_wall_source == "estimated"
    assert record.thinnest_wall_uncertainty_m is not None
    assert shown.thinnest_wall_uncertainty_m == record.thinnest_wall_uncertainty_m
    value, plus_minus = format_with_uncertainty_mm(
        record.thinnest_wall_m, record.thinnest_wall_uncertainty_m
    )
    from mrfoundry.app.modulus_text import modulus_texts

    assert record.modulus is not None
    assert shown.modulus == record.modulus
    modulus = modulus_texts(record.modulus)
    assert modulus.modulus_mm is not None
    row = panel.row_texts(0)
    assert row[1:] == [
        format_spacing_range_mm(record.spacing_m),
        f"{value} \u00b1 {plus_minus}",
        modulus.modulus_mm,
        str(len(record.warnings)),
    ]
    item = panel.analyses_list.topLevelItem(0)
    assert item is not None
    spacing_tip = item.toolTip(1)
    assert spacing_tip == f"Voxel spacing: {format_spacing_mm(record.spacing_m)} mm"
    assert "Stored in the project." in window.field_panel.info_text()
    status = window.statusBar().currentMessage()
    assert f"Voxel spacing {format_spacing_mm(record.spacing_m)} mm" in status
    assert _NOT_SAVED not in status
    if window.plotter is not None and sys.platform != "win32":
        assert window.slice_actor is not None


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_reopened_project_lists_and_shows_the_stored_analysis(
    make_window: Callable[[], "MainWindow"],
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import child_jobs
    from mrfoundry.project import load_project
    from mrfoundry.workflow import read_distance_field

    first = make_window()
    project = _new_project(first, step_file, tmp_path)
    _analyze(first, wait_until)
    first.close()

    def no_recomputing(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a stored analysis must not be recomputed")

    monkeypatch.setattr(child_jobs, "run_distance_analysis", no_recomputing)
    monkeypatch.setattr(child_jobs, "analyze_casting_model", no_recomputing)
    window = make_window()
    assert window.open_project(project)
    _finish_job(window)

    panel = window.project_panel
    assert not panel.isHidden()
    assert panel.analyses_list.topLevelItemCount() == 1
    assert window.shown_analysis is None
    assert window.import_result is not None
    assert window.import_result.reader == "step"

    panel.select(0)  # as a click on the row
    shown = window.shown_analysis
    assert shown is not None
    loaded = load_project(project)
    record = loaded.project.analyses[0]
    assert shown.record == record
    stored = read_distance_field(loaded, record)
    np.testing.assert_array_equal(shown.field.values_m, stored["distance_m"])
    assert shown.field.grid.inside_count == record.grid["inside_cells"]
    assert not window.field_panel.isHidden()
    status = window.statusBar().currentMessage()
    assert status.startswith("Stored analysis of ")
    if window.plotter is not None and sys.platform != "win32":
        assert window.slice_actor is not None


def test_stored_analysis_time_out_of_local_range_is_shown_in_utc_in_the_status_bar(
    make_window: Callable[[], "MainWindow"],
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stored time at the start of the ``datetime`` range cannot be shown west of UTC.

    ``astimezone()`` raises ``OverflowError`` for it; the status bar shows it in UTC, as the
    project panel does, instead of failing.
    """
    from datetime import datetime

    from mrfoundry.app.project_panel import DATE_TIME_FORMAT, UTC_SUFFIX
    from mrfoundry.project import load_project, save_project

    tzset = getattr(time, "tzset", None)
    if tzset is None:
        pytest.skip("time.tzset is not available on this platform (Windows)")
    first = make_window()
    project = _new_project(first, step_file, tmp_path)
    _analyze(first, wait_until)
    first.close()

    earliest = datetime.fromisoformat("0001-01-01T00:00:00Z")
    loaded = load_project(project)
    record = loaded.project.analyses[0].model_copy(update={"created_at": earliest})
    save_project(
        loaded.project.model_copy(update={"analyses": [record]}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )

    monkeypatch.setenv("TZ", "EST+5")
    tzset()
    try:
        with pytest.raises(OverflowError):
            earliest.astimezone()
        window = make_window()
        assert window.open_project(project)
        _finish_job(window)
        window.project_panel.select(0)
        status = window.statusBar().currentMessage()
    finally:
        # Restore TZ first and then apply it, so a TZ set before the test is in effect again.
        monkeypatch.undo()
        tzset()
    # Compared with strftime itself: "%Y" pads year 1 to "0001" on some platforms only.
    date = earliest.strftime(DATE_TIME_FORMAT) + UTC_SUFFIX
    assert status.startswith(f"Stored analysis of {date}. ")


def test_gui_and_command_show_the_same_numbers(
    window: "MainWindow", step_file: Path, tmp_path: Path, wait_until: WaitUntil
) -> None:
    from mrfoundry.app.cli import main as mrf
    from mrfoundry.app.field_panel import format_mm
    from mrfoundry.app.wall_text import format_with_uncertainty_mm
    from mrfoundry.core.units import m_to_mm
    from mrfoundry.project import load_project

    project = _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    gui_info = window.field_panel.info_text()

    out = io.StringIO()
    with redirect_stdout(out):
        assert mrf(["analyze", str(project)]) == 0

    gui, command = load_project(project).project.analyses
    assert gui.thinnest_wall_m is not None
    assert gui.thinnest_wall_m == command.thinnest_wall_m
    assert gui.max_distance_m == command.max_distance_m
    assert gui.spacing_m == command.spacing_m
    assert gui.grid["shape"] == command.grid["shape"]
    assert gui.thinnest_wall_uncertainty_m is not None
    assert gui.thinnest_wall_uncertainty_m == command.thinnest_wall_uncertainty_m
    # What each shows, in millimeters: the estimate with its uncertainty, the same digits.
    value, plus_minus = format_with_uncertainty_mm(
        gui.thinnest_wall_m, gui.thinnest_wall_uncertainty_m
    )
    wall = f"{value} mm \u00b1 {plus_minus} mm"
    assert f"Thinnest wall (estimate): {wall}" in gui_info
    assert f"Maximum distance: {format_mm(gui.max_distance_m)} mm" in gui_info
    printed = out.getvalue()
    assert f"thinnest wall: {wall} (estimated, " in printed
    assert f"max distance: {m_to_mm(command.max_distance_m):.4g} mm" in printed
    # The solidification modulus of the whole casting: the same value, the same digits.
    from mrfoundry.app.modulus_text import modulus_texts

    assert gui.modulus is not None
    assert command.modulus is not None
    assert gui.modulus.modulus_m == command.modulus.modulus_m
    texts = modulus_texts(gui.modulus)
    parts = f"(V = {texts.volume_cm3} cm\u00b3, A = {texts.area_cm2} cm\u00b2)"
    assert f"Solidification modulus: {texts.modulus_mm} mm {parts}" in gui_info
    printed_parts = f"(V = {texts.volume_cm3} cm3, A = {texts.area_cm2} cm2)"
    assert f"modulus: {texts.modulus_mm} mm {printed_parts}" in printed


def test_new_project_through_the_dialogs_asks_for_the_stl_unit(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    from mrfoundry.project import load_project

    model = _stl_file(tmp_path / "block.stl")
    target = tmp_path / "out" / "block"  # the dialog adds the suffix
    target.parent.mkdir()
    asked: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(model), ""))
    _answer_save_dialog(monkeypatch, str(target) + ".mrcast")
    names = window.stl_unit_names()

    def ask_unit(*args: object) -> tuple[str, bool]:
        asked.append(str(args[1]))
        return names[0], True  # millimeters

    monkeypatch.setattr(QInputDialog, "getItem", ask_unit)
    window.new_project_action.trigger()
    _finish_job(window)

    created = target.with_name("block.mrcast")
    assert asked == ["STL unit"]
    assert window.project_path == created
    loaded = load_project(created)
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.original_units == "mm"
    assert loaded.project.analyses == []


def _answer_save_dialog(
    monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> list[tuple[str, str, str]]:
    """Make the next save dialogs return ``answer`` (``None`` cancels).

    Returns the ``(title, start, filters)`` the dialogs were opened with.
    """
    from PySide6.QtWidgets import QFileDialog

    seen: list[tuple[str, str, str]] = []

    def fake_save(_parent: object, title: str, start: str, filters: str) -> tuple[str, str]:
        seen.append((title, start, filters))
        return ("" if answer is None else answer), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", fake_save)
    return seen


def test_save_dialog_starts_at_the_model_with_the_project_suffix(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _answer_save_dialog(monkeypatch, None)
    assert window.ask_project_target(tmp_path / "block.stl") is None
    assert seen == [
        (
            "Save the new project",
            str(tmp_path / "block.mrcast"),
            ";;".join(window.project_file_filters()),
        )
    ]


def test_save_dialog_adds_the_project_suffix_and_asks_before_replacing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]

    def question(_parent: object, _title: str, text: str, *_args: object) -> object:
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    (tmp_path / "x.mrcast").write_bytes(b"old")
    _answer_save_dialog(monkeypatch, str(tmp_path / "x"))
    model = tmp_path / "block.stl"

    assert window.ask_project_target(model) is None
    assert window.ask_project_target(model) == tmp_path / "x.mrcast"
    assert asked == ["x.mrcast already exists. Do you want to replace it?"] * 2

    # A name that already has the suffix was confirmed by the dialog: no second question.
    _answer_save_dialog(monkeypatch, str(tmp_path / "x.mrcast"))
    assert window.ask_project_target(model) == tmp_path / "x.mrcast"
    assert len(asked) == 2


def test_create_project_does_not_replace_an_unconfirmed_existing_file(
    window: "MainWindow", step_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    existing = tmp_path / "x.mrcast"
    existing.write_bytes(b"precious")
    # "x" was confirmed (if at all) as "x"; the suffix makes it the existing "x.mrcast".
    assert window.create_project(step_file, None, tmp_path / "x", overwrite=True)
    _finish_job(window)
    assert existing.read_bytes() == b"precious"
    assert shown == [
        (
            "Cannot save project",
            "The project x.mrcast could not be saved:\nThe file already exists.",
        )
    ]
    assert window.project_path is None


def test_create_project_replaces_a_confirmed_existing_file(
    window: "MainWindow", step_file: Path, tmp_path: Path
) -> None:
    existing = tmp_path / "x.mrcast"
    existing.write_bytes(b"old")
    assert window.create_project(step_file, None, existing, overwrite=True)
    _finish_job(window)
    with zipfile.ZipFile(existing) as archive:
        assert "project.json" in archive.namelist()
    assert window.project_path == existing


def test_save_writes_the_open_project(
    window: "MainWindow", step_file: Path, tmp_path: Path, wait_until: WaitUntil
) -> None:
    from mrfoundry.project import load_project

    project = _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    before = load_project(project)
    project.unlink()

    window.save_project_action.trigger()
    _finish_job(window)

    assert window.statusBar().currentMessage() == "Project saved: housing.mrcast"
    after = load_project(project)
    assert after.project == before.project
    assert after.provenance == before.provenance
    assert dict(after.files) == dict(before.files)


def test_open_model_without_a_project_says_results_are_not_saved(
    window: "MainWindow", step_file: Path, tmp_path: Path, wait_until: WaitUntil
) -> None:
    project = _new_project(window, step_file, tmp_path)
    assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
    _finish_job(window)

    assert window.project_path is None
    assert window.project_panel.isHidden()
    assert not window.save_project_action.isEnabled()
    assert window.windowTitle() == "mrFOUNDRY Cast Design"
    assert window.statusBar().currentMessage().endswith(_NOT_SAVED)

    _analyze(window, wait_until)
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record is None
    assert window.statusBar().currentMessage().endswith(_NOT_SAVED)
    assert "Not saved: no project is open." in window.field_panel.info_text()
    from mrfoundry.project import load_project

    assert load_project(project).project.analyses == []


def test_unreadable_project_shows_a_warning(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    broken = tmp_path / "broken.mrcast"
    broken.write_bytes(b"not a zip archive")
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))

    assert window.open_project(broken)
    _finish_job(window)
    assert shown == ["Cannot open project"]
    assert window.project_path is None


def test_polish_texts_after_switching(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    ui_translation: Translate,
) -> None:
    _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    window.language_actions["pl"].trigger()

    def pl(context: str, source: str) -> str:
        return ui_translation("pl", context, source)

    assert window.new_project_action.text() == pl("MainWindow", "&New project from model...")
    assert window.open_project_action.text() == pl("MainWindow", "Open &project...")
    assert window.save_project_action.text() == pl("MainWindow", "&Save")
    assert window.open_model_action.text() == pl("MainWindow", "Open &model...")
    panel = window.project_panel
    assert panel.windowTitle() == pl("ProjectPanel", "Project")
    header = panel.analyses_list.headerItem()
    assert [header.text(column) for column in range(5)] == [
        pl("ProjectPanel", "Date"),
        pl("ProjectPanel", "Spacing\n[mm]"),
        pl("ProjectPanel", "Thinnest\nwall [mm]"),
        pl("ProjectPanel", "Modulus\n[mm]"),
        pl("ProjectPanel", "Warnings"),
    ]
    # The Polish term comes from the glossary, so the test source holds no Polish (rule 0).
    modulus_term = _glossary_polish("solidification modulus").casefold()
    modulus_header = pl("ProjectPanel", "Modulus\n[mm]").casefold()
    assert modulus_header.startswith(modulus_term.split()[0])
    modulus_line = pl(
        "FieldPanel", "Solidification modulus: {modulus} mm (V = {volume} cm³, A = {area} cm²)"
    )
    assert modulus_line.casefold().startswith(modulus_term)
    assert modulus_line.split("{")[0] in window.field_panel.info_text()
    assert panel.info_text().startswith(pl("ProjectPanel", "Project: {name}").split("{")[0])
    assert pl("FieldPanel", "Stored in the project.") in window.field_panel.info_text()
    assert window.stage_text("results_file") == pl(
        "MainWindow", "Analyzing: saving the results in the project..."
    )

    window.language_actions["en"].trigger()
    assert panel.windowTitle() == "Project"
    assert window.save_project_action.text() == "&Save"


def test_save_keeps_analyses_stored_by_the_command(
    window: "MainWindow", step_file: Path, tmp_path: Path, wait_until: WaitUntil
) -> None:
    from mrfoundry.app.cli import main as mrf
    from mrfoundry.project import load_project

    # One analysis in the app, two more by "mrf analyze" on the same file, then File > Save
    # in the window that is still open.
    project = _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    for _ in range(2):
        with redirect_stdout(io.StringIO()):
            assert mrf(["analyze", str(project)]) == 0
    stored = load_project(project).project.analyses
    assert len(stored) == 3

    window.save_project_action.trigger()
    _finish_job(window)

    assert window.statusBar().currentMessage() == "Project saved: housing.mrcast"
    assert load_project(project).project.analyses == stored
    panel = window.project_panel
    assert panel.analyses_list.topLevelItemCount() == 3
    assert panel.selected_index == 0  # the app's own analysis is still the shown one
    loaded = window.loaded_project
    assert loaded is not None
    assert loaded.project.analyses == stored
    panel.select(2)  # an analysis of the command shows from its stored field
    shown = window.shown_analysis
    assert shown is not None
    assert shown.record == stored[2]


def test_save_refuses_a_file_with_another_casting_model(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.workflow import create_project_from_import, import_casting_model

    project = _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    other = import_casting_model(
        _stl_file(tmp_path / "block.stl"), "mm", registry=window.reader_registry
    )
    create_project_from_import(other, project, overwrite=True)
    before = project.read_bytes()
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))

    assert window.save_current_project()
    _finish_job(window)

    assert shown == ["Cannot save project"]
    assert project.read_bytes() == before


def test_analyze_refuses_a_file_that_holds_another_casting_model(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.workflow import create_project_from_import, import_casting_model

    project = _new_project(window, step_file, tmp_path)
    held = window.loaded_project
    assert held is not None
    # As "mrf import ... --force" does while the window is open.
    other = import_casting_model(
        _stl_file(tmp_path / "block.stl"), "mm", registry=window.reader_registry
    )
    create_project_from_import(other, project, overwrite=True)
    before = project.read_bytes()
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)

    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"

    assert finished == [False]
    assert shown == ["Analysis not run"]
    assert project.read_bytes() == before  # nothing was stored in the other model's file
    assert window.loaded_project is held  # the window still holds its own model
    assert window.shown_analysis is None


def test_click_on_an_analysis_without_a_field_returns_to_the_shown_one(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.cli import main as mrf

    project = _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    with redirect_stdout(io.StringIO()):
        assert mrf(["analyze", str(project), "--no-field"]) == 0
    window.save_project_action.trigger()  # the window reads the analysis of the command
    _finish_job(window)
    panel = window.project_panel
    assert panel.analyses_list.topLevelItemCount() == 2
    assert panel.selected_index == 0
    shown_before = window.shown_analysis
    assert shown_before is not None
    dialogs: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda _parent, title, _text: dialogs.append(title)
    )

    panel.select(1)  # as a click on the row without a distance field

    assert dialogs == ["No distance field"]
    assert panel.selected_index == 0  # back on the analysis that is shown
    assert window.shown_analysis is shown_before


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_failed_analysis_replaces_the_status_of_the_shown_one(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import child_jobs

    _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    assert window.show_stored_analysis(0)  # as a click on the stored analysis
    assert window.statusBar().currentMessage().startswith("Stored analysis of ")
    shown_before = window.shown_analysis

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise ValueError("the voxel grid would need too many cells")

    monkeypatch.setattr(child_jobs, "run_distance_analysis", failing_analysis)
    monkeypatch.setattr(QMessageBox, "exec", lambda *_args: None)
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"

    assert finished == [False]
    status = window.statusBar().currentMessage()
    assert status.startswith(
        "The analysis failed. The window shows the earlier stored analysis of "
    )
    assert window.shown_analysis is shown_before  # the earlier field stays on view

    assert window.show_stored_analysis(0)  # showing an analysis clears the failure
    assert window.statusBar().currentMessage().startswith("Stored analysis of ")


_SIDE_PANEL_FONTS = {
    "platform": (1.0, 100.0),
    "large": (1.6, 100.0),
    "wide": (1.0, 150.0),
}
"""Window fonts for the side-panel layout test: name -> (factor on the platform's point size,
letter spacing in percent). Test inputs, not physical constants.

The layout must hold whatever font the platform gives, so the test does not rely on the
platform's font alone. "large" makes the field panel's lines need more height than the
default dock split gives the panel, so the test sees whether the panel is fitted to them.
"wide" makes a one-line text wider than Qt's preferred width for wrapped labels, so the
label's size hint asks for two lines where its real width needs one (QLabel height 14 vs
sizeHint 28, as under offscreen Qt on Windows 11).
"""
_MAX_LAYOUT_PASSES = 20
"""How many event-loop passes the layout may take to settle (a test limit)."""


def _analysis_over_the_size_limit(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    limit_bytes: int,
) -> tuple[list[tuple[str, str]], Path]:
    """Analyze with the project size limit lowered; return the dialogs shown and the project."""
    from functools import partial

    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.project import save_project
    from mrfoundry.workflow import distance_analysis

    project = _new_project(window, step_file, tmp_path)
    monkeypatch.setattr(
        distance_analysis, "save_project", partial(save_project, max_uncompressed_bytes=limit_bytes)
    )
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text: shown.append((title, text))
    )
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [False]
    return shown, project


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_analysis_over_the_size_limit_says_it_could_not_be_stored(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before_limit = 1_000
    shown, project = _analysis_over_the_size_limit(
        window, step_file, tmp_path, wait_until, monkeypatch, before_limit
    )

    assert len(shown) == 1
    title, text = shown[0]
    assert title == "Analysis could not be stored"
    assert text.startswith("The analysis finished, but its result is too large to store")
    assert re.search(r"would hold \d+\.\d+ MB, over the limit of \d+\.\d+ MB", text)
    assert "coarser analysis resolution" in text
    assert "could not be computed" not in text
    assert "e+" not in text
    from mrfoundry.project import load_project

    assert load_project(project).project.analyses == []  # the project file is unchanged


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_analysis_too_large_to_store_uses_the_polish_decimal_comma(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
) -> None:
    window.language_actions["pl"].trigger()
    shown, _project = _analysis_over_the_size_limit(
        window, step_file, tmp_path, wait_until, monkeypatch, 1_000
    )

    assert len(shown) == 1
    title, text = shown[0]
    assert title == ui_translation("pl", "MainWindow", "Analysis could not be stored")
    assert re.search(r"zajmowałby \d+,\d+ MB, a limit wynosi \d+,\d+ MB", text)


def _failed_analysis(
    window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, str]:
    """Run an analysis that must fail; return the title, text and details of its one dialog."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [False]
    (dialog,) = shown
    return dialog


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize(
    ("error_number", "reason"),
    [
        (errno.EACCES, "Access to the file was denied."),
        (
            errno.ENOSPC,
            "A file operation failed (disk, permissions, or the file is in use).",
        ),
    ],
    ids=["read-only", "full-disk"],
)
def test_analysis_whose_project_cannot_be_written_says_the_result_is_lost(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
    error_number: int,
    reason: str,
    language: str,
) -> None:
    project = _new_project(window, step_file, tmp_path)
    before = project.read_bytes()
    files_before = sorted(project.parent.iterdir())
    window.language_actions[language].trigger()

    def failing_fsync(_descriptor: int) -> None:
        raise OSError(error_number, os.strerror(error_number))

    # The real save runs up to the end of writing its temporary file.
    monkeypatch.setattr(os, "fsync", failing_fsync)
    title, text, details = _failed_analysis(window, wait_until, monkeypatch)

    expected_title = "Analysis could not be stored"
    expected_text = (
        "The analysis finished, but it could not be stored in the project {name}:\n{reason}\n"
        "The result is lost."
    )
    if language != "en":
        expected_title = ui_translation(language, "MainWindow", expected_title)
        expected_text = ui_translation(language, "MainWindow", expected_text)
        reason = ui_translation(language, "ErrorTexts", reason)
    assert title == expected_title
    assert text == expected_text.format(name=project.name, reason=reason)
    assert os.strerror(error_number) in details
    assert project.read_bytes() == before
    assert sorted(project.parent.iterdir()) == files_before


@pytest.mark.usefixtures("child_jobs_in_thread")
@pytest.mark.parametrize("language", ["en", "pl"])
def test_failed_read_back_of_a_stored_analysis_does_not_say_the_result_is_lost(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
    ui_translation: Translate,
    language: str,
) -> None:
    from mrfoundry.app import analysis_worker
    from mrfoundry.project import load_project

    project = _new_project(window, step_file, tmp_path)
    window.language_actions[language].trigger()

    def failing_load(_path: Path) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    # Only the read-back after the save uses this name.
    monkeypatch.setattr(analysis_worker, "load_project", failing_load)
    title, text, _details = _failed_analysis(window, wait_until, monkeypatch)

    expected_title = "Cannot show analysis"
    expected_text = (
        "The analysis finished and was stored in the project {name}, but the project could not "
        "be read back:\n{reason}\nOpen the project again to see the result."
    )
    reason = "A file operation failed (disk, permissions, or the file is in use)."
    if language != "en":
        expected_title = ui_translation(language, "MainWindow", expected_title)
        expected_text = ui_translation(language, "MainWindow", expected_text)
        reason = ui_translation(language, "ErrorTexts", reason)
    assert title == expected_title
    assert text == expected_text.format(name=project.name, reason=reason)
    assert len(load_project(project).project.analyses) == 1


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_file_error_before_the_result_is_stored_keeps_the_analysis_failed_text(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.workflow import distance_analysis

    _new_project(window, step_file, tmp_path)

    def failing_import(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))

    monkeypatch.setattr(distance_analysis, "import_casting_model_from_project", failing_import)
    title, text, _details = _failed_analysis(window, wait_until, monkeypatch)

    assert title == "Analysis failed"
    assert text == "The distance field could not be computed:\nAccess to the file was denied."


def _settle_layout(qapp: "QApplication", widgets: "list[QWidget]") -> None:
    """Process events and activate the layouts of ``widgets`` until no geometry changes."""
    previous = None
    for _ in range(_MAX_LAYOUT_PASSES):
        qapp.processEvents()
        for widget in widgets:
            layout = widget.layout()
            if layout is not None:
                layout.activate()
        current = [widget.geometry() for widget in widgets]
        if current == previous:
            return
        previous = current
    raise AssertionError(f"the layout did not settle in {_MAX_LAYOUT_PASSES} passes")


@pytest.mark.parametrize("font_name", list(_SIDE_PANEL_FONTS))
def test_polish_side_panels_show_every_line_and_whole_headers(
    qapp: "QApplication",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    ui_translation: Translate,
    font_name: str,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QLabel, QWidget

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    # Without the 3D view, so the window can be shown on every CI runner; the side panels
    # are laid out the same way.
    window = create_main_window(qapp, settings, language="pl", view_3d=False)
    try:
        # The font is set on the window, not on the application, so other tests keep theirs.
        size_factor, letter_spacing_percent = _SIDE_PANEL_FONTS[font_name]
        font = QFont(window.font())
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * size_factor)
        else:
            font.setPixelSize(round(font.pixelSize() * size_factor))
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, letter_spacing_percent)
        window.setFont(font)
        window.show()
        # The default size, 1280x800 px, where the screen is large enough (the Windows CI
        # runners have a smaller one, and the window is then fitted to it).
        screen = window.screen().availableGeometry()
        if screen.width() >= 1280 and screen.height() >= 800:
            assert (window.width(), window.height()) == (1280, 800)
        _new_project(window, step_file, tmp_path)
        _analyze(window, wait_until)

        stored = ui_translation("pl", "FieldPanel", "Stored in the project.")
        panel = window.field_panel
        assert panel.info_label.text().endswith(stored)
        area = panel.scroll_area
        body = area.widget()
        assert isinstance(body, QWidget)
        labels = [label for label in body.findChildren(QLabel) if label.isVisibleTo(body)]
        assert panel.info_label in labels
        assert panel.warnings_label in labels
        _settle_layout(qapp, [window, panel, area, body, *labels])

        viewport_height = area.viewport().height()
        scroll_range = area.verticalScrollBar().maximum()
        for label in labels:
            # Every line fits in the label at the width the layout gave it. (Its size hint
            # is no measure: Qt computes the hint of wrapped text at a width of its own.)
            if label.hasHeightForWidth():
                needed = label.heightForWidth(label.width())
            else:
                needed = label.sizeHint().height()
            assert label.height() >= needed, label.text()
            # The label is in view or the scroll bar reaches its last line.
            bottom = label.mapTo(body, label.rect().bottomLeft()).y()
            assert bottom <= body.height(), label.text()
            assert bottom <= viewport_height + scroll_range, label.text()

        # Where the window has room, the panel is fitted to its lines, so all of them are in
        # view without scrolling. The room is the panel's height plus what the model panel,
        # in the same dock area, can give up down to its minimum height.
        body_width = max(area.contentsRect().width(), body.minimumSizeHint().width())
        if body.hasHeightForWidth():
            body_needed = body.heightForWidth(body_width)
        else:
            body_needed = body.sizeHint().height()
        model = window.model_panel
        shares_area = window.dockWidgetArea(model) == window.dockWidgetArea(panel)
        shares_area = shares_area and not model.isHidden()
        model_minimum = max(model.minimumHeight(), model.minimumSizeHint().height())
        room = panel.height() + (model.height() - model_minimum if shares_area else 0)
        if panel.height() - viewport_height + body_needed <= room:
            assert scroll_range == 0
            assert viewport_height >= body_needed
        elif shares_area:
            # Otherwise the panel has all the room there is: the model panel is at its minimum.
            assert model.height() == model_minimum

        tree = window.project_panel.analyses_list
        header = tree.header()
        warnings_column = 4
        assert header.model().headerData(warnings_column, header.orientation()) == (
            ui_translation("pl", "ProjectPanel", "Warnings")
        )
        columns = warnings_column + 1
        for column in range(columns):
            assert header.sectionSize(column) >= header.sectionSizeHint(column)
        assert sum(header.sectionSize(c) for c in range(columns)) <= tree.viewport().width()
        assert not tree.horizontalScrollBar().isVisible()
    finally:
        try:
            dispose_window(qapp, window)
        finally:
            window._switcher.set_language("en")


def _stl_project(window: "MainWindow", tmp_path: Path) -> Path:
    project = tmp_path / "block.mrcast"
    assert window.create_project(_stl_file(tmp_path / "block.stl"), "mm", project)
    _finish_job(window)
    return project


def _checked_mold_top(window: "MainWindow") -> list[str]:
    return [axis for axis, action in window.mold_top_actions.items() if action.isChecked()]


def test_mold_top_is_kept_marked_as_modified_and_saved(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.project import load_project

    window = make_window()
    project = _stl_project(window, tmp_path)
    assert window.mold_orientation is None
    assert _checked_mold_top(window) == []
    assert all(action.isEnabled() for action in window.mold_top_actions.values())
    assert "Mold top: not set" in window.project_panel.info_text()

    window.mold_top_actions["+y"].trigger()

    orientation = window.mold_orientation
    assert orientation is not None
    assert orientation.up == (0.0, 1.0, 0.0)
    assert window.is_modified
    assert window.windowTitle() == "*block.mrcast - mrFOUNDRY Cast Design"
    assert _checked_mold_top(window) == ["+y"]
    assert "Mold top: +Y" in window.project_panel.info_text()
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation is None  # not saved yet
    if window.plotter is not None and sys.platform != "win32":
        assert window.mold_top_actor is not None
        assert float(np.dot(window.plotter.camera.up, orientation.up)) > 0.0

    window.save_project_action.trigger()
    _finish_job(window)

    assert not window.is_modified
    assert window.windowTitle() == "block.mrcast - mrFOUNDRY Cast Design"
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == orientation

    reopened = make_window()
    assert reopened.open_project(project)
    _finish_job(reopened)
    assert reopened.mold_orientation == orientation
    assert _checked_mold_top(reopened) == ["+y"]
    assert not reopened.is_modified


def test_unsaved_mold_top_is_saved_before_an_analysis(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil
) -> None:
    from mrfoundry.project import MoldOrientation, load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("-z")
    _analyze(window, wait_until)

    loaded = load_project(project)
    assert len(loaded.project.analyses) == 1
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.mold_orientation == MoldOrientation.from_axis("-z")
    assert window.mold_orientation == MoldOrientation.from_axis("-z")
    assert not window.is_modified
    assert _checked_mold_top(window) == ["-z"]


def test_unsaved_mold_top_asks_before_going_on(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save]
    asked: list[str] = []

    def answer(_parent: object, title: str, *_args: object) -> QMessageBox.StandardButton:
        asked.append(title)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", answer)

    went_on: list[bool] = []

    assert not window.maybe_save_changes(lambda: went_on.append(True))  # canceled
    assert window.is_modified
    assert went_on == []
    assert window.maybe_save_changes(lambda: went_on.append(True))  # saved
    assert went_on == []  # not before the save job has succeeded
    _finish_job(window)
    assert went_on == [True]
    assert asked == ["Unsaved changes", "Unsaved changes"]
    assert not window.is_modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation is not None
    assert stored.mold_orientation.axis == "+x"


def test_mold_top_needs_a_project(window: "MainWindow", tmp_path: Path) -> None:
    assert not any(action.isEnabled() for action in window.mold_top_actions.values())
    assert not window.set_mold_top("+z")

    assert window.load_model(_stl_file(tmp_path / "block.stl"), "mm")
    _finish_job(window)

    assert not window.is_busy
    assert not any(action.isEnabled() for action in window.mold_top_actions.values())
    assert not window.set_mold_top("+z")
    assert window.mold_orientation is None
    assert all(
        action.toolTip() == "Open a project to choose the mold top."
        for action in window.mold_top_actions.values()
    )


def _no_question(*_args: object) -> object:
    raise AssertionError("no question was expected")


def _expect_no_dialog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any message box the window would open fail the test instead of blocking it.

    The window uses the static ``QMessageBox.question``/``warning``/``information``;
    patching ``QMessageBox.exec`` would not intercept them.
    """
    from PySide6.QtWidgets import QMessageBox

    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, _no_question)


@pytest.mark.parametrize(
    "dialog", ["new_project_dialog", "open_project_dialog", "open_model_dialog"]
)
def test_canceled_file_dialog_asks_nothing_and_keeps_the_change(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dialog: str
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: ("", ""))
    monkeypatch.setattr(QMessageBox, "question", _no_question)

    getattr(window, dialog)()

    assert window.project_path == project
    assert window.is_modified
    assert _checked_mold_top(window) == ["+x"]
    # Save, so that closing the window in the fixture teardown asks nothing.
    assert window.save_current_project()
    _finish_job(window)
    assert not window.is_modified


def test_discard_opens_the_chosen_project_without_the_change(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from mrfoundry.project import load_project

    other = tmp_path / "other"
    other.mkdir()
    second = _stl_project(window, other)
    first = _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(second), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)

    window.open_project_action.trigger()
    _finish_job(window)

    assert window.project_path == second
    assert not window.is_modified
    assert window.mold_orientation is None
    stored = load_project(first).project.casting_model
    assert stored is not None
    assert stored.mold_orientation is None
    monkeypatch.setattr(QMessageBox, "question", _no_question)
    assert window.close()  # nothing left to save


def test_save_after_own_analysis_does_not_ask(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wait_until: WaitUntil
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    _expect_no_dialog(monkeypatch)
    _analyze(window, wait_until)
    assert window.set_mold_top("+z")

    assert window.save_current_project()
    _finish_job(window)

    stored = load_project(project).project
    assert len(stored.analyses) == 1
    assert stored.casting_model is not None
    assert stored.casting_model.mold_orientation is not None


def test_mold_top_round_trip_through_a_save_that_merges_analyses(
    make_window: Callable[[], "MainWindow"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait_until: WaitUntil,
) -> None:
    from mrfoundry.app.cli import main as mrf
    from mrfoundry.project import MoldOrientation, load_project

    # One analysis in the app, then an unsaved mold top; "mrf analyze" adds a second
    # analysis to the file on disk (which still has no mold top). File > Save merges both.
    window = make_window()
    project = _stl_project(window, tmp_path)
    _analyze(window, wait_until)
    assert window.set_mold_top("-y")
    assert window.is_modified
    with redirect_stdout(io.StringIO()):
        assert mrf(["analyze", str(project)]) == 0
    on_disk = load_project(project).project
    assert len(on_disk.analyses) == 2
    assert on_disk.casting_model is not None
    assert on_disk.casting_model.mold_orientation is None
    _expect_no_dialog(monkeypatch)

    window.save_project_action.trigger()
    _finish_job(window)

    assert not window.is_modified
    assert window.statusBar().currentMessage() == "Project saved: block.mrcast"
    assert window.project_panel.analyses_list.topLevelItemCount() == 2
    assert window.mold_orientation == MoldOrientation.from_axis("-y")
    stored = load_project(project).project
    assert stored.analyses == on_disk.analyses
    assert stored.casting_model is not None
    assert stored.casting_model.mold_orientation == MoldOrientation.from_axis("-y")

    reopened = make_window()
    assert reopened.open_project(project)
    _finish_job(reopened)
    assert reopened.mold_orientation == MoldOrientation.from_axis("-y")
    assert _checked_mold_top(reopened) == ["-y"]
    assert reopened.project_panel.analyses_list.topLevelItemCount() == 2
    assert not reopened.is_modified


@pytest.mark.parametrize(
    "up", [(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)]
)
def test_oblique_view_has_equal_parts_along_up_and_across(up: tuple[float, float, float]) -> None:
    from mrfoundry.app.main_window import oblique_view_vector

    view = oblique_view_vector(np.array(up))

    assert float(view @ np.array(up)) == pytest.approx(1.0)
    assert float(np.linalg.norm(view)) == pytest.approx(np.sqrt(3.0))


def test_oblique_view_with_z_up_is_the_isometric_view() -> None:
    from mrfoundry.app.main_window import oblique_view_vector

    np.testing.assert_allclose(oblique_view_vector(np.array([0.0, 0.0, 1.0])), [1.0, 1.0, 1.0])


def test_polish_mold_top_texts(
    window: "MainWindow", tmp_path: Path, ui_translation: Translate
) -> None:
    _stl_project(window, tmp_path)
    assert window.set_mold_top("-x")
    minus_x = "\N{MINUS SIGN}X"
    # the tool tip is the menu text without its number mnemonic (a tool tip shows "&" as is)
    assert window.mold_top_actions["-x"].toolTip() == f"Mold top: {minus_x}"
    window.language_actions["pl"].trigger()

    def pl(context: str, source: str) -> str:
        return ui_translation("pl", context, source)

    assert window.orientation_menu.title() == pl("MainWindow", "&Orientation")
    # -X is the second entry of MOLD_TOP_LABELS, so its number mnemonic is &2
    assert window.mold_top_actions["-x"].text() == "&2 " + pl(
        "MainWindow", "Mold top: {direction}"
    ).format(direction=minus_x)
    assert window.mold_top_actions["-x"].toolTip() == pl(
        "MainWindow", "Mold top: {direction}"
    ).format(direction=minus_x)
    assert not any("&" in action.toolTip() for action in window.mold_top_actions.values())
    panel_line = pl("ProjectPanel", "Mold top: {direction}").format(direction=minus_x)
    assert panel_line in window.project_panel.info_text()
    assert window.save_current_project()
    _finish_job(window)


# -- parting plane (workflow step 3) ------------------------------------------------------


def test_parting_plane_needs_a_mold_top(window: "MainWindow", tmp_path: Path) -> None:
    panel = window.parting_plane_panel
    _stl_project(window, tmp_path)

    assert not panel.isHidden()
    assert not panel.enabled_check.isEnabled()
    assert panel.hint_text() == "Choose the mold top first (Orientation menu)."
    assert window.parting_plane_range_m() is None
    assert not window.set_parting_plane(0.0)
    assert window.parting_plane is None
    assert not window.is_modified
    assert "Parting plane: not set" in window.project_panel.info_text()


def test_parting_plane_is_kept_marked_as_modified_and_saved(
    make_window: Callable[[], "MainWindow"], tmp_path: Path
) -> None:
    from mrfoundry.project import load_project

    window = make_window()
    panel = window.parting_plane_panel
    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.save_current_project()
    _finish_job(window)
    half_height_m = 0.5e-3 * _BOX_MM[2]  # the box is centered on the origin
    assert window.parting_plane_range_m() == pytest.approx((-half_height_m, half_height_m))
    assert panel.enabled_check.isEnabled()
    assert not panel.enabled_check.isChecked()
    assert not panel.offset_spin.isEnabled()

    panel.enabled_check.setChecked(True)  # starts at mid-height

    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.0)
    assert window.is_modified
    assert panel.offset_spin.isEnabled()
    assert "Parting plane: 0 mm along the mold top" in window.project_panel.info_text()
    if window.plotter is not None and sys.platform != "win32":
        assert window.parting_plane_actor is not None

    panel.offset_spin.setValue(10.0)

    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.010)
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.parting_plane is None  # not saved yet

    window.save_project_action.trigger()
    _finish_job(window)

    assert not window.is_modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.parting_plane == plane

    reopened = make_window()
    assert reopened.open_project(project)
    _finish_job(reopened)
    assert reopened.parting_plane == plane
    assert not reopened.is_modified
    assert reopened.parting_plane_panel.enabled_check.isChecked()
    assert reopened.parting_plane_panel.offset_spin.value() == pytest.approx(10.0)


def test_slider_and_mid_height_move_the_parting_plane(window: "MainWindow", tmp_path: Path) -> None:
    panel = window.parting_plane_panel
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")
    half_length_m = 0.5e-3 * _BOX_MM[0]
    panel.enabled_check.setChecked(True)

    panel.offset_slider.setValue(panel.offset_slider.maximum())

    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(half_length_m)

    panel.mid_height_button.click()

    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.0)
    assert window.save_current_project()
    _finish_job(window)


def test_unchecking_removes_the_parting_plane(window: "MainWindow", tmp_path: Path) -> None:
    panel = window.parting_plane_panel
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    panel.enabled_check.setChecked(True)
    assert window.parting_plane is not None

    panel.enabled_check.setChecked(False)

    assert window.parting_plane is None
    assert window.parting_plane_actor is None
    assert not panel.offset_spin.isEnabled()
    assert window.save_current_project()
    _finish_job(window)


def test_a_new_project_does_not_show_the_previous_parting_height(
    window: "MainWindow", tmp_path: Path
) -> None:
    panel = window.parting_plane_panel
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    _stl_project(window, first)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.005)
    assert window.save_current_project()
    _finish_job(window)
    assert panel.offset_spin.text() == "5.00 mm"

    _stl_project(window, second)  # File > New project from model: no mold top, no plane

    assert window.parting_plane is None
    assert panel.offset_spin.text() == panel.offset_spin.specialValueText()
    assert (panel.offset_spin.minimum(), panel.offset_spin.maximum()) == (0.0, 0.0)
    assert panel.offset_slider.value() == panel.offset_slider.minimum()


def test_another_mold_top_removes_the_parting_plane(window: "MainWindow", tmp_path: Path) -> None:
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.01)

    assert window.set_mold_top("+y")

    assert window.parting_plane is None
    assert window.parting_plane_actor is None
    assert not window.parting_plane_panel.enabled_check.isChecked()
    assert window.statusBar().currentMessage() == (
        "The parting plane was removed: place it again for the new mold top."
    )

    assert window.set_parting_plane(0.02)
    assert window.set_mold_top("+y")  # the same mold top keeps the plane
    assert window.parting_plane is not None
    assert window.save_current_project()
    _finish_job(window)


def test_stored_parting_plane_outside_the_model_opens_unchanged(
    window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.project import MoldOrientation, PartingPlane, load_project, save_project

    project = _stl_project(window, tmp_path)
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    offset_m = 0.123456789  # above the 50 mm high box, and finer than the spin box shows
    parted = reference.model_copy(
        update={
            "mold_orientation": MoldOrientation.from_axis("+z"),
            "parting_plane": PartingPlane(offset_m=offset_m),
        }
    )
    save_project(
        loaded.project.model_copy(update={"casting_model": parted}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )

    assert window.open_project(project)
    _finish_job(window)

    panel = window.parting_plane_panel
    assert not window.is_modified
    assert window.parting_plane == PartingPlane(offset_m=offset_m)
    assert panel.offset_m == offset_m
    assert panel.offset_spin.maximum() >= 123.45
    assert panel.offset_spin.value() == pytest.approx(123.46)


def test_parting_plane_is_read_only_during_an_analysis(
    window: "MainWindow", tmp_path: Path, wait_until: WaitUntil
) -> None:
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.005)
    assert window.save_current_project()
    _finish_job(window)  # the plane is stored: the analysis below starts without a save
    assert not window.is_modified
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()

    assert not window.parting_plane_panel.isEnabled()
    assert not window.set_parting_plane(0.01)

    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [True]
    assert window.parting_plane_panel.isEnabled()
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.005)
    assert not window.is_modified


def test_parting_plane_follows_a_model_away_from_the_origin(
    window: "MainWindow", tmp_path: Path
) -> None:
    import trimesh

    # The box spans x 40..140, y 10..90, z 200..250 mm: nowhere near the origin.
    box = trimesh.creation.box(extents=list(_BOX_MM))
    box.apply_translation([90.0, 50.0, 225.0])
    path = tmp_path / "away.stl"
    box.export(path, file_type="stl")
    assert window.create_project(path, "mm", tmp_path / "away.mrcast")
    _finish_job(window)
    panel = window.parting_plane_panel

    assert window.set_mold_top("+z")
    assert window.parting_plane_range_m() == pytest.approx((0.200, 0.250))
    panel.enabled_check.setChecked(True)  # mid-height of the model, not the origin
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.225)
    panel.offset_slider.setValue(panel.offset_slider.maximum())
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.250)
    panel.mid_height_button.click()
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.225)

    # The opposite direction measures along -z: the range is mirrored and negative.
    assert window.set_mold_top("-z")
    assert window.parting_plane is None  # another mold top removes the plane
    assert window.parting_plane_range_m() == pytest.approx((-0.250, -0.200))
    panel.enabled_check.setChecked(True)
    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(-0.225)

    assert window.set_mold_top("+x")
    assert window.parting_plane_range_m() == pytest.approx((0.040, 0.140))


def test_mid_height_is_halfway_between_the_lowest_and_highest_point() -> None:
    from mrfoundry.app.parting_plane_panel import mid_height_m

    assert mid_height_m((-0.02, 0.06)) == pytest.approx(0.02)


def test_polish_parting_plane_texts(
    window: "MainWindow", tmp_path: Path, ui_translation: Translate
) -> None:
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0125)
    window.language_actions["pl"].trigger()

    def pl(context: str, source: str) -> str:
        return ui_translation("pl", context, source)

    panel = window.parting_plane_panel
    assert panel.windowTitle() == pl("PartingPlanePanel", "Parting plane")
    assert panel.enabled_check.text() == pl("PartingPlanePanel", "Flat &parting plane")
    assert panel.hint_text() == pl("PartingPlanePanel", "Undercuts are not checked yet.")
    panel_line = pl("ProjectPanel", "Parting plane: {offset} mm along the mold top").format(
        offset="12,5"
    )
    assert "12,5" in panel_line  # the Polish decimal comma, not a point
    assert panel_line in window.project_panel.info_text()
    assert window.save_current_project()
    _finish_job(window)


def test_save_then_open_opens_the_chosen_project_after_the_save(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from mrfoundry.project import MoldOrientation, load_project

    other = tmp_path / "other"
    other.mkdir()
    second = _stl_project(window, other)
    first = _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(second), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)
    kinds: list[str] = []
    window.job_finished.connect(lambda kind, _succeeded: kinds.append(kind))

    window.open_project_action.trigger()
    _finish_job(window)  # the save; the open starts when it has succeeded
    _finish_job(window)

    assert len(kinds) == 2
    stored = load_project(first).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == MoldOrientation.from_axis("+x")
    assert window.project_path == second
    assert not window.is_modified


def test_failed_save_goes_on_with_nothing(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import background_jobs
    from mrfoundry.app.main_window import MainWindow

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+x")

    def failing_save(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "save_project", failing_save)
        shown: list[str] = []
        patch.setattr(QMessageBox, "exec", lambda box: shown.append(box.windowTitle()))
        patch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)
        went_on: list[bool] = []
        analyses: list[bool] = []
        window.analysis_finished.connect(analyses.append)
        closes: list[bool] = []

        def close_spy() -> bool:
            closes.append(True)
            return MainWindow.close(window)

        patch.setattr(window, "close", close_spy)

        assert window.maybe_save_changes(lambda: went_on.append(True))
        _finish_job(window)
        assert window.start_analysis()  # saves first: the save fails, no analysis starts
        _finish_job(window)
        assert not window.close()  # Save on closing: the save fails, the window stays
        _finish_job(window)

        assert shown == ["Cannot save project"] * 3
        assert went_on == []
        assert analyses == []
        assert closes == [True]  # the close was not repeated after the failed save
        assert window.is_modified
        assert window.project_path == project
    assert window.save_current_project()  # so that the fixture teardown asks nothing
    _finish_job(window)
    assert not window.is_modified


def test_close_with_save_closes_after_the_save(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app.main_window import MainWindow
    from mrfoundry.project import MoldOrientation, load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("-y")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)
    closes: list[bool] = []

    def close_spy() -> bool:
        closed = MainWindow.close(window)
        closes.append(closed)
        return closed

    monkeypatch.setattr(window, "close", close_spy)

    assert not window.close()  # the window closes when the save has succeeded
    _finish_job(window)

    assert closes == [False, True]
    assert not window.is_modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == MoldOrientation.from_axis("-y")


def test_mold_top_is_refused_while_a_job_runs(window: "MainWindow", tmp_path: Path) -> None:
    from mrfoundry.project import MoldOrientation, load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.save_current_project()
    assert window.is_busy

    assert not window.set_mold_top("-x")
    assert not any(action.isEnabled() for action in window.mold_top_actions.values())
    _finish_job(window)

    assert window.mold_orientation == MoldOrientation.from_axis("+z")
    assert not window.is_modified
    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.mold_orientation == MoldOrientation.from_axis("+z")


def test_parting_plane_is_refused_while_a_job_runs(window: "MainWindow", tmp_path: Path) -> None:
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0)
    assert window.save_current_project()
    assert window.is_busy

    assert not window.set_parting_plane(0.01)
    assert not window.parting_plane_panel.isEnabled()
    _finish_job(window)

    plane = window.parting_plane
    assert plane is not None
    assert plane.offset_m == pytest.approx(0.0)
    assert not window.is_modified


# -- keyboard mnemonics ---------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_duplicate_mnemonics_between_menu_bar_and_docked_panels(
    window: "MainWindow", language: str
) -> None:
    """Docked panels share the Alt+letter scope of the menu bar, so no letter may repeat."""
    import re

    from PySide6.QtWidgets import QAbstractButton, QDockWidget, QGroupBox, QLabel

    window.language_actions[language].trigger()
    owners: dict[str, list[str]] = {}

    def add(text: str) -> None:
        for match in re.finditer(r"&(?!&)(.)", text):
            owners.setdefault(match.group(1).casefold(), []).append(text)

    for action in window.menuBar().actions():
        add(action.text())
    for dock in window.findChildren(QDockWidget):
        widget = dock.widget()
        assert widget is not None
        for label in widget.findChildren(QLabel):
            add(label.text())
        for button in widget.findChildren(QAbstractButton):
            add(button.text())
        for group in widget.findChildren(QGroupBox):
            add(group.title())
    assert len(owners) >= 9  # menu bar titles plus the panel labels were found
    duplicates = {letter: texts for letter, texts in owners.items() if len(texts) > 1}
    assert not duplicates


@pytest.mark.parametrize(("language", "letter"), [("en", "p"), ("pl", "i")])
def test_flat_parting_plane_check_box_has_its_own_mnemonic(
    window: "MainWindow", language: str, letter: str
) -> None:
    """Alt+letter reaches the check box, and no other control of the panel uses the letter."""
    import re

    from PySide6.QtWidgets import QAbstractButton, QGroupBox, QLabel

    window.language_actions[language].trigger()
    panel = window.parting_plane_panel
    widget = panel.widget()
    assert widget is not None

    def letters(text: str) -> list[str]:
        return [match.group(1).casefold() for match in re.finditer(r"&(?!&)(.)", text)]

    assert letters(panel.enabled_check.text()) == [letter]
    others = [
        *(label.text() for label in widget.findChildren(QLabel)),
        *(
            button.text()
            for button in widget.findChildren(QAbstractButton)
            if button is not panel.enabled_check
        ),
        *(group.title() for group in widget.findChildren(QGroupBox)),
    ]
    assert any(letters(text) for text in others)  # the label and the button were found
    assert [text for text in others if letter in letters(text)] == []


# -- audit 2026-12-07: save action, pending spin input, UI-language numbers -----------------


def test_save_action_does_not_pass_its_checked_flag_on(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``triggered(bool)`` must not end up as the ``then`` callback of the save."""
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    reported: list[object] = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: reported.append(args))

    window.save_project_action.trigger()
    assert window._after_save is None
    _finish_job(window)

    assert reported == []
    assert not window.is_modified


def test_value_typed_into_the_parting_plane_spin_is_saved_with_ctrl_s(
    window: "MainWindow", tmp_path: Path
) -> None:
    from mrfoundry.project import load_project

    project = _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0125)
    assert window.save_current_project()
    _finish_job(window)
    spin = window.parting_plane_panel.offset_spin

    spin.lineEdit().setText("20")  # typed, not yet committed (no Enter, no focus-out)
    window.save_project_action.trigger()
    _finish_job(window)

    stored = load_project(project).project.casting_model
    assert stored is not None
    assert stored.parting_plane is not None
    assert stored.parting_plane.offset_m == pytest.approx(0.020)
    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == pytest.approx(0.020)
    assert spin.value() == pytest.approx(20.0)
    assert not window.is_modified


def _type_pending_offset(window: "MainWindow", tmp_path: Path) -> None:
    """Leave "20" typed (not committed) in the parting-plane spin of a saved project."""
    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0125)
    assert window.save_current_project()
    _finish_job(window)
    window.parting_plane_panel.offset_spin.lineEdit().setText("20")
    assert not window.is_modified


def test_typed_parting_plane_value_is_kept_by_a_language_switch(
    window: "MainWindow", tmp_path: Path
) -> None:
    _type_pending_offset(window, tmp_path)
    try:
        window.language_actions["pl"].trigger()

        assert window.parting_plane is not None
        assert window.parting_plane.offset_m == pytest.approx(0.020)
        assert window.parting_plane_panel.offset_spin.cleanText() == "20,00"
        assert window.is_modified
    finally:
        window.set_language("en")


def test_typed_parting_plane_value_makes_maybe_save_changes_ask(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _type_pending_offset(window, tmp_path)
    asked: list[object] = []

    def answer(*args: object) -> "QMessageBox.StandardButton":
        asked.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", answer)
    called: list[bool] = []

    assert not window.maybe_save_changes(lambda: called.append(True))
    assert len(asked) == 1
    assert called == []
    assert window.is_modified


def test_typed_parting_plane_value_makes_close_ask(
    window: "MainWindow", tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _type_pending_offset(window, tmp_path)
    asked: list[object] = []

    def answer(*args: object) -> "QMessageBox.StandardButton":
        asked.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", answer)

    assert not window.close()
    assert len(asked) == 1


def test_start_analysis_commits_the_typed_parting_plane_value(
    window: "MainWindow", tmp_path: Path
) -> None:
    _type_pending_offset(window, tmp_path)

    assert window.start_analysis()  # saves first because the typed value is a change
    assert window.parting_plane is not None
    assert window.parting_plane.offset_m == pytest.approx(0.020)
    assert window.is_modified or window.is_busy
    _finish_job(window)


def test_parting_plane_spin_follows_the_ui_language(window: "MainWindow", tmp_path: Path) -> None:
    from PySide6.QtCore import QLocale

    _stl_project(window, tmp_path)
    assert window.set_mold_top("+z")
    assert window.set_parting_plane(0.0125)
    spin = window.parting_plane_panel.offset_spin
    window.set_language("pl")
    assert spin.locale().decimalPoint() == QLocale("pl").decimalPoint() == ","
    assert spin.text().startswith("12,50")
    window.set_language("en")
    assert spin.text().startswith("12.50")


def test_oblique_mold_top_label_uses_the_ui_decimal_separator() -> None:
    from mrfoundry.app.project_panel import mold_top_label
    from mrfoundry.project import MoldOrientation

    orientation = MoldOrientation(up=(0.5, 0.0, 0.8660254037844386))
    assert mold_top_label(orientation) == "(0.5, 0, 0.866)"
    assert mold_top_label(orientation, ",") == "(0,5; 0; 0,866)"


def test_resolution_dialog_prefill_uses_ui_separator_and_no_exponent() -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution, AnalysisResolutionDialog

    initial = AnalysisResolution(spacing_mm=2.5, thinnest_wall_mm=0.00001)
    dialog = AnalysisResolutionDialog(None, initial, ",")
    assert dialog.spacing_edit.text() == "2,5"
    assert dialog.wall_edit.text() == "0,00001"
    assert AnalysisResolutionDialog(None, initial).spacing_edit.text() == "2.5"
