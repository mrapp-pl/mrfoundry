"""The distance-field preview: background analysis, slice, legend and translations."""

import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.field_analysis import ShownAnalysis
    from mrfoundry.app.main_window import MainWindow

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("child_jobs_in_thread")]

UiTranslation = Callable[[str, str, str], str]
"""Signature of ``ui_translation``: (language, context, English source) -> translation."""
WaitUntil = Callable[[Callable[[], bool]], bool]
"""Signature of ``wait_until``: process Qt events until the condition holds."""

_LEGEND_TITLE = "Distance to the surface [mm]"
_WAIT_TIMEOUT_S = 60.0
_POLL_INTERVAL_S = 0.001
_BLOCK_TIMEOUT_S = 30.0
_MM_PER_M = 1000.0
_WIDE_WINDOW_PX = (1400, 900)
_NARROW_WINDOW_PX = (700, 500)
_NOT_SAVED = "Without a project, analysis results are not saved."


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    # As in test_main_window.py: the Windows CI runners cannot create the VTK OpenGL
    # context, so there the tests check the unshown window.
    if sys.platform != "win32":
        # Wide enough for all five legend labels (a narrow view labels fewer ticks).
        main_window.resize(*_WIDE_WINDOW_PX)
        main_window.show()
    qapp.processEvents()
    yield main_window
    # Translators are installed application-wide: leave the next test in English.
    main_window.set_language("en")
    dispose_window(qapp, main_window)


@pytest.fixture
def ui_translation() -> UiTranslation:
    """Look up translations in the app's compiled translation files.

    The lookup fails when a text is untranslated or equals the English source, so
    comparing a visible text with it really checks that the language changed.
    """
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


@pytest.fixture
def wait_until(qapp: "QApplication") -> WaitUntil:
    """Process Qt events until ``condition()`` is true; return whether it became true."""

    def wait(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        return True

    return wait


def _run_analysis(window: "MainWindow", wait_until: WaitUntil) -> "ShownAnalysis":
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [True]
    result = window.shown_analysis
    assert result is not None
    return result


def _english_labels(window: "MainWindow") -> list[str]:
    """Return the legend's tick labels as the English UI draws them (with a dot)."""
    from mrfoundry.app.legend_labels import legend_label_format, legend_tick_texts

    actor = window.slice_actor
    assert actor is not None
    low_mm, high_mm = actor.mapper.scalar_range
    return legend_tick_texts(low_mm, high_mm, 5, legend_label_format(low_mm, high_mm))


def _text_actors_in_view(window: "MainWindow") -> list[str]:
    """Return the texts of the text actors in the 3D view (the legend's tick labels)."""
    from vtkmodules.vtkRenderingCore import vtkTextActor

    assert window.plotter is not None
    props = window.plotter.renderer.GetViewProps()
    texts: list[str] = []
    for index in range(props.GetNumberOfItems()):
        prop = props.GetItemAsObject(index)
        if isinstance(prop, vtkTextActor):
            texts.append(str(prop.GetInput()))
    return texts


def test_analysis_of_the_demo_model_shows_a_slice(
    window: "MainWindow", wait_until: WaitUntil
) -> None:
    result = _run_analysis(window, wait_until)

    assert result.record is None  # no project: nothing is stored
    assert result.sampled_max_distance_m == result.field.max_m > 0.0
    assert result.max_distance_m > result.field.max_m
    assert window.slice_actor is not None
    assert window.plotter is not None
    assert window.slice_actor in window.plotter.renderer.actors.values()
    assert not window.field_panel.isHidden()
    assert not window.is_analysis_running
    assert window.analyze_action.isEnabled()
    assert window.progress_bar.isHidden()
    status = window.statusBar().currentMessage()
    assert status.startswith("Distance field ready. Voxel spacing ")
    assert status.endswith(f" mm, warnings: {len(result.warnings)}. {_NOT_SAVED}")
    info = window.field_panel.info_text()
    assert "Voxel spacing: " in info
    nx, ny, nz = result.shape
    assert f"Voxel grid: {nx} \u00d7 {ny} \u00d7 {nz} cells" in info
    # The panel shows the one thinnest wall of the analysis, as "mrf analyze" prints it.
    from mrfoundry.app.wall_text import format_with_uncertainty_mm

    wall_m = result.thinnest_wall_m
    assert wall_m is not None
    assert result.thinnest_wall_source == "estimated"
    uncertainty_m = result.thinnest_wall_uncertainty_m
    assert uncertainty_m is not None
    value, plus_minus = format_with_uncertainty_mm(wall_m, uncertainty_m)
    assert f"Thinnest wall (estimate): {value} mm \u00b1 {plus_minus} mm" in info
    assert "Not saved: no project is open." in info


def test_slice_follows_the_axis_and_the_slider(window: "MainWindow", wait_until: WaitUntil) -> None:
    from mrfoundry.app.field_analysis import slice_position_m

    result = _run_analysis(window, wait_until)
    panel = window.field_panel
    for axis in (0, 1, 2):
        panel.axis_combo.setCurrentIndex(axis)
        # The slider counts layers from 1 (issue #1178); value 2 is the 0-based layer 1.
        assert panel.slider.minimum() == 1
        assert panel.slider.maximum() == result.field.grid.shape[axis]
        panel.slider.setValue(2)
        assert panel.index == 1
        actor = window.slice_actor
        assert actor is not None
        low, high = actor.GetBounds()[2 * axis : 2 * axis + 2]
        position_m = slice_position_m(result.field, axis, 1)
        assert low == pytest.approx(position_m)
        assert high == pytest.approx(position_m)


def test_the_worker_does_not_block_the_event_loop(
    window: "MainWindow",
    wait_until: WaitUntil,
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QTimer

    from mrfoundry.app import child_jobs
    from mrfoundry.workflow import CastingModelAnalysis, analyze_casting_model

    real_analysis = analyze_casting_model
    released_by_gui = threading.Event()
    worker_started = threading.Event()

    def blocking_analysis(*args: object, **kwargs: object) -> CastingModelAnalysis:
        worker_started.set()
        # Only the GUI thread's event loop can release this; a blocked GUI would time out.
        assert released_by_gui.wait(_BLOCK_TIMEOUT_S)
        return real_analysis(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(child_jobs, "analyze_casting_model", blocking_analysis)
    ticks: list[int] = []
    timer = QTimer()
    timer.setInterval(1)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    try:
        assert window.start_analysis()
        assert window.is_analysis_running
        assert not window.analyze_action.isEnabled()
        assert not window.start_analysis(), "a second analysis must not start"
        assert wait_until(worker_started.is_set)
        assert wait_until(lambda: len(ticks) >= 3), "the event loop stalled"
        assert window.is_analysis_running
        assert not window.progress_bar.isHidden()
        assert window.statusBar().currentMessage().startswith("Analyzing: ")
        released_by_gui.set()
        assert wait_until(lambda: not window.is_analysis_running)
    finally:
        released_by_gui.set()
        timer.stop()
    assert window.shown_analysis is not None
    assert window.slice_actor is not None


def test_legend_and_slice_values_are_in_millimeters(
    window: "MainWindow", wait_until: WaitUntil
) -> None:
    from mrfoundry.app.field_analysis import DISTANCE_MM_ARRAY

    result = _run_analysis(window, wait_until)
    assert window.legend_title() == _LEGEND_TITLE
    assert window.shown_legend_title() == _LEGEND_TITLE
    actor = window.slice_actor
    assert actor is not None
    low_mm, high_mm = actor.mapper.scalar_range
    assert low_mm == 0.0
    assert high_mm == pytest.approx(result.field.max_m * _MM_PER_M)
    shown = actor.mapper.dataset.cell_data[DISTANCE_MM_ARRAY]
    assert np.nanmax(shown) <= high_mm * (1.0 + 1e-12)
    assert "mm" in window.field_panel.position_text()
    # VTK's own tick labels are off; the same five values are drawn as text actors.
    assert window.plotter is not None
    (bar,) = window.plotter.scalar_bars.values()
    assert not bar.GetDrawTickLabels()
    labels = window.shown_legend_labels()
    assert labels == _english_labels(window)
    assert sorted(_text_actors_in_view(window)) == sorted(labels)
    assert len(labels) == 5
    assert labels[0] == "0.0"
    assert labels[-1] == f"{high_mm:.1f}"


@pytest.mark.skipif(sys.platform == "win32", reason="the unshown window has no 3D view size")
def test_legend_labels_are_refitted_when_the_view_is_resized(
    window: "MainWindow", wait_until: WaitUntil
) -> None:
    _run_analysis(window, wait_until)
    wide = window.shown_legend_labels()
    assert len(wide) == 5

    window.resize(*_NARROW_WINDOW_PX)
    assert wait_until(lambda: len(window.shown_legend_labels()) < 5), "labels were not reduced"
    narrow = window.shown_legend_labels()
    assert narrow[0] == wide[0]
    assert narrow[-1] == wide[-1]
    assert sorted(_text_actors_in_view(window)) == sorted(narrow)

    window.resize(*_WIDE_WINDOW_PX)
    assert wait_until(lambda: window.shown_legend_labels() == wide), "labels did not come back"


def test_polish_texts_after_switching(
    window: "MainWindow", wait_until: WaitUntil, ui_translation: UiTranslation
) -> None:
    _run_analysis(window, wait_until)
    window.language_actions["pl"].trigger()

    def pl(context: str, source: str) -> str:
        return ui_translation("pl", context, source)

    assert window.analysis_menu.title() == pl("MainWindow", "A&nalysis")
    assert window.analyze_action.text() == pl("MainWindow", "&Analyze")
    legend = pl("MainWindow", _LEGEND_TITLE)
    assert legend.endswith("[mm]")
    assert window.shown_legend_title() == legend
    english_labels = _english_labels(window)
    assert all("." in label for label in english_labels)
    polish_labels = window.shown_legend_labels()
    assert polish_labels == [label.replace(".", ",") for label in english_labels]
    assert polish_labels[0] == "0,0"
    assert sorted(_text_actors_in_view(window)) == sorted(polish_labels)
    panel = window.field_panel
    assert panel.windowTitle() == pl("FieldPanel", "Distance field")
    assert panel.axis_label.text() == pl("FieldPanel", "&Slice axis:")
    spacing_source = "Voxel spacing: {x} \u00d7 {y} \u00d7 {z} mm"
    spacing_prefix = pl("FieldPanel", spacing_source).split("{", 1)[0]
    assert panel.info_label.text().startswith(spacing_prefix)
    ready_prefix = pl(
        "MainWindow", "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
    ).split("{", 1)[0]
    assert window.statusBar().currentMessage().startswith(ready_prefix)

    window.language_actions["en"].trigger()
    assert window.analyze_action.text() == "&Analyze"
    assert window.shown_legend_title() == _LEGEND_TITLE
    assert window.shown_legend_labels() == english_labels
    assert panel.windowTitle() == "Distance field"


def test_failed_analysis_shows_a_warning(
    window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from mrfoundry.app import child_jobs
    from mrfoundry.mesh import OpenSurfaceError

    def failing_analysis(*_args: object, **_kwargs: object) -> None:
        raise OpenSurfaceError("voxelization needs a watertight surface mesh")

    monkeypatch.setattr(child_jobs, "analyze_casting_model", failing_analysis)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    assert window.start_analysis()
    assert wait_until(lambda: bool(finished))
    assert finished == [False]
    assert window.statusBar().currentMessage().startswith("The analysis failed.")
    assert shown == [
        (
            "Analysis failed",
            "The distance field could not be computed:\nThe model is not a closed solid, so "
            "it cannot be analyzed. Repair it in CAD first.",
        )
    ]
    assert window.slice_actor is None
    assert window.field_panel.isHidden()
    assert window.analyze_action.isEnabled()


def test_loading_a_new_model_discards_the_field(
    window: "MainWindow", wait_until: WaitUntil
) -> None:
    from mrfoundry.app.field_analysis import surface_mesh_from_polydata
    from mrfoundry.app.main_window import demo_solid

    _run_analysis(window, wait_until)
    window.show_surface(surface_mesh_from_polydata(demo_solid()))
    assert window.shown_analysis is None
    assert window.slice_actor is None
    assert window.shown_legend_title() is None
    assert window.shown_legend_labels() == []
    assert window.plotter is not None
    assert _text_actors_in_view(window) == []
    assert window.field_panel.isHidden()


def test_analysis_without_3d_view_shows_numbers_only(
    qapp: "QApplication",
    tmp_path: Path,
    wait_until: WaitUntil,
    ui_translation: UiTranslation,
) -> None:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.field_panel import format_spacing_mm
    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en", view_3d=False)
    try:
        if sys.platform != "win32":
            window.show()
        qapp.processEvents()
        assert window.plotter is None
        assert window.analyze_action.isEnabled()

        result = _run_analysis(window, wait_until)

        assert result.field.max_m > 0.0
        assert window.slice_actor is None
        assert window.shown_legend_title() is None
        assert window.shown_legend_labels() == []
        panel = window.field_panel
        assert not panel.isHidden()
        assert "Voxel spacing: " in panel.info_text()
        for control in (panel.axis_label, panel.axis_combo, panel.slider, panel.position_label):
            assert control.isHidden()
        ready_source = "Distance field ready. Voxel spacing {spacing} mm, warnings: {count}."
        no_view_source = "The 3D view is not available, so no slice is shown."
        values = {
            "spacing": format_spacing_mm(result.spacing_m),
            "count": len(result.warnings),
        }
        expected = [ready_source.format(**values), no_view_source, _NOT_SAVED]
        assert window.statusBar().currentMessage() == " ".join(expected)

        window.language_actions["pl"].trigger()
        # Polish numbers use a decimal comma (F3.5).
        values["spacing"] = format_spacing_mm(result.spacing_m, decimal_point=",")
        translated = [
            ui_translation("pl", "MainWindow", ready_source).format(**values),
            ui_translation("pl", "MainWindow", no_view_source),
            ui_translation("pl", "MainWindow", _NOT_SAVED),
        ]
        assert window.statusBar().currentMessage() == " ".join(translated)
    finally:
        window.set_language("en")
        window.close()
        qapp.processEvents()


def test_unresolved_solid_warnings_are_translated(
    window: "MainWindow", ui_translation: UiTranslation
) -> None:
    from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_QUANTITY, VOLUME_DEVIATION_QUANTITY
    from mrfoundry.project import AnalysisWarning

    volume = AnalysisWarning(
        code="out_of_range", message="x", quantity=VOLUME_DEVIATION_QUANTITY, value=-0.571
    )
    surface = AnalysisWarning(
        code="out_of_range", message="x", quantity=UNRESOLVED_SURFACE_QUANTITY, value=0.1734
    )
    volume_source = (
        "Part of the solid is not resolved by the voxel grid: the voxel volume differs "
        "from the volume of the model by {deviation} %, so walls thinner than a voxel "
        "may be missing. Give a finer voxel spacing or the thinnest wall thickness."
    )
    surface_source = (
        "Part of the solid is not resolved by the voxel grid: {share} % of its surface "
        "has no voxel inside the solid nearby. If another warning says that the triangles "
        "are not consistently oriented, repair that first: a finer voxel spacing does not "
        "fill the overlap of bodies. Otherwise walls thinner than a voxel are missing: "
        "give a finer voxel spacing or the thinnest wall thickness."
    )
    panel = window.field_panel
    assert panel.warning_message(volume) == volume_source.format(deviation="-57.1")
    assert panel.warning_message(surface) == surface_source.format(share="17.3")

    window.language_actions["pl"].trigger()
    pl_volume = ui_translation("pl", "FieldPanel", volume_source)
    pl_surface = ui_translation("pl", "FieldPanel", surface_source)
    assert panel.warning_message(volume) == pl_volume.format(deviation="-57,1")
    assert panel.warning_message(surface) == pl_surface.format(share="17,3")
    window.language_actions["en"].trigger()
