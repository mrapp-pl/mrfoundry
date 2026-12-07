"""The feeding-zone panel and the "Find hot spots" action of the main window (needs Qt)."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.workflow import STAGE_HOT_SPOTS, STAGE_ZONE_MODULI

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.feeding_zone_panel import FeedingZonePanel
    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_SPACING_MM = 5.0
_DUMBBELL_BOXES = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
"""Two cubes (60 mm and 40 mm) joined by a 20 mm bar: two zones, one neck."""
_ZONE_COLUMNS = 10


def _dumbbell() -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(_DUMBBELL_BOXES)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _wait_idle(window: MainWindow) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QApplication.processEvents()
        time.sleep(0.001)


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.set_language("en")
    main_window.close()
    qapp.processEvents()


@pytest.fixture
def analyzed(window: MainWindow) -> MainWindow:
    """The window with the dumbbell analyzed (distance field shown)."""
    window.show_surface(_dumbbell())
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(window)
    assert window.shown_analysis is not None
    return window


def _panel(window: MainWindow) -> FeedingZonePanel:
    return window.feeding_zone_panel


def _find(window: MainWindow) -> None:
    assert window.find_hot_spots()
    _wait_idle(window)


def test_action_is_enabled_only_with_an_analysis_shown(window: MainWindow) -> None:
    assert not window.find_hot_spots_action.isEnabled()  # demo solid, no analysis
    assert not window.find_hot_spots()
    window.show_surface(_dumbbell())
    assert not window.find_hot_spots_action.isEnabled()
    assert window.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    assert not window.find_hot_spots_action.isEnabled()  # a job runs
    _wait_idle(window)
    assert window.find_hot_spots_action.isEnabled()
    assert window.find_hot_spots()
    assert not window.find_hot_spots_action.isEnabled()
    assert not window.find_hot_spots()  # one job at a time
    _wait_idle(window)
    assert window.find_hot_spots_action.isEnabled()


def test_stage_texts_exist_for_both_stages(window: MainWindow) -> None:
    generic = window.stage_text("no such stage")
    assert window.stage_text(STAGE_HOT_SPOTS) != generic
    assert window.stage_text(STAGE_ZONE_MODULI) != generic


def test_rows_markers_and_notes_after_the_job(analyzed: MainWindow) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    assert panel.isVisibleTo(analyzed)
    result = panel.analysis
    assert result is not None
    assert len(result.zones) == 2
    assert panel.zone_table.rowCount() == len(result.zones)
    assert panel.zone_table.columnCount() == _ZONE_COLUMNS
    assert panel.neck_table.rowCount() == len(result.necks) == 1
    assert "Geometric method" in panel.method_label.text()
    assert "cores and chills" in panel.method_label.text()
    assert "Not stored in the project" in panel.stored_label.text()
    assert "Feeding zones: 2" in panel.summary_label.text()
    markers = analyzed.zone_markers
    assert markers is not None
    assert markers.zones == tuple(zone.zone for zone in result.zones)
    assert markers.actor_count == len(result.zones) + 1  # spheres and one label actor
    assert analyzed.statusBar().currentMessage() != ""


def test_choosing_a_row_highlights_its_marker_and_the_switch_hides_them(
    analyzed: MainWindow,
) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    markers = analyzed.zone_markers
    assert markers is not None
    base = markers.opacity(2)
    panel.select_zone(1)
    assert panel.selected_zone == 1
    assert markers.opacity(1) > markers.opacity(2) == base
    panel.select_zone(2)
    assert markers.opacity(2) > markers.opacity(1)
    panel.markers_check.setChecked(False)
    assert all(not actor.GetVisibility() for actor in markers._spheres.values())
    panel.markers_check.setChecked(True)
    assert all(actor.GetVisibility() for actor in markers._spheres.values())


def test_a_new_analysis_or_model_clears_panel_and_markers(analyzed: MainWindow) -> None:
    _find(analyzed)
    assert analyzed.zone_markers is not None
    assert analyzed.start_analysis(AnalysisResolution(spacing_mm=_SPACING_MM))
    _wait_idle(analyzed)
    panel = _panel(analyzed)
    assert panel.analysis is None
    assert panel.zone_table.rowCount() == 0
    assert panel.isHidden()
    assert analyzed.zone_markers is None
    _find(analyzed)
    assert panel.zone_table.rowCount() == 2
    analyzed.show_surface(_dumbbell())  # another model
    assert panel.analysis is None
    assert panel.isHidden()
    assert analyzed.zone_markers is None
    assert not analyzed.find_hot_spots_action.isEnabled()


def test_a_failed_job_shows_the_error_dialog_and_leaves_the_panel_empty(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    def fail(*_args: object) -> None:
        raise ValueError("the mesh is not the mesh of the field")

    monkeypatch.setattr("mrfoundry.app.main_window.analyze_shown_feeding_zones", fail)
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append((box.windowTitle(), box.text()))
    )
    _find(analyzed)
    assert [title for title, _text in shown] == ["Hot spots failed"]
    assert shown[0][1].startswith("The hot spots could not be found:\n")
    assert "not the mesh of the field" not in shown[0][1]  # English detail only under "Details"
    assert _panel(analyzed).analysis is None
    assert analyzed.zone_markers is None
    assert analyzed.find_hot_spots_action.isEnabled()


def _large_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    monkeypatch.setattr(
        "mrfoundry.app.main_window.hot_spot_step_cost",
        lambda _count: hot_spot_step_cost(6_000_000),
    )


def test_a_large_step_asks_first_and_declining_starts_nothing(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _large_cost(monkeypatch)
    asked: list[tuple[str, str]] = []

    def decline(_parent: object, title: str, text: str, *_rest: object) -> object:
        asked.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    assert not analyzed.find_hot_spots()
    assert not analyzed.is_busy
    assert len(asked) == 1
    title, text = asked[0]
    assert title == "Find hot spots"
    assert "6,000,000 voxels" in text
    assert "about 5.7 to 12.5 s on the measurement computer" in text
    assert "3.3 GiB" in text  # 6e6 voxels x 592 B
    assert "measured only on a plain block" in text  # 6e6: only the block was measured
    assert "extrapolation" not in text
    assert "one computer only" in text
    assert _panel(analyzed).analysis is None


@pytest.mark.parametrize(
    ("voxels", "block_only", "extrapolation"),
    [
        (500_000, False, True),  # below 1 009 714: outside every measurement
        (3_000_000, False, False),  # inside 1e6 to 5e6: neither sentence
        (6_000_000, True, False),  # above 5 023 517: only the block was measured
        (20_000_000, False, True),  # above 10 091 250: outside every measurement
    ],
)
def test_the_cost_text_names_the_basis_of_the_figures(
    analyzed: MainWindow, voxels: int, block_only: bool, extrapolation: bool
) -> None:
    from mrfoundry.app.hot_spot_cost import hot_spot_step_cost

    text = _panel(analyzed).cost_warning_text(hot_spot_step_cost(voxels))
    assert ("measured only on a plain block" in text) is block_only
    assert ("extrapolation" in text) is extrapolation


def test_a_large_step_runs_after_the_user_agrees(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    _large_cost(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    _find(analyzed)
    assert _panel(analyzed).analysis is not None


def test_closing_the_window_during_the_job_is_refused_without_hanging(
    analyzed: MainWindow,
) -> None:
    assert analyzed.find_hot_spots()
    assert not analyzed.close()
    assert analyzed.statusBar().currentMessage() == analyzed.close_refused_text()
    _wait_idle(analyzed)
    assert _panel(analyzed).analysis is not None  # the job still ended normally


def test_panel_texts_follow_the_language(
    analyzed: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _find(analyzed)
    panel = _panel(analyzed)
    english = panel.zone_table.horizontalHeaderItem(0)
    assert english is not None
    assert english.text() == "Zone"
    analyzed.set_language("pl")
    assert panel.windowTitle() == "Strefy zasilania"
    first = panel.zone_table.horizontalHeaderItem(0)
    assert first is not None
    assert first.text() == "Strefa"
    assert "Metoda geometryczna" in panel.method_label.text()
    assert analyzed.find_hot_spots_action.text() == "Znajdź &gorące węzły"
    # the decimal comma of Polish shows in the numbers of the table
    cell = panel.zone_table.item(0, 2)
    assert cell is not None
    assert "." not in cell.text()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_mnemonics_of_the_analysis_menu_are_unique(window: MainWindow, language: str) -> None:
    window.set_language(language)
    letters = []
    for action in window.analysis_menu.actions():
        text = action.text()
        if "&" in text:
            letters.append(text[text.index("&") + 1].lower())
    assert len(letters) >= 2
    assert len(set(letters)) == len(letters)
