"""The desktop app creates, opens, analyzes and saves ``.mrcast`` projects.

The STEP and STL models are generated in ``tmp_path``; no CAD files are committed. With a
project open, Analyze runs ``mrfoundry.workflow.run_distance_analysis`` (as ``mrf analyze``
does) and stores the analysis in the project; a stored analysis is shown from its results
file without recomputing it.
"""

import io
import sys
import time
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
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def make_window(qapp: "QApplication", tmp_path: Path) -> Iterator[Callable[[], "MainWindow"]]:
    from PySide6.QtCore import QSettings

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
    for window in windows:
        # Translators are installed application-wide: leave the next test in English.
        window.set_language("en")
        window.close()
    qapp.processEvents()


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


def test_reopened_project_lists_and_shows_the_stored_analysis(
    make_window: Callable[[], "MainWindow"],
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import analysis_worker
    from mrfoundry.project import load_project
    from mrfoundry.workflow import read_distance_field

    first = make_window()
    project = _new_project(first, step_file, tmp_path)
    _analyze(first, wait_until)
    first.close()

    def no_recomputing(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a stored analysis must not be recomputed")

    monkeypatch.setattr(analysis_worker, "run_distance_analysis", no_recomputing)
    monkeypatch.setattr(analysis_worker, "analyze_casting_model", no_recomputing)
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
    target = tmp_path / "out" / "block"  # the suffix is added
    target.parent.mkdir()
    asked: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(model), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(target), ""))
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
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, _text: shown.append(title))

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
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, _text: shown.append(title))

    assert window.save_current_project()
    _finish_job(window)

    assert shown == ["Cannot save project"]
    assert project.read_bytes() == before


def test_failed_analysis_replaces_the_status_of_the_shown_one(
    window: "MainWindow",
    step_file: Path,
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import analysis_worker

    _new_project(window, step_file, tmp_path)
    _analyze(window, wait_until)
    assert window.show_stored_analysis(0)  # as a click on the stored analysis
    assert window.statusBar().currentMessage().startswith("Stored analysis of ")
    shown_before = window.shown_analysis

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise ValueError("the voxel grid would need too many cells")

    monkeypatch.setattr(analysis_worker, "run_distance_analysis", failing_analysis)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: None)
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"

    assert finished == [False]
    status = window.statusBar().currentMessage()
    assert status.startswith("The analysis failed. Stored analysis of ")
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
        window.set_language("en")
        window.close()
        qapp.processEvents()
